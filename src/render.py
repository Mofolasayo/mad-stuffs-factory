"""Compose the final vertical Short with ffmpeg only (no paid APIs).

Background: procedurally generated animation, with style and palette selected in config.json.
Overlay: per-sentence illustrations, progress bar + burned-in captions. Audio: narration + generated ambient pad.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from .util import ROOT, log, media_duration, run

PALETTES = [
    ("0x050816", "0x0e7490", "0x22d3ee", "0x1e1b4b"),
    ("0x0a0a0a", "0x14532d", "0xa3e635", "0x052e16"),
    ("0x0c0a09", "0x7c2d12", "0xfb923c", "0x1c1917"),
    ("0x020617", "0x1d4ed8", "0x38bdf8", "0x0f172a"),
    ("0x0b0f19", "0x9f1239", "0xf43f5e", "0x111827"),
    ("0x04130f", "0x0f766e", "0x5eead4", "0x022c22"),
]
CHORDS = [(110.0, 164.81, 220.0), (130.81, 196.0, 261.63), (98.0, 146.83, 196.0), (87.31, 130.81, 174.61)]


def _hex_rgb(h: str) -> tuple[int, int, int]:
    v = int(h, 16)
    return (v >> 16) & 255, (v >> 8) & 255, v & 255


def background_filter(style: int, pal: tuple[str, ...], d: float, w: int, h: int, fps: int) -> str:
    c0, c1, c2, c3 = pal
    finish = f"scale={w}:{h}:flags=bicubic,format=yuv420p"
    kind = style % 5
    if kind in (0, 1, 2):
        gtype = ["spiral", "radial", "linear"][kind]
        return (
            f"gradients=s={w // 2}x{h // 2}:r={fps}:d={d:.2f}:speed=0.012:n=4:type={gtype}:"
            f"c0={c0}:c1={c1}:c2={c2}:c3={c3},drawgrid=w=36:h=36:t=1:c=white@0.07,{finish},"
            f"eq=brightness=-0.06:saturation=1.15,vignette=PI/4.5"
        )
    if kind == 3:
        return (
            f"life=s=270x480:r={fps}:mold=12:ratio=0.10:life_color={c2}:death_color={c0}:mold_color={c1},"
            f"scale={w}:{h}:flags=neighbor,gblur=sigma=2,eq=brightness=-0.12,format=yuv420p,vignette=PI/4"
        )
    r0, g0, b0 = _hex_rgb(c1)
    r1, g1, b1 = _hex_rgb(c2)
    wave_ = "(0.5+0.25*sin(X/13+T*1.1)+0.25*sin(hypot(X-108,Y-192)/15-T*1.2))"
    return (
        f"nullsrc=s=216x384:r={fps}:d={d:.2f},format=rgb24,"
        f"geq=r='{r0}*0.35+({r1}-{r0}*0.35)*{wave_}*0.7':g='{g0}*0.35+({g1}-{g0}*0.35)*{wave_}*0.7':"
        f"b='{b0}*0.35+({b1}-{b0}*0.35)*{wave_}*0.7',drawgrid=w=18:h=18:t=1:c=white@0.06,{finish},vignette=PI/4"
    )


CARD = 820          # illustration size (px)
CARD_Y = 600        # top of the illustration card


def illustration_chain(segs, pal: tuple[str, ...], fps: int, first_input: int = 1) -> tuple[str, str]:
    """Filters that slide each illustration in with a slow zoom. Returns (filters, last label)."""
    parts, last = [], "bg"
    border = 10
    for n, (_p, start, end) in enumerate(segs):
        dur = end - start
        frames = max(int(dur * fps), 2)
        fade = min(0.3, dur / 4)
        parts.append(
            f"[{first_input + n}:v]scale=1024:1024:force_original_aspect_ratio=increase,crop=1024:1024,crop=900:900:62:62,"
            f"zoompan=z='min(1.0+0.10*on/{frames},1.10)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={frames}:s={CARD}x{CARD}:fps={fps},pad={CARD + 2 * border}:{CARD + 2 * border}:{border}:{border}:{pal[2]},"
            f"format=yuva420p,fade=t=in:st=0:d={fade:.2f}:alpha=1,fade=t=out:st={dur - fade:.2f}:d={fade:.2f}:alpha=1,"
            f"setpts=PTS-STARTPTS+{start:.3f}/TB[im{n}]"
        )
        nxt = f"ov{n}"
        parts.append(f"[{last}][im{n}]overlay=x=(W-w)/2:y={CARD_Y - border}:eof_action=pass[{nxt}]")
        last = nxt
    return ";".join(parts), last


def motion_chain(clips, fps: int, w: int, h: int, first_input: int) -> str:
    """Fit full-frame generated clips to their narration windows and join them."""
    parts = []
    labels = []
    for n, (_path, start, end) in enumerate(clips):
        label = f"motion{n}"
        duration = max(end - start, 0.1)
        parts.append(
            f"[{first_input + n}:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},fps={fps},trim=duration={duration:.3f},setpts=PTS-STARTPTS,"
            f"tpad=stop_mode=clone:stop_duration={duration:.3f},trim=duration={duration:.3f},"
            f"setsar=1,format=yuv420p[{label}]"
        )
        labels.append(f"[{label}]")
    parts.append(f"{''.join(labels)}concat=n={len(labels)}:v=1:a=0[bg]")
    return ";".join(parts)


def overlay_chain(overlays: list[tuple[Path, float, float, int, int]], base_label: str, first_input: int) -> tuple[str, str]:
    """Composite static RGBA PNG overlays (speech bubbles, fact cards, badges) over timed spans."""
    if not overlays:
        return "", base_label
    parts: list[str] = []
    last = base_label
    for n, (_p, start, end, x, y) in enumerate(overlays):
        nxt = f"bub{n}"
        parts.append(
            f"[{last}][{first_input + n}:v]overlay=x={int(x)}:y={int(y)}:format=auto:"
            f"eof_action=repeat:enable='between(t,{start:.3f},{end:.3f})'[{nxt}]"
        )
        last = nxt
    return ";".join(parts), last


def render(narration: Path, ass: Path, out: Path, index: int, cfg: dict, total: float, segs=(), clips=(), sfx: Path | None = None, overlays=()) -> Path:
    v = cfg["video"]
    w, h, fps = v["width"], v["height"], v["fps"]
    style_index = int(cfg.get("background_style_index", index))
    palette_index = int(cfg.get("background_palette_index", index))
    pal = PALETTES[palette_index % len(PALETTES)]
    work = ass.parent
    fonts = work / "fonts"
    if not fonts.exists():
        shutil.copytree(ROOT / "assets" / "fonts", fonts)
    sfx_path = Path(sfx) if sfx else (work / "sfx.wav" if (work / "sfx.wav").exists() else None)
    sfx_inputs = ["-i", str(sfx_path.resolve())] if sfx_path and sfx_path.exists() else []
    overlays_list = list(overlays or [])
    sfx_idx = 1 + len(segs) + len(clips) + len(overlays_list)

    if clips:
        bg = motion_chain(list(clips), fps, w, h, first_input=1 + len(segs))
        base = "bg"
        ill = ""
    else:
        bg = f"{background_filter(style_index, pal, total, w, h, fps)}[bg]"
        ill, base = illustration_chain(list(segs), pal, fps)
    ov_chain, base = overlay_chain(overlays_list, base, first_input=1 + len(segs) + len(clips))
    vf = (
        f"{bg};{ill + ';' if ill else ''}{ov_chain + ';' if ov_chain else ''}"
        f"color=c={pal[2]}:s={w}x14:r={fps}:d={total:.2f}[bar];"
        f"[{base}][bar]overlay=x='-w+w*t/{total:.2f}':y=H-14:shortest=1,ass={ass.name}:fontsdir=fonts[v]"
    )
    audio_fmt = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
    if cfg.get("music", True):
        f1, f2, f3 = CHORDS[index % len(CHORDS)]
        mix_inputs = "[nar][sfx][pad]" if sfx_inputs else "[nar][pad]"
        sfx_chain = f"[{sfx_idx}:a]apad=whole_dur={total:.2f}[sfx];" if sfx_inputs else ""
        pad = (
            f"aevalsrc='0.30*sin(2*PI*{f1}*t)*(0.7+0.3*sin(2*PI*0.13*t))+0.22*sin(2*PI*{f2}*t)"
            f"+0.18*sin(2*PI*{f3}*t+0.8*sin(2*PI*0.21*t))':s=48000:d={total:.2f},lowpass=f=900,"
            f"afade=t=in:d=0.6,afade=t=out:st={max(total - 0.8, 0):.2f}:d=0.8,volume=0.06[pad];"
            f"[0:a]apad=whole_dur={total:.2f},volume=1.55[nar];{sfx_chain}"
            f"{mix_inputs}amix=inputs={3 if sfx_inputs else 2}:duration=first:normalize=0,"
            f"alimiter=limit=0.92,{audio_fmt}[a]"
        )
    elif sfx_inputs:
        pad = (
            f"[0:a]apad=whole_dur={total:.2f},volume=1.55[nar];"
            f"[{sfx_idx}:a]apad=whole_dur={total:.2f}[sfx];"
            f"[nar][sfx]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.92,{audio_fmt}[a]"
        )
    else:
        pad = f"[0:a]apad=whole_dur={total:.2f},volume=1.55,alimiter=limit=0.92,{audio_fmt}[a]"

    if clips:
        log(f"Rendering {total:.1f}s video from {len(clips)} animated clips (palette {index % len(PALETTES)})")
    else:
        log(f"Rendering {total:.1f}s video (background style {index % 5}, palette {index % len(PALETTES)})")
    run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(narration.resolve()),
            *[a for p, _s, _e in segs for a in ("-i", str(Path(p).resolve()))],
            *[a for p, _s, _e in clips for a in ("-i", str(Path(p).resolve()))],
            *[a for p, _s, _e, _x, _y in overlays_list for a in ("-i", str(Path(p).resolve()))],
            *sfx_inputs,
            "-filter_complex", f"{vf};{pad}",
            "-map", "[v]", "-map", "[a]", "-t", f"{total:.2f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(fps),
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out.resolve()),
        ],
        cwd=work,
    )
    return out


def _detect_speech_end(clip: Path, clip_dur: float) -> float:
    """Estimate where spoken dialogue finishes in a native-audio Flow clip."""
    from imageio_ffmpeg import get_ffmpeg_exe

    proc = subprocess.run(
        [
            get_ffmpeg_exe(), "-hide_banner", "-v", "info", "-i", str(clip.resolve()),
            "-af", "silencedetect=noise=-32dB:d=0.14", "-f", "null", "-",
        ],
        check=False, capture_output=True, text=True,
    )
    starts = [float(m.group(1)) for m in re.finditer(r"silence_start:\s*([0-9.]+)", proc.stderr)]
    ends = [float(m.group(1)) for m in re.finditer(r"silence_end:\s*([0-9.]+)", proc.stderr)]
    floor = 4.0 if clip_dur > 5.5 else clip_dur * 0.45
    if starts:
        last_start = starts[-1]
        has_trailing = len(starts) > len(ends) or (ends and ends[-1] >= clip_dur - 0.25)
        if has_trailing and last_start >= floor:
            return min(last_start, max(0.2, clip_dur - 0.08))
    return max(0.2, clip_dur - 0.14)


def _resolve_laugh_wav(sfx_cfg: dict, laugh_style: str | None) -> Path | None:
    if not laugh_style or not sfx_cfg.get("enabled", True):
        return None
    for candidate in (laugh_style, "chuckle", "laugh"):
        p = ROOT / "assets" / "sfx" / f"{candidate}.wav"
        if p.is_file():
            return p
    return None


def render_native_audio(clip: Path, out: Path, cfg: dict, laugh_style: str | None = "chuckle") -> Path:
    """Upscale and master a single native-audio Flow clip to 1080x1920 48kHz stereo, with post-punchline laugh SFX."""
    v = cfg["video"]
    w, h, fps = v["width"], v["height"], v["fps"]
    out.parent.mkdir(parents=True, exist_ok=True)
    sfx_cfg = cfg.get("sfx", {})
    laugh_wav = _resolve_laugh_wav(sfx_cfg, laugh_style)
    if not laugh_wav:
        log(f"Mastering native-audio Flow Short ({w}x{h} @ {fps}fps, 48kHz stereo)")
        run(
            [
                "ffmpeg", "-y", "-v", "error", "-i", str(clip.resolve()),
                "-filter_complex",
                f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={w}:{h},fps={fps},setsar=1,format=yuv420p[v];"
                "[0:a]alimiter=limit=0.92,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[a]",
                "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-r", str(fps),
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out.resolve()),
            ],
            cwd=out.parent,
        )
        return out

    clip_dur = media_duration(clip)
    laugh_dur = media_duration(laugh_wav)
    speech_end = _detect_speech_end(clip, clip_dur)
    laugh_start = max(speech_end + 0.08, 0.2)
    raw_end = laugh_start + laugh_dur + 0.12
    # Cap frozen tail padding on full ~8s Flow clips so Shorts end crisply and loop smoothly.
    end_total = max(clip_dur, min(clip_dur + 0.45, raw_end) if clip_dur >= 7.0 else raw_end)
    pad_s = max(0.0, end_total - clip_dur)
    style_key = laugh_wav.stem
    default_gain = 0.72 if style_key == "laugh" else 0.68
    gain = float(sfx_cfg.get(f"{style_key}_native_volume", default_gain))

    v_pad = f",tpad=stop_mode=clone:stop_duration={pad_s:.3f}" if pad_s > 0.04 else ""
    a_pad = f",apad=pad_dur={pad_s:.3f}" if pad_s > 0.04 else ""
    actual_laugh = min(laugh_dur, max(0.25, end_total - laugh_start))
    fade_out_st = max(0.05, actual_laugh - 0.18)
    delay_ms = int(round(laugh_start * 1000))
    log(
        f"Mastering native-audio Flow Short ({w}x{h} @ {fps}fps, 48kHz stereo, "
        f"{style_key} SFX @ {laugh_start:.2f}s -> {end_total:.2f}s)"
    )
    run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(clip.resolve()),
            "-i", str(laugh_wav.resolve()),
            "-filter_complex",
            f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h},fps={fps},setsar=1,format=yuv420p{v_pad}[v];"
            f"[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo{a_pad}[main_a];"
            f"[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"afade=t=in:st=0:d=0.03,afade=t=out:st={fade_out_st:.3f}:d=0.18,"
            f"volume={gain:.2f},adelay={delay_ms}|{delay_ms}[laugh_a];"
            "[main_a][laugh_a]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.92[a]",
            "-map", "[v]", "-map", "[a]", "-t", f"{end_total:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-r", str(fps),
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out.resolve()),
        ],
        cwd=out.parent,
    )
    return out
