"""Original Talking Everyday Objects 8-second scripts, with Gemini-generated additions."""
from __future__ import annotations

import json
import os
import re
import urllib.request

from .util import ROOT, load_json, log, retry, save_json

BANK = ROOT / "content" / "scripts_objects.json"
GENERATED = ROOT / "content" / "generated"


def _valid(s: dict) -> bool:
    sentences = s.get("sentences")
    if s.get("format") != "comedy_8s":
        return False
    if not (isinstance(s.get("title"), str) and 8 <= len(s["title"].strip()) <= 90):
        return False
    if not (isinstance(s.get("object_name"), str) and len(s["object_name"].strip()) >= 8):
        return False
    if not (isinstance(s.get("setting"), str) and len(s["setting"].strip()) >= 8):
        return False
    if not (isinstance(s.get("voice"), str) and len(s["voice"].strip()) >= 6):
        return False
    if not isinstance(sentences, list) or not (1 <= len(sentences) <= 3):
        return False
    if not all(isinstance(x, str) and 6 <= len(x.strip()) <= 160 for x in sentences):
        return False
    words = len(" ".join(sentences).split())
    return 7 <= words <= 24


def _normalize_script(s: dict) -> dict:
    s = dict(s)
    s.setdefault("format", "comedy_8s")
    s["sentences"] = [str(x).strip() for x in s.get("sentences", []) if str(x).strip()]
    cues = []
    for cue in s.get("laugh_cues") or []:
        if isinstance(cue, int) and 0 <= cue < len(s["sentences"]):
            cues.append({"after": cue, "style": "chuckle"})
        elif isinstance(cue, dict) and isinstance(cue.get("after"), int) and 0 <= cue["after"] < len(s["sentences"]):
            style = str(cue.get("style", "chuckle")).lower()
            cues.append({"after": cue["after"], "style": style if style in {"chuckle", "laugh"} else "chuckle"})
    s["laugh_cues"] = cues or [{"after": max(0, len(s["sentences"]) - 1), "style": "chuckle"}]
    return s


def all_scripts() -> list[dict]:
    scripts = [_normalize_script(s) for s in load_json(BANK, [])]
    for p in sorted(GENERATED.glob("*.json")):
        scripts.append(_normalize_script(load_json(p)))
    return scripts


def script_by_id(script_id: str) -> dict | None:
    target = script_id.strip()
    if not target:
        return None
    for s in all_scripts():
        if s.get("id") == target:
            return s
    return None


def next_script(used_ids: set[str], cfg: dict) -> dict | None:
    for s in all_scripts():
        if s["id"] not in used_ids:
            return s
    if os.environ.get("GEMINI_API_KEY"):
        return _generate(cfg, [s["title"] for s in all_scripts()])
    return None


def _generate(cfg: dict, past_titles: list[str]) -> dict:
    key = os.environ["GEMINI_API_KEY"]
    model = cfg.get("gemini_model", "gemini-2.5-flash")
    prompt = (
        "Write ONE short, ultra-relatable 8-second animated YouTube Short featuring ONE everyday object "
        "coming to life with big glossy cartoon eyes and speaking its blunt honest confession.\n"
        "Requirements:\n"
        "- Pick a brand-new everyday household, work, food, tech, or lifestyle object NOT in past titles.\n"
        "- TOTAL spoken words across `sentences` MUST be strictly 12-18 words so it finishes inside 6.4 seconds.\n"
        "- Choose ONE clear single voice persona (`voice`), e.g. 'deep tired male baritone voice' or 'sassy bright female voice'.\n"
        "- Include a short visual reaction beat (`reaction`) and subtle sound hint (`sfx_hint`) for after the punchline.\n"
        f"Avoid repeating these past titles: {json.dumps(past_titles[-80:])}\n"
        'Return JSON: {"format": "comedy_8s", "title": "max 55 chars, no hashtags", '
        '"object_name": "visual description of anthropomorphic object with glossy eyes, mouth, tiny limbs", '
        '"setting": "cozy blurred real-world background where object lives", '
        '"voice": "single distinct adult voice style", '
        '"reaction": "visual comedic reaction hold after speaking", '
        '"sfx_hint": "natural foley sound effect matching object", '
        '"sentences": ["1-2 punchy sentences totaling 12-18 words"], '
        '"laugh_cues": [{"after": 0, "style": "chuckle"}], '
        '"tags": ["talking objects", "relatable comedy", "everyday things"], '
        '"hashtags": ["#Comedy", "#Relatable", "#Shorts"]}'
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.95},
    }

    def call() -> dict:
        req = urllib.request.Request(
            url, json.dumps(payload).encode(), {"Content-Type": "application/json", "x-goog-api-key": key}
        )
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.loads(r.read())
        s = _normalize_script(json.loads(data["candidates"][0]["content"]["parts"][0]["text"]))
        if not _valid(s):
            raise ValueError("Gemini script failed validation")
        return s

    s = retry(call, attempts=4, base_delay=10, label="Gemini object script")
    n = len(list(GENERATED.glob("*.json"))) + 1
    slug = re.sub(r"[^a-z0-9]+", "-", s["title"].lower()).strip("-")[:40]
    s["id"] = f"gen-{n:03d}-{slug}"
    s.setdefault("tags", [])
    s.setdefault("hashtags", ["#Comedy", "#Relatable", "#Shorts"])
    save_json(GENERATED / f"{s['id']}.json", s)
    log(f"Generated new object confession script: {s['title']}")
    return s
