"""Check whether a scheduled Short is due before installing node/Chrome deps in CI."""
from __future__ import annotations

import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import main
from src.util import load_json, log


def _set_output(due: bool) -> None:
    out_path = os.environ.get("GITHUB_OUTPUT")
    value = "true" if due else "false"
    if out_path:
        with open(out_path, "a", encoding="utf-8") as fh:
            fh.write(f"due={value}\n")


def check_due() -> bool:
    dry_run = os.environ.get("DRY_RUN") == "1"
    force = os.environ.get("FORCE") == "1"
    if dry_run or force or os.environ.get("FORCE_SCRIPT_ID", "").strip():
        log("Run explicitly requested (dry_run/force/script_id); due=true")
        return True
    cfg = load_json(ROOT / "config.json")
    state = load_json(main.STATE, {"campaign_start": None, "posts": []})
    now = datetime.now(timezone.utc)
    today, _ = main.posting_day(cfg, now)
    if state.get("campaign_start"):
        end = date.fromisoformat(state["campaign_start"]) + timedelta(days=cfg["campaign_days"])
        if date.fromisoformat(today) >= end:
            log(f"Skipping heavy runner steps: campaign finished ({cfg['campaign_days']} days).")
            return False
    slot, reason = main.plan_post(
        cfg,
        state.get("posts", []),
        now,
        early_catch_up=os.environ.get("CATCH_UP") == "1",
    )
    if not slot:
        log(f"Skipping heavy runner steps: {reason}")
        return False
    log(f"Scheduled post is due for slot '{slot}'; proceeding.")
    return True


if __name__ == "__main__":
    _set_output(check_due())
