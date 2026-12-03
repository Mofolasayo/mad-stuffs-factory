"""Generate real Flow clips through the signed-in Chrome browser UI."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from .util import ROOT, load_json, log, save_json

PROJECT_STATE = ROOT / "state" / "flow_project.json"
FLOW_BROWSER_SCRIPT = ROOT / "scripts" / "flow_ui.mjs"


def _run_browser(arguments: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["node", str(FLOW_BROWSER_SCRIPT), *arguments],
            cwd=ROOT,
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("Node.js and Puppeteer Core are required for Google Flow automation.") from exc


def _validate_motion_clip(path: Path) -> None:
    if not path.is_file() or path.stat().st_size < 10_000:
        raise RuntimeError("Google Flow returned an empty video download")
    from imageio_ffmpeg import get_ffmpeg_exe

    ffmpeg = get_ffmpeg_exe()
    probe = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path)],
        check=False,
        capture_output=True,
        text=True,
    )
    details = probe.stderr
    stream = next((line for line in details.splitlines() if "Video:" in line), "")
    if not stream:
        raise RuntimeError("The Google Flow download has no video stream")
    dimensions = re.search(r"(\d{2,5})x(\d{2,5})", stream)
    if not dimensions:
        raise RuntimeError("Could not read the Google Flow clip dimensions")
    width, height = map(int, dimensions.groups())
    if width < 720 or height < 1280 or width >= height:
        raise RuntimeError(f"Google Flow clip is not vertical 720p video ({width}x{height})")
    match = re.search(r"Duration: (\d{2}):(\d{2}):(\d{2}(?:\.\d+)?)", details)
    duration = 0.0
    if match:
        hours, minutes, seconds = map(float, match.groups())
        duration = hours * 3600 + minutes * 60 + seconds
    if duration < 4:
        raise RuntimeError(f"The Google Flow download is unexpectedly short ({duration:.1f}s)")

    try:
        from PIL import Image, ImageChops, ImageStat
    except ImportError as exc:
        raise RuntimeError("Pillow is required to verify Flow motion clips") from exc
    from io import BytesIO

    samples = []
    for second in (1, min(6, max(1, int(duration - 1)))):
        frame = subprocess.run(
            [
                ffmpeg, "-v", "error", "-ss", str(second), "-i", str(path), "-frames:v", "1",
                "-vf", "scale=64:64", "-f", "image2pipe", "-vcodec", "png", "-",
            ],
            check=False,
            capture_output=True,
        )
        if frame.returncode or not frame.stdout:
            raise RuntimeError("Could not sample frames from the Google Flow clip")
        samples.append(Image.open(BytesIO(frame.stdout)).convert("RGB"))
    difference = ImageStat.Stat(ImageChops.difference(samples[0], samples[1])).mean
    if sum(difference) / 3 < 1.5:
        raise RuntimeError("Google Flow returned a clip with no visible frame motion; refusing to publish it")


def _validate_native_audio(path: Path) -> None:
    """Verify Flow returned a real audible soundtrack."""
    from imageio_ffmpeg import get_ffmpeg_exe

    ffmpeg = get_ffmpeg_exe()
    probe = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
        check=False,
        capture_output=True,
        text=True,
    )
    details = probe.stderr
    if "Audio:" not in details:
        raise RuntimeError("Google Flow clip has no audio stream; refusing silent upload.")
    mean_match = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", details)
    max_match = re.search(r"max_volume:\s*([-\d.]+)\s*dB", details)
    if not mean_match or not max_match:
        raise RuntimeError("Could not measure Google Flow clip audio levels.")
    mean_db = float(mean_match.group(1))
    max_db = float(max_match.group(1))
    if mean_db <= -48.0 or max_db <= -24.0:
        raise RuntimeError(
            f"Google Flow returned effectively silent audio (mean {mean_db:.1f} dB, max {max_db:.1f} dB); refusing to publish it."
        )


def check_browser() -> None:
    state = load_json(PROJECT_STATE, {}) or {}
    env = os.environ.copy()
    if state.get("project_url"):
        env["FLOW_PROJECT_URL"] = state["project_url"]
    try:
        result = subprocess.run(
            ["node", str(FLOW_BROWSER_SCRIPT), "--check"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=90,
        )
    except FileNotFoundError as exc:
        raise SystemExit("Node.js and Puppeteer Core are required for Google Flow automation.") from exc
    except subprocess.TimeoutExpired as exc:
        raise SystemExit("The signed-in Chrome connection did not finish its readiness check.") from exc
    if result.returncode:
        message = result.stderr.strip() or "Google Flow is not ready in the signed-in Chrome profile."
        raise SystemExit(message)
    print(result.stdout.strip() or "Google Flow project is ready in signed-in Chrome.")


def generate(
    groups: list[tuple[float, float, str, int]],
    reference_asset: str,
    work: Path,
    cfg: dict,
) -> list[tuple[Path, float, float]]:
    """Generate and download an 8-second Flow clip through the dedicated Flow project tab."""
    if not groups:
        raise RuntimeError("Google Flow received an empty scene list")
    reference_asset = reference_asset.strip()
    allow_text_only = bool(cfg.get("allow_text_only", True))
    if not reference_asset and not allow_text_only:
        raise RuntimeError("The Google Flow video reference asset title is empty")
    if any(duration != 8 for _start, _end, _prompt, duration in groups):
        raise RuntimeError("The configured Flow UI model currently requires 8-second clips")

    from imageio_ffmpeg import get_ffmpeg_exe

    work.mkdir(parents=True, exist_ok=True)
    continuity_mode = str(cfg.get("continuity_mode", "ingredients")).lower()
    silent_videos = bool(cfg.get("silent_videos", False))
    ref_file = str(cfg.get("reference_file", "")).strip()
    ref_file_path = (ROOT / ref_file).resolve() if ref_file else None
    state = load_json(PROJECT_STATE, {}) or {}
    request = {
        "projectUrl": state.get("project_url", ""),
        "model": str(cfg.get("model", "Omni 1.2 Flash")).strip(),
        "silentVideos": silent_videos,
        "allowTextOnly": allow_text_only,
        "referenceAsset": reference_asset,
        "referenceFile": str(ref_file_path) if ref_file_path and ref_file_path.is_file() else "",
        "continuityMode": continuity_mode,
        "ffmpegPath": get_ffmpeg_exe(),
        "work": str(work.resolve()),
        "groups": [
            {
                "start": start,
                "end": end,
                "prompt": prompt,
                "duration": duration,
                "mode": "frames" if (continuity_mode == "frames" and idx > 0) else "ingredients",
                "cutSeconds": round(max(0.5, min(7.9, (end - start) - 0.05)), 3),
            }
            for idx, (start, end, prompt, duration) in enumerate(groups)
        ],
    }
    request_file: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            suffix=".json",
            prefix=".flow-request-",
            dir=work,
            delete=False,
        ) as stream:
            json.dump(request, stream, ensure_ascii=False)
            request_file = Path(stream.name)
        log("Connecting to signed-in Chrome through its approved remote debugging endpoint")
        result = _run_browser([str(request_file)])
        if result.returncode:
            message = result.stderr.strip() or "Google Flow browser automation failed."
            raise RuntimeError(message)
        try:
            payload = json.loads(result.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError) as exc:
            raise RuntimeError("Google Flow browser automation returned an invalid result.") from exc
        project_url = payload.get("projectUrl", "")
        if project_url.startswith("https://flow.google.com/project/") and not state.get("project_url"):
            save_json(PROJECT_STATE, {"project_url": project_url})
        clips = payload.get("clips", [])
        if len(clips) != len(groups):
            raise RuntimeError("Google Flow did not return every requested scene clip.")
        results: list[tuple[Path, float, float]] = []
        work_root = work.resolve()
        for item in clips:
            clip_path = Path(item["path"]).resolve()
            if not clip_path.is_relative_to(work_root):
                raise RuntimeError("Google Flow returned a clip outside the render workspace.")
            _validate_motion_clip(clip_path)
            if not silent_videos:
                _validate_native_audio(clip_path)
            results.append((clip_path, float(item["start"]), float(item["end"])))
        return results
    finally:
        if request_file:
            request_file.unlink(missing_ok=True)
