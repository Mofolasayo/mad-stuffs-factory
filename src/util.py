"""Small shared helpers: paths, logging, subprocess, retries."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, TypeVar

ROOT = Path(__file__).resolve().parent.parent
T = TypeVar("T")


def log(msg: str) -> None:
    print(f"[shorts] {msg}", flush=True)


def load_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def run(cmd: list[str], cwd: Path | None = None) -> None:
    """Run a command; on failure show the tail of stderr so CI logs are useful."""
    if cmd and cmd[0] == "ffmpeg":
        from imageio_ffmpeg import get_ffmpeg_exe
        cmd = [get_ffmpeg_exe(), *cmd[1:]]
    proc = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-25:])
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd[:3])} ...\n{tail}")


def media_duration(path: Path) -> float:
    from imageio_ffmpeg import get_ffmpeg_exe
    out = subprocess.run(
        [get_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
        check=False, capture_output=True, text=True,
    )
    import re
    match = re.search(r"Duration: (\d{2}):(\d{2}):(\d{2}(?:\.\d+)?)", out.stderr)
    if not match:
        raise RuntimeError(f"Could not read media duration: {path.name}")
    hours, minutes, seconds = map(float, match.groups())
    return hours * 3600 + minutes * 60 + seconds


def retry(fn: Callable[[], T], attempts: int = 4, base_delay: float = 3.0, label: str = "step") -> T:
    last: Exception | None = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - we re-raise after the last attempt
            last = exc
            if i == attempts - 1:
                break
            wait = base_delay * (2**i)
            log(f"{label} failed (attempt {i + 1}/{attempts}): {exc}. Retrying in {wait:.0f}s")
            time.sleep(wait)
    assert last is not None
    raise last


def fail(msg: str, code: int = 1) -> None:
    print(f"::error::{msg}", flush=True)
    sys.exit(code)
