#!/usr/bin/env python3
"""
Reddit Top Posts of the Day -> Email (HTML digest)

Fetches the day's top posts from one or more subreddits, drops NSFW posts and
anything already emailed recently, and emails the rest as a digest of cards
(thumbnail, title, subreddit, score, comment count).

Runs in two phases, like the sibling 9gag-meme-emailer, so the GitHub Actions
workflow can commit the sent-post history after a successful send:

    python reddit_top_post_emailer.py generate
        -> fetches posts and writes the email (subject/html/text) to ./email/

    python reddit_top_post_emailer.py send
        -> sends ./email/* via Gmail SMTP, then records the posts as sent

SETUP
-----
1. pip install -r requirements.txt

2. Create a Gmail "App Password" (https://myaccount.google.com/apppasswords;
   2-Step Verification must be on).

3. Optional: Reddit app keys. Without them the script reads Reddit's public
   RSS feed, which needs no account but has no scores or NSFW flag. With a
   "script" app's client ID and secret (https://www.reddit.com/prefs/apps)
   it uses Reddit's official API instead.

4. Environment variables:
       GMAIL_ADDRESS          sender Gmail address (required for send)
       GMAIL_APP_PASSWORD     Gmail App Password (required for send)
       REDDIT_RECIPIENT       where to send the digest (required for send)
       REDDIT_CLIENT_ID       Reddit app client ID (optional)
       REDDIT_CLIENT_SECRET   Reddit app secret (optional)
       REDDIT_USERNAME        optional, the Reddit account that owns the app;
                              goes in the User-Agent as Reddit's rules ask
       SUBREDDITS             optional, "+"-separated, default "all"
                              e.g. "worldnews+technology+vietnam"
       TOP_N                  optional, posts per email, default 25
       TIME_FILTER            optional, hour/day/week/month/year/all, default day
       TIMEZONE               optional, for the subject line, default Asia/Ho_Chi_Minh
       SENT_RETENTION_HOURS   optional, how long a sent post is skipped, default 48
"""

import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from html import escape, unescape
from urllib.parse import urlparse
from xml.etree import ElementTree

import requests

import botkit

APP_ID = "github.com/tuongphanbase/reddit-top-post-emailer"
APP_VERSION = "v1.2"
OAUTH_TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
OAUTH_API_BASE = "https://oauth.reddit.com"
# Without app keys the bot reads Reddit's public RSS (Atom) feed, which needs
# no account. Reddit refuses it from GitHub's servers; a refusal is accepted
# as it is (no other host, proxy or browser disguise), and the fix is the
# official API with app keys.
RSS_BASE = "https://www.reddit.com"
# Longest the bot waits when Reddit's API asks it to slow down (HTTP 429).
RATE_LIMIT_WAIT_MAX = 60
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "media": "http://search.yahoo.com/mrss/"}
NSFW_RE = re.compile(r"\bnsfw\b", re.IGNORECASE)
IMG_SRC_RE = re.compile(r'<img[^>]+src="([^"]+)"', re.IGNORECASE)
COMMENTS_RE = re.compile(r"\[(\d[\d,]*) comments?\]", re.IGNORECASE)

# Fetch more than TOP_N so there's room to drop NSFW / already-sent posts.
FETCH_LIMIT = 100

EMAIL_DIR = "email"
STATE_DIR = "state"
STATE_FILE = os.path.join(STATE_DIR, "sent_ids.json")
LATEST_FILE = os.path.join("docs", "latest.json")  # read by the docs/ dashboard

SENT_RETENTION_HOURS = float(os.environ.get("SENT_RETENTION_HOURS") or "48")


class RedditAccessError(RuntimeError):
    """Reddit answered but did not let the app in. `reason` is a short
    Vietnamese note for the dashboard on what to do about it."""

    def __init__(self, message, reason):
        super().__init__(message)
        self.reason = reason


def user_agent():
    """User-Agent in the form Reddit's API rules ask for:
    <platform>:<app ID>:<version> (by /u/<username>)."""
    username = (os.environ.get("REDDIT_USERNAME") or "").strip().lstrip("/")
    if username.lower().startswith("u/"):
        username = username[2:]
    contact = f"by /u/{username}" if username else "personal daily digest"
    return f"python:{APP_ID}:{APP_VERSION} ({contact})"


def _access_reason(status):
    """What a refusal from Reddit's API means, for the dashboard note."""
    if status == 401:
        return ("Reddit không nhận khóa ứng dụng (HTTP 401): kiểm tra REDDIT_CLIENT_ID "
                "và REDDIT_CLIENT_SECRET, ứng dụng phải là loại script.")
    if status == 403:
        return ("Reddit chưa cho ứng dụng này dùng API (HTTP 403): ứng dụng cần được "
                "Reddit duyệt quyền truy cập dữ liệu.")
    if status == 429:
        return "Reddit báo đọc quá nhiều (HTTP 429), lần chạy sau sẽ thử lại."
    return f"Reddit API trả lỗi HTTP {status}."


def get_oauth_token(client_id, client_secret):
    """App-only OAuth token (no Reddit user login needed)."""
    resp = requests.post(
        OAUTH_TOKEN_URL,
        auth=(client_id, client_secret),
        data={"grant_type": "client_credentials"},
        headers={"User-Agent": user_agent()},
        timeout=20,
    )
    if resp.status_code >= 400:
        raise RedditAccessError(
            f"Reddit refused the app token (HTTP {resp.status_code})",
            _access_reason(resp.status_code))
    try:
        token = resp.json().get("access_token")
    except ValueError:
        token = None
    if not token:
        # Reddit answers 200 with {"error": "invalid_grant"} for some key mix-ups.
        raise RedditAccessError(
            "Reddit returned no access token",
            "Reddit không cấp token cho khóa ứng dụng này: kiểm tra REDDIT_CLIENT_ID "
            "và REDDIT_CLIENT_SECRET, ứng dụng phải là loại script.")
    return token


def _rate_limit_wait(attempt, resp):
    """How long to wait before trying the API again. After a 429, Reddit's
    own X-Ratelimit-Reset header (seconds) is followed, up to a minute."""
    if resp is not None and resp.status_code == 429:
        for header in ("Retry-After", "X-Ratelimit-Reset"):
            try:
                return min(max(float(resp.headers.get(header)), 1), RATE_LIMIT_WAIT_MAX)
            except (TypeError, ValueError):
                continue
        return min(10 * attempt, RATE_LIMIT_WAIT_MAX)
    return 2 * attempt


def _api_get(url, params, headers):
    """GET from the official API: 2 tries, retrying only a 429 (after the
    wait Reddit asks for) or a server error. A 401/403 is an answer, not a
    hiccup, so it is not retried."""
    return botkit.http_get(
        url, params=params, headers=headers, timeout=20, attempts=2,
        wait=_rate_limit_wait,
        retry_status=lambda status: status == 429 or status >= 500,
    )


def _rss_get(url, params, headers):
    """GET the public feed: a refusal (403/429) is accepted at once, only a
    server error or dropped connection is tried again."""
    return botkit.http_get(
        url, params=params, headers=headers, timeout=20, attempts=2,
        wait=lambda attempt, resp: 2 * attempt,
        retry_status=lambda status: status >= 500,
    )


def parse_rss(xml_text):
    """Turn a Reddit Atom feed into post dicts shaped like the JSON API's.
    The feed has no score and no NSFW flag; score is None, and a post whose
    title or body says NSFW is marked over_18 so select_posts() drops it.
    Entries keep the feed's order, which is Reddit's own top ranking."""
    root = ElementTree.fromstring(xml_text)
    posts = []
    for entry in root.findall("atom:entry", ATOM_NS):
        post_id = (entry.findtext("atom:id", "", ATOM_NS) or "").strip()
        link = entry.find("atom:link", ATOM_NS)
        href = link.get("href", "") if link is not None else ""
        if not post_id or not href:
            continue
        category = entry.find("atom:category", ATOM_NS)
        sub_label = category.get("label") if category is not None else None
        sub_name = category.get("term") if category is not None else None
        title = unescape(entry.findtext("atom:title", "", ATOM_NS) or "").strip()
        content = entry.findtext("atom:content", "", ATOM_NS) or ""

        thumb = None
        media = entry.find("media:thumbnail", ATOM_NS)
        if media is not None and media.get("url", "").startswith("http"):
            thumb = unescape(media.get("url"))
        else:
            img = IMG_SRC_RE.search(content)
            if img and img.group(1).startswith("http"):
                thumb = unescape(img.group(1))

        comments = COMMENTS_RE.search(content)
        posts.append({
            "name": post_id,
            "title": title or "(untitled)",
            "subreddit": sub_name or "?",
            "subreddit_name_prefixed": sub_label or (f"r/{sub_name}" if sub_name else None),
            "permalink": urlparse(href).path,
            "score": None,
            "num_comments": int(comments.group(1).replace(",", "")) if comments else None,
            "thumbnail": thumb or "",
            "over_18": bool(NSFW_RE.search(title) or NSFW_RE.search(content)),
            "stickied": False,
        })
    return posts


def fetch_rss_posts(subreddits, time_filter, limit=FETCH_LIMIT):
    """Top posts from the public RSS feed (no app keys needed)."""
    params = {"t": time_filter, "limit": limit}
    url = f"{RSS_BASE}/r/{subreddits}/top/.rss"
    try:
        resp = _rss_get(url, params, {"User-Agent": user_agent()})
        posts = parse_rss(resp.text)
    except (requests.RequestException, ElementTree.ParseError) as e:
        print(f"RSS feed {url} failed: {e}", file=sys.stderr)
        raise RuntimeError(f"Failed to read the Reddit RSS feed - {e}")
    print(f"Read {len(posts)} post(s) from the RSS feed.")
    return posts


def fetch_top_posts(subreddits, time_filter, limit=FETCH_LIMIT):
    """Return post dicts from /r/<subreddits>/top: through the official API
    when REDDIT_CLIENT_ID/SECRET are set, otherwise from the public RSS feed."""
    client_id = os.environ.get("REDDIT_CLIENT_ID")
    client_secret = os.environ.get("REDDIT_CLIENT_SECRET")
    if not (client_id and client_secret):
        return fetch_rss_posts(subreddits, time_filter, limit)

    token = get_oauth_token(client_id, client_secret)
    url = f"{OAUTH_API_BASE}/r/{subreddits}/top"
    headers = {"User-Agent": user_agent(), "Authorization": f"bearer {token}"}
    params = {"t": time_filter, "limit": limit, "raw_json": 1}
    try:
        resp = _api_get(url, params, headers)
        children = resp.json().get("data", {}).get("children", [])
    except requests.HTTPError as e:
        status = e.response.status_code if e.response is not None else 0
        raise RedditAccessError(f"Reddit API refused {url} (HTTP {status})",
                                _access_reason(status))
    except (requests.RequestException, ValueError) as e:
        raise RuntimeError(f"Failed to fetch top posts from {url}: {e}")
    print(f"Read {len(children)} post(s) from Reddit's official API.")
    return [c.get("data", {}) for c in children]


def pick_thumbnail(post):
    """Best small image URL for a post, or None."""
    try:
        preview = post["preview"]["images"][0]
        # Pick the smallest resolution at least 320px wide, else the source.
        for res in preview.get("resolutions", []):
            if res.get("width", 0) >= 320:
                return unescape(res["url"])
        return unescape(preview["source"]["url"])
    except (KeyError, IndexError, TypeError):
        pass
    thumb = post.get("thumbnail") or ""
    return thumb if thumb.startswith("http") else None


def select_posts(posts, excluded_ids, top_n):
    """SFW, non-stickied, not-recently-sent posts, highest score first."""
    picked = []
    # Stable sort: RSS posts have no score and keep Reddit's own top order.
    for p in sorted(posts, key=lambda p: p.get("score") or 0, reverse=True):
        if p.get("over_18") or p.get("stickied"):
            continue
        post_id = p.get("name") or p.get("id")
        if not post_id or post_id in excluded_ids:
            continue
        picked.append({
            "id": post_id,
            "title": p.get("title", "(untitled)"),
            "subreddit": p.get("subreddit_name_prefixed") or f"r/{p.get('subreddit', '?')}",
            "score": int(p["score"]) if p.get("score") is not None else None,
            "comments": int(p["num_comments"]) if p.get("num_comments") is not None else None,
            "permalink": "https://www.reddit.com" + p.get("permalink", ""),
            "thumbnail": pick_thumbnail(p),
        })
        if len(picked) >= top_n:
            break
    for rank, post in enumerate(picked, start=1):
        post["rank"] = rank
    return picked


def load_sent_ids():
    """{post_id: iso_timestamp} for posts sent within the retention window."""
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE) as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}
    cutoff = time.time() - SENT_RETENTION_HOURS * 3600
    fresh = {}
    for post_id, ts_str in data.items():
        try:
            if datetime.fromisoformat(ts_str).timestamp() >= cutoff:
                fresh[post_id] = ts_str
        except ValueError:
            continue
    return fresh


def save_sent_ids(sent_ids, newly_sent_ids):
    now_iso = datetime.now(timezone.utc).isoformat()
    merged = dict(sent_ids)
    for post_id in newly_sent_ids:
        merged[str(post_id)] = now_iso
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(merged, f, indent=2)


# Email look shared by all the bots: system fonts, neutral greys, one blue accent.
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif"


def stats_text(p):
    """'1,234 points · 56 comments', leaving out what the source didn't give."""
    parts = []
    if p.get("score") is not None:
        parts.append(f"{p['score']:,} points")
    if p.get("comments") is not None:
        parts.append(f"{p['comments']:,} comments")
    return " \u00b7 ".join(parts)


def build_card_html(p):
    title_esc = escape(p["title"])
    thumb = (
        f'<td style="width:96px; padding-right:12px; vertical-align:top;">'
        f'<a href="{escape(p["permalink"])}"><img src="{escape(p["thumbnail"])}" alt="" '
        f'width="96" style="display:block; width:96px; height:auto; max-height:120px; '
        f'object-fit:cover; border-radius:4px; background:#F7F8FA;"></a></td>'
        if p["thumbnail"] else ""
    )
    return f"""
<tr><td style="padding:12px 16px; border-top:1px solid #E2E4E8;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
{thumb}
<td style="vertical-align:top; font-family:{FONT};">
<div style="font-size:12px; color:#6E7581;">#{p['rank']} &middot; {escape(p['subreddit'])}</div>
<a href="{escape(p['permalink'])}" style="display:block; margin-top:2px; font-size:15px; line-height:1.4; color:#1D2129; text-decoration:none; font-weight:600;">{title_esc}</a>
{f'<div style="font-size:12px; color:#596170; margin-top:4px;">{escape(stats_text(p))}</div>' if stats_text(p) else ""}
</td>
</tr></table>
</td></tr>"""


def build_html(posts, subreddits):
    cards = "".join(build_card_html(p) for p in posts)
    return f"""\
<html>
<body style="margin:0; padding:24px 12px; background:#F4F5F7; font-family:{FONT}; color:#1D2129;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:680px; margin:0 auto; background:#FFFFFF; border:1px solid #E2E4E8; border-radius:8px;">
<tr><td style="padding:16px; font-family:{FONT};">
<div style="font-size:20px; font-weight:600; line-height:1.3; color:#1D2129;">Top {len(posts)} Reddit posts</div>
<div style="font-size:13px; color:#596170; margin-top:2px;">r/{escape(subreddits)} &middot; safe-for-work only, in Reddit's top order</div>
</td></tr>
{cards}
</table>
<p style="max-width:680px; margin:12px auto 0; color:#6E7581; font-size:12px; font-family:{FONT};">Posts already sent recently are skipped.</p>
</body>
</html>"""


def build_plain_text(posts, subreddits):
    lines = [f"Top {len(posts)} Reddit posts from r/{subreddits}", ""]
    for p in posts:
        stats = f" ({stats_text(p)})" if stats_text(p) else ""
        lines.append(f"#{p['rank']} [{p['subreddit']}] {p['title']}{stats} - {p['permalink']}")
    return "\n".join(lines)


def report_status(level, message):
    """
    Leave a note for the emailer dashboard: a GitHub Actions annotation
    titled "bot-status". Use "error" when no post came back and no email
    was sent.
    """
    text = " ".join(str(message).split()).replace("%", "%25")
    print(f"::{level} title=bot-status::{text}", flush=True)


def write_latest(item_count, status):
    os.makedirs(os.path.dirname(LATEST_FILE), exist_ok=True)
    with open(LATEST_FILE, "w") as f:
        json.dump({
            "repo": "reddit-top-post-emailer",
            "status": status,
            "item_count": item_count,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }, f, indent=2)


def cmd_generate():
    subreddits = os.environ.get("SUBREDDITS") or "all"
    top_n = int(os.environ.get("TOP_N") or "25")
    time_filter = os.environ.get("TIME_FILTER") or "day"

    os.makedirs(EMAIL_DIR, exist_ok=True)
    sent_ids = load_sent_ids()
    print(f"Skipping {len(sent_ids)} post(s) sent in the last {SENT_RETENTION_HOURS:g}h.")

    print(f"Fetching top posts from r/{subreddits} (t={time_filter})...")
    has_keys = bool(os.environ.get("REDDIT_CLIENT_ID") and os.environ.get("REDDIT_CLIENT_SECRET"))
    try:
        raw_posts = fetch_top_posts(subreddits, time_filter)
    except RuntimeError as e:
        with open(os.path.join(EMAIL_DIR, "meta.json"), "w") as f:
            json.dump({"total": 0, "ids": []}, f)
        if has_keys:
            # With app keys a failure is real: note why for the dashboard,
            # then fail the run so GitHub reports it.
            reason = getattr(e, "reason", None) or f"Không đọc được Reddit API: {e}."
            report_status("error", f"{reason} Không gửi email.")
            write_latest(0, "Reddit API refused")
            raise
        # Without app keys a refused RSS feed skips the day instead of
        # failing the run (and emailing a failure notice).
        print(f"Reddit refused the RSS feed, so no email was sent this run. ({e})")
        report_status("error", "Reddit từ chối RSS từ máy chủ GitHub, không gửi email. "
                      "Cần khóa ứng dụng Reddit: thêm secret REDDIT_CLIENT_ID và "
                      f"REDDIT_CLIENT_SECRET. ({e})")
        write_latest(0, "Reddit RSS feed refused")
        return
    if not raw_posts:
        print("Reddit returned 0 posts - not sending an empty email.")
        report_status("error", f"Reddit trả về 0 bài cho r/{subreddits}, không gửi email.")
        with open(os.path.join(EMAIL_DIR, "meta.json"), "w") as f:
            json.dump({"total": 0, "ids": []}, f)
        write_latest(0, "Reddit returned 0 posts")
        return
    posts = select_posts(raw_posts, sent_ids, top_n)

    if not posts:
        print("No new qualifying posts.")
        with open(os.path.join(EMAIL_DIR, "meta.json"), "w") as f:
            json.dump({"total": 0, "ids": []}, f)
        write_latest(0, "no new posts")
        return

    timezone_name = os.environ.get("TIMEZONE") or "Asia/Ho_Chi_Minh"
    try:
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo(timezone_name))
    except Exception:
        now = datetime.now()

    subject = f"Top {len(posts)} Reddit posts - {now.strftime('%b %d, %Y')}"
    with open(os.path.join(EMAIL_DIR, "subject.txt"), "w") as f:
        f.write(subject)
    with open(os.path.join(EMAIL_DIR, "body.html"), "w") as f:
        f.write(build_html(posts, subreddits))
    with open(os.path.join(EMAIL_DIR, "body.txt"), "w") as f:
        f.write(build_plain_text(posts, subreddits))
    with open(os.path.join(EMAIL_DIR, "meta.json"), "w") as f:
        json.dump({"total": len(posts), "ids": [p["id"] for p in posts]}, f)
    write_latest(len(posts), "ok")

    for p in posts:
        print(f"  #{p['rank']} [{p['subreddit']}] {p['title']} ({stats_text(p) or 'no score in RSS'})")
    print(f"Generated {len(posts)} post(s). Email saved to ./{EMAIL_DIR}/")


def cmd_send():
    sender, app_password, recipient = botkit.require_env(
        "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "REDDIT_RECIPIENT")

    with open(os.path.join(EMAIL_DIR, "meta.json")) as f:
        meta = json.load(f)
    if meta.get("total", 0) == 0:
        print("No posts were found in the generate step - not sending an email.")
        return

    draft = botkit.read_draft(EMAIL_DIR)
    msg = botkit.build_email(draft["subject"], sender, recipient, draft["text"], draft["html"])
    botkit.send_email(msg, sender, app_password)
    print(f"Sent to {recipient}!")

    # Only record posts as sent once the email actually went out.
    save_sent_ids(load_sent_ids(), meta.get("ids", []))
    print(f"Recorded {len(meta.get('ids', []))} post ID(s) in {STATE_FILE}.")


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ("generate", "send"):
        print("Usage: python reddit_top_post_emailer.py [generate|send]", file=sys.stderr)
        sys.exit(1)
    if sys.argv[1] == "generate":
        cmd_generate()
    else:
        cmd_send()


if __name__ == "__main__":
    main()
