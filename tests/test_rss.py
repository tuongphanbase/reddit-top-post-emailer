"""Run: python -m unittest discover tests

Without app keys the bot reads Reddit's public RSS feed: posts keep the
feed's order, NSFW-marked posts are dropped, the email leaves out the
missing score, and a refused feed is accepted (no other host is tried).
"""
import os
import sys
import unittest
from unittest import mock

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_settings import load  # noqa: E402

emailer = load(unset=["REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET"])


def entry(post_id, title, sub, thumb=None, extra=""):
    media = f'<media:thumbnail url="{thumb}" />' if thumb else ""
    content = (f"&lt;table&gt; &lt;tr&gt;&lt;td&gt; submitted by &amp;#32; "
               f"&lt;a href=&quot;https://www.reddit.com/user/someone&quot;&gt; /u/someone &lt;/a&gt; "
               f"&lt;span&gt;&lt;a href=&quot;https://www.reddit.com/r/{sub}/comments/{post_id[3:]}/x/&quot;&gt;"
               f"[comments]&lt;/a&gt;&lt;/span&gt; {extra}&lt;/td&gt;&lt;/tr&gt;&lt;/table&gt;")
    return f"""<entry>
<author><name>/u/someone</name></author>
<category term="{sub}" label="r/{sub}"/>
<content type="html">{content}</content>
<id>{post_id}</id>
{media}
<link href="https://www.reddit.com/r/{sub}/comments/{post_id[3:]}/some_title/" />
<updated>2026-12-21T08:00:00+00:00</updated>
<title>{title}</title>
</entry>"""


FEED = f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/">
<title>top scoring links : all</title>
{entry("t3_aaa", "First &amp; best", "pics", thumb="https://b.thumbs.redditmedia.com/a.jpg?w=1&amp;s=2")}
{entry("t3_bbb", "Something [NSFW]", "videos")}
{entry("t3_ccc", "Third post", "news")}
</feed>"""


def response(status, text=""):
    resp = requests.Response()
    resp.status_code = status
    resp._content = text.encode()
    resp.url = "https://example.invalid/"
    return resp


class ParseRss(unittest.TestCase):
    def test_posts_keep_feed_order_and_drop_nsfw(self):
        posts = emailer.select_posts(emailer.parse_rss(FEED), excluded_ids=set(), top_n=25)
        self.assertEqual([p["id"] for p in posts], ["t3_aaa", "t3_ccc"])
        first = posts[0]
        self.assertEqual(first["title"], "First & best")
        self.assertEqual(first["subreddit"], "r/pics")
        self.assertEqual(first["permalink"], "https://www.reddit.com/r/pics/comments/aaa/some_title/")
        self.assertEqual(first["thumbnail"], "https://b.thumbs.redditmedia.com/a.jpg?w=1&s=2")
        self.assertIsNone(first["score"])
        self.assertIsNone(posts[1]["thumbnail"])

    def test_email_leaves_out_missing_score(self):
        posts = emailer.select_posts(emailer.parse_rss(FEED), excluded_ids=set(), top_n=25)
        html = emailer.build_html(posts, "all")
        text = emailer.build_plain_text(posts, "all")
        self.assertNotIn("points", html)
        self.assertNotIn("None", html + text)
        self.assertIn("First &amp; best", html)

    def test_api_posts_still_show_score(self):
        api_post = {"name": "t3_x", "title": "T", "subreddit": "pics", "permalink": "/r/pics/x/",
                    "score": 1234, "num_comments": 56}
        posts = emailer.select_posts([api_post], set(), 5)
        self.assertIn("1,234 points", emailer.build_plain_text(posts, "all"))
        self.assertIn("56 comments", emailer.build_plain_text(posts, "all"))


class FetchRss(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(emailer.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_without_keys_uses_rss(self):
        calls = []

        def fake_get(url, **kwargs):
            calls.append(url)
            return response(200, FEED)

        with mock.patch.dict(os.environ, {"REDDIT_CLIENT_ID": "", "REDDIT_CLIENT_SECRET": ""}), \
                mock.patch.object(emailer.requests, "get", side_effect=fake_get):
            posts = emailer.fetch_top_posts("all", "day")
        self.assertEqual(len(posts), 3)
        self.assertEqual(calls, ["https://www.reddit.com/r/all/top/.rss"])

    def test_refused_feed_is_not_worked_around(self):
        # A 403 or 429 from Reddit is accepted: no retry, no other host.
        for status in (403, 429):
            calls = []

            def fake_get(url, **kwargs):
                calls.append(url)
                return response(status)

            with mock.patch.dict(os.environ, {"REDDIT_CLIENT_ID": "", "REDDIT_CLIENT_SECRET": ""}), \
                    mock.patch.object(emailer.requests, "get", side_effect=fake_get):
                with self.assertRaises(RuntimeError):
                    emailer.fetch_top_posts("all", "day")
            self.assertEqual(calls, ["https://www.reddit.com/r/all/top/.rss"], status)

    def test_refused_feed_raises(self):
        with mock.patch.dict(os.environ, {"REDDIT_CLIENT_ID": "", "REDDIT_CLIENT_SECRET": ""}), \
                mock.patch.object(emailer.requests, "get", return_value=response(403)):
            with self.assertRaises(RuntimeError):
                emailer.fetch_top_posts("all", "day")


if __name__ == "__main__":
    unittest.main()
