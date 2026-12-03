"""Entry point: schedule check -> Flow talking-object clip -> chuckle mix -> YouTube upload.

Env flags:
  DRY_RUN=1          render the Short into out/ without uploading
  FORCE=1            post now, ignoring posting windows (manual slot never blocks daily schedule)
  FORCE_SCRIPT_ID=.. produce or publish a specific script ID
  USE_ARCHIVE=1      reuse pre-mastered local archive video if present
"""
from __future__ import annotations

import os
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import content, render, video_clips, youtube
from .util import ROOT, fail, load_json, log, save_json

STATE = ROOT / "state" / "posted.json"
OUT = ROOT / "out"
ARCHIVE = Path.home() / ".cache" / "object-confessions" / "archive"


def summary(md: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(md + "\n")
    log(md.replace("\n", " "))


def posting_day(cfg: dict, now: datetime) -> tuple[str, float]:
    """Return (posting-day date, hour within that day) accounting for past-midnight rollover."""
    rollover = int(cfg.get("day_rollover_hour_utc", 0))
    shifted = now - timedelta(hours=rollover)
    hour = shifted.hour + shifted.minute / 60 + rollover
    return shifted.date().isoformat(), hour


def current_slot(cfg: dict, now: datetime) -> dict | None:
    _, hour = posting_day(cfg, now)
    for slot in cfg["slots_utc"]:
        if slot["start_hour"] <= hour < slot["end_hour"]:
            return slot
    return None


def _uploaded_at(p: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(p["uploaded_at"])
    except (KeyError, TypeError, ValueError):
        return None


def plan_post(
    cfg: dict, posts: list[dict], now: datetime, *, early_catch_up: bool = False
) -> tuple[str | None, str]:
    """Decide whether a scheduled run should post. Returns (slot_name, reason)."""
    today, hour = posting_day(cfg, now)
    scheduled = [p for p in posts if p.get("date") == today and p.get("slot") != "manual"]
    slots = cfg["slots_utc"]
    if current_slot(cfg, now) is None and not early_catch_up:
        return None, f"{now:%H:%M} UTC is outside the posting windows. Skipping."
    if len(scheduled) >= cfg["max_posts_per_day"]:
        return None, f"Daily limit of {cfg['max_posts_per_day']} reached. Skipping."
    due = len(slots) if early_catch_up else sum(1 for s in slots if s["start_hour"] <= hour)
    if len(scheduled) >= due:
        return None, "This window's Short is already live today. Skipping."
    gap = cfg.get("min_gap_minutes", 45)
    times = [t for t in (_uploaded_at(p) for p in scheduled) if t]
    if times and (now - max(times)).total_seconds() < gap * 60:
        return None, f"Last Short went up less than {gap} min ago. The next run will retry."
    taken = {p["slot"] for p in scheduled}
    available = slots if early_catch_up else [s for s in slots if s["start_hour"] <= hour]
    name = next((s["name"] for s in available if s["name"] not in taken), slots[len(scheduled)]["name"])
    return name, f"Posting the '{name}' Short."


def build_description(s: dict, cfg: dict) -> str:
    hashtags = " ".join(dict.fromkeys(["#Shorts", *s.get("hashtags", [])]))
    return f"{' '.join(s['sentences'])}\n\n{cfg['description_footer']}\n\n{hashtags}"


def produce(s: dict, _index: int, cfg: dict) -> Path:
    work = OUT / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    video_cfg = cfg.get("video_generation", {})
    if not video_cfg.get("enabled", False):
        raise RuntimeError("Publishing is disabled because video generation is not enabled")

    out = OUT / f"{s['id']}.mp4"
    archived = ARCHIVE / f"{s['id']}.mp4"
    if os.environ.get("USE_ARCHIVE") == "1" and archived.is_file():
        log(f"Reusing pre-mastered archive clip: {archived.name}")
        shutil.copy2(archived, out)
        return out

    raw_clip = video_clips.generate(s, work, video_cfg)
    cues = s.get("laugh_cues") or []
    laugh_style = (
        str(cues[-1].get("style", "chuckle")).lower()
        if cues and isinstance(cues[-1], dict)
        else "chuckle"
    )
    rendered = render.render_native_audio(raw_clip, out, cfg, laugh_style=laugh_style)
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    shutil.copy2(rendered, archived)
    return rendered


def main() -> None:
    cfg = load_json(ROOT / "config.json")
    state = load_json(STATE, {"campaign_start": None, "posts": []})
    dry, force = os.environ.get("DRY_RUN") == "1", os.environ.get("FORCE") == "1"
    early_catch_up = os.environ.get("CATCH_UP") == "1"
    now = datetime.now(timezone.utc)
    today, _ = posting_day(cfg, now)

    if state["campaign_start"] and not dry:
        end = date.fromisoformat(state["campaign_start"]) + timedelta(days=cfg["campaign_days"])
        if date.fromisoformat(today) >= end:
            summary(f"Campaign finished ({cfg['campaign_days']} days from {state['campaign_start']}). Nothing to do.")
            return

    slot_name = "manual"
    if not force and not dry:
        slot_name, reason = plan_post(cfg, state["posts"], now, early_catch_up=early_catch_up)
        if slot_name is None:
            summary(reason)
            return
        log(reason)

    used = {p["script_id"] for p in state["posts"]}
    force_id = os.environ.get("FORCE_SCRIPT_ID", "").strip()
    if force_id:
        s = content.script_by_id(force_id)
        if s is None:
            fail(f"Requested script_id '{force_id}' was not found.")
    else:
        s = content.next_script(used, cfg)
    if s is None:
        fail("The object confession bank is exhausted. Add GEMINI_API_KEY to keep generating original scripts.")
    index = len(state["posts"])
    log(f"Script: {s['id']} - {s['title']}")

    yt = None
    if not dry:
        yt = youtube.client()
        log(f"Authorised for channel: {youtube.channel_title(yt)}")

    video = produce(s, index, cfg)
    if dry:
        summary(f"Dry run OK: rendered `{video.name}` (download it from the run's Artifacts).")
        return

    title = f"{s['title']} #Shorts"
    tags = list(dict.fromkeys([*s.get("tags", []), *cfg["default_tags"]]))
    video_id = youtube.upload(yt, video, title, build_description(s, cfg), tags, cfg)

    state["campaign_start"] = state["campaign_start"] or today
    state["posts"].append(
        {
            "date": today,
            "slot": slot_name,
            "script_id": s["id"],
            "video_id": video_id,
            "title": title,
            "uploaded_at": now.isoformat(timespec="seconds"),
        }
    )
    save_json(STATE, state)
    summary(f"Published: [{title}](https://youtube.com/shorts/{video_id}) - post #{len(state['posts'])}")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        fail(f"Unexpected error: {exc}")
