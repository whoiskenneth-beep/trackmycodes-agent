"""Regression tests: a coding agent parked at a confirmation/approval prompt
must be reported as waiting even when its app window is NOT frontmost.

Background: when the user switches focus away from the agent's window (e.g. to
Chrome or a different agent), the old frontmost-gated detection stopped seeing
the waiting agent and flipped it to "Idle" — even though the agent is genuinely
still waiting on the user. ``detect_waiting_activities`` must scan all running
agents and report waiting independent of which window is frontmost.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from trackmycodes.activity import isoformat_utc  # noqa: E402
from trackmycodes.db import Store  # noqa: E402
from trackmycodes.input_watcher import FrontmostAgentTarget  # noqa: E402
from trackmycodes.waiting_watcher import detect_waiting_activities  # noqa: E402


def _seed_event(
    store: Store,
    agent: str,
    reason: str,
    *,
    source: str = "process",
    session_id: str | None = None,
    seconds_ago: float = 30.0,
) -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    store.record_event(
        {
            "type": "heartbeat",
            "session_id": session_id if session_id is not None else f"{source}-{agent}-1",
            "source": source,
            "agent": agent,
            "timestamp": isoformat_utc(now - timedelta(seconds=seconds_ago)),
            "metadata": {"reason": reason},
        }
    )


def _seed_precursor(store: Store, agent: str, reason: str, *, seconds_ago: float = 30.0) -> None:
    _seed_event(store, agent, reason, source="process", seconds_ago=seconds_ago)


class WaitingNotFrontmostTests(unittest.TestCase):
    def test_waiting_detected_when_agent_not_frontmost(self) -> None:
        """Core regression: Claude is waiting at a prompt while the user is on
        another window (frontmost app is NOT the agent). It must still count."""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            _seed_precursor(store, "claude", "waiting_for_approval")

            with patch(
                "trackmycodes.waiting_watcher._running_agents",
                return_value={"claude"},
            ), patch(
                # User is focused on Chrome, not the agent's window.
                "trackmycodes.waiting_watcher.frontmost_agent_target",
                return_value=None,
            ), patch(
                "trackmycodes.waiting_watcher.hid_idle_seconds", return_value=1.0
            ), patch(
                "trackmycodes.waiting_watcher.agent_process_cpu", return_value=2.0
            ):
                activities = detect_waiting_activities(
                    store=store,
                    idle_threshold_seconds=8.0,
                    busy_cpu_threshold=30.0,
                    waiting_window_seconds=600.0,
                )

            store.close()

        self.assertEqual(len(activities), 1)
        self.assertEqual(activities[0].agent, "claude")
        self.assertEqual(activities[0].last_work_source, "process")

    def test_waiting_detected_when_another_agent_is_frontmost(self) -> None:
        """Claude is waiting while the user actively works in Codex (Codex is
        frontmost). Claude must still be reported as waiting."""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            _seed_precursor(store, "claude", "waiting_for_approval")

            with patch(
                "trackmycodes.waiting_watcher._running_agents",
                return_value={"claude", "codex"},
            ), patch(
                "trackmycodes.waiting_watcher.frontmost_agent_target",
                return_value=FrontmostAgentTarget(app_name="Codex", agent="codex"),
            ), patch(
                "trackmycodes.waiting_watcher.hid_idle_seconds", return_value=1.0
            ), patch(
                "trackmycodes.waiting_watcher.agent_process_cpu", return_value=2.0
            ), patch(
                # Codex is busy/frontmost -> not waiting.
                "trackmycodes.waiting_watcher.app_process_cpu", return_value=80.0
            ):
                activities = detect_waiting_activities(
                    store=store,
                    idle_threshold_seconds=8.0,
                    busy_cpu_threshold=30.0,
                    waiting_window_seconds=600.0,
                )

            store.close()

        agents = {a.agent for a in activities}
        self.assertEqual(agents, {"claude"})

    def test_busy_agent_not_reported(self) -> None:
        """An agent whose process CPU is above the busy threshold is working,
        not waiting, and must NOT be reported."""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            _seed_precursor(store, "claude", "waiting_for_approval")

            with patch(
                "trackmycodes.waiting_watcher._running_agents",
                return_value={"claude"},
            ), patch(
                "trackmycodes.waiting_watcher.frontmost_agent_target",
                return_value=None,
            ), patch(
                "trackmycodes.waiting_watcher.hid_idle_seconds", return_value=1.0
            ), patch(
                "trackmycodes.waiting_watcher.agent_process_cpu", return_value=75.0
            ):
                activities = detect_waiting_activities(
                    store=store,
                    idle_threshold_seconds=8.0,
                    busy_cpu_threshold=30.0,
                    waiting_window_seconds=600.0,
                )

            store.close()

        self.assertEqual(activities, [])

    def test_idle_claude_process_alone_not_reported(self) -> None:
        """Core regression for the false "waiting" bug: a bare Claude process
        heartbeat (``cpu_or_running_state`` / ``process_present``) with no genuine
        approval/confirmation signal means Claude is simply idle, not waiting on
        the user. The process watcher cannot tell an approval prompt apart from
        an agent sitting idle between turns, so mere presence must NOT count."""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            _seed_precursor(store, "claude", "cpu_or_running_state")
            _seed_precursor(store, "claude", "process_present", seconds_ago=20.0)

            with patch(
                "trackmycodes.waiting_watcher._running_agents",
                return_value={"claude"},
            ), patch(
                "trackmycodes.waiting_watcher.frontmost_agent_target",
                return_value=None,
            ), patch(
                "trackmycodes.waiting_watcher.hid_idle_seconds", return_value=1.0
            ), patch(
                "trackmycodes.waiting_watcher.agent_process_cpu", return_value=2.0
            ):
                activities = detect_waiting_activities(
                    store=store,
                    idle_threshold_seconds=8.0,
                    busy_cpu_threshold=30.0,
                    waiting_window_seconds=600.0,
                )

            store.close()

        self.assertEqual(activities, [])

    def test_resume_work_after_approval_clears_waiting(self) -> None:
        """After the user approves, Claude resumes working and the process
        watcher emits a newer work heartbeat. That newer work supersedes the
        stale approval prompt, so Claude must no longer be reported as waiting
        (otherwise it keeps accruing "waiting" time until the window expires)."""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            _seed_event(store, "claude", "waiting_for_approval", seconds_ago=30.0)
            # Newer genuine work => approval was granted, agent moved on.
            _seed_event(store, "claude", "cpu_or_running_state", seconds_ago=3.0)

            with patch(
                "trackmycodes.waiting_watcher._running_agents",
                return_value={"claude"},
            ), patch(
                "trackmycodes.waiting_watcher.frontmost_agent_target",
                return_value=None,
            ), patch(
                "trackmycodes.waiting_watcher.hid_idle_seconds", return_value=1.0
            ), patch(
                "trackmycodes.waiting_watcher.agent_process_cpu", return_value=2.0
            ):
                activities = detect_waiting_activities(
                    store=store,
                    idle_threshold_seconds=8.0,
                    busy_cpu_threshold=30.0,
                    waiting_window_seconds=600.0,
                )

            store.close()

        self.assertEqual(activities, [])

    def test_explicit_resume_marker_clears_waiting(self) -> None:
        """A hook can emit an explicit resume marker (e.g. on UserPromptSubmit /
        PostToolUse) for instant clearing. A resume marker newer than the
        approval prompt cancels the waiting state."""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            _seed_event(store, "claude", "approval_prompt", source="hook", seconds_ago=30.0)
            _seed_event(store, "claude", "resumed", source="hook", seconds_ago=2.0)

            with patch(
                "trackmycodes.waiting_watcher._running_agents",
                return_value={"claude"},
            ), patch(
                "trackmycodes.waiting_watcher.frontmost_agent_target",
                return_value=None,
            ), patch(
                "trackmycodes.waiting_watcher.hid_idle_seconds", return_value=1.0
            ), patch(
                "trackmycodes.waiting_watcher.agent_process_cpu", return_value=2.0
            ):
                activities = detect_waiting_activities(
                    store=store,
                    idle_threshold_seconds=8.0,
                    busy_cpu_threshold=30.0,
                    waiting_window_seconds=600.0,
                )

            store.close()

        self.assertEqual(activities, [])

    def test_approval_after_work_is_still_waiting(self) -> None:
        """The approval prompt is the most recent signal (work happened earlier,
        then Claude hit a prompt). Claude must be reported as waiting."""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            _seed_event(store, "claude", "cpu_or_running_state", seconds_ago=40.0)
            _seed_event(store, "claude", "approval_prompt", source="hook", seconds_ago=5.0)

            with patch(
                "trackmycodes.waiting_watcher._running_agents",
                return_value={"claude"},
            ), patch(
                "trackmycodes.waiting_watcher.frontmost_agent_target",
                return_value=None,
            ), patch(
                "trackmycodes.waiting_watcher.hid_idle_seconds", return_value=1.0
            ), patch(
                "trackmycodes.waiting_watcher.agent_process_cpu", return_value=2.0
            ):
                activities = detect_waiting_activities(
                    store=store,
                    idle_threshold_seconds=8.0,
                    busy_cpu_threshold=30.0,
                    waiting_window_seconds=600.0,
                )

            store.close()

        self.assertEqual({a.agent for a in activities}, {"claude"})
        self.assertEqual(activities[0].last_work_reason, "approval_prompt")

    def test_agent_without_recent_precursor_not_reported(self) -> None:
        """A running, non-busy agent with no recent waiting-precursor work event
        must NOT be reported as waiting."""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = Store(Path(tmpdir) / "track.sqlite")
            # No precursor seeded for claude at all.

            with patch(
                "trackmycodes.waiting_watcher._running_agents",
                return_value={"claude"},
            ), patch(
                "trackmycodes.waiting_watcher.frontmost_agent_target",
                return_value=None,
            ), patch(
                "trackmycodes.waiting_watcher.hid_idle_seconds", return_value=1.0
            ), patch(
                "trackmycodes.waiting_watcher.agent_process_cpu", return_value=2.0
            ):
                activities = detect_waiting_activities(
                    store=store,
                    idle_threshold_seconds=8.0,
                    busy_cpu_threshold=30.0,
                    waiting_window_seconds=600.0,
                )

            store.close()

        self.assertEqual(activities, [])


if __name__ == "__main__":
    unittest.main()
