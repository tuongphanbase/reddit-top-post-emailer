"""Run: python -m unittest discover tests

Notes for the emailer dashboard: a refused feed or 0 posts leaves an error
and no email goes out.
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

emailer = load(unset=["REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET"])


class StatusNotes(unittest.TestCase):
    def generate(self, **fetch):
        cwd = os.getcwd()
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                with mock.patch.object(emailer, "fetch_top_posts", **fetch), \
                        mock.patch.object(emailer, "load_sent_ids", return_value=set()), \
                        mock.patch.dict(os.environ, {}, clear=False), \
                        contextlib.redirect_stdout(out):
                    os.environ.pop("REDDIT_CLIENT_ID", None)
                    emailer.cmd_generate()
                with open(os.path.join(emailer.EMAIL_DIR, "meta.json")) as f:
                    meta = json.load(f)
                with open(emailer.LATEST_FILE) as f:
                    latest = json.load(f)
            finally:
                os.chdir(cwd)
        return out.getvalue(), meta, latest

    def test_zero_posts_is_an_error(self):
        out, meta, latest = self.generate(return_value=[])
        self.assertEqual(meta["total"], 0)
        self.assertEqual(latest["status"], "Reddit returned 0 posts")
        self.assertIn("::error title=bot-status::", out)

    def test_refused_feed_is_an_error(self):
        out, meta, _ = self.generate(side_effect=RuntimeError("403"))
        self.assertEqual(meta["total"], 0)
        self.assertIn("::error title=bot-status::Reddit từ chối RSS", out)


if __name__ == "__main__":
    unittest.main()
