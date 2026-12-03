# Object Confessions Factory

Standalone, completely isolated YouTube Shorts + Weekly 16:9 Compilation pipeline for **"Object Confessions"** — relatable 8-second comedy confessions starring a different talking everyday object every day (*Leftover 2 AM Pizza*, *1% Phone Battery*, *Ignored Gym Dumbbell*, *Missing Left Sock*, *$8 Iced Latte*, etc.).

## Complete Separation From Your Other Channels

| Layer | Max & Bea (`shorts-factory`) | Object Confessions (This Repo) |
|---|---|---|
| **Local code folder** | `Downloads/future-shorts-factory-main/shorts-factory` | `Downloads/object-confessions-factory` |
| **Google Flow project** | `Shorts Factory - Max & Bea` (`add9b856-...`) | **`Object Confessions`** (`203413fb-1998-44dd-a9a8-06d9522e429d`) |
| **Archive cache folder** | `~/.cache/shorts-factory/archive/` | `~/.cache/object-confessions/archive/` |
| **GitHub repo & concurrency** | `shorts-factory` | Your new GitHub repo (`object-confessions-factory`) |
| **Mac self-hosted runner** | `~/.gemini/antigravity/scratch/shorts-factory-runner` | `~/.gemini/antigravity/scratch/object-confessions-runner` |
| **Daily cron timing** | `:07, :37` (`16:00–04:00 UTC`) | `:22, :52` (`14:00–02:00 UTC`) — staggered so they never clash in Chrome |

`scripts/flow_ui.mjs` strictly matches the project URL in `state/flow_project.json`, so keeping both Flow projects open in Chrome will never cross-post into the wrong project.

---

## Quick Setup for This New Channel

1. **Create a new YouTube channel** under your Google account.
2. **Create a new GitHub repository** (for example `object-confessions-factory`) and push everything in this folder to `main`.
3. **Authorize the new YouTube channel once locally** using your `client_secret.json` (select the **new** channel in the browser picker!):
   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pip install google-auth-oauthlib google-api-python-client -r requirements.txt
   .venv/bin/python scripts/get_refresh_token.py /path/to/client_secret.json
   ```
   Paste the printed `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, and `YT_REFRESH_TOKEN` (plus optional `GEMINI_API_KEY`) into the new GitHub repo's **Settings → Secrets and variables → Actions**.
4. **Register a dedicated Mac runner outside `~/Downloads/`**:
   In GitHub **Settings → Actions → Runners → New self-hosted runner (macOS x64)**, unpack and configure it inside `~/.gemini/antigravity/scratch/object-confessions-runner/` (so macOS LaunchAgent never hits `Operation not permitted`), then run `./svc.sh install && ./svc.sh start`.
5. **Test with `dry_run` ticked first**:
   In **Actions → Object Confessions Factory → Run workflow**, run with `dry_run` ticked to watch your first talking-object clip (`obj-001-fridge-pizza`) with its end chuckle SFX. Once verified, uncomment `schedule:` in `.github/workflows/shorts.yml` and `.github/workflows/weekly.yml` for hands-free daily Shorts and Sunday 16:9 compilations.
