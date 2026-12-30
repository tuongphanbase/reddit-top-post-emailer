#!/usr/bin/env python3
"""
Hacker News top stories -> Email (HTML digest)

Reads the current Hacker News front page through HN's official, open API
(https://github.com/HackerNews/API, no account or key needed), skips stories
already emailed recently, and emails the best-scored rest as a digest of
cards (title, site, points, comment count, link to the discussion).

This repository started as a Reddit digest. Reddit refuses its feed from
GitHub's servers and now approves API access by hand, so the bot switched to
Hacker News; the file and repository keep their old names so the workflow,
secrets and dashboard links stay the same.

Runs in two phases, like the sibling 9gag-meme-emailer, so the GitHub Actions
workflow can commit the sent-story history afterwards:

    python reddit_top_post_emailer.py generate
        -> fetches stories and writes the email (subject/html/text) to ./email/

    python reddit_top_post_emailer.py digest
        -> saves those stories to docs/digest.json for emailer-dashboard's
           morning summary email, then records them as sent. Since 30/12/2026
           this is what the workflow runs: no email of its own.

    python reddit_top_post_emailer.py send
        -> sends ./email/* via Gmail SMTP, then records the stories as sent
           (kept for a separate email sent by hand)

SETUP
-----
1. pip install -r requirements.txt

2. Create a Gmail "App Password" (https://myaccount.google.com/apppasswords;
   2-Step Verification must be on).

3. Environment variables:
       GMAIL_ADDRESS          sender Gmail address (required for send)
       GMAIL_APP_PASSWORD     Gmail App Password (required for send)
       REDDIT_RECIPIENT       where to send the digest (required for send;
                              the name is kept from the Reddit days)
       HN_LIST                optional, "top" (front page, default) or
                              "best" (highest voted of the last few days)
       TOP_N                  optional, stories per email, default 20
       TIMEZONE               optional, for the subject line, default Asia/Ho_Chi_Minh
       SENT_RETENTION_HOURS   optional, how long a sent story is skipped, default 48
"""

import json
import os
import sys
import time
from datetime import datetime, timezone
from html import escape
from urllib.parse import urlparse

import requests

import botkit

API_BASE = "https://hacker-news.firebaseio.com/v0"
LISTS = {"top": "topstories", "best": "beststories"}
ITEM_PAGE = "https://news.ycombinator.com/item?id={}"
USER_AGENT = "hn-top-stories-emailer (github.com/tuongphanbase/reddit-top-post-emailer)"

# Stories read from the list: room to skip jobs, dead and already-sent ones.
FETCH_LIMIT = 60

EMAIL_DIR = "email"
STATE_DIR = "state"
STATE_FILE = os.path.join(STATE_DIR, "sent_ids.json")
LATEST_FILE = os.path.join("docs", "latest.json")  # read by the docs/ dashboard

SENT_RETENTION_HOURS = float(os.environ.get("SENT_RETENTION_HOURS") or "48")


def _get_json(session, url):
    """GET JSON with a few tries; a 4xx is an answer and is not retried."""
    resp = botkit.http_get(
        url, headers={"User-Agent": USER_AGENT}, timeout=20, attempts=3, wait=2,
        retry_status=lambda status: status == 429 or status >= 500, session=session,
    )
    return resp.json()


def list_name():
    value = (os.environ.get("HN_LIST") or "top").strip().lower()
    return value if value in LISTS else "top"


def fetch_top_stories(kind="top", limit=FETCH_LIMIT):
    """Stories from the chosen HN list, in HN's own order, as item dicts.
    Only live stories are kept (no jobs, polls, dead or deleted items).
    Raises RuntimeError when the list itself can't be read; a story that
    fails to load is skipped."""
    session = requests.Session()
    url = f"{API_BASE}/{LISTS.get(kind, 'topstories')}.json"
    try:
        ids = _get_json(session, url)
    except (requests.RequestException, ValueError) as e:
        raise RuntimeError(f"Failed to read the Hacker News list {url}: {e}")
    if not isinstance(ids, list):
        raise RuntimeError(f"Hacker News list {url} is not a list of ids")

    stories, failed = [], 0
    for story_id in ids[:limit]:
        try:
            item = _get_json(session, f"{API_BASE}/item/{story_id}.json")
        except (requests.RequestException, ValueError) as e:
            failed += 1
            print(f"  story {story_id} failed: {e}", file=sys.stderr)
            continue
        if not isinstance(item, dict) or item.get("type") != "story":
            continue
        if item.get("dead") or item.get("deleted") or not item.get("title"):
            continue
        stories.append(item)
    print(f"Read {len(stories)} story(ies) from Hacker News ({len(ids)} on the list"
          f"{f', {failed} failed to load' if failed else ''}).")
    return stories


def site_of(url):
    """'example.com' for an article link, or None for Ask/Show HN text posts."""
    if not url:
        return None
    host = urlparse(url).netloc.lower()
    return (host[4:] if host.startswith("www.") else host) or None


def select_stories(stories, excluded_ids, top_n):
    """Not-recently-sent stories, most points first (ties keep HN's order)."""
    picked = []
    for s in sorted(stories, key=lambda s: s.get("score") or 0, reverse=True):
        if s.get("id") is None:
            continue
        story_id = f"hn_{s['id']}"
        if story_id in excluded_ids:
            continue
        discussion = ITEM_PAGE.format(s["id"])
        picked.append({
            "id": story_id,
            "title": s.get("title", "(untitled)"),
            "site": site_of(s.get("url")),
            "link": s.get("url") or discussion,
            "discussion": discussion,
            "score": int(s["score"]) if s.get("score") is not None else None,
            "comments": int(s.get("descendants") or 0),
        })
        if len(picked) >= top_n:
            break
    for rank, story in enumerate(picked, start=1):
        story["rank"] = rank
    return picked


def load_sent_ids():
    """{story_id: iso_timestamp} for stories sent within the retention window."""
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE) as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}
    cutoff = time.time() - SENT_RETENTION_HOURS * 3600
    fresh = {}
    for story_id, ts_str in data.items():
        try:
            if datetime.fromisoformat(ts_str).timestamp() >= cutoff:
                fresh[story_id] = ts_str
        except ValueError:
            continue
    return fresh


def save_sent_ids(sent_ids, newly_sent_ids):
    now_iso = datetime.now(timezone.utc).isoformat()
    merged = dict(sent_ids)
    for story_id in newly_sent_ids:
        merged[str(story_id)] = now_iso
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(merged, f, indent=2)


# Email look shared by all the bots: system fonts, neutral greys, one blue accent.
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif"


def stats_text(s):
    """'1,234 points · 56 comments', leaving out a missing score."""
    parts = []
    if s.get("score") is not None:
        parts.append(f"{s['score']:,} points")
    parts.append(f"{s['comments']:,} comments")
    return " \u00b7 ".join(parts)


def build_card_html(s):
    site = f" &middot; {escape(s['site'])}" if s["site"] else ""
    return f"""
<tr><td style="padding:12px 16px; border-top:1px solid #E2E4E8; font-family:{FONT};">
<div style="font-size:12px; color:#6E7581;">#{s['rank']}{site}</div>
<a href="{escape(s['link'])}" style="display:block; margin-top:2px; font-size:15px; line-height:1.4; color:#1D2129; text-decoration:none; font-weight:600;">{escape(s['title'])}</a>
<div style="font-size:12px; color:#596170; margin-top:4px;"><a href="{escape(s['discussion'])}" style="color:#2F6FDB; text-decoration:none;">{escape(stats_text(s))}</a></div>
</td></tr>"""


def build_html(stories, kind):
    cards = "".join(build_card_html(s) for s in stories)
    source = "the front page" if kind == "top" else "the best of the last few days"
    return f"""\
<html>
<body style="margin:0; padding:24px 12px; background:#F4F5F7; font-family:{FONT}; color:#1D2129;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:680px; margin:0 auto; background:#FFFFFF; border:1px solid #E2E4E8; border-radius:8px;">
<tr><td style="padding:16px; font-family:{FONT};">
<div style="font-size:20px; font-weight:600; line-height:1.3; color:#1D2129;">Top {len(stories)} Hacker News stories</div>
<div style="font-size:13px; color:#596170; margin-top:2px;">From {source}, most points first</div>
</td></tr>
{cards}
</table>
<p style="max-width:680px; margin:12px auto 0; color:#6E7581; font-size:12px; font-family:{FONT};">Stories already sent recently are skipped. The points link opens the discussion.</p>
</body>
</html>"""


def build_plain_text(stories):
    lines = [f"Top {len(stories)} Hacker News stories", ""]
    for s in stories:
        site = f" ({s['site']})" if s["site"] else ""
        lines.append(f"#{s['rank']} {s['title']}{site} - {stats_text(s)}")
        lines.append(f"    {s['link']}")
        if s["link"] != s["discussion"]:
            lines.append(f"    Discussion: {s['discussion']}")
    return "\n".join(lines)


def report_status(level, message):
    """
    Leave a note for the emailer dashboard: a GitHub Actions annotation
    titled "bot-status". Use "error" when no story came back and no email
    was sent.
    """
    text = " ".join(str(message).split()).replace("%", "%25")
    print(f"::{level} title=bot-status::{text}", flush=True)


def write_latest(item_count, status):
    os.makedirs(os.path.dirname(LATEST_FILE), exist_ok=True)
    with open(LATEST_FILE, "w") as f:
        json.dump({
            "repo": "reddit-top-post-emailer",
            "source": "Hacker News",
            "status": status,
            "item_count": item_count,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }, f, indent=2)


def _no_email(status, note):
    with open(os.path.join(EMAIL_DIR, "meta.json"), "w") as f:
        json.dump({"total": 0, "ids": [], "status": status}, f)
    write_latest(0, status)
    if note:
        report_status("error", note)


def cmd_generate():
    top_n = int(os.environ.get("TOP_N") or "20")
    kind = list_name()

    os.makedirs(EMAIL_DIR, exist_ok=True)
    sent_ids = load_sent_ids()
    print(f"Skipping {len(sent_ids)} story(ies) sent in the last {SENT_RETENTION_HOURS:g}h.")

    print(f"Fetching the Hacker News '{kind}' list...")
    try:
        raw = fetch_top_stories(kind)
    except RuntimeError as e:
        print(f"Hacker News could not be read, so no email was sent this run. ({e})")
        _no_email("source failed", f"Không đọc được Hacker News, không gửi email. ({e})")
        return
    if not raw:
        print("Hacker News returned 0 stories - not sending an empty email.")
        _no_email("source failed", "Hacker News trả về 0 bài, không gửi email.")
        return

    stories = select_stories(raw, sent_ids, top_n)
    if not stories:
        print("No new stories.")
        _no_email("no new posts", None)
        botkit.mark_daily_done()  # nothing new is today's answer too; a failed read is retried
        return

    timezone_name = os.environ.get("TIMEZONE") or "Asia/Ho_Chi_Minh"
    try:
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo(timezone_name))
    except Exception:
        now = datetime.now()

    subject = f"Top {len(stories)} Hacker News stories - {now.strftime('%b %d, %Y')}"
    with open(os.path.join(EMAIL_DIR, "subject.txt"), "w") as f:
        f.write(subject)
    with open(os.path.join(EMAIL_DIR, "body.html"), "w") as f:
        f.write(build_html(stories, kind))
    with open(os.path.join(EMAIL_DIR, "body.txt"), "w") as f:
        f.write(build_plain_text(stories))
    with open(os.path.join(EMAIL_DIR, "meta.json"), "w") as f:
        json.dump({"total": len(stories), "ids": [s["id"] for s in stories], "stories": stories}, f)
    write_latest(len(stories), "ok")

    for s in stories:
        print(f"  #{s['rank']} {s['title']} ({stats_text(s)})")
    print(f"Generated {len(stories)} story(ies). Email saved to ./{EMAIL_DIR}/")


def cmd_send():
    sender, app_password, recipient = botkit.require_env(
        "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "REDDIT_RECIPIENT")

    with open(os.path.join(EMAIL_DIR, "meta.json")) as f:
        meta = json.load(f)
    if meta.get("total", 0) == 0:
        print("No stories were found in the generate step - not sending an email.")
        return

    draft = botkit.read_draft(EMAIL_DIR)
    msg = botkit.build_email(draft["subject"], sender, recipient, draft["text"], draft["html"])
    botkit.send_email(msg, sender, app_password)
    print(f"Sent to {recipient}!")

    # Only record stories as sent once the email actually went out.
    save_sent_ids(load_sent_ids(), meta.get("ids", []))
    botkit.mark_daily_done()
    print(f"Recorded {len(meta.get('ids', []))} story ID(s) in {STATE_FILE}.")


def digest_items(stories):
    """Stories as items of the morning summary (botkit.save_digest)."""
    return [{"id": s["id"], "title": s["title"], "url": s["link"],
             "meta": stats_text(s) + (f" \u00b7 {s['site']}" if s.get("site") else "")} for s in stories]


def cmd_digest():
    """Save the generated stories for emailer-dashboard's morning summary
    email (docs/digest.json) and record them as sent. A run that could not
    read Hacker News saves nothing, so the next run tries again."""
    with open(os.path.join(EMAIL_DIR, "meta.json")) as f:
        meta = json.load(f)
    stories = meta.get("stories") or []
    if not stories and meta.get("status") != "no new posts":
        print("Hacker News could not be read - nothing saved; the next run tries again.")
        return
    botkit.save_digest(items=digest_items(stories), link=("Trang nhất Hacker News", "https://news.ycombinator.com/"))
    save_sent_ids(load_sent_ids(), meta.get("ids", []))
    botkit.mark_daily_done()
    print(f"Saved {len(stories)} story(ies) to {botkit.DIGEST_FILE} and recorded them as sent.")


def main():
    commands = {"generate": cmd_generate, "digest": cmd_digest, "send": cmd_send}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        print("Usage: python reddit_top_post_emailer.py [generate|digest|send]", file=sys.stderr)
        sys.exit(1)
    commands[sys.argv[1]]()


if __name__ == "__main__":
    main()
