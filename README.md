# Reddit Top Post Emailer

Emails a daily digest of the top Reddit posts (safe-for-work only), as cards
with a thumbnail, title, subreddit, score and comment count. Posts already
sent in the last 48 hours are skipped, so each email only has new posts.

Runs on GitHub Actions every day at 8:00 AM Vietnam time
(`.github/workflows/send-reddit.yml`); nothing needs to run on your computer.

> The original emailer code was lost when its GitHub account was suspended.
> `reddit_top_post_emailer.py` and its workflow are a **rewrite**, built the
> same way as the sibling 9gag-meme-emailer. The `docs/` dashboard is from the
> recovery bundle.

## Setup

1. **Gmail App Password**: turn on 2-Step Verification, then create one at
   https://myaccount.google.com/apppasswords.
2. **Reddit app keys (needed on GitHub)**: Reddit refuses its public RSS
   feed from GitHub's servers (HTTP 429/403), so on GitHub Actions the bot
   only gets posts through Reddit's official API. Sign in to Reddit, open
   https://www.reddit.com/prefs/apps and create a **script** app (any
   redirect URI, e.g. `http://localhost:8080`). Since late 2025 Reddit
   approves new API access by hand: if the page asks you to request access,
   describe the use (a personal, read-only daily digest of top posts, one
   request a day, nothing posted) and wait for Reddit's answer. The bot does
   not try to get around a refusal (no other hosts, proxies or browser
   disguises). Without keys it still tries the RSS feed once, which works
   from a home connection but not from GitHub.
3. **Add secrets** under Settings -> Secrets and variables -> Actions:
   - `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`
   - `REDDIT_RECIPIENT`: where to send the digest
   - `REDDIT_CLIENT_ID`: the code under the app's name on the apps page
   - `REDDIT_CLIENT_SECRET`: the app's "secret"
4. **Optional settings**: add them as **Variables** (same page, Variables tab):
   - `REDDIT_USERNAME`: the Reddit account that owns the app (without `u/`),
     so the User-Agent reads `python:<app>:<version> (by /u/<name>)` as
     Reddit's API rules ask
   - `SUBREDDITS`: `+`-separated, default `all` (e.g. `worldnews+technology+vietnam`)
   - `TOP_N`: posts per email, default 25
   - `TIME_FILTER`: `hour`, `day`, `week`, `month`, `year` or `all`; default `day`
5. **Test it**: Actions tab -> "Send Reddit Top Posts" -> Run workflow.

## Changing the schedule

Edit the `cron` line in `.github/workflows/send-reddit.yml`. It's always in
UTC: `0 1 * * *` is 01:00 UTC = 8:00 AM in Vietnam.

## Files

- `reddit_top_post_emailer.py`: fetches posts and sends the email
- `state/sent_ids.json`: recently sent posts (committed by the workflow)
- `docs/`: status dashboard; `docs/latest.json` is updated after each run
- `RECOVERY_STATUS.md`: notes from the account recovery

## Saved source pages

`tests/fixtures/sources/` holds saved copies of the real pages the bot reads, and `tests/test_source_samples.py` checks the bot still reads them, offline, on every push. The **Check sources** workflow fetches fresh copies every day (no email, no secrets) and turns red when a site changes its layout, before the bot sends a wrong or empty email. Run it by hand with **save** ticked to replace the saved copies; `python tools/capture_sources.py` does the same locally.
