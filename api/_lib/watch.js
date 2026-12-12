// Independent watch over the local engine: it is offline (no heartbeat) or a queued command is not being executed.
// State lives in the private queue document (doc.watch), so every problem is announced once and both sides share it.
// No LLM, no commands are executed or changed here: it only reads the queue and sends the owner a Telegram message.

"use strict";

const env = require("./env");

const COMMAND_LIMIT = 600;   // a command not picked up for 10 minutes
const OFFLINE = 600;         // with a command waiting: heartbeat this old means the computer is unreachable
const IDLE_OFFLINE = 900;    // nothing waiting: three missed heartbeats
const GPU_COMMANDS = ["prod_night", "prod_continue", "prod_auto", "prod_retry"];

const mins = (s) => Math.round(s / 60);

// Pure: returns the messages to send and the new doc.watch. No messages means nothing has to be written.
function evaluate(doc, now) {
  const old = doc.watch || {};
  const watch = { ...old, told: [...(old.told || [])], offline: old.offline || 0 };
  const messages = [];
  const seen = doc.worker && doc.worker.last_seen;
  if (!seen) return { messages, watch };
  const silent = now - seen;

  if (watch.offline && silent < OFFLINE) {
    messages.push(`✅ James: связь с компьютером восстановлена. Перерыв около ${mins(seen - watch.offline)} мин.`);
    watch.offline = 0;
  }

  const waiting = (doc.requests || []).filter((r) => r.status === "new" && now - r.created >= COMMAND_LIMIT && !watch.told.includes(`cmd:${r.id}`));
  if (waiting.length) {
    const lines = waiting.map((r) => `#${r.id} (${r.cmd}) — ждёт ${mins(now - r.created)} мин`);
    let text = `⚠️ James: команда не исполнена:\n${lines.join("\n")}`;
    if (silent >= OFFLINE) {
      text += `\nКомпьютер не на связи ${mins(silent)} мин: проверьте, что он включён, есть интернет и выполнен вход в Windows.`;
      watch.offline = watch.offline || seen;
    }
    if (waiting.some((r) => GPU_COMMANDS.includes(r.cmd))) {
      text += "\nКоманды запуска производства старше 10 минут сами не выполнятся — после восстановления отправьте заново.";
    }
    messages.push(text);
    watch.told = [...watch.told, ...waiting.map((r) => `cmd:${r.id}`)].slice(-50);
  } else if (silent >= IDLE_OFFLINE && !watch.offline) {
    messages.push(`⚠️ James: компьютер не на связи ${mins(silent)} мин (нет heartbeat). Проверьте, что он включён, есть интернет и выполнен вход в Windows.`);
    watch.offline = seen;
  }
  return { messages, watch };
}

async function sendOwner(text, fetchImpl = fetch) {
  const res = await fetchImpl(`https://api.telegram.org/bot${env.get("TELEGRAM_BOT_TOKEN")}/sendMessage`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ chat_id: env.get("TELEGRAM_CHAT_ID"), text: text.slice(0, 4000) }),
    signal: AbortSignal.timeout(5000),
  });
  if (!res.ok) throw new Error(`telegram ${res.status}`);
}

// Mark first, then send (two concurrent checks cannot both announce); a failed send restores the old marks.
async function run({ store, send = sendOwner, now = () => Math.floor(Date.now() / 1000) }) {
  if (!store.enabled) throw new Error("queue store disabled");
  if (!evaluate(await store.read(), now()).messages.length) return 0;
  const { result } = await store.update((doc) => {
    const before = doc.watch;
    const r = evaluate(doc, now());
    if (r.messages.length) doc.watch = r.watch;
    return { messages: r.messages, before };
  }, "director: watch [skip ci]");
  if (!result.messages.length) return 0;
  try {
    for (const text of result.messages) await send(text);
  } catch (err) {
    await store.update((doc) => { doc.watch = result.before || {}; }, "director: watch retry [skip ci]");
    throw err;
  }
  return result.messages.length;
}

// Precise 10-minute timer: a queued command starts one short GitHub job that calls the check ~10.5 minutes later
// (GitHub's own schedule is delayed by hours). Never breaks the command itself.
async function arm(fetchImpl = fetch) {
  const token = env.get("GH_DISPATCH_TOKEN");
  if (!token) return false;
  try {
    const repo = process.env.GITHUB_REPO || "rustams060575-bot/ar-design-agent";
    const res = await fetchImpl(`https://api.github.com/repos/${repo}/actions/workflows/watch.yml/dispatches`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "ar-design-watch", "content-type": "application/json" },
      body: JSON.stringify({ ref: process.env.GITHUB_REF || "main", inputs: { delay: "630" } }),
      signal: AbortSignal.timeout(4000),
    });
    if (res.status !== 204) console.error(`watch arm -> ${res.status}`);
    return res.status === 204;
  } catch (err) {
    console.error("watch arm:", err && err.message);
    return false;
  }
}

module.exports = { evaluate, run, arm };
