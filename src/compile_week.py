"""Combine the week's Object Confessions Shorts into one landscape 16:9 YouTube compilation video."""
from __future__ import annotations

import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import content, main as pipeline_main
from .util import ROOT, media_duration, run

OUT = ROOT / "out"
FONT_PATH = ROOT / "assets" / "fonts" / "Anton-Regular.ttf"


def _load_font(size: int):
    if FONT_PATH.is_file():
        return ImageFont.truetype(str(FONT_PATH), size)
    return ImageFont.load_default()


def iso_week_tag(now: datetime) -> str:
    iso = now.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def weekly_posts(posts: list[dict], now: datetime, days: int = 7) -> list[dict]:
    """Return eligible non-private uploaded Shorts from the past `days` days in chronological order."""
    cutoff = now - timedelta(days=days)
    script_ids = {s["id"] for s in content.all_scripts()}
    selected: list[dict] = []
    for p in posts:
        if p.get("type") == "weekly_compilation" or p.get("privacy") == "private":
            continue
        if p.get("script_id") not in script_ids:
            continue
        ts_raw = p.get("uploaded_at")
        if not ts_raw:
            continue
        try:
            dt = datetime.fromisoformat(str(ts_raw))
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if cutoff <= dt <= now + timedelta(minutes=5):
            selected.append(p)
    return selected


def _chapter_badge_png(index_num: int, title: str, out_path: Path) -> None:
    text = f"#{index_num}  {title.upper()[:38]}"
    font = _load_font(28)
    dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    tw = int(dummy.textlength(text, font=font))
    pw, ph = min(640, max(240, tw + 48)), 58
    img = Image.new("RGBA", (pw + 12, ph + 12), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((6, 6, pw + 6, ph + 6), radius=18, fill=(15, 23, 42, 235))
    draw.rounded_rectangle((2, 2, pw + 2, ph + 2), radius=18, fill=(250, 204, 21, 255), outline=(15, 23, 42, 255), width=4)
    draw.text((pw // 2 + 2, ph // 2 + 2), text, font=font, fill=(15, 23, 42, 255), anchor="mm")
    img.save(out_path, "PNG")


def _outro_slate_mp4(out_mp4: Path, work: Path, channel_name: str) -> Path:
    img = Image.new("RGB", (1920, 1080), (15, 23, 42))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((180, 260, 1740, 820), radius=48, fill=(30, 41, 59), outline=(250, 204, 21), width=8)
    big_font = _load_font(74)
    sub_font = _load_font(42)
    draw.text((960, 460), "EVERYDAY OBJECTS HAVE SPOKEN!", font=big_font, fill=(250, 204, 21), anchor="mm")
    draw.text((960, 610), f"SUBSCRIBE TO {channel_name.upper()}", font=sub_font, fill=(255, 255, 255), anchor="mm")
    slate_png = work / "weekly_outro.png"
    img.save(slate_png, "PNG")
    run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-loop", "1", "-i", str(slate_png),
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-t", "2.5",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-shortest", str(out_mp4),
        ],
        cwd=work,
    )
    return out_mp4


def _to_landscape(src_mp4: Path, dst_mp4: Path, badge_png: Path, work: Path) -> Path:
    run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(src_mp4.resolve()),
            "-i", str(badge_png.resolve()),
            "-filter_complex",
            "[0:v]split=2[bg0][fg0];"
            "[bg0]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,boxblur=28:5,eq=brightness=-0.40:saturation=0.65[bg];"
            "[fg0]scale=-2:1080[fg];"
            "[bg][fg]overlay=(W-w)/2:0[framed];"
            "[framed][1:v]overlay=x=44:y=44:eof_action=repeat[v];"
            "[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[a]",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", str(dst_mp4.resolve()),
        ],
        cwd=work,
    )
    return dst_mp4


def _fmt_ts(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    m, s = divmod(sec, 60)
    return f"{m}:{s:02d}"


def build_compilation(posts: list[dict], cfg: dict, out_mp4: Path, work: Path, now: datetime) -> tuple[Path, str, str]:
    """Assemble weekly 16:9 normal YouTube video + title + chapter description."""
    if not posts:
        raise RuntimeError("No eligible Shorts found in this week's posting window")

    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    scripts_by_id = {s["id"]: s for s in content.all_scripts()}

    segments: list[Path] = []
    chapters: list[str] = []
    acc_sec = 0.0

    for idx, post in enumerate(posts):
        sid = post["script_id"]
        script = scripts_by_id[sid]
        local_clip = work / f"short_{idx:02d}.mp4"
        existing = OUT / f"{sid}.mp4"
        archived = pipeline_main.ARCHIVE / f"{sid}.mp4"
        if existing.is_file():
            shutil.copy2(existing, local_clip)
        elif archived.is_file():
            shutil.copy2(archived, local_clip)
        else:
            rendered = pipeline_main.produce(script, idx, cfg)
            shutil.copy2(rendered, local_clip)

        badge = work / f"badge_{idx:02d}.png"
        _chapter_badge_png(idx + 1, script["title"], badge)
        seg = work / f"land_{idx:02d}.mp4"
        _to_landscape(local_clip, seg, badge, work)
        dur = media_duration(seg)
        chapters.append(f"{_fmt_ts(acc_sec)} #{idx + 1} - {script['title']}")
        acc_sec += dur
        segments.append(seg)

    slate = _outro_slate_mp4(work / "slate.mp4", work, cfg.get("channel_name", "Object Confessions"))
    segments.append(slate)

    concat_list = work / "concat.txt"
    concat_list.write_text("\n".join(f"file '{p.resolve()}'" for p in segments) + "\n", encoding="utf-8")
    run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "concat", "-safe", "0", "-i", str(concat_list.resolve()),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out_mp4.resolve()),
        ],
        cwd=work,
    )

    date_label = now.strftime("%b %d")
    title = f"Everyday Objects Confessions Weekly ({len(posts)} Episodes!) — {date_label}"
    description = (
        f"Every honest everyday-object confession from this week in one 16:9 compilation!\n\n"
        f"Chapters:\n" + "\n".join(chapters) + f"\n\n{cfg['description_footer']}\n\n#Animation #Comedy #Compilation"
    )
    return out_mp4, title, description
