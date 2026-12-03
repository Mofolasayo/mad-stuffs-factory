#!/usr/bin/env python3
"""Verify the real Flow UI is ready in the user's signed-in Chrome session."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.flow_ui import check_browser


if __name__ == "__main__":
    check_browser()
