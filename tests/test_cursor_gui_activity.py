"""Regression tests for GUI/Electron agent (Cursor) activity detection.

Cursor is a multi-process Electron IDE -- GPU, renderer, plugin-host and other
helpers idle with light background work (repaint, indexing, telemetry), so the
5% CPU / "R" running-state heuristic tuned for lean CLI agents (Claude Code,
Codex) trips constantly and flickers Cursor active<->idle while the user does
nothing. GUI agents instead require a high sustained CPU bar, ignore the bare
"R" running state, and must persist across consecutive polls (debounce). The
network-throughput signal is preserved so a streaming AI response still counts.

These tests never touch the real process table; list_processes is monkeypatched.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from trackmycodes import process_watcher  # noqa: E402
from trackmycodes.process_watcher import (  # noqa: E402
    GUI_AGENTS,
    GUI_DEBOUNCE_POLLS,
    AgentActivity,
    ProcessSample,
    apply_activity_debounce,
    detect_agent_activity,
)


CURSOR_MAIN = "/Applications/Cursor.app/Contents/MacOS/Cursor"
CURSOR_RENDERER = (
    "/Applications/Cursor.app/Contents/Frameworks/Cursor Helper (Renderer).app/"
    "Contents/MacOS/Cursor Helper (Renderer)"
)
CLAUDE_CMD = "/usr/bin/node /opt/node_modules/@anthropic-ai/claude-code/cli.js"


class _PatchProcessesMixin:
    def setUp(self):
        self._orig_list = process_watcher.list_processes

    def tearDown(self):
        process_watcher.list_processes = self._orig_list

    def _patch(self, samples):
        process_watcher.list_processes = lambda: list(samples)


class CursorGuiThresholdTests(_PatchProcessesMixin, unittest.TestCase):
    def test_cursor_is_a_gui_agent(self):
        self.assertIn("cursor", GUI_AGENTS)

    def test_idle_blip_just_over_cli_threshold_is_not_active(self):
        """6.6% trips the 5% CLI bar; for a GUI agent it must not."""
        self._patch([ProcessSample(pid=1, ppid=1, cpu=6.6, stat="S", command=CURSOR_RENDERER)])
        self.assertEqual([a for a in detect_agent_activity() if a.agent == "cursor"], [])

    def test_idle_blip_at_eleven_percent_is_not_active(self):
        self._patch([ProcessSample(pid=1, ppid=1, cpu=11.8, stat="S", command=CURSOR_MAIN)])
        self.assertEqual([a for a in detect_agent_activity() if a.agent == "cursor"], [])

    def test_running_state_at_low_cpu_is_not_active(self):
        """The recorded 1.9% "R" false-positive: bare running state is ignored."""
        self._patch([ProcessSample(pid=1, ppid=1, cpu=1.9, stat="R", command=CURSOR_MAIN)])
        self.assertEqual([a for a in detect_agent_activity() if a.agent == "cursor"], [])

    def test_sustained_high_cpu_is_active(self):
        self._patch([ProcessSample(pid=1, ppid=1, cpu=45.0, stat="R", command=CURSOR_RENDERER)])
        cursor = [a for a in detect_agent_activity() if a.agent == "cursor"]
        self.assertEqual(len(cursor), 1)
        self.assertEqual(cursor[0].reason, "cpu_or_running_state")

    def test_network_throughput_low_cpu_is_active(self):
        """A streaming AI response: low CPU but live bytes flowing."""
        self._patch([ProcessSample(pid=1, ppid=1, cpu=2.0, stat="S", command=CURSOR_MAIN)])
        cursor = [
            a
            for a in detect_agent_activity(network_active_agents={"cursor"})
            if a.agent == "cursor"
        ]
        self.assertEqual(len(cursor), 1)
        self.assertEqual(cursor[0].reason, "network_active")

    def test_custom_gui_threshold_respected(self):
        self._patch([ProcessSample(pid=1, ppid=1, cpu=20.0, stat="S", command=CURSOR_RENDERER)])
        self.assertEqual(
            [a for a in detect_agent_activity(gui_cpu_threshold=50.0) if a.agent == "cursor"],
            [],
        )
        cursor = [
            a for a in detect_agent_activity(gui_cpu_threshold=10.0) if a.agent == "cursor"
        ]
        self.assertEqual(len(cursor), 1)


class CliAgentRegressionTests(_PatchProcessesMixin, unittest.TestCase):
    def test_cli_agent_low_cpu_running_state_still_active(self):
        """CLI agents must KEEP the sensitive 5%/"R" heuristic."""
        self._patch([ProcessSample(pid=9, ppid=1, cpu=1.0, stat="R", command=CLAUDE_CMD)])
        claude = [a for a in detect_agent_activity() if a.agent == "claude"]
        self.assertEqual(len(claude), 1)
        self.assertEqual(claude[0].reason, "cpu_or_running_state")

    def test_cli_agent_just_over_threshold_active(self):
        self._patch([ProcessSample(pid=9, ppid=1, cpu=6.0, stat="S", command=CLAUDE_CMD)])
        claude = [a for a in detect_agent_activity() if a.agent == "claude"]
        self.assertEqual(len(claude), 1)


def _act(agent: str) -> AgentActivity:
    return AgentActivity(
        agent=agent,
        session_id=f"process-{agent}",
        project_path=None,
        active_pids=[1],
        active_cpu=50.0,
        process_count=1,
        reason="cpu_or_running_state",
    )


class ActivityDebounceTests(unittest.TestCase):
    def setUp(self):
        self.required = {agent: GUI_DEBOUNCE_POLLS for agent in GUI_AGENTS}

    def test_gui_agent_first_poll_suppressed(self):
        confirmed, counts = apply_activity_debounce(
            [_act("cursor")], {}, required_by_agent=self.required
        )
        self.assertEqual(confirmed, [])
        self.assertEqual(counts, {"cursor": 1})

    def test_gui_agent_confirmed_on_second_consecutive_poll(self):
        _, counts = apply_activity_debounce(
            [_act("cursor")], {}, required_by_agent=self.required
        )
        confirmed, counts = apply_activity_debounce(
            [_act("cursor")], counts, required_by_agent=self.required
        )
        self.assertEqual([a.agent for a in confirmed], ["cursor"])
        self.assertEqual(counts, {"cursor": 2})

    def test_gap_resets_debounce(self):
        _, counts = apply_activity_debounce(
            [_act("cursor")], {}, required_by_agent=self.required
        )  # count 1, suppressed
        confirmed, counts = apply_activity_debounce(
            [], counts, required_by_agent=self.required
        )  # not active -> reset
        self.assertEqual(confirmed, [])
        self.assertEqual(counts, {})
        confirmed, counts = apply_activity_debounce(
            [_act("cursor")], counts, required_by_agent=self.required
        )  # count 1 again, still suppressed
        self.assertEqual(confirmed, [])

    def test_cli_agent_active_immediately(self):
        confirmed, counts = apply_activity_debounce(
            [_act("claude")], {}, required_by_agent=self.required
        )
        self.assertEqual([a.agent for a in confirmed], ["claude"])
        self.assertEqual(counts, {"claude": 1})

    def test_isolated_spikes_never_confirm(self):
        """The pathological idle pattern: active/idle/active/idle/active never
        reaches two consecutive polls, so it never confirms."""
        counts: dict[str, int] = {}
        seen: list[str] = []
        for active in [True, False, True, False, True]:
            acts = [_act("cursor")] if active else []
            confirmed, counts = apply_activity_debounce(
                acts, counts, required_by_agent=self.required
            )
            seen.extend(a.agent for a in confirmed)
        self.assertEqual(seen, [])


if __name__ == "__main__":
    unittest.main()
