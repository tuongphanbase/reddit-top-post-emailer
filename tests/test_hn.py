"""Run: python -m unittest discover tests

The bot reads Hacker News' official open API: the story list, then each
story; it keeps live stories only, ranks by points, skips stories already
sent, and builds the email with points, comments and the discussion link.
"""
import json
import os
import sys
import unittest
from unittest import mock

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_settings import load  # noqa: E402

emailer = load()
API = "https://hacker-news.firebaseio.com/v0"
ITEMS = {
    1: {"id": 1, "type": "story", "title": "Low & small", "url": "https://www.a.example/x",
        "score": 50, "descendants": 4},
    2: {"id": 2, "type": "story", "title": "Ask HN: Big?", "score": 300, "descendants": 120},
    3: {"id": 3, "type": "job", "title": "We're hiring"},
    4: {"id": 4, "type": "story", "title": "Dead", "dead": True, "score": 999},
    5: {"id": 5, "type": "story", "deleted": True},
    6: {"id": 6, "type": "story", "title": "Middle", "url": "https://b.example/", "score": 120,
        "descendants": 0},
}


def response(status, body):
    resp = requests.Response()
    resp.status_code = status
    resp._content = json.dumps(body).encode()
    resp.url = "https://hacker-news.firebaseio.com/"
    return resp


def fake_request(session, method, url, *args, **kwargs):
    if url == f"{API}/topstories.json":
        return response(200, [1, 2, 3, 4, 5, 6, 7])
    if url == f"{API}/item/7.json":
        return response(404, None)
    item_id = int(url.rsplit("/", 1)[1].split(".")[0])
    return response(200, ITEMS[item_id])


class FetchStories(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(emailer.botkit.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_keeps_live_stories_in_hn_order(self):
        with mock.patch.object(requests.sessions.Session, "request", fake_request):
            stories = emailer.fetch_top_stories("top")
        self.assertEqual([s["id"] for s in stories], [1, 2, 6])

    def test_unreadable_list_raises(self):
        with mock.patch.object(requests.sessions.Session, "request",
                               lambda *a, **k: response(503, None)):
            with self.assertRaises(RuntimeError):
                emailer.fetch_top_stories("top")

    def test_best_list(self):
        seen = []

        def record(session, method, url, *a, **k):
            seen.append(url)
            return response(200, [])

        with mock.patch.object(requests.sessions.Session, "request", record), \
                mock.patch.dict(os.environ, {"HN_LIST": "best"}):
            emailer.fetch_top_stories(emailer.list_name())
        self.assertEqual(seen, [f"{API}/beststories.json"])

    def test_unknown_list_falls_back_to_top(self):
        with mock.patch.dict(os.environ, {"HN_LIST": "weird"}):
            self.assertEqual(emailer.list_name(), "top")


class SelectAndEmail(unittest.TestCase):
    def stories(self):
        live = [ITEMS[1], ITEMS[2], ITEMS[6]]
        return emailer.select_stories(live, excluded_ids={"hn_6"}, top_n=5)

    def test_ranked_by_points_and_sent_skipped(self):
        picked = self.stories()
        self.assertEqual([s["id"] for s in picked], ["hn_2", "hn_1"])
        self.assertEqual([s["rank"] for s in picked], [1, 2])
        ask, link = picked
        self.assertIsNone(ask["site"])
        self.assertEqual(ask["link"], "https://news.ycombinator.com/item?id=2")
        self.assertEqual(link["site"], "a.example")
        self.assertEqual(link["discussion"], "https://news.ycombinator.com/item?id=1")

    def test_top_n(self):
        live = [ITEMS[1], ITEMS[2], ITEMS[6]]
        self.assertEqual(len(emailer.select_stories(live, set(), 2)), 2)

    def test_email_shows_points_comments_and_links(self):
        picked = self.stories()
        html = emailer.build_html(picked, "top")
        text = emailer.build_plain_text(picked)
        self.assertIn("Top 2 Hacker News stories", html)
        self.assertIn("300 points \u00b7 120 comments", html)
        self.assertIn("Low &amp; small", html)
        self.assertIn('href="https://www.a.example/x"', html)
        self.assertIn('href="https://news.ycombinator.com/item?id=1"', html)
        self.assertIn("Discussion: https://news.ycombinator.com/item?id=1", text)
        self.assertNotIn("None", html + text)


if __name__ == "__main__":
    unittest.main()
