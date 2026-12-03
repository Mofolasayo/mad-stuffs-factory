"""Compile and optionally publish the weekly horizontal Object Confessions compilation video."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import compile_week, youtube
from src.util import fail, load_json, log, save_json

STATE = ROOT / "state" / "posted.json"
OUT = ROOT / "out"


def main() -> None:
    cfg = load_json(ROOT / "config.json")
    state = load_json(STATE, {"campaign_start": None, "posts": []})
    now = datetime.now(timezone.utc)
    week_tag = compile_week.iso_week_tag(now)
    dry = os.environ.get("DRY_RUN") == "1"
    force = os.environ.get("FORCE") == "1"
    days = int(os.environ.get("WEEK_DAYS", "7") or "7")

    if not dry and not force:
        already = any(
            p.get("type") == "weekly_compilation" and p.get("week") == week_tag
            for p in state.get("posts", [])
        )
        if already:
            log(f"Weekly compilation already published for {week_tag}; skipping.")
            return

    yt = None
    if not dry:
        yt = youtube.client()
        log(f"Authorised for channel: {youtube.channel_title(yt)}")

    posts = compile_week.weekly_posts(state.get("posts", []), now, days=days)
    if not posts:
        fail("No eligible non-private Shorts from this week to compile yet.")

    out_mp4 = OUT / f"object-confessions-weekly-{week_tag}.mp4"
    video, title, description = compile_week.build_compilation(posts, cfg, out_mp4, OUT / "weekly_work", now)
    if dry:
        log(f"Weekly compilation dry run OK: {video.name} ({title})")
        return

    tags = [t for t in dict.fromkeys([*cfg.get("default_tags", []), "compilation", "weekly compilation"]) if t.lower() != "shorts"]
    video_id = youtube.upload(yt, video, title, description, tags, cfg)
    state["posts"].append(
        {
            "date": now.date().isoformat(),
            "type": "weekly_compilation",
            "week": week_tag,
            "slot": "weekly",
            "script_id": f"weekly-{week_tag}",
            "included_count": len(posts),
            "video_id": video_id,
            "title": title,
            "uploaded_at": now.isoformat(timespec="seconds"),
        }
    )
    save_json(STATE, state)
    log(f"Published weekly compilation: https://youtube.com/watch?v={video_id}")


if __name__ == "__main__":
    main()
