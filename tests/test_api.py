"""Run: python -m unittest discover tests

With app keys the bot uses Reddit's official API: an app-only OAuth token,
a User-Agent in the form Reddit's rules ask for, Reddit's own wait after a
429, and a clear note for the dashboard when Reddit does not let the app in.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_settings import load  # noqa: E402

emailer = load()
KEYS = {"REDDIT_CLIENT_ID": "id", "REDDIT_CLIENT_SECRET": "secret"}
LISTING = {"data": {"children": [
    {"data": {"name": "t3_a", "title": "A", "subreddit": "pics", "permalink": "/r/pics/a/",
              "score": 900, "num_comments": 12, "over_18": False}},
    {"data": {"name": "t3_b", "title": "B", "subreddit": "nsfw", "permalink": "/r/nsfw/b/",
              "score": 950, "num_comments": 3, "over_18": True}},
]}}


def response(status, body=None, headers=None):
    resp = requests.Response()
    resp.status_code = status
    resp._content = json.dumps(body).encode() if body is not None else b""
    resp.url = "https://oauth.reddit.com/r/all/top"
    resp.headers.update(headers or {})
    return resp


class UserAgent(unittest.TestCase):
    def test_names_the_reddit_account(self):
        for name in ("someone", "u/someone", "/u/someone"):
            with mock.patch.dict(os.environ, {"REDDIT_USERNAME": name}):
                self.assertTrue(emailer.user_agent().startswith("python:"))
                self.assertTrue(emailer.user_agent().endswith("(by /u/someone)"), name)

    def test_without_username(self):
        with mock.patch.dict(os.environ, {"REDDIT_USERNAME": ""}):
            self.assertNotIn("/u/", emailer.user_agent())


class OfficialApi(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(emailer.botkit.time, "sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def fetch(self, post, get):
        with mock.patch.dict(os.environ, dict(KEYS, REDDIT_USERNAME="someone")), \
                mock.patch.object(emailer.requests, "post", side_effect=post) as p, \
                mock.patch.object(emailer.requests, "get", side_effect=get) as g:
            try:
                return emailer.fetch_top_posts("all", "day"), p, g
            except Exception as e:
                e.calls = (p, g)
                raise

    def test_reads_top_posts_with_token_and_user_agent(self):
        posts, post, get = self.fetch(
            lambda *a, **k: response(200, {"access_token": "tok"}),
            lambda *a, **k: response(200, LISTING))
        self.assertEqual([p["name"] for p in posts], ["t3_a", "t3_b"])
        self.assertEqual(post.call_args.kwargs["data"], {"grant_type": "client_credentials"})
        self.assertEqual(post.call_args.kwargs["auth"], ("id", "secret"))
        headers = get.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "bearer tok")
        self.assertTrue(headers["User-Agent"].endswith("(by /u/someone)"))
        self.assertEqual(get.call_args.args[0], "https://oauth.reddit.com/r/all/top")
        picked = emailer.select_posts(posts, set(), 5)
        self.assertEqual([p["id"] for p in picked], ["t3_a"])  # NSFW dropped

    def test_wrong_keys(self):
        with self.assertRaises(emailer.RedditAccessError) as ctx:
            self.fetch(lambda *a, **k: response(401, {"message": "Unauthorized"}),
                       lambda *a, **k: self.fail("no API call without a token"))
        self.assertIn("401", ctx.exception.reason)

    def test_token_reply_without_token(self):
        with self.assertRaises(emailer.RedditAccessError):
            self.fetch(lambda *a, **k: response(200, {"error": "invalid_grant"}),
                       lambda *a, **k: self.fail("no API call without a token"))

    def test_app_not_allowed_is_not_retried(self):
        with self.assertRaises(emailer.RedditAccessError) as ctx:
            self.fetch(lambda *a, **k: response(200, {"access_token": "tok"}),
                       lambda *a, **k: response(403, {"message": "Forbidden"}))
        self.assertIn("403", ctx.exception.reason)
        self.assertEqual(ctx.exception.calls[1].call_count, 1)

    def test_429_waits_as_reddit_asks(self):
        answers = [response(429, {}, {"X-Ratelimit-Reset": "7"}), response(200, LISTING)]
        posts, _, get = self.fetch(lambda *a, **k: response(200, {"access_token": "tok"}),
                                   lambda *a, **k: answers.pop(0))
        self.assertEqual(len(posts), 2)
        self.assertEqual(get.call_count, 2)
        self.sleep.assert_called_once_with(7.0)

    def test_429_wait_is_capped(self):
        self.assertEqual(emailer._rate_limit_wait(1, response(429, {}, {"X-Ratelimit-Reset": "600"})),
                         emailer.RATE_LIMIT_WAIT_MAX)


class DashboardNote(unittest.TestCase):
    def test_refusal_with_keys_leaves_a_note_and_fails(self):
        cwd = os.getcwd()
        out = io.StringIO()
        refused = emailer.RedditAccessError("x", emailer._access_reason(403))
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                with mock.patch.object(emailer, "fetch_top_posts", side_effect=refused), \
                        mock.patch.object(emailer, "load_sent_ids", return_value={}), \
                        mock.patch.dict(os.environ, KEYS), contextlib.redirect_stdout(out):
                    with self.assertRaises(emailer.RedditAccessError):
                        emailer.cmd_generate()
                with open(os.path.join(emailer.EMAIL_DIR, "meta.json")) as f:
                    self.assertEqual(json.load(f)["total"], 0)
                with open(emailer.LATEST_FILE) as f:
                    self.assertEqual(json.load(f)["status"], "Reddit API refused")
            finally:
                os.chdir(cwd)
        self.assertIn("::error title=bot-status::Reddit chưa cho ứng dụng này dùng API", out.getvalue())


if __name__ == "__main__":
    unittest.main()
