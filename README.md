# Free Game Alerts

Posts free games to a Discord channel: Epic Games' weekly free games (from Epic's own feed) and full-game
giveaways on Steam and GOG (from GamerPower's public feed). Each game is posted once, with its normal price,
when the offer ends (Central time), and a claim link. DLC, loot, betas and free weekends are skipped.

## Setup
1. In Discord: Server Settings → Integrations → Webhooks → New Webhook → pick the channel → Copy Webhook URL.
2. In this repo: Settings → Secrets and variables → Actions → New repository secret
   - Name: `DISCORD_WEBHOOK_URL`, Secret: the webhook URL.
3. Actions → Free game alerts → Run workflow (mode `sample` sends a labelled example; `run` checks for real).

Each game is posted as an Odds & Ends picture card: the store's promo art, FREE badge, end time and normal price
(`cardkit.py`, shared with the other scanners; rendered by the headless Chrome on GitHub's runners). If the card can't be
made or uploaded, the normal text message goes out. Turn cards off with the repo variable `DISCORD_PICK_IMAGES=off`.

Runs every 2 hours on GitHub's schedule. Posted games are remembered in the workflow cache (by the store's own
giveaway id and the game's name, so a changed end date doesn't cause a second post).

**Very first run, or if that memory is lost** (GitHub clears caches nobody has used for 7 days): the run posts
nothing. It just remembers every game that is free right now, so old giveaways aren't posted again, and from then on
only new ones are posted. To post everything that is live instead, run the workflow by hand with
`first_run_posts` ticked (it only has an effect when the memory is missing).

**When a run shows a red ❌**: it says why in one line at the end of the "Check for free games" step. A red run means
a game couldn't be posted to Discord (check the webhook still exists; the game is tried again next run) or a feed
couldn't be read (including Epic showing no free game, which usually means its feed format changed). Whatever was
posted is still remembered, so a failed run never causes repeats. If Discord doesn't answer after a post, the game is
counted as posted rather than sent again, so a slow Discord never gives you doubles.

## Files
- `alerts.py` — fetch, filter, de-duplicate, post
- `test_alerts.py` — tests (run with `python -m unittest`)
- `.github/workflows/free-games.yml` — schedule
