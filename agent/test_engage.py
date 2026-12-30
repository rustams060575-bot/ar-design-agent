"""Offline checks of the daily AR TARGET pack: no network, no model, no Telegram.   python agent/test_engage.py"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engage  # noqa: E402

CFG = json.loads((Path(engage.__file__).parent / "config.json").read_text(encoding="utf-8"))
CAP = "The new library wraps a public staircase around the reading room, so the climb becomes part of the visit."
ROW = {"source": "wraps a public staircase around the reading room", "comment": "Putting the public staircase around the reading room makes the climb part of the visit.",
       "ru": "Общественная лестница вокруг читального зала делает подъём частью посещения."}


class G:
    fail = ()

    def has(self, _):
        return True


def posts(g, handle, limit=5):
    if handle in g.fail:
        raise RuntimeError("meta 400: Invalid user id")
    at = (datetime.now(timezone.utc) - timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%S+0000")
    return [{"id": f"{handle}-1", "caption": CAP, "permalink": f"https://www.instagram.com/p/{handle}/", "timestamp": at, "name": handle, "followers": 10}]


class Pack(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.sent, self.marks, self.calls, self.ok = [], [], [], True
        engage.llm.last_usage = {"input_tokens": 6000, "output_tokens": 3000}
        reply = lambda *a, **k: (self.calls.append(1), json.dumps([{**ROW, "i": i} for i in range(15)], ensure_ascii=False))[1]
        self.p = [mock.patch.object(engage, "STATE_PATH", Path(self.dir.name) / "hub" / "s.json"), mock.patch.object(engage, "Graph", G),
                  mock.patch.object(engage, "fetch_posts", posts), mock.patch.object(engage, "feed", lambda *a: [{"title": "t", "link": "https://x.y/1"}]),
                  mock.patch.object(engage, "send_text", lambda t, m=None: (self.sent.append(t), self.marks.append(m), self.ok)[2]), mock.patch.object(engage.llm, "once", reply),
                  mock.patch.dict(os.environ, {"SEARCH_QUERY": ""})]
        [p.start() for p in self.p]

    def tearDown(self):
        [p.stop() for p in self.p]
        self.dir.cleanup()

    def test_pack_once_a_day(self):
        self.assertEqual(engage.run_engage(CFG), 0)
        text = "\n".join(self.sent)
        self.assertGreaterEqual(text.count("EN: "), 5)
        self.assertEqual(text.count("EN: "), text.count("RU: "))
        self.assertIn("Подписаться", text)
        self.assertTrue(all(len(t) <= 4000 for t in self.sent))
        n = len(self.sent)
        engage.run_engage(CFG)
        self.assertEqual((len(self.sent), len(self.calls)), (n, 1))          # second trigger: no duplicate, no second model call
        st = engage.load_state()
        self.assertEqual(len({s["account"] for s in st["sent"]}), len(st["sent"]))
        for name in engage.GROUPS.values():                                  # every direction is in the pack
            self.assertIn(name, text)
        self.assertIn("6000 + 3000, $0.0021", text)
        self.assertEqual(len(st["usage"]), 1)

    def test_card_buttons(self):
        engage.run_engage(CFG)
        cards = [m["inline_keyboard"] for m in self.marks if m]
        self.assertGreaterEqual(len(cards), 5)
        for rows in cards:
            self.assertEqual(rows[0][0]["copy_text"], {"text": ROW["comment"]})   # English only: no translation, no service text
            self.assertLessEqual(len(rows[0][0]["copy_text"]["text"]), 256)      # Telegram limit
            self.assertIn("/p/", rows[1][0]["url"])
            self.assertTrue(rows[1][1]["url"].startswith("https://www.instagram.com/"))
            self.assertTrue(all(len(b["callback_data"].encode()) <= 64 for b in rows[2]))

    def test_sample_card_touches_nothing(self):
        os.environ["SEARCH_QUERY"] = "test"
        self.assertEqual(engage.run_engage(CFG), 0)
        self.assertEqual((len(self.sent), self.calls, engage.STATE_PATH.exists()), (1, [], False))

    def test_not_delivered_is_not_recorded(self):
        self.ok = False
        self.assertEqual(engage.run_engage(CFG), 1)
        self.assertEqual(engage.load_state()["sent"], [])
        self.ok = True                                                       # the reserve run resends the same pack, the model is not asked again
        self.assertEqual(engage.run_engage(CFG), 0)
        self.assertEqual(len(self.calls), 1)
        self.assertGreaterEqual(len(engage.load_state()["sent"]), 5)
        self.assertNotIn("pending", engage.load_state())

    def test_crash_does_not_buy_a_second_request(self):
        with mock.patch.object(engage.llm, "once", side_effect=KeyboardInterrupt):
            self.assertRaises(KeyboardInterrupt, engage.run_engage, CFG)
        engage.run_engage(CFG)
        self.assertEqual(self.calls, [])

    def test_once_is_one_http_request(self):
        import llm
        self.p[5].stop()
        try:
            with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x", "OPENAI_API_KEY": "y"}), mock.patch.object(llm, "LLM_ENABLED", True), \
                    mock.patch.object(llm.requests, "post", side_effect=llm.requests.ConnectionError) as post:
                self.assertIsNone(llm.once("s", "p", CFG, 10, "claude-haiku-5-5"))
            self.assertEqual(post.call_count, 1)
        finally:
            self.p[5].start()

    def test_request_limit_stops_reading(self):
        seen = []

        def limited(g, handle, limit=5):
            seen.append(handle)
            raise RuntimeError("meta 403: (#4) Application request limit reached (code 4)")
        with mock.patch.object(engage, "fetch_posts", limited):
            engage.run_engage(CFG)
        self.assertEqual((len(seen), self.calls), (1, []))

    def test_balance(self):
        row = lambda n, g, f, q="": ({"handle": n, "group": g, "followers": f}, {"comment": n + q})
        got = engage.balance([row("big", "motion", 9_000_000), row("small", "motion", 900), row("a", "clients", 5, "?"), row("b", "digital", 5, "?"), row("c", "digital", 5)],
                             5, lambda x: x[0], lambda x: "?" in x[1]["comment"])
        self.assertEqual([x[0]["handle"] for x in got], ["small", "a", "c", "big"])

    def test_check_touches_nothing(self):
        os.environ["SEARCH_QUERY"] = "check"
        self.assertEqual(engage.run_engage(CFG), 0)
        self.assertEqual((self.sent, self.calls, engage.STATE_PATH.exists()), ([], [], False))

    def test_model_silent_warns_once(self):
        with mock.patch.object(engage.llm, "once", lambda *a, **k: None):
            engage.run_engage(CFG)
            engage.run_engage(CFG)
        self.assertEqual(sum("Модель не ответила" in t for t in self.sent), 1)

    def test_validator(self):
        self.assertTrue(engage.valid_comment(ROW, CAP))
        for bad in ({"comment": None}, {"ru": ""}, {"source": "a facade made of recycled brick"}, {"comment": ROW["comment"] + " Great work"},
                    {"comment": "You should open the staircase to the reading room even more, it would help."}, {"comment": ROW["comment"] + " https://a.b"},
                    {"comment": "The warm colors around the public staircase make the climb feel calm."},
                    {"comment": "Our studio builds websites around the same staircase idea for libraries."}):
            self.assertFalse(engage.valid_comment({**ROW, **bad}, CAP), bad)

    def test_rotation_mixes_groups_and_capacity(self):
        groups = engage.target_groups(CFG["james"]["engagement"])
        self.assertEqual(len({groups[h] for h in engage.rotation(groups, {})[:5]}), 5)
        self.assertGreaterEqual(len(groups), 7 * 5)                      # weekly limit leaves room for 5 a day


if __name__ == "__main__":
    unittest.main()
