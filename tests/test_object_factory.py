import json
import re
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import imageio_ffmpeg

ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(ROOT))

from src import compile_week, content, flow_ui, main as pipeline_main, render, video_clips
from src.util import media_duration, run

CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
FLOW_JS = ROOT / "scripts" / "flow_ui.mjs"


class ObjectConfessionsConfigAndFlowTests(unittest.TestCase):
    def test_config_isolated_text_only_omni_and_zero_ai_disclaimers(self):
        vg = CFG["video_generation"]
        self.assertTrue(vg["enabled"])
        self.assertEqual(vg["provider"], "google_flow_ui")
        self.assertEqual(vg["model"], "Omni 1.2 Flash")
        self.assertFalse(vg["silent_videos"])
        self.assertTrue(vg["allow_text_only"])
        self.assertEqual(vg["reference_asset"], "")
        self.assertEqual(vg["max_scenes"], 1)
        self.assertIsNone(re.search(r"\bai\b", CFG["description_footer"], re.I))
        self.assertEqual(CFG["channel_name"], "Mad Stuffs")
        self.assertIn("mad-stuffs", str(pipeline_main.ARCHIVE))

        project_state = json.loads((ROOT / "state" / "flow_project.json").read_text(encoding="utf-8"))
        self.assertTrue(project_state["project_url"].startswith("https://flow.google.com/project/"))
        self.assertNotIn("add9b856-71e3-41ee-98a9-c2d7630ebdda", project_state["project_url"])

    def test_flow_js_syntax_strict_project_isolation_and_optional_reference(self):
        proc = subprocess.run(["node", "--check", str(FLOW_JS)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        source = FLOW_JS.read_text(encoding="utf-8")
        self.assertNotIn("targetFilter:", source)
        self.assertIn("hasTargetUrl ? url.startsWith(projectUrl)", source)
        self.assertIn("await openOrCreateProject(browser, preferred)", source)
        self.assertIn("if (!referenceAsset && !allowTextOnly)", source)

    def test_starter_scripts_are_valid_unique_objects_with_bounded_prompts(self):
        scripts = content.all_scripts()
        self.assertGreaterEqual(len(scripts), 12)
        seen_ids = set()
        seen_objects = set()
        for s in scripts:
            self.assertTrue(content._valid(s), msg=f"Invalid script: {s.get('id')}")
            self.assertNotIn(s["id"], seen_ids)
            seen_ids.add(s["id"])
            seen_objects.add(s["object_name"])
            prompt = video_clips.build_object_prompt(s)
            self.assertLessEqual(len(prompt), 1800)
            self.assertIn("6.4-8.0s:", prompt)
            self.assertIn("zero subtitles", prompt)
            self.assertIn("zero background music", prompt)
            self.assertNotIn("@", prompt)
        self.assertEqual(len(seen_objects), len(scripts))


class AudioAndRenderingTests(unittest.TestCase):
    def test_rejects_silent_audio_and_mixes_end_chuckle(self):
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            silent = tmp_path / "silent.mp4"
            audible = tmp_path / "audible.mp4"
            mastered = tmp_path / "mastered.mp4"
            subprocess.run(
                [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=720x1280:rate=24:duration=1.5",
                 "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo:d=1.5", "-shortest",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(silent)],
                check=True,
            )
            subprocess.run(
                [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=720x1280:rate=24:duration=1.5",
                 "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1.5", "-shortest",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(audible)],
                check=True,
            )
            with self.assertRaises((RuntimeError, ValueError)):
                flow_ui._validate_native_audio(silent)
            flow_ui._validate_native_audio(audible)
            render.render_native_audio(audible, mastered, CFG, laugh_style="chuckle")
            info = subprocess.run([ffmpeg, "-i", str(mastered)], text=True, capture_output=True)
            self.assertIn("1080x1920", info.stderr)
            self.assertIn("30 fps", info.stderr)
            self.assertIn("48000 Hz, stereo", info.stderr)
            self.assertGreater(media_duration(mastered), 2.3)


class ScheduleAndWeeklyTests(unittest.TestCase):
    def test_manual_post_never_blocks_daily_schedule(self):
        now = datetime(2026, 12, 3, 15, 22, tzinfo=timezone.utc)
        posts = [{"date": "2026-12-03", "slot": "manual", "script_id": "obj-001-fridge-pizza", "uploaded_at": now.isoformat()}]
        slot, _reason = pipeline_main.plan_post(CFG, posts, now)
        self.assertEqual(slot, "afternoon")

        posts.append({"date": "2026-12-03", "slot": "afternoon", "script_id": "obj-002-battery-one-percent", "uploaded_at": now.isoformat()})
        slot_after, _ = pipeline_main.plan_post(CFG, posts, now + timedelta(hours=5))
        self.assertIsNone(slot_after)

    def test_weekly_compilation_16x9_stereo_and_privacy_filter(self):
        now = datetime(2026, 12, 7, 20, 15, tzinfo=timezone.utc)
        posts = [
            {"script_id": "obj-001-fridge-pizza", "uploaded_at": (now - timedelta(days=20)).isoformat()},
            {"script_id": "obj-002-battery-one-percent", "uploaded_at": (now - timedelta(days=2)).isoformat(), "privacy": "private"},
            {"script_id": "obj-003-gym-dumbbell", "uploaded_at": (now - timedelta(days=1)).isoformat()},
            {"script_id": "obj-004-missing-sock", "uploaded_at": (now - timedelta(hours=6)).isoformat()},
        ]
        selected = compile_week.weekly_posts(posts, now, days=7)
        self.assertEqual([p["script_id"] for p in selected], ["obj-003-gym-dumbbell", "obj-004-missing-sock"])

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            a = tmp_dir / "a.mp4"
            b = tmp_dir / "b.mp4"
            for dst in (a, b):
                run([
                    "ffmpeg", "-y", "-v", "error",
                    "-f", "lavfi", "-i", "testsrc2=s=720x1280:d=1.2:r=30",
                    "-f", "lavfi", "-i", "sine=f=440:r=48000:d=1.2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-ac", "2", str(dst),
                ])
            out_mp4 = tmp_dir / "weekly.mp4"
            with mock.patch("src.compile_week.pipeline_main.produce", side_effect=[a, b]):
                vid, title, desc = compile_week.build_compilation(selected, CFG, out_mp4, tmp_dir / "work", now)
            self.assertTrue(vid.is_file())
            self.assertNotIn("#Shorts", title)
            self.assertIn("Chapters:", desc)
            self.assertGreater(media_duration(vid), 3.0)

    def test_ci_check_due_respects_daily_cap_and_dry_run(self):
        from scripts import check_due

        now = datetime(2026, 12, 6, 17, 42, tzinfo=timezone.utc)
        done_state = {
            "campaign_start": "2026-12-06",
            "posts": [{"date": "2026-12-06", "slot": "afternoon", "script_id": "x", "uploaded_at": now.isoformat()}],
        }
        empty_state = {"campaign_start": "2026-12-06", "posts": []}

        class FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        with mock.patch.object(check_due, "datetime", FixedDateTime), \
             mock.patch.object(check_due, "load_json", side_effect=[CFG, done_state]), \
             mock.patch.dict("os.environ", {"DRY_RUN": "0", "FORCE": "0", "FORCE_SCRIPT_ID": ""}, clear=False):
            self.assertFalse(check_due.check_due())

        with mock.patch.object(check_due, "datetime", FixedDateTime), \
             mock.patch.object(check_due, "load_json", side_effect=[CFG, empty_state]), \
             mock.patch.dict("os.environ", {"DRY_RUN": "0", "FORCE": "0", "FORCE_SCRIPT_ID": ""}, clear=False):
            self.assertTrue(check_due.check_due())

        with mock.patch.dict("os.environ", {"DRY_RUN": "1"}, clear=False):
            self.assertTrue(check_due.check_due())
