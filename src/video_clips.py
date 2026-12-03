"""Build cohesive 3D cartoon talking-object prompts and run Flow generation."""
from __future__ import annotations

from pathlib import Path

from . import flow_ui
from .util import log

STYLE_ANCHOR = (
    "Vertical 9:16 3D Pixar-inspired tactile cartoon animation with consistent glossy surfaces, "
    "big expressive cartoon eyes, curved brows, a clean animated mouth on the object's front surface, "
    "tiny bendy cartoon limbs, and warm shallow-depth-of-field indoor lighting."
)


def build_object_prompt(script: dict) -> str:
    """Build a single-shot 8-second Flow prompt starring a unique talking everyday object."""
    obj = str(script.get("object_name") or script.get("title") or "cute coffee mug with eyes").strip()
    setting = str(script.get("setting") or "cozy warm blurred indoor background").strip()
    voice = str(script.get("voice") or "clear expressive adult voice").strip()
    reaction = str(script.get("reaction") or "gives a cheeky exasperated look toward the camera").strip()
    sfx_hint = str(script.get("sfx_hint") or "natural crisp foley sound effects").strip()
    spoken = " ".join(str(x).strip() for x in (script.get("sentences") or []) if str(x).strip())

    tail = (
        f" 6.4-8.0s: {reaction} silently with mouth closed for a comedy beat."
        f" One continuous unbroken macro close-up shot, tight phoneme lip-sync matching only the single object speaker,"
        f" {sfx_hint}, clear English speech, zero background music, zero subtitles,"
        " zero speech bubbles, zero on-screen text or watermarks."
    )
    body = (
        f"{STYLE_ANCHOR} Setting: {setting}. "
        f"Hero character centered in close-up: {obj}. "
        f'0.0-6.4s: The character looks straight into camera with lively facial acting and says in ONE consistent {voice}: "{spoken}"'
    )
    budget = max(400, 1800 - len(tail))
    return (body[:budget].rstrip() + tail)[:1800]


def generate(script: dict, work: Path, video_cfg: dict) -> Path:
    """Generate one 8-second native-audio clip in the isolated Object Confessions Flow project."""
    provider = video_cfg.get("provider", "google_flow_ui")
    if provider != "google_flow_ui":
        raise RuntimeError(f"Unsupported video provider: {provider}")
    model_name = str(video_cfg.get("model", "Omni 1.2 Flash")).strip()
    ref_asset = str(video_cfg.get("reference_asset", "")).strip()
    prompt = build_object_prompt(script)
    log(f"Google Flow UI ({model_name}): 1 eight-second talking-object clip at {video_cfg.get('resolution', '720p')}")
    clips = flow_ui.generate([(0.0, float(video_cfg.get("clip_seconds", 8)), prompt, 8)], ref_asset, work, video_cfg)
    return clips[0][0]
