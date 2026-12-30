"""Run: python -m unittest discover tests

Offline tests for github_trending.py (the "GitHub nổi bật" section of the
morning summary). No request leaves the machine.
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import github_trending as gt  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "fixtures", "github_trending_sample.html")
NOW = datetime(2026, 12, 30, 22, 0, tzinfo=timezone.utc)


def sample_repos():
    with open(SAMPLE, encoding="utf-8") as f:
        return gt.parse_trending(f.read())


class InScratchDir(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self._tmp = tempfile.TemporaryDirectory()
        os.chdir(self._tmp.name)

    def tearDown(self):
        os.chdir(self._cwd)
        self._tmp.cleanup()


class Parse(unittest.TestCase):
    def test_reads_every_repository(self):
        repos = sample_repos()
        self.assertEqual([r["name"] for r in repos],
                         ["acme/agent-kit", "rust-dev/fastgrep", "someone/awesome-things"])
        first = repos[0]
        self.assertEqual(first["url"], "https://github.com/acme/agent-kit")
        self.assertEqual(first["description"], "A Python framework for building LLM agents that use tools & memory")
        self.assertEqual(first["language"], "Python")
        self.assertEqual(first["stars"], 12345)
        self.assertEqual(first["stars_period"], 1234)
        self.assertEqual(first["period"], "today")

    def test_missing_parts_are_empty(self):
        last = sample_repos()[2]
        self.assertEqual(last["description"], "")
        self.assertEqual(last["language"], "")
        self.assertEqual(last["stars"], 987)
        self.assertEqual(last["stars_period"], 1)

    def test_page_without_repositories(self):
        self.assertEqual(gt.parse_trending("<html><body>Rate limited</body></html>"), [])
        self.assertEqual(gt.parse_trending(""), [])


class Words(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(gt.label_vi("A Python framework for building LLM agents"), "AI, thư viện")
        self.assertEqual(gt.label_vi("Blazing fast command-line search tool"), "công cụ dòng lệnh")
        self.assertEqual(gt.label_vi("A curated list of awesome things"), "danh sách tổng hợp")
        self.assertEqual(gt.label_vi("Said nothing in particular"), "")
        self.assertEqual(gt.label_vi(None), "")
        # whole words only: "maintain" is not "ai", "email" is not "ai"
        self.assertEqual(gt.label_vi("Maintain your email"), "")

    def test_meta_line(self):
        meta = gt.meta_text(sample_repos()[0])
        self.assertTrue(meta.startswith("+1.234 sao hôm nay · Python · AI, thư viện · A Python framework"), meta)

    def test_search_result_line(self):
        meta = gt.meta_text({"name": "a/b", "stars": 2500, "stars_period": None, "period": "new",
                             "language": "Go", "description": ""})
        self.assertEqual(meta, "repo mới, 2.500 sao · Go")

    def test_long_description_is_cut(self):
        text = "word " * 100
        short = gt.shorten(text)
        self.assertLessEqual(len(short), gt.DESCRIPTION_LIMIT + 1)
        self.assertTrue(short.endswith("…"))


class Choose(InScratchDir):
    def test_skips_recently_shown(self):
        repos = sample_repos()
        seen = {"acme/agent-kit": NOW.isoformat()}
        self.assertEqual([r["name"] for r in gt.select(repos, seen, 10)],
                         ["rust-dev/fastgrep", "someone/awesome-things"])
        self.assertEqual([r["name"] for r in gt.select(repos, {}, 2)], ["acme/agent-kit", "rust-dev/fastgrep"])

    def test_most_stars_gained_first(self):
        repos = [{"name": "a/slow", "stars_period": 5}, {"name": "b/fast", "stars_period": 900},
                 {"name": "c/none", "stars_period": None}]
        self.assertEqual([r["name"] for r in gt.select(repos, {}, 3)], ["b/fast", "a/slow", "c/none"])

    def test_old_seen_entries_expire(self):
        os.makedirs("state")
        with open(gt.SEEN_FILE, "w") as f:
            json.dump({"old/repo": (NOW - timedelta(days=8)).isoformat(),
                       "new/repo": (NOW - timedelta(days=1)).isoformat(),
                       "bad/repo": "not a date"}, f)
        self.assertEqual(list(gt.load_seen(NOW, days=7)), ["new/repo"])


class Run(InScratchDir):
    def test_saves_digest_and_skips_tomorrow(self):
        repos = sample_repos()
        with mock.patch.object(gt, "fetch_trending", return_value=repos), \
                mock.patch.object(gt, "fetch_new_popular") as search:
            picked = gt.run(NOW)
        search.assert_not_called()  # one request a day when the page works
        self.assertEqual(len(picked), 3)
        with open(gt.DIGEST_FILE, encoding="utf-8") as f:
            digest = json.load(f)
        self.assertEqual(digest["items"][0]["title"], "acme/agent-kit")
        self.assertEqual(digest["items"][0]["url"], "https://github.com/acme/agent-kit")
        self.assertIn("+1.234 sao hôm nay", digest["items"][0]["meta"])
        self.assertEqual(digest["link"], ["GitHub Trending", "https://github.com/trending"])
        with open(gt.LATEST_FILE, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["github"]["item_count"], 3)

        # The next day the same three are still trending: nothing new to show.
        with mock.patch.object(gt, "fetch_trending", return_value=repos):
            self.assertEqual(gt.run(NOW + timedelta(days=1)), [])
        with open(gt.DIGEST_FILE, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["items"], [])

    def test_keeps_the_rest_of_latest_json(self):
        os.makedirs("docs")
        with open(gt.LATEST_FILE, "w") as f:
            json.dump({"repo": "reddit-top-post-emailer", "status": "ok"}, f)
        with mock.patch.object(gt, "fetch_trending", return_value=sample_repos()):
            gt.run(NOW)
        with open(gt.LATEST_FILE, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["github"]["status"], "ok")

    def test_falls_back_to_one_search(self):
        found = [{"name": "x/new-thing", "url": "https://github.com/x/new-thing", "description": "An AI app",
                  "language": "TypeScript", "stars": 900, "stars_period": None, "period": "new"}]
        with mock.patch.object(gt, "fetch_trending", side_effect=RuntimeError("503")), \
                mock.patch.object(gt, "fetch_new_popular", return_value=found) as search:
            picked = gt.run(NOW)
        search.assert_called_once()
        self.assertEqual([r["name"] for r in picked], ["x/new-thing"])
        with open(gt.DIGEST_FILE, encoding="utf-8") as f:
            self.assertIn("không đọc được", json.load(f)["note"])

    def test_nothing_readable_saves_no_digest(self):
        with mock.patch.object(gt, "fetch_trending", return_value=[]), \
                mock.patch.object(gt, "fetch_new_popular", side_effect=RuntimeError("403")):
            self.assertEqual(gt.run(NOW), [])
        self.assertFalse(os.path.exists(gt.DIGEST_FILE))
        with open(gt.LATEST_FILE, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["github"]["status"], "source failed")


class SearchStandIn(unittest.TestCase):
    def test_reads_search_answer(self):
        answer = mock.Mock()
        answer.json.return_value = {"items": [
            {"full_name": "a/b", "html_url": "https://github.com/a/b", "description": "Tool  for\nthings",
             "language": None, "stargazers_count": 42}, {"no": "name"}]}
        with mock.patch.object(gt.botkit, "http_get", return_value=answer) as get:
            repos = gt.fetch_new_popular(token="t", now=NOW)
        self.assertEqual(repos, [{"name": "a/b", "url": "https://github.com/a/b", "description": "Tool for things",
                                  "language": "", "stars": 42, "stars_period": None, "period": "new"}])
        kwargs = get.call_args.kwargs
        self.assertEqual(kwargs["params"]["q"], "created:>2026-12-23")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer t")
        self.assertEqual(kwargs["attempts"], 1)

    def test_one_request_for_trending(self):
        answer = mock.Mock(text=open(SAMPLE, encoding="utf-8").read())
        with mock.patch.object(gt.botkit, "http_get", return_value=answer) as get:
            self.assertEqual(len(gt.fetch_trending()), 3)
        get.assert_called_once()
        self.assertEqual(get.call_args.kwargs["attempts"], 1)


class Settings(unittest.TestCase):
    def test_empty_settings(self):
        with mock.patch.dict(os.environ, {"GH_TRENDING_TOP_N": "", "GH_TRENDING_SEEN_DAYS": "x"}):
            self.assertEqual(gt._int_setting("GH_TRENDING_TOP_N", 10), 10)
            self.assertEqual(gt._int_setting("GH_TRENDING_SEEN_DAYS", 7), 7)


if __name__ == "__main__":
    unittest.main()
