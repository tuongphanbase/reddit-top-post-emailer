#!/usr/bin/env python3
"""
GitHub's fast-rising repositories -> the morning summary ("GitHub nổi bật").

Reads https://github.com/trending (the whole world, every language) once a
day, skips repositories already shown in the last few days, and saves the
rest to docs/github-digest.json. emailer-dashboard's morning summary email
(from 7:00) lists them in its "GitHub nổi bật" section, next to the Hacker
News one. Nothing is emailed from here.

One run makes one request: the trending page. Only when that page can't be
read or gives no repository, one search on GitHub's API (repositories made
in the last week, most stars first) stands in for it. Nothing is retried in
a loop, so the bot never hammers GitHub.

The summary under each repository is its own description, kept as written
(usually English): there is no translation without an API key. A short
Vietnamese label in front of it ("AI, thư viện", "công cụ dòng lệnh", ...)
comes from simple keyword rules on that description.

    python github_trending.py

Settings (environment variables, all optional):
    GH_TRENDING_TOP_N      repositories in the summary, default 10
    GH_TRENDING_SEEN_DAYS  how long a shown repository is skipped, default 7
    GITHUB_TOKEN           used only for the fallback search (the workflow's
                           own token), to stay well inside GitHub's limits
"""

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from html import unescape

import requests

import botkit

TRENDING_URL = "https://github.com/trending"
SEARCH_URL = "https://api.github.com/search/repositories"
USER_AGENT = "github-trending-digest (github.com/tuongphanbase/reddit-top-post-emailer)"

DIGEST_FILE = os.path.join("docs", "github-digest.json")
SEEN_FILE = os.path.join("state", "github_seen.json")
LATEST_FILE = os.path.join("docs", "latest.json")  # the status page; "github" key

DESCRIPTION_LIMIT = 160  # keeps the morning email light (Gmail cuts at ~100 KB)

PERIOD_TEXT = {"today": "hôm nay", "this week": "tuần này", "this month": "tháng này"}


def _int_setting(name, default):
    try:
        return int(os.environ.get(name) or default)
    except ValueError:
        return default


# --- Reading GitHub ---------------------------------------------------------

def _text(fragment):
    """Plain text of an HTML fragment, spaces squeezed."""
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", fragment or "")).split())


def _number(text):
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else None


def parse_trending(html):
    """Repositories on a github.com/trending page, in GitHub's order:
    [{"name": "owner/repo", "url", "description", "language", "stars",
      "stars_period", "period"}]."""
    repos = []
    for block in re.split(r"<article\b", html or "")[1:]:
        block = block.split("</article>", 1)[0]
        heading = re.search(r"<h[12][^>]*>(.*?)</h[12]>", block, re.S)
        link = re.search(r'href="/([\w.-]+/[\w.-]+)"', heading.group(1) if heading else block)
        if not link:
            continue
        name = link.group(1)
        desc = re.search(r"<p\b[^>]*>(.*?)</p>", block, re.S)
        lang = re.search(r'itemprop="programmingLanguage"[^>]*>(.*?)<', block, re.S)
        stars = re.search(r'href="/' + re.escape(name) + r'/stargazers"[^>]*>(.*?)</a>', block, re.S)
        gained = re.search(r"([\d,.]+)\s+stars?\s+(today|this week|this month)", _text(block))
        repos.append({
            "name": name,
            "url": f"https://github.com/{name}",
            "description": _text(desc.group(1)) if desc else "",
            "language": _text(lang.group(1)) if lang else "",
            "stars": _number(_text(stars.group(1))) if stars else None,
            "stars_period": _number(gained.group(1)) if gained else None,
            "period": gained.group(2) if gained else "today",
        })
    return repos


def fetch_trending(since="daily"):
    """Today's trending repositories, one request. Raises RuntimeError when
    the page can't be read."""
    try:
        resp = botkit.http_get(TRENDING_URL, params={"since": since},
                               headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
                               timeout=30, attempts=1)
    except requests.RequestException as e:
        raise RuntimeError(f"GitHub trending could not be read: {e}")
    return parse_trending(resp.text)


def fetch_new_popular(days=7, token=None, now=None):
    """Stand-in when the trending page fails: repositories made in the last
    `days` days, most stars first (one search request)."""
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(days=days)).strftime("%Y-%m-%d")
    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        resp = botkit.http_get(SEARCH_URL, params={"q": f"created:>{since}", "sort": "stars",
                                                   "order": "desc", "per_page": 30},
                               headers=headers, timeout=30, attempts=1)
        items = resp.json().get("items") or []
    except (requests.RequestException, ValueError, AttributeError) as e:
        raise RuntimeError(f"GitHub search could not be read: {e}")
    return [{
        "name": i["full_name"],
        "url": i.get("html_url") or f"https://github.com/{i['full_name']}",
        "description": " ".join((i.get("description") or "").split()),
        "language": i.get("language") or "",
        "stars": i.get("stargazers_count"),
        "stars_period": None,
        "period": "new",
    } for i in items if isinstance(i, dict) and i.get("full_name")]


# --- A short Vietnamese label -------------------------------------------------

# (pattern, label), first match per group wins; at most two labels are shown.
TOPIC_RULES = [
    (r"\b(llms?|gpt|ai|agents?|agentic|rag|mcp|claude|openai|gemini|chatbot|diffusion|"
     r"transformers?|machine[- ]learning|deep[- ]learning|neural|inference|fine-?tun\w*|prompts?)\b", "AI"),
    (r"\b(security|pentest\w*|vulnerabilit\w*|exploit\w*|malware|osint|ctf)\b", "bảo mật"),
    (r"\b(database|sql|postgres\w*|sqlite|vector store|key-value)\b", "cơ sở dữ liệu"),
    (r"\b(games?|game engine)\b", "game"),
    (r"\b(kubernetes|docker|devops|deploy\w*|infrastructure|observability|monitoring)\b", "hạ tầng"),
    (r"\b(android|ios|mobile)\b", "di động"),
]
FORM_RULES = [
    (r"\b(awesome|curated list|list of|collection of)\b", "danh sách tổng hợp"),
    (r"\b(tutorials?|course|learn\w*|guide|book|roadmap|interview|examples?|cookbook)\b", "tài liệu học"),
    (r"\b(cli|command[- ]line|terminal|shell)\b", "công cụ dòng lệnh"),
    (r"\b(extension|plugin|add-?on)\b", "tiện ích mở rộng"),
    (r"\b(self-?hosted)\b", "tự cài trên máy chủ"),
    (r"\b(library|sdk|framework|package|toolkit)\b", "thư viện"),
    (r"\b(desktop app|app|application)\b", "ứng dụng"),
]


def label_vi(description):
    """'AI, công cụ dòng lệnh' and the like, or '' when no rule fits."""
    text = (description or "").lower()
    labels = []
    for rules in (TOPIC_RULES, FORM_RULES):
        for pattern, label in rules:
            if re.search(pattern, text):
                labels.append(label)
                break
    return ", ".join(labels)


def vn_number(n):
    return f"{n:,}".replace(",", ".")


def shorten(text, limit=DESCRIPTION_LIMIT):
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(".,;:") + "…"


def meta_text(repo):
    """'+1.234 sao hôm nay · Python · AI, thư viện · <description>'."""
    parts = []
    if repo.get("stars_period") is not None:
        parts.append(f"+{vn_number(repo['stars_period'])} sao {PERIOD_TEXT.get(repo.get('period'), 'hôm nay')}")
    elif repo.get("period") == "new" and repo.get("stars") is not None:
        parts.append(f"repo mới, {vn_number(repo['stars'])} sao")
    if repo.get("language"):
        parts.append(repo["language"])
    label = label_vi(repo.get("description"))
    if label:
        parts.append(label)
    if repo.get("description"):
        parts.append(shorten(repo["description"]))
    return " \u00b7 ".join(parts)


# --- Choosing and saving --------------------------------------------------------

def load_seen(now=None, days=None):
    """{"owner/repo" (lower case): iso time first shown} within the window."""
    now = now or datetime.now(timezone.utc)
    days = _int_setting("GH_TRENDING_SEEN_DAYS", 7) if days is None else days
    data = botkit.load_json(SEEN_FILE, default={}) or {}
    cutoff = now - timedelta(days=days)
    fresh = {}
    for name, stamp in data.items() if isinstance(data, dict) else []:
        try:
            when = datetime.fromisoformat(str(stamp))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if when >= cutoff:
            fresh[name] = stamp
    return fresh


def select(repos, seen, top_n):
    """Repositories not shown recently, most stars gained first (ties, and
    search results without that count, keep GitHub's order)."""
    picked, names = [], set()
    ranked = sorted(repos, key=lambda r: -(r.get("stars_period") or 0))
    for repo in ranked:
        key = repo["name"].lower()
        if key in seen or key in names:
            continue
        names.add(key)
        picked.append(repo)
        if len(picked) >= top_n:
            break
    return picked


def digest_items(repos):
    return [{"id": f"gh_{r['name'].lower()}", "title": r["name"], "url": r["url"], "meta": meta_text(r)}
            for r in repos]


def write_status(status, count, source, now=None):
    """The "github" part of docs/latest.json, for the status page."""
    now = now or datetime.now(timezone.utc)
    data = botkit.load_json(LATEST_FILE, default={}) or {}
    if not isinstance(data, dict):
        data = {}
    data["github"] = {"status": status, "item_count": count, "source": source,
                      "updated_at": now.isoformat(timespec="seconds")}
    botkit.save_json(LATEST_FILE, data, trailing_newline=True)


def report(level, message):
    text = " ".join(str(message).split()).replace("%", "%25")
    print(f"::{level} title=bot-status::{text}", flush=True)


def run(now=None):
    now = now or datetime.now(timezone.utc)
    top_n = _int_setting("GH_TRENDING_TOP_N", 10)
    source, note = "trending", None
    try:
        repos = fetch_trending()
    except RuntimeError as e:
        print(e)
        repos = []
    if not repos:
        print("No repository from the trending page; trying one search instead.")
        source, note = "search", "Trang GitHub Trending không đọc được, đây là repo mới tạo nhiều sao nhất tuần"
        try:
            repos = fetch_new_popular(token=os.environ.get("GITHUB_TOKEN"), now=now)
        except RuntimeError as e:
            print(e)
            repos = []
    if not repos:
        write_status("source failed", 0, source, now)
        report("warning", "Không đọc được GitHub Trending lẫn tìm kiếm GitHub, mục GitHub nổi bật hôm nay trống.")
        return []

    seen = load_seen(now)
    picked = select(repos, seen, top_n)
    botkit.save_digest(items=digest_items(picked), note=note,
                       link=("GitHub Trending", "https://github.com/trending"),
                       path=DIGEST_FILE, now=now)
    stamp = now.isoformat(timespec="seconds")
    seen.update({r["name"].lower(): stamp for r in picked})
    botkit.save_json(SEEN_FILE, dict(sorted(seen.items())), trailing_newline=True)
    write_status("ok" if picked else "no new repos", len(picked), source, now)
    for r in picked:
        print(f"  {r['name']}: {meta_text(r)}")
    print(f"Saved {len(picked)} repository(ies) from {len(repos)} ({source}) to {DIGEST_FILE}.")
    return picked


if __name__ == "__main__":
    run()
    sys.exit(0)
