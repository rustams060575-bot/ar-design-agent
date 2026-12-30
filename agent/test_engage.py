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
        self.sent, self.calls, self.ok = [], [], True
        reply = lambda *a, **k: (self.calls.append(1), json.dumps([{**ROW, "i": i} for i in range(14)], ensure_ascii=False))[1]
        self.p = [mock.patch.object(engage, "STATE_PATH", Path(self.dir.name) / "hub" / "s.json"), mock.patch.object(engage, "Graph", G),
                  mock.patch.object(engage, "fetch_posts", posts), mock.patch.object(engage, "feed", lambda *a: [{"title": "t", "link": "https://x.y/1"}]),
                  mock.patch.object(engage, "send_text", lambda t: (self.sent.append(t), self.ok)[1]), mock.patch.object(engage.llm, "complete", reply),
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

    def test_not_delivered_is_not_recorded(self):
        self.ok = False
        self.assertEqual(engage.run_engage(CFG), 1)
        self.assertEqual(engage.load_state()["sent"], [])

    def test_check_touches_nothing(self):
        os.environ["SEARCH_QUERY"] = "check"
        self.assertEqual(engage.run_engage(CFG), 0)
        self.assertEqual((self.sent, self.calls, engage.STATE_PATH.exists()), ([], [], False))

    def test_model_silent_warns_once(self):
        with mock.patch.object(engage.llm, "complete", lambda *a, **k: None):
            engage.run_engage(CFG)
            engage.run_engage(CFG)
        self.assertEqual(len(self.sent), 1)

    def test_validator(self):
        self.assertTrue(engage.valid_comment(ROW, CAP))
        for bad in ({"comment": None}, {"ru": ""}, {"source": "a facade made of recycled brick"}, {"comment": ROW["comment"] + " Great work"},
                    {"comment": "You should open the staircase to the reading room even more, it would help."}, {"comment": ROW["comment"] + " https://a.b"},
                    {"comment": "Our studio builds websites around the same staircase idea for libraries."}):
            self.assertFalse(engage.valid_comment({**ROW, **bad}, CAP), bad)

    def test_rotation_mixes_groups_and_capacity(self):
        groups = engage.target_groups(CFG["james"]["engagement"])
        self.assertEqual(len({groups[h] for h in engage.rotation(groups, {})[:4]}), 4)
        self.assertGreaterEqual(len(groups) * 2, 7 * 5)                      # weekly limit leaves room for 5 a day


if __name__ == "__main__":
    unittest.main()
