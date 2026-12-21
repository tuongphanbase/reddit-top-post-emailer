# Reddit Top Post Emailer

Emails a daily digest of the top Reddit posts (safe-for-work only), as cards
with a thumbnail, title and subreddit (plus score and comment count when
Reddit app keys are set). Posts already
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
2. **Reddit app keys (optional)**: without them the bot reads Reddit's public
   RSS feed, which needs no account. The feed has no score or NSFW flag, so
   the email shows posts in Reddit's own top order without points, and a post
   is skipped as NSFW only when its title or text says so. If you can create a
   **script** app at https://www.reddit.com/prefs/apps, its client ID and
   secret switch the bot to Reddit's official API, which has scores, comment
   counts and a real NSFW flag.
3. **Add secrets** under Settings -> Secrets and variables -> Actions:
   - `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`
   - `REDDIT_RECIPIENT`: where to send the digest
   - `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`: optional, from step 2
4. **Optional settings**: add them as **Variables** (same page, Variables tab):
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
