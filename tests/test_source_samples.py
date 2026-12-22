"""Run: python -m unittest discover tests

The bot's Hacker News reader, run against saved copies of HN's real API
answers (tests/fixtures/sources/). See tests/source_samples.py.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import source_samples  # noqa: E402
from test_settings import load  # noqa: E402

emailer = load()


def top_stories(m):
    return m.fetch_top_stories("top", limit=30)


# Name -> what to fetch. tools/capture_sources.py runs these live.
CHECKS = {"Hacker News top stories": top_stories}


class SavedSources(source_samples.SampleTestCase):
    module = emailer
    checks = CHECKS

    def test_top_stories(self):
        stories = self.run_check("Hacker News top stories")
        self.assertGreaterEqual(len(stories), 20, "the list gave almost no stories")
        for story in stories:
            self.assertIsInstance(story["id"], int)
            self.assertTrue(story["title"].strip(), story["id"])
            self.assertIsInstance(story.get("score"), int, story["id"])
        picked = emailer.select_stories(stories, set(), 10)
        self.assertEqual(len(picked), 10, "too few stories left to email")
        self.assertTrue(all(p["link"].startswith("http") for p in picked))


if __name__ == "__main__":
    unittest.main()
