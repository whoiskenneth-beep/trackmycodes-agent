"""Regression tests for the network-throughput "working" signal.

Background: I/O-bound agents (notably Claude Code and the Codex desktop app)
block on the model API at near-zero CPU in an "S" (sleeping) state while
generating, so the process watcher's CPU/running-state path never catches them
-- and the input and waiting watchers only run when the agent is frontmost. The
fix samples per-agent network throughput: when live data is flowing above an
idle noise floor, the agent is treated as actively working regardless of CPU or
which window is frontmost.

The lsof connection heuristic was replaced because the Codex desktop app holds
persistent background connections (telemetry/keep-alives) that would falsely
read as "working" 24/7; only actual byte throughput distinguishes the two.

These tests never touch nettop or the network; the byte reader and
list_processes are monkeypatched.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from trackmycodes import process_watcher  # noqa: E402
from trackmycodes.process_watcher import (  # noqa: E402
    ProcessSample,
    detect_agent_activity,
    network_active_agents,
    read_network_bytes,
)


CLAUDE_CMD = "/usr/bin/node /opt/node_modules/@anthropic-ai/claude-code/cli.js"
CODEX_CMD = "/Applications/Codex.app/Contents/Resources/codex app-server --listen stdio://"
CODEX_UI_CMD = "/Applications/Codex.app/Contents/Resources/codex app-server --analytics-default-enabled"


class DetectWithNetworkSignalTests(unittest.TestCase):
    def setUp(self):
        self._orig_list = process_watcher.list_processes

    def tearDown(self):
        process_watcher.list_processes = self._orig_list

    def _patch(self, samples):
        process_watcher.list_processes = lambda: list(samples)

    def test_low_cpu_sleeping_claude_with_throughput_is_active(self):
        """A Claude process at low CPU in "S" state, but flagged as having live
        network throughput, must be reported active with reason
        'network_active'."""
        sample = ProcessSample(pid=4242, ppid=1, cpu=0.1, stat="S", command=CLAUDE_CMD)
        self._patch([sample])

        activities = detect_agent_activity(network_active_agents={"claude"})
        claude = [a for a in activities if a.agent == "claude"]
        self.assertEqual(len(claude), 1)
        self.assertEqual(claude[0].reason, "network_active")
        self.assertIn(4242, claude[0].active_pids)

    def test_low_cpu_sleeping_claude_without_throughput_is_idle(self):
        """The same low-CPU "S" Claude with no throughput must NOT be active --
        an idle Claude sitting at a prompt is not working."""
        sample = ProcessSample(pid=4242, ppid=1, cpu=0.1, stat="S", command=CLAUDE_CMD)
        self._patch([sample])

        activities = detect_agent_activity(network_active_agents=frozenset())
        self.assertEqual([a for a in activities if a.agent == "claude"], [])

    def test_low_cpu_sleeping_codex_with_throughput_is_active(self):
        """Codex now benefits from the same signal: a low-CPU app-server with
        live throughput is active."""
        sample = ProcessSample(pid=900, ppid=1, cpu=0.0, stat="S", command=CODEX_CMD)
        self._patch([sample])

        activities = detect_agent_activity(network_active_agents={"codex"})
        codex = [a for a in activities if a.agent == "codex"]
        self.assertEqual(len(codex), 1)
        self.assertEqual(codex[0].reason, "network_active")

    def test_codex_ui_only_with_throughput_is_synthesized(self):
        """When only the Codex desktop UI is running (no app-server process
        group) but it has throughput, an activity is still emitted."""
        ui = ProcessSample(pid=21440, ppid=1, cpu=0.3, stat="S", command=CODEX_UI_CMD)
        self._patch([ui])

        activities = detect_agent_activity(network_active_agents={"codex"})
        codex = [a for a in activities if a.agent == "codex"]
        self.assertEqual(len(codex), 1)
        self.assertEqual(codex[0].reason, "network_active")
        self.assertIn(21440, codex[0].active_pids)

    def test_high_cpu_claude_still_active_without_throughput(self):
        """Existing behavior preserved: a Claude above the CPU threshold is
        active even with no network signal."""
        sample = ProcessSample(pid=4242, ppid=1, cpu=42.0, stat="S", command=CLAUDE_CMD)
        self._patch([sample])

        activities = detect_agent_activity(network_active_agents=frozenset())
        claude = [a for a in activities if a.agent == "claude"]
        self.assertEqual(len(claude), 1)
        self.assertEqual(claude[0].reason, "cpu_or_running_state")

    def test_throughput_does_not_override_cpu_reason(self):
        """When CPU already marks the agent active, the reason stays the
        CPU/running reason."""
        sample = ProcessSample(pid=4242, ppid=1, cpu=42.0, stat="S", command=CLAUDE_CMD)
        self._patch([sample])

        activities = detect_agent_activity(network_active_agents={"claude"})
        claude = [a for a in activities if a.agent == "claude"]
        self.assertEqual(len(claude), 1)
        self.assertEqual(claude[0].reason, "cpu_or_running_state")


class NetworkActiveAgentsTests(unittest.TestCase):
    def _reader(self, totals):
        return lambda pids: dict(totals)

    def test_first_call_reports_nothing(self):
        """With no prior totals (or zero elapsed) no agent can be active yet."""
        active, totals = network_active_agents(
            pids_by_agent={"claude": [1]},
            prev_totals={},
            elapsed_seconds=0.0,
            threshold_bps=4096.0,
            reader=self._reader({1: (1000, 1000)}),
        )
        self.assertEqual(active, set())
        self.assertEqual(totals, {"claude": (1000, 1000)})

    def test_throughput_above_threshold_is_active(self):
        """50 KB over 5s = 10 KB/s, well above the 4 KB/s floor."""
        active, _ = network_active_agents(
            pids_by_agent={"claude": [1]},
            prev_totals={"claude": (0, 0)},
            elapsed_seconds=5.0,
            threshold_bps=4096.0,
            reader=self._reader({1: (10_000, 40_000)}),
        )
        self.assertIn("claude", active)

    def test_idle_background_chatter_below_threshold_is_inactive(self):
        """Codex idle telemetry (~360 B/s) stays below the floor."""
        active, _ = network_active_agents(
            pids_by_agent={"codex": [21440]},
            prev_totals={"codex": (0, 0)},
            elapsed_seconds=5.0,
            threshold_bps=4096.0,
            reader=self._reader({21440: (900, 900)}),  # 1800 B / 5s = 360 B/s
        )
        self.assertEqual(active, set())

    def test_counter_reset_does_not_falsely_activate(self):
        """If a process restarts, counters can drop below the previous read;
        the negative delta must clamp to 0, not wrap to a huge value."""
        active, _ = network_active_agents(
            pids_by_agent={"codex": [21440]},
            prev_totals={"codex": (1_000_000, 1_000_000)},
            elapsed_seconds=5.0,
            threshold_bps=4096.0,
            reader=self._reader({21440: (10, 10)}),
        )
        self.assertEqual(active, set())

    def test_sums_pids_per_agent(self):
        """Per-agent throughput is the sum across the agent's PIDs."""
        active, totals = network_active_agents(
            pids_by_agent={"codex": [10, 11]},
            prev_totals={"codex": (0, 0)},
            elapsed_seconds=5.0,
            threshold_bps=4096.0,
            reader=self._reader({10: (10_000, 0), 11: (15_000, 0)}),
        )
        self.assertEqual(totals["codex"], (25_000, 0))
        self.assertIn("codex", active)  # 25 KB / 5s = 5 KB/s > 4 KB/s


class ReadNetworkBytesTests(unittest.TestCase):
    NETTOP_OUTPUT = (
        "time,,interface,state,bytes_in,bytes_out,rx_dupe\n"
        "18:08:27.5,codex.21440,,,2273100,4539544,0\n"
        "18:08:27.5,claude.82058,,,79725,6755735,0\n"
        "18:08:27.5,Codex (Service).21423,,,210700,633916,0\n"
    )

    def test_parses_and_filters_to_wanted_pids(self):
        orig = process_watcher.subprocess.check_output
        process_watcher.subprocess.check_output = lambda *a, **k: self.NETTOP_OUTPUT
        try:
            result = read_network_bytes([21440, 82058])
        finally:
            process_watcher.subprocess.check_output = orig
        self.assertEqual(result, {21440: (2273100, 4539544), 82058: (79725, 6755735)})

    def test_returns_empty_when_nettop_raises(self):
        orig = process_watcher.subprocess.check_output

        def boom(*a, **k):
            raise OSError("nettop not found")

        process_watcher.subprocess.check_output = boom
        try:
            self.assertEqual(read_network_bytes([21440]), {})
        finally:
            process_watcher.subprocess.check_output = orig

    def test_returns_empty_on_timeout(self):
        orig = process_watcher.subprocess.check_output

        def slow(*a, **k):
            raise process_watcher.subprocess.TimeoutExpired(cmd="nettop", timeout=5)

        process_watcher.subprocess.check_output = slow
        try:
            self.assertEqual(read_network_bytes([21440]), {})
        finally:
            process_watcher.subprocess.check_output = orig

    def test_returns_empty_for_no_pids(self):
        self.assertEqual(read_network_bytes([]), {})
        self.assertEqual(read_network_bytes([0, -1]), {})


if __name__ == "__main__":
    unittest.main()
