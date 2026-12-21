"""Run: python -m unittest discover tests

The bot's RSS reader, run against a saved copy of Reddit's real top-posts
feed (tests/fixtures/sources/). See tests/source_samples.py.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import source_samples  # noqa: E402
from test_settings import load  # noqa: E402

emailer = load()


def top_feed(m):
    return m.fetch_rss_posts("all", "day")


# Name -> what to fetch. tools/capture_sources.py runs these live.
CHECKS = {"Reddit top posts RSS": top_feed}


class SavedSources(source_samples.SampleTestCase):
    module = emailer
    checks = CHECKS

    def test_top_feed(self):
        posts = self.run_check("Reddit top posts RSS")
        self.assertGreaterEqual(len(posts), 10, "the feed gave almost no posts")
        for post in posts:
            self.assertTrue(post["name"].startswith("t3_"), post["name"])
            self.assertTrue(post["permalink"].startswith("/r/"), post["permalink"])
            self.assertNotEqual(post["subreddit"], "?", post["name"])
        titled = [p for p in posts if p["title"] != "(untitled)"]
        self.assertGreater(len(titled), len(posts) * 0.9, "posts lost their titles")
        picked = emailer.select_posts(posts, set(), 10)
        self.assertGreaterEqual(len(picked), 5, "too few posts left to email")


if __name__ == "__main__":
    unittest.main()
