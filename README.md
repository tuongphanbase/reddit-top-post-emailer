# Hacker News Top Stories Emailer

Live page: https://tuongphanbase.github.io/reddit-top-post-emailer/

Emails a daily digest of the top Hacker News stories, as cards with the
title, the site, points and comment count; the points link opens the HN
discussion. Stories already sent in the last 48 hours are skipped, so each
email only has new stories.

Runs on GitHub Actions every day from 5:00 AM Vietnam time
(`.github/workflows/send-reddit.yml`); nothing needs to run on your computer.

Since 30/12/2026 the bot sends no email of its own: it saves the day's
stories to `docs/digest.json`, and the "Tổng hợp buổi sáng" email of
[emailer-dashboard](https://github.com/tuongphanbase/emailer-dashboard)
(from 7:00) lists them in its "Hacker News" section. `generate` then `send`
still sends a separate email by hand, with the secrets below.

## GitHub nổi bật (since 30/12/2026)

The same morning run also reads https://github.com/trending (every language,
the whole world) and saves the repositories rising fastest today to
`docs/github-digest.json`; the morning summary lists them in its
"GitHub nổi bật" section: name, stars gained today, language, a short
Vietnamese label from keyword rules ("AI, thư viện", "công cụ dòng lệnh",
...) and the repository's own description, kept as written (no translation
without an API key). A repository shown once is skipped for 7 days
(`state/github_seen.json`), so each morning only has new ones.

It makes one request a day (`github_trending.py`); only when the trending
page can't be read does one search on GitHub's API (repositories made in
the last week, most stars first) stand in for it. A failure here never
stops the Hacker News part. Optional Variables: `GH_TRENDING_TOP_N`
(default 10), `GH_TRENDING_SEEN_DAYS` (default 7).

> This repository started as a Reddit digest. Reddit refuses its feed from
> GitHub's servers and now approves API access by hand, so in December 2026
> the bot switched to Hacker News' official, open API
> (https://github.com/HackerNews/API), which needs no account or key. The
> repository, script and secret names stay the same so nothing has to be set
> up again.

## Setup

1. **Gmail App Password**: turn on 2-Step Verification, then create one at
   https://myaccount.google.com/apppasswords.
2. **Add secrets** under Settings -> Secrets and variables -> Actions:
   - `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`
   - `REDDIT_RECIPIENT`: where to send the digest (old name, kept)
3. **Optional settings**: add them as **Variables** (same page, Variables tab):
   - `HN_LIST`: `top` (the front page, default) or `best` (highest voted of
     the last few days)
   - `TOP_N`: stories per email, default 20
4. **Test it**: Actions tab -> "Send Hacker News Top Stories" -> Run workflow.

The old `REDDIT_CLIENT_ID` / `REDDIT_CLIENT_SECRET` secrets are no longer used.

## Changing the schedule

Edit the `cron` line in `.github/workflows/send-reddit.yml`. It's always in
UTC: `0 1 * * *` is 01:00 UTC = 8:00 AM in Vietnam.

## Files

- `reddit_top_post_emailer.py`: fetches stories and sends the email
- `github_trending.py`: the "GitHub nổi bật" section
- `state/sent_ids.json`: recently sent stories (committed by the workflow)
- `docs/`: status dashboard; `docs/latest.json` is updated after each run
- `RECOVERY_STATUS.md`: notes from the account recovery

## Saved source pages

`tests/fixtures/sources/` holds saved copies of the real API answers the bot reads, and `tests/test_source_samples.py` checks the bot still reads them, offline, on every push. The **Check sources** workflow fetches fresh copies every day (no email, no secrets) and turns red when the source changes, before the bot sends a wrong or empty email. Run it by hand with **save** ticked to replace the saved copies; `python tools/capture_sources.py` does the same locally.
