"""Run: python -m unittest discover tests

The bot's Hacker News reader and its GitHub trending reader, run against
saved copies of the real answers (tests/fixtures/sources/). See
tests/source_samples.py.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import source_samples  # noqa: E402
from test_settings import load  # noqa: E402

emailer = load()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import github_trending  # noqa: E402


def top_stories(m):
    return m.fetch_top_stories("top", limit=30)


def github_trending_page(m):
    # One request, the same one the bot makes each morning.
    return github_trending.fetch_trending()


# Name -> what to fetch. tools/capture_sources.py runs these live.
CHECKS = {"Hacker News top stories": top_stories, "GitHub trending": github_trending_page}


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

    def test_github_trending(self):
        repos = self.run_check("GitHub trending")
        self.assertGreaterEqual(len(repos), 10, "the trending page gave almost no repositories")
        for repo in repos:
            self.assertRegex(repo["name"], r"^[\w.-]+/[\w.-]+$")
            self.assertIsInstance(repo["stars"], int, repo["name"])
        gained = [r for r in repos if r["stars_period"] is not None]
        self.assertGreaterEqual(len(gained), len(repos) // 2, "the 'stars today' counts were not found")
        self.assertGreaterEqual(sum(1 for r in repos if r["description"]), len(repos) // 2,
                                "the descriptions were not found")


if __name__ == "__main__":
    unittest.main()
