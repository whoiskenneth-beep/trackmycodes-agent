from __future__ import annotations

import tempfile
import sys
import unittest
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from trackmycodes.activity import ACTIVE_GRACE_SECONDS, isoformat_utc
from trackmycodes.cli import resolve_command, track_command
from trackmycodes.license import license_status, save_license
from trackmycodes.server import _history_payload
from trackmycodes.services import build_plist, prepare_python_helper
from trackmycodes import updates as updates_module
from trackmycodes.updates import check_for_updates, compare_versions
from trackmycodes.db import Store
from trackmycodes.input_watcher import FrontmostAgentTarget, detect_input_activity
from trackmycodes.process_watcher import ProcessSample, classify_agent_process, detect_agent_activity
from trackmycodes.waiting_watcher import detect_waiting_activity


class StoreTests(unittest.TestCase):
    def test_resolve_codex_from_app_bundle_when_not_on_path(self) -> None:
        with patch("trackmycodes.cli.shutil.which", return_value=None):
            resolved = resolve_command(["codex", "--help"])
        self.assertTrue(resolved[0].endswith("/codex"))
        self.assertEqual(resolved[1:], ["--help"])

    def test_active_intervals_merge_until_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "track.sqlite"
            store = Store(db_path)
            now = (datetime.now(timezone.utc) - timedelta(minutes=10)).replace(microsecond=0)
            session_id = "session-1"

            for event_type, offset in [
                ("session_started", 0),
                ("output_seen", 30),
                ("heartbeat", 131),
                ("session_ended", 132),
            ]:
                store.record_event(
                    {
                        "type": event_type,
                        "session_id": session_id,
                        "source": "cli",
                        "agent": "codex",
                        "project_path": "/tmp/project",
                        "timestamp": isoformat_utc(now + timedelta(seconds=offset)),
                        "metadata": {"exit_status": 0} if event_type == "session_ended" else {},
                    }
                )

            summary = store.summary_for_date(now.astimezone().date().isoformat())
            sessions = store.sessions_for_date(now.astimezone().date().isoformat())
            buckets = store.buckets()
            store.close()

            # session_started/session_ended are not "active" event types, so
            # only output_seen (offset 30) and heartbeat (offset 131) open
            # active windows. Their interval gap is 131 - (30 + grace); with the
            # current 60s grace that is 41s, under ACTIVE_TIMEOUT_SECONDS (90s),
            # so the two windows merge into one interval spanning offset 30 ..
            # 131 + grace.
            active_start, last_active = 30, 131
            expected_active = last_active + ACTIVE_GRACE_SECONDS - active_start
            self.assertEqual(summary["total_seconds"], expected_active)
            self.assertIn("inactive_seconds", summary)
            self.assertIn("is_tracking", summary)
            self.assertIn("now", summary)
            self.assertEqual(summary["interval_count"], 1)
            self.assertEqual(summary["by_agent"], [{"name": "codex", "seconds": expected_active}])
            self.assertEqual(summary["by_source"], [{"name": "cli", "seconds": expected_active}])
            self.assertEqual(summary["by_bucket"][0]["name"].split("_")[0], "agentwatch-cli")
            self.assertEqual(len(sessions["sessions"]), 1)
            self.assertEqual(sessions["sessions"][0]["active_seconds"], expected_active)
            self.assertEqual(len(buckets["buckets"]), 1)

    def test_overlapping_intervals_are_unioned_for_total(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "track.sqlite"
            store = Store(db_path)
            now = (datetime.now(timezone.utc) - timedelta(minutes=10)).replace(microsecond=0)

            for source, session_id in [("cli", "s1"), ("process", "s2")]:
                store.record_event(
                    {
                        "type": "heartbeat",
                        "session_id": session_id,
                        "source": source,
                        "agent": "codex",
                        "project_path": "/tmp/project",
                        "timestamp": isoformat_utc(now),
                    }
                )

            summary = store.summary_for_date(now.astimezone().date().isoformat())
            store.close()

            # Two same-time events in different sessions each open a
            # [now, now + grace] window; unioned they total one grace window.
            self.assertEqual(summary["total_seconds"], ACTIVE_GRACE_SECONDS)
            self.assertGreaterEqual(summary["inactive_seconds"], 0)
            self.assertEqual(summary["by_agent"], [{"name": "codex", "seconds": ACTIVE_GRACE_SECONDS}])
            self.assertEqual(len(summary["by_source"]), 2)

    def test_sessions_can_be_paginated(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "track.sqlite"
            store = Store(db_path)
            now = (datetime.now(timezone.utc) - timedelta(minutes=10)).replace(microsecond=0)

            for index in range(3):
                store.record_event(
                    {
                        "type": "heartbeat",
                        "session_id": f"session-{index}",
                        "source": "input",
                        "agent": "codex",
                        "timestamp": isoformat_utc(now + timedelta(seconds=index)),
                    }
                )

            first_page = store.sessions_for_date(
                now.astimezone().date().isoformat(),
                limit=2,
                offset=0,
            )
            second_page = store.sessions_for_date(
                now.astimezone().date().isoformat(),
                limit=2,
                offset=2,
            )
            store.close()

            self.assertEqual(first_page["total_count"], 3)
            self.assertEqual(first_page["limit"], 2)
            self.assertEqual(first_page["offset"], 0)
            self.assertEqual([session["id"] for session in first_page["sessions"]], ["session-2", "session-1"])
            self.assertEqual([session["id"] for session in second_page["sessions"]], ["session-0"])

    def test_history_includes_zero_days_and_unioned_totals(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "track.sqlite"
            store = Store(db_path)
            local_tz = datetime.now().astimezone().tzinfo
            end_day = datetime.now().astimezone().date() - timedelta(days=1)
            middle_day = end_day - timedelta(days=1)
            start_day = end_day - timedelta(days=2)

            start_time = datetime.combine(start_day, time(10, 0), tzinfo=local_tz)
            for source, session_id in [("cli", "overlap-cli"), ("process", "overlap-process")]:
                store.record_event(
                    {
                        "type": "heartbeat",
                        "session_id": session_id,
                        "source": source,
                        "agent": "codex",
                        "timestamp": isoformat_utc(start_time),
                    }
                )

            middle_time = datetime.combine(middle_day, time(11, 0), tzinfo=local_tz)
            store.record_event(
                {
                    "type": "heartbeat",
                    "session_id": "middle-session",
                    "source": "input",
                    "agent": "claude",
                    "timestamp": isoformat_utc(middle_time),
                }
            )

            history = store.history_for_range(start_day.isoformat(), end_day.isoformat())
            store.close()

            self.assertEqual(history["start_date"], start_day.isoformat())
            self.assertEqual(history["end_date"], end_day.isoformat())
            self.assertEqual(history["day_count"], 3)
            # start_day (two overlapping sessions) and middle_day (one session)
            # each union to a single grace window.
            self.assertEqual(history["total_seconds"], ACTIVE_GRACE_SECONDS * 2)
            self.assertEqual([day["date"] for day in history["days"]], [
                end_day.isoformat(),
                middle_day.isoformat(),
                start_day.isoformat(),
            ])
            self.assertEqual(history["days"][0]["total_seconds"], 0)
            self.assertEqual(history["days"][0]["session_count"], 0)
            self.assertEqual(history["days"][1]["total_seconds"], ACTIVE_GRACE_SECONDS)
            self.assertEqual(history["days"][1]["session_count"], 1)
            self.assertEqual(history["days"][2]["total_seconds"], ACTIVE_GRACE_SECONDS)
            self.assertEqual(history["days"][2]["session_count"], 2)
            self.assertEqual(history["days"][2]["interval_count"], 2)

    def test_history_clips_ranges_that_span_midnight(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "track.sqlite"
            store = Store(db_path)
            local_tz = datetime.now().astimezone().tzinfo
            start_day = datetime.now().astimezone().date() - timedelta(days=3)
            end_day = start_day + timedelta(days=1)
            event_time = datetime.combine(start_day, time(23, 59, 30), tzinfo=local_tz)

            store.record_event(
                {
                    "type": "heartbeat",
                    "session_id": "midnight-session",
                    "source": "cli",
                    "agent": "codex",
                    "timestamp": isoformat_utc(event_time),
                    "metadata": {"active_grace_seconds": 90},
                }
            )

            history = store.history_for_range(start_day.isoformat(), end_day.isoformat())
            store.close()

            self.assertEqual(history["days"][0]["date"], end_day.isoformat())
            self.assertEqual(history["days"][0]["total_seconds"], 60)
            self.assertEqual(history["days"][1]["date"], start_day.isoformat())
            self.assertEqual(history["days"][1]["total_seconds"], 30)

    def test_history_rejects_invalid_ranges(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "track.sqlite"
            store = Store(db_path)

            with self.assertRaises(ValueError):
                store.history_for_range("not-a-date", "2026-01-01")
            with self.assertRaises(ValueError):
                store.history_for_range("2026-01-02", "2026-01-01")
            with self.assertRaises(ValueError):
                store.history_for_range("2025-01-01", "2026-01-02")

            store.close()

    def test_current_streak_counts_consecutive_active_days(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            now_local = datetime.now().astimezone()
            local_tz = now_local.tzinfo
            today = now_local.date()

            # Today: 1 minute ago (guaranteed in the past, so it counts today).
            store.record_event(
                {
                    "type": "heartbeat",
                    "session_id": "today",
                    "source": "cli",
                    "agent": "codex",
                    "timestamp": isoformat_utc(now_local - timedelta(minutes=1)),
                }
            )
            # Yesterday and the day before at 10:00 local.
            for offset in (1, 2):
                day = today - timedelta(days=offset)
                store.record_event(
                    {
                        "type": "heartbeat",
                        "session_id": f"day-{offset}",
                        "source": "cli",
                        "agent": "codex",
                        "timestamp": isoformat_utc(
                            datetime.combine(day, time(10, 0), tzinfo=local_tz)
                        ),
                    }
                )

            streak = store.current_streak()
            summary = store.summary_for_date(today.isoformat())
            store.close()

            self.assertEqual(streak, 3)
            self.assertEqual(summary["day_streak"], 3)

    def test_current_streak_grants_grace_when_today_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            local_tz = datetime.now().astimezone().tzinfo
            today = datetime.now().astimezone().date()

            # No activity today; yesterday and the day before are active.
            for offset in (1, 2):
                day = today - timedelta(days=offset)
                store.record_event(
                    {
                        "type": "heartbeat",
                        "session_id": f"day-{offset}",
                        "source": "cli",
                        "agent": "codex",
                        "timestamp": isoformat_utc(
                            datetime.combine(day, time(10, 0), tzinfo=local_tz)
                        ),
                    }
                )

            streak = store.current_streak()
            store.close()

            # Today isn't over, so the streak counts back from yesterday: 2.
            self.assertEqual(streak, 2)

    def test_current_streak_is_zero_with_no_activity(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            streak = store.current_streak()
            store.close()
            self.assertEqual(streak, 0)

    def test_current_streak_breaks_when_yesterday_is_also_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            local_tz = datetime.now().astimezone().tzinfo
            today = datetime.now().astimezone().date()
            # Active only on day-2 and day-3 (today and yesterday empty).
            for offset in (2, 3):
                day = today - timedelta(days=offset)
                store.record_event(
                    {
                        "type": "heartbeat",
                        "session_id": f"day-{offset}",
                        "source": "cli",
                        "agent": "codex",
                        "timestamp": isoformat_utc(
                            datetime.combine(day, time(10, 0), tzinfo=local_tz)
                        ),
                    }
                )
            streak = store.current_streak()
            store.close()
            self.assertEqual(streak, 0)

    def test_summary_day_streak_is_zero_for_historical_dates(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            local_tz = datetime.now().astimezone().tzinfo
            today = datetime.now().astimezone().date()
            # Active today and yesterday (so the live streak would be >= 1).
            for offset in (0, 1):
                day = today - timedelta(days=offset)
                when = (
                    datetime.now(timezone.utc) - timedelta(minutes=1)
                    if offset == 0
                    else datetime.combine(day, time(10, 0), tzinfo=local_tz)
                )
                store.record_event(
                    {
                        "type": "heartbeat",
                        "session_id": f"day-{offset}",
                        "source": "cli",
                        "agent": "codex",
                        "timestamp": isoformat_utc(when),
                    }
                )
            yesterday = (today - timedelta(days=1)).isoformat()
            historical = store.summary_for_date(yesterday)
            store.close()
            # Historical summaries report the streak as of the shown day so
            # past-day share cards can show the run that was active then.
            self.assertFalse(historical["is_today"])
            self.assertEqual(historical["day_streak"], 1)

    def test_history_api_payload_rejects_bad_range_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "track.sqlite"
            store = Store(db_path)

            try:
                for params in [
                    {"start": ["not-a-date"], "end": ["2026-01-01"]},
                    {"start": ["2026-01-02"], "end": ["2026-01-01"]},
                    {"start": ["2025-01-01"], "end": ["2026-01-02"]},
                ]:
                    with self.assertRaises(ValueError):
                        _history_payload(store, params)
            finally:
                store.close()

    def test_summary_reports_input_timeout_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "track.sqlite"
            store = Store(db_path)
            now = datetime.now(timezone.utc).replace(microsecond=0)
            store.record_event(
                {
                    "type": "heartbeat",
                    "session_id": "input-codex-1",
                    "source": "input",
                    "agent": "codex",
                    "timestamp": isoformat_utc(now),
                    "metadata": {
                        "app_name": "Codex",
                        "reason": "recent_user_input",
                        "input_timeout_seconds": 10,
                    },
                }
            )
            store.record_event(
                {
                    "type": "heartbeat",
                    "session_id": "input-claude-1",
                    "source": "input",
                    "agent": "claude",
                    "timestamp": isoformat_utc(now - timedelta(seconds=3)),
                    "metadata": {
                        "app_name": "Terminal",
                        "reason": "recent_user_input",
                        "input_timeout_seconds": 10,
                    },
                }
            )

            summary = store.summary_for_date(now.astimezone().date().isoformat())
            store.close()

            self.assertIsNotNone(summary["input_status"])
            self.assertEqual(summary["input_status"]["agent"], "codex")
            self.assertEqual(summary["input_status"]["timeout_seconds"], 10)
            self.assertIn("remaining_seconds", summary["input_status"])
            self.assertEqual(set(summary["input_statuses"]), {"codex", "claude"})
            self.assertEqual(summary["input_statuses"]["claude"]["app_name"], "Terminal")
            agent_statuses = {status["name"]: status for status in summary["agent_statuses"]}
            self.assertIn("codex", agent_statuses)
            self.assertIn("claude", agent_statuses)
            self.assertEqual(agent_statuses["codex"]["input_status"]["agent"], "codex")
            self.assertEqual(agent_statuses["claude"]["input_status"]["agent"], "claude")

    def test_event_can_extend_active_grace_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "track.sqlite"
            store = Store(db_path)
            now = (datetime.now(timezone.utc) - timedelta(seconds=8)).replace(microsecond=0)
            store.record_event(
                {
                    "type": "heartbeat",
                    "session_id": "process-codex-ui",
                    "source": "process",
                    "agent": "codex",
                    "timestamp": isoformat_utc(now),
                    "metadata": {
                        "reason": "codex_ui_busy",
                        "active_grace_seconds": 15,
                    },
                }
            )

            summary = store.summary_for_date(now.astimezone().date().isoformat())
            store.close()

            self.assertTrue(summary["is_tracking"])
            self.assertEqual(summary["active_sources"], ["process"])

    def test_status_tracking_includes_desktop_agents(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "track.sqlite"
            store = Store(db_path)
            now = (datetime.now(timezone.utc) - timedelta(seconds=2)).replace(microsecond=0)
            for agent in ("cursor", "antigravity"):
                store.record_event(
                    {
                        "type": "heartbeat",
                        "session_id": f"process-{agent}-1",
                        "source": "process",
                        "agent": agent,
                        "timestamp": isoformat_utc(now),
                    }
                )

            summary = store.summary_for_date(now.astimezone().date().isoformat())
            store.close()

            self.assertTrue(summary["is_tracking"])
            self.assertTrue(summary["status_is_tracking"])
            self.assertEqual(summary["status_active_agents"], ["antigravity", "cursor"])
            self.assertGreater(summary["status_total_seconds"], 0)

    def test_export_and_delete_activity_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "track.sqlite"
            store = Store(db_path)
            now = datetime.now(timezone.utc).replace(microsecond=0)
            store.record_event(
                {
                    "type": "heartbeat",
                    "session_id": "session-1",
                    "source": "cli",
                    "agent": "codex",
                    "timestamp": isoformat_utc(now),
                }
            )

            exported = store.export_data()
            deleted = store.delete_activity_data()
            summary = store.summary_for_date(now.astimezone().date().isoformat())
            store.close()

            self.assertEqual(len(exported["events"]), 1)
            self.assertEqual(deleted["deleted"]["events"], 1)
            self.assertEqual(summary["total_seconds"], 0)

    def test_launch_agent_plist_is_user_specific(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            settings = {
                "db_path": str(Path(tmpdir) / "trackmycodes.sqlite"),
                "log_dir": str(Path(tmpdir) / "logs"),
            }
            plist = build_plist("agent", binary_path="/usr/local/bin/agentwatch", settings=settings)

            self.assertEqual(plist["Label"], "com.trackmycodes.agent")
            self.assertEqual(plist["ProgramArguments"][0], "/usr/local/bin/agentwatch")
            self.assertIn("run-services", plist["ProgramArguments"])
            self.assertIn(str(Path(tmpdir) / "trackmycodes.sqlite"), plist["ProgramArguments"])
            self.assertNotIn(str(Path.home() / "Library/Python"), str(plist))

    def test_python_helper_is_named_trackmycodes_agent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            helper = Path(prepare_python_helper(tmpdir))

            self.assertEqual(helper.name, "TrackMyCodes Agent")
            self.assertTrue(helper.exists())
            self.assertTrue(helper.stat().st_mode & 0o111)
            self.assertIn("python3 -B -m trackmycodes", helper.read_text(encoding="utf-8"))

    def test_license_status_handles_offline_grace_for_active_license(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            license_path = Path(tmpdir) / "license.json"
            now = datetime.now(timezone.utc).replace(microsecond=0)
            save_license(
                {
                    "status": "active",
                    "license_key": "tmc_test_123456789",
                    "last_checked_at": isoformat_utc(now - timedelta(days=13)),
                },
                license_path,
            )
            self.assertTrue(license_status(license_path, now=now).entitled)

            save_license(
                {
                    "status": "active",
                    "license_key": "tmc_test_123456789",
                    "last_checked_at": isoformat_utc(now - timedelta(days=15)),
                },
                license_path,
            )
            self.assertFalse(license_status(license_path, now=now).entitled)

    def test_update_version_comparison_and_missing_manifest(self) -> None:
        self.assertEqual(compare_versions("0.2.0", "0.1.9"), 1)
        self.assertEqual(compare_versions("1.0.0", "1.0"), 0)
        # With no manifest URL configured (and no baked-in default), the check
        # is a no-op: nothing fetched, no update reported.
        with patch.object(updates_module, "DEFAULT_RELEASE_MANIFEST_URL", ""):
            result = check_for_updates("", current_version="0.1.0")
        self.assertFalse(result.update_available)
        self.assertFalse(result.checked)

    def test_cli_wrapper_records_output_without_running_server(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "track.sqlite"
            status = track_command(
                command=[
                    sys.executable,
                    "-c",
                    "import time; print('agent output', flush=True); time.sleep(1)",
                ],
                agent="fake-agent",
                project_path=tmpdir,
                api="http://127.0.0.1:9/events",
                db_path=str(db_path),
                heartbeat_seconds=0.1,
            )

            store = Store(db_path)
            summary = store.summary_for_date()
            sessions = store.sessions_for_date()
            store.close()

            self.assertEqual(status, 0)
            self.assertGreaterEqual(summary["total_seconds"], 1)
            self.assertEqual(summary["by_agent"][0]["name"], "fake-agent")
            self.assertNotIn(
                "fake-agent",
                {status["name"] for status in summary["agent_statuses"]},
            )
            self.assertEqual(len(sessions["sessions"]), 1)

    def test_process_classification(self) -> None:
        self.assertEqual(
            classify_agent_process("/Applications/Codex.app/Contents/Resources/codex app-server --listen stdio://"),
            "codex",
        )
        self.assertIsNone(classify_agent_process("/Applications/Codex.app/Contents/MacOS/Codex"))
        self.assertIsNone(
            classify_agent_process(
                "/Applications/Codex.app/Contents/Frameworks/Codex Helper.app/Contents/MacOS/Codex Helper --type=gpu-process"
            )
        )
        self.assertIsNone(
            classify_agent_process(
                "/Applications/Codex.app/Contents/Resources/codex app-server --analytics-default-enabled"
            )
        )
        self.assertEqual(
            classify_agent_process(
                "/Users/me/.vscode/extensions/openai.chatgpt-26.519.32039-darwin-arm64/bin/macos-aarch64/codex app-server --analytics-default-enabled"
            ),
            "codex",
        )
        self.assertEqual(classify_agent_process("/usr/local/bin/claude"), "claude")
        self.assertEqual(
            classify_agent_process(
                "/opt/homebrew/bin/node /opt/homebrew/lib/node_modules/@anthropic-ai/claude-code/cli.js"
            ),
            "claude",
        )
        self.assertIsNone(classify_agent_process("/Applications/Claude.app/Contents/MacOS/Claude"))
        self.assertEqual(classify_agent_process("/Applications/Cursor.app/Contents/MacOS/Cursor"), "cursor")
        self.assertIsNone(
            classify_agent_process("/Applications/Antigravity.app/Contents/MacOS/Antigravity"),
        )
        self.assertIsNone(
            classify_agent_process(
                "/Applications/Antigravity.app/Contents/Frameworks/Antigravity Helper (Renderer).app/Contents/MacOS/Antigravity Helper (Renderer) --type=renderer"
            )
        )
        self.assertEqual(
            classify_agent_process(
                "/Applications/Antigravity.app/Contents/Resources/bin/language_server --standalone --override_ide_name antigravity"
            ),
            "antigravity",
        )
        self.assertIsNone(
            classify_agent_process("python3 /Users/me/bin/agentwatch track -- codex")
        )

    def test_codex_busy_ui_process_counts_as_agent_activity(self) -> None:
        samples = [
            ProcessSample(
                pid=10,
                ppid=1,
                cpu=41.0,
                stat="R",
                command="/Applications/Codex.app/Contents/Frameworks/Codex Helper (Renderer).app/Contents/MacOS/Codex Helper (Renderer) --type=renderer",
            )
        ]
        with patch("trackmycodes.process_watcher.list_processes", return_value=samples):
            activities = detect_agent_activity(codex_ui_cpu_threshold=30.0)

        self.assertEqual(len(activities), 1)
        self.assertEqual(activities[0].agent, "codex")
        self.assertEqual(activities[0].reason, "codex_ui_busy")

    def test_codex_busy_ui_counts_even_when_worker_process_is_idle(self) -> None:
        samples = [
            ProcessSample(
                pid=10,
                ppid=1,
                cpu=0.0,
                stat="S",
                command="/Applications/Codex.app/Contents/Resources/codex app-server --listen stdio://",
            ),
            ProcessSample(
                pid=11,
                ppid=1,
                cpu=41.0,
                stat="R",
                command="/Applications/Codex.app/Contents/Frameworks/Codex Helper (Renderer).app/Contents/MacOS/Codex Helper (Renderer) --type=renderer",
            ),
        ]
        with patch("trackmycodes.process_watcher.list_processes", return_value=samples):
            activities = detect_agent_activity(codex_ui_cpu_threshold=30.0)

        self.assertEqual(len(activities), 1)
        self.assertEqual(activities[0].active_pids, [11])
        self.assertEqual(activities[0].reason, "codex_ui_busy")

    def test_low_codex_ui_process_does_not_count_as_agent_activity(self) -> None:
        samples = [
            ProcessSample(
                pid=10,
                ppid=1,
                cpu=12.0,
                stat="S",
                command="/Applications/Codex.app/Contents/Frameworks/Codex Helper (Renderer).app/Contents/MacOS/Codex Helper (Renderer) --type=renderer",
            )
        ]
        with patch("trackmycodes.process_watcher.list_processes", return_value=samples):
            activities = detect_agent_activity(codex_ui_cpu_threshold=30.0)

        self.assertEqual(activities, [])

    def test_low_cpu_claude_process_does_not_count_as_agent_activity(self) -> None:
        samples = [
            ProcessSample(
                pid=20,
                ppid=10,
                cpu=1.1,
                stat="S",
                command="/opt/homebrew/bin/node /opt/homebrew/lib/node_modules/@anthropic-ai/claude-code/cli.js",
            )
        ]
        with patch("trackmycodes.process_watcher.list_processes", return_value=samples):
            activities = detect_agent_activity()

        self.assertEqual(activities, [])

    def test_input_activity_counts_recent_codex_input(self) -> None:
        last_input: dict[str, float] = {}
        with patch("trackmycodes.input_watcher.frontmost_app_name", return_value="Codex"), patch(
            "trackmycodes.input_watcher.hid_idle_seconds", return_value=0.4
        ), patch("trackmycodes.input_watcher.app_process_cpu", return_value=0.0):
            activity = detect_input_activity(
                idle_threshold_seconds=4.0,
                last_input_at_by_agent=last_input,
            )

        self.assertIsNotNone(activity)
        self.assertEqual(activity.agent, "codex")
        self.assertEqual(activity.reason, "recent_user_input")
        self.assertIn("codex", last_input)

    def test_input_activity_counts_recent_claude_code_input_in_terminal(self) -> None:
        last_input: dict[str, float] = {}
        samples = [
            ProcessSample(
                pid=20,
                ppid=10,
                cpu=0.0,
                stat="S",
                command="/opt/homebrew/bin/node /opt/homebrew/lib/node_modules/@anthropic-ai/claude-code/cli.js",
            )
        ]
        with patch("trackmycodes.input_watcher.frontmost_app_name", return_value="Terminal"), patch(
            "trackmycodes.input_watcher.frontmost_app_pid", return_value=10
        ), patch("trackmycodes.input_watcher.list_processes", return_value=samples), patch(
            "trackmycodes.input_watcher.hid_idle_seconds", return_value=0.4
        ):
            activity = detect_input_activity(
                idle_threshold_seconds=4.0,
                last_input_at_by_agent=last_input,
            )

        self.assertIsNotNone(activity)
        self.assertEqual(activity.agent, "claude")
        self.assertEqual(activity.app_name, "Terminal")
        self.assertIn("claude", last_input)

    def test_input_activity_ignores_agent_outside_frontmost_terminal(self) -> None:
        # A claude process exists but lives under a different process tree (e.g.
        # a backgrounded desktop app), not the focused terminal. Typing in the
        # terminal must not be attributed to that agent.
        samples = [
            ProcessSample(
                pid=20,
                ppid=999,
                cpu=0.0,
                stat="S",
                command="/opt/homebrew/bin/node /opt/homebrew/lib/node_modules/@anthropic-ai/claude-code/cli.js",
            )
        ]
        with patch("trackmycodes.input_watcher.frontmost_app_name", return_value="Terminal"), patch(
            "trackmycodes.input_watcher.frontmost_app_pid", return_value=10
        ), patch("trackmycodes.input_watcher.list_processes", return_value=samples), patch(
            "trackmycodes.input_watcher.hid_idle_seconds", return_value=0.4
        ):
            activity = detect_input_activity(
                idle_threshold_seconds=4.0,
                last_input_at_by_agent={},
            )

        self.assertIsNone(activity)

    def test_input_activity_counts_codex_inside_vscode(self) -> None:
        last_input: dict[str, float] = {}
        samples = [
            ProcessSample(
                pid=100,
                ppid=1,
                cpu=0.0,
                stat="S",
                command="/Applications/Visual Studio Code.app/Contents/MacOS/Electron",
            ),
            ProcessSample(
                pid=101,
                ppid=100,
                cpu=0.0,
                stat="S",
                command="/bin/zsh",
            ),
            ProcessSample(
                pid=102,
                ppid=101,
                cpu=0.0,
                stat="S",
                command="/usr/local/bin/codex",
            ),
        ]
        with patch(
            "trackmycodes.input_watcher.frontmost_app_name",
            return_value="Visual Studio Code",
        ), patch("trackmycodes.input_watcher.frontmost_app_pid", return_value=100), patch(
            "trackmycodes.input_watcher.list_processes",
            return_value=samples,
        ), patch(
            "trackmycodes.input_watcher.hid_idle_seconds",
            return_value=0.4,
        ):
            activity = detect_input_activity(
                idle_threshold_seconds=4.0,
                last_input_at_by_agent=last_input,
            )

        self.assertIsNotNone(activity)
        self.assertEqual(activity.agent, "codex")
        self.assertEqual(activity.app_name, "Visual Studio Code")
        self.assertIn("codex", last_input)

    def test_input_activity_counts_codex_extension_inside_code(self) -> None:
        samples = [
            ProcessSample(
                pid=100,
                ppid=1,
                cpu=0.0,
                stat="S",
                command="/Applications/Visual Studio Code.app/Contents/MacOS/Code",
            ),
            ProcessSample(
                pid=101,
                ppid=100,
                cpu=0.0,
                stat="S",
                command="/Applications/Visual Studio Code.app/Contents/Frameworks/Code Helper (Plugin).app/Contents/MacOS/Code Helper (Plugin)",
            ),
            ProcessSample(
                pid=102,
                ppid=101,
                cpu=0.0,
                stat="S",
                command="/Users/me/.vscode/extensions/openai.chatgpt-26.519.32039-darwin-arm64/bin/macos-aarch64/codex app-server --analytics-default-enabled",
            ),
        ]
        with patch("trackmycodes.input_watcher.frontmost_app_name", return_value="Code"), patch(
            "trackmycodes.input_watcher.frontmost_app_pid",
            return_value=100,
        ), patch("trackmycodes.input_watcher.list_processes", return_value=samples), patch(
            "trackmycodes.input_watcher.hid_idle_seconds",
            return_value=0.4,
        ):
            activity = detect_input_activity(
                idle_threshold_seconds=4.0,
                last_input_at_by_agent={},
            )

        self.assertIsNotNone(activity)
        self.assertEqual(activity.agent, "codex")
        self.assertEqual(activity.app_name, "Code")

    def test_input_activity_keeps_plain_vscode_as_vscode(self) -> None:
        last_input: dict[str, float] = {}
        with patch(
            "trackmycodes.input_watcher.frontmost_app_name",
            return_value="Visual Studio Code",
        ), patch("trackmycodes.input_watcher.frontmost_app_pid", return_value=100), patch(
            "trackmycodes.input_watcher.list_processes",
            return_value=[],
        ), patch(
            "trackmycodes.input_watcher.hid_idle_seconds",
            return_value=0.4,
        ), patch(
            "trackmycodes.input_watcher.app_process_cpu",
            return_value=0.0,
        ):
            activity = detect_input_activity(
                idle_threshold_seconds=4.0,
                last_input_at_by_agent=last_input,
            )

        self.assertIsNotNone(activity)
        self.assertEqual(activity.agent, "vscode")
        self.assertIn("vscode", last_input)

    def test_input_activity_does_not_count_open_idle_codex(self) -> None:
        with patch("trackmycodes.input_watcher.frontmost_app_name", return_value="Codex"), patch(
            "trackmycodes.input_watcher.hid_idle_seconds", return_value=120.0
        ), patch("trackmycodes.input_watcher.app_process_cpu", return_value=0.0):
            activity = detect_input_activity(
                idle_threshold_seconds=4.0,
                last_input_at_by_agent={},
            )

        self.assertIsNone(activity)

    def test_input_activity_stops_when_typing_goes_idle_even_if_ui_is_busy(self) -> None:
        last_input = {"codex": 1000.0}
        with patch("trackmycodes.input_watcher.time.monotonic", return_value=1100.0), patch(
            "trackmycodes.input_watcher.frontmost_app_name", return_value="Codex"
        ), patch("trackmycodes.input_watcher.hid_idle_seconds", return_value=30.0), patch(
            "trackmycodes.input_watcher.app_process_cpu", return_value=22.0
        ):
            activity = detect_input_activity(
                idle_threshold_seconds=4.0,
                last_input_at_by_agent=last_input,
            )

        self.assertIsNone(activity)

    def test_waiting_activity_counts_after_recent_waiting_marker(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            now = datetime.now(timezone.utc).replace(microsecond=0)
            store.record_event(
                {
                    "type": "heartbeat",
                    "session_id": "process-codex-1",
                    "source": "process",
                    "agent": "codex",
                    "timestamp": isoformat_utc(now - timedelta(seconds=30)),
                    "metadata": {"reason": "approval_prompt"},
                }
            )

            with patch(
                "trackmycodes.waiting_watcher.frontmost_agent_target",
                return_value=FrontmostAgentTarget(app_name="Codex", agent="codex"),
            ), patch(
                "trackmycodes.waiting_watcher.hid_idle_seconds", return_value=25.0
            ), patch("trackmycodes.waiting_watcher.app_process_cpu", return_value=2.0):
                activity = detect_waiting_activity(
                    store=store,
                    idle_threshold_seconds=8.0,
                    busy_cpu_threshold=30.0,
                    waiting_window_seconds=600.0,
                )

            store.close()

        self.assertIsNotNone(activity)
        self.assertEqual(activity.agent, "codex")
        self.assertEqual(activity.last_work_source, "process")

    def test_waiting_activity_does_not_count_bare_claude_process_work(self) -> None:
        """A bare Claude process heartbeat (cpu_or_running_state) is just the
        process being alive and idle on CPU — not an approval/confirmation
        prompt. The process watcher cannot tell those apart, so an idle Claude
        process alone must NOT be reported as waiting."""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            now = datetime.now(timezone.utc).replace(microsecond=0)
            store.record_event(
                {
                    "type": "heartbeat",
                    "session_id": "process-claude-1",
                    "source": "process",
                    "agent": "claude",
                    "timestamp": isoformat_utc(now - timedelta(seconds=30)),
                    "metadata": {"reason": "cpu_or_running_state"},
                }
            )

            with patch(
                "trackmycodes.waiting_watcher.frontmost_agent_target",
                return_value=FrontmostAgentTarget(app_name="Terminal", agent="claude"),
            ), patch(
                "trackmycodes.waiting_watcher.hid_idle_seconds", return_value=25.0
            ), patch("trackmycodes.waiting_watcher.app_process_cpu", return_value=2.0):
                activity = detect_waiting_activity(
                    store=store,
                    idle_threshold_seconds=8.0,
                    busy_cpu_threshold=30.0,
                    waiting_window_seconds=600.0,
                )

            store.close()

        self.assertIsNone(activity)

    def test_waiting_activity_does_not_count_generic_recent_process_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            now = datetime.now(timezone.utc).replace(microsecond=0)
            store.record_event(
                {
                    "type": "heartbeat",
                    "session_id": "process-codex-1",
                    "source": "process",
                    "agent": "codex",
                    "timestamp": isoformat_utc(now - timedelta(seconds=30)),
                    "metadata": {"reason": "codex_ui_busy"},
                }
            )

            with patch(
                "trackmycodes.waiting_watcher.frontmost_agent_target",
                return_value=FrontmostAgentTarget(app_name="Codex", agent="codex"),
            ), patch(
                "trackmycodes.waiting_watcher.hid_idle_seconds", return_value=25.0
            ), patch("trackmycodes.waiting_watcher.app_process_cpu", return_value=2.0):
                activity = detect_waiting_activity(
                    store=store,
                    idle_threshold_seconds=8.0,
                    busy_cpu_threshold=30.0,
                    waiting_window_seconds=600.0,
                )

            store.close()

        self.assertIsNone(activity)

    def test_waiting_activity_does_not_count_unsent_idle_input_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            now = datetime.now(timezone.utc).replace(microsecond=0)
            store.record_event(
                {
                    "type": "heartbeat",
                    "session_id": "input-codex-1",
                    "source": "input",
                    "agent": "codex",
                    "timestamp": isoformat_utc(now - timedelta(seconds=30)),
                    "metadata": {"reason": "recent_user_input"},
                }
            )

            with patch(
                "trackmycodes.waiting_watcher.frontmost_agent_target",
                return_value=FrontmostAgentTarget(app_name="Codex", agent="codex"),
            ), patch(
                "trackmycodes.waiting_watcher.hid_idle_seconds", return_value=25.0
            ), patch("trackmycodes.waiting_watcher.app_process_cpu", return_value=2.0):
                activity = detect_waiting_activity(
                    store=store,
                    idle_threshold_seconds=8.0,
                    busy_cpu_threshold=30.0,
                    waiting_window_seconds=600.0,
                )

            store.close()

        self.assertIsNone(activity)


    def test_fresh_install_is_inactive_not_a_local_trial(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            from trackmycodes.license import license_status, load_license

            license_path = Path(tmpdir) / "license.json"
            data = load_license(license_path)
            # No key -> no entitlement. There is no free trial: an unactivated
            # machine stays inactive until a paid license key is activated.
            self.assertEqual(data["status"], "inactive")
            self.assertNotIn("trial_ends_at", data)
            self.assertFalse(license_status(license_path).entitled)
            # load_license must NOT write a license file for an empty machine.
            self.assertFalse(license_path.exists())

    def test_lifetime_license_has_thirty_day_offline_grace(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            license_path = Path(tmpdir) / "license.json"
            now = datetime.now(timezone.utc).replace(microsecond=0)

            # Lifetime: still entitled 29 days offline.
            save_license(
                {
                    "status": "active",
                    "plan": "lifetime",
                    "license_key": "tmc_life_123",
                    "last_checked_at": isoformat_utc(now - timedelta(days=29)),
                },
                license_path,
            )
            self.assertTrue(license_status(license_path, now=now).entitled)

            # Lifetime: lapses after 31 days offline.
            save_license(
                {
                    "status": "active",
                    "plan": "lifetime",
                    "license_key": "tmc_life_123",
                    "last_checked_at": isoformat_utc(now - timedelta(days=31)),
                },
                license_path,
            )
            self.assertFalse(license_status(license_path, now=now).entitled)

            # Annual: still lapses at 15 days (unchanged).
            save_license(
                {
                    "status": "active",
                    "plan": "annual",
                    "license_key": "tmc_year_123",
                    "last_checked_at": isoformat_utc(now - timedelta(days=15)),
                },
                license_path,
            )
            self.assertFalse(license_status(license_path, now=now).entitled)


if __name__ == "__main__":
    unittest.main()
