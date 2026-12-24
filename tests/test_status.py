"""Run: python -m unittest discover tests

Notes for the emailer dashboard: an unreadable source or 0 stories leaves
an error and no email goes out.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_settings import load  # noqa: E402

emailer = load()


class StatusNotes(unittest.TestCase):
    def generate(self, **fetch):
        cwd = os.getcwd()
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                with mock.patch.object(emailer, "fetch_top_stories", **fetch), \
                        mock.patch.object(emailer, "load_sent_ids", return_value={}), \
                        contextlib.redirect_stdout(out):
                    emailer.cmd_generate()
                with open(os.path.join(emailer.EMAIL_DIR, "meta.json")) as f:
                    meta = json.load(f)
                with open(emailer.LATEST_FILE) as f:
                    latest = json.load(f)
            finally:
                os.chdir(cwd)
        return out.getvalue(), meta, latest

    def done_after(self, **fetch):
        with mock.patch.object(emailer.botkit, "mark_daily_done") as done:
            self.generate(**fetch)
        return done.called

    def test_zero_stories_is_an_error(self):
        out, meta, latest = self.generate(return_value=[])
        self.assertEqual(meta["total"], 0)
        self.assertEqual(latest["status"], "source failed")
        self.assertIn("::error title=bot-status::Hacker News trả về 0 bài", out)

    def test_unreadable_source_is_an_error(self):
        out, meta, latest = self.generate(side_effect=RuntimeError("503"))
        self.assertEqual(meta["total"], 0)
        self.assertEqual(latest["status"], "source failed")
        self.assertIn("::error title=bot-status::Không đọc được Hacker News", out)

    def test_ok_run(self):
        story = {"id": 1, "type": "story", "title": "T", "url": "https://a.example/x",
                 "score": 10, "descendants": 2}
        out, meta, latest = self.generate(return_value=[story])
        self.assertEqual(meta, {"total": 1, "ids": ["hn_1"]})
        self.assertEqual(latest["status"], "ok")
        self.assertEqual(latest["source"], "Hacker News")
        self.assertNotIn("bot-status", out)

    def test_the_day_is_done_only_when_hacker_news_answered(self):
        story = {"id": 1, "type": "story", "title": "T", "url": "https://a.example/x", "score": 10}
        with mock.patch.object(emailer, "select_stories", return_value=[]):
            self.assertTrue(self.done_after(return_value=[story]))  # nothing new: done for today
        self.assertFalse(self.done_after(side_effect=RuntimeError("503")))  # retried by the next run
        self.assertFalse(self.done_after(return_value=[story]))  # marked only once the email is sent


if __name__ == "__main__":
    unittest.main()
