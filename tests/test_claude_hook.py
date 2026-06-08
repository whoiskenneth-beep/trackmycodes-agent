"""Tests for the Claude Code hook bridge.

The hook turns Claude Code lifecycle events into TrackMyCodes "waiting" markers
so genuine approval/confirmation prompts (and idle "waiting for input") show up
as waiting time, and clear the moment Claude resumes.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from trackmycodes.claude_hook import reason_for_hook, run_claude_hook  # noqa: E402
from trackmycodes.db import Store  # noqa: E402
from trackmycodes.waiting_watcher import detect_waiting_activities  # noqa: E402


class _FakeSink:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.closed = False

    def emit(self, payload: dict) -> None:
        self.events.append(payload)

    def close(self) -> None:
        self.closed = True


class ReasonForHookTests(unittest.TestCase):
    def test_permission_notification_is_approval(self) -> None:
        self.assertEqual(
            reason_for_hook("Notification", "Claude needs your permission to use Bash"),
            "approval_prompt",
        )

    def test_confirm_notification_is_approval(self) -> None:
        self.assertEqual(
            reason_for_hook("Notification", "Please confirm before continuing"),
            "approval_prompt",
        )

    def test_idle_notification_is_waiting_for_user(self) -> None:
        self.assertEqual(
            reason_for_hook("Notification", "Claude is waiting for your input"),
            "waiting_for_user",
        )

    def test_resume_events_map_to_resumed(self) -> None:
        for event in ("UserPromptSubmit", "PostToolUse", "Stop", "SessionEnd"):
            self.assertEqual(reason_for_hook(event, ""), "resumed", event)

    def test_unrelated_events_record_nothing(self) -> None:
        for event in ("SessionStart", "PreCompact", "", "Bogus"):
            self.assertIsNone(reason_for_hook(event, ""), event)


class RunClaudeHookTests(unittest.TestCase):
    def test_emits_approval_marker_without_session_id(self) -> None:
        sink = _FakeSink()
        payload = json.dumps(
            {
                "hook_event_name": "Notification",
                "message": "Claude needs your permission to use Bash",
                "cwd": "/tmp/project",
            }
        )

        rc = run_claude_hook(payload, sink_factory=lambda: sink)

        self.assertEqual(rc, 0)
        self.assertTrue(sink.closed)
        self.assertEqual(len(sink.events), 1)
        event = sink.events[0]
        self.assertEqual(event["type"], "heartbeat")
        self.assertEqual(event["source"], "hook")
        self.assertEqual(event["agent"], "claude")
        self.assertIsNone(event.get("session_id"))
        self.assertEqual(event["project_path"], "/tmp/project")
        self.assertEqual(event["metadata"]["reason"], "approval_prompt")

    def test_emits_resume_marker(self) -> None:
        sink = _FakeSink()
        rc = run_claude_hook(
            json.dumps({"hook_event_name": "PostToolUse"}),
            sink_factory=lambda: sink,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(sink.events[0]["metadata"]["reason"], "resumed")

    def test_irrelevant_event_emits_nothing(self) -> None:
        sink = _FakeSink()
        rc = run_claude_hook(
            json.dumps({"hook_event_name": "SessionStart"}),
            sink_factory=lambda: sink,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(sink.events, [])

    def test_invalid_json_is_safe(self) -> None:
        sink = _FakeSink()
        rc = run_claude_hook("not json at all", sink_factory=lambda: sink)
        self.assertEqual(rc, 0)
        self.assertEqual(sink.events, [])


class HookEndToEndTests(unittest.TestCase):
    """The marker the hook writes must make the waiting watcher report waiting,
    and a later resume marker must clear it."""

    def _emit_to_store(self, store: Store, payload: str) -> None:
        class _StoreSink:
            def emit(self, event: dict) -> None:
                store.record_event(event)

            def close(self) -> None:
                pass

        run_claude_hook(payload, sink_factory=_StoreSink)

    def _detect(self, store: Store) -> list:
        with patch(
            "trackmycodes.waiting_watcher._running_agents", return_value={"claude"}
        ), patch(
            "trackmycodes.waiting_watcher.frontmost_agent_target", return_value=None
        ), patch(
            "trackmycodes.waiting_watcher.hid_idle_seconds", return_value=1.0
        ), patch(
            "trackmycodes.waiting_watcher.agent_process_cpu", return_value=2.0
        ):
            return detect_waiting_activities(
                store=store,
                idle_threshold_seconds=8.0,
                busy_cpu_threshold=30.0,
                waiting_window_seconds=600.0,
            )

    def test_approval_marker_makes_claude_wait_then_resume_clears(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")

            self._emit_to_store(
                store,
                json.dumps(
                    {
                        "hook_event_name": "Notification",
                        "message": "Claude needs your permission to use Bash",
                    }
                ),
            )
            waiting = self._detect(store)
            self.assertEqual({a.agent for a in waiting}, {"claude"})
            self.assertEqual(waiting[0].last_work_reason, "approval_prompt")

            # User approves -> tool runs -> PostToolUse fires -> waiting clears.
            self._emit_to_store(
                store, json.dumps({"hook_event_name": "PostToolUse"})
            )
            self.assertEqual(self._detect(store), [])

            store.close()


if __name__ == "__main__":
    unittest.main()
