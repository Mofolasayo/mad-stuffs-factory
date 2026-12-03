# Mad Stuffs Factory

Standalone, completely isolated YouTube Shorts + Weekly 16:9 Compilation pipeline for **Mad Stuffs** — relatable 8-second animated comedy starring a different talking everyday object every day (*Leftover 2 AM Pizza*, *1% Phone Battery*, *Ignored Gym Dumbbell*, *Missing Left Sock*, *$8 Iced Latte*, etc.).

## Complete Separation From Your Other Channels

| Layer | Max & Bea (`shorts-factory`) | Mad Stuffs (This Repo) |
|---|---|---|
| **Local code folder** | `Downloads/future-shorts-factory-main/shorts-factory` | `Downloads/mad-stuffs-factory` |
| **Google Flow project** | `Shorts Factory - Max & Bea` (`add9b856-...`) | **`Mad Stuffs`** (`203413fb-1998-44dd-a9a8-06d9522e429d`) |
| **Archive cache folder** | `~/.cache/shorts-factory/archive/` | `~/.cache/mad-stuffs/archive/` |
| **GitHub repo & concurrency** | `shorts-factory` | `mad-stuffs-factory` |
| **Mac self-hosted runner** | `~/.gemini/antigravity/scratch/shorts-factory-runner` | `~/.gemini/antigravity/scratch/mad-stuffs-runner` |
| **Daily cron timing** | `:07, :37` (`16:00–04:00 UTC`) | `:22, :52` (`14:00–02:00 UTC`) — staggered so they never clash in Chrome |

`scripts/flow_ui.mjs` strictly matches the project URL in `state/flow_project.json`, so keeping both Flow projects open in Chrome will never cross-post into the wrong project.

---

## Quick Setup for Mad Stuffs

1. **YouTube channel & GitHub repo**:
   - Channel is authorized under `osikoyamofolasayo3@gmail.com` (rename channel to **Mad Stuffs** in YouTube Studio → Customization).
   - Create GitHub repository `mad-stuffs-factory` and push everything in `/Users/mofolasayoosikoya/Downloads/mad-stuffs-factory` to `main`.
2. **Add GitHub Actions Secrets**:
   - Under `mad-stuffs-factory` → **Settings → Secrets and variables → Actions**, add `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN` (from `scripts/get_refresh_token.py`), plus optional `GEMINI_API_KEY`.
3. **Register a dedicated Mac runner outside `~/Downloads/`**:
   - In GitHub **Settings → Actions → Runners → New self-hosted runner (macOS x64)**, unpack and configure it inside `~/.gemini/antigravity/scratch/mad-stuffs-runner/` (so macOS LaunchAgent never hits `Operation not permitted`), then run `./svc.sh install && ./svc.sh start`.
4. **Test with `dry_run` ticked first**:
   - In **Actions → Mad Stuffs Shorts Factory → Run workflow**, run with `dry_run` ticked to watch your first talking-object clip (`obj-001-fridge-pizza`) with its end chuckle SFX. Once verified, uncomment `schedule:` in `.github/workflows/shorts.yml` and `.github/workflows/weekly.yml` for hands-free daily Shorts and Sunday 16:9 compilations.
