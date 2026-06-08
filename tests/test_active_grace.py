"""Regression tests for the active-interval grace window.

Background: I/O-bound agents (notably Claude Code) spend most wall-clock time
sleeping on the model API, so the process watcher only catches them on
intermittent CPU/running-state polls. If the active-interval grace window is
shorter than the gaps between those catches, the agent flips to "Idle" while
actually working. The grace window must be long enough to bridge those valleys.
"""

import os
import sys
import tempfile
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from trackmycodes import activity as activity_mod  # noqa: E402
from trackmycodes.activity import (  # noqa: E402
    ACTIVE_GRACE_SECONDS,
    active_interval_for_event,
    isoformat_utc,
    parse_timestamp,
    utc_now,
)
from trackmycodes.db import Store  # noqa: E402


# The process watcher polls every 5s; a model-API wait routinely spans several
# missed polls. The grace window must comfortably exceed that gap.
MIN_BRIDGE_SECONDS = 45


class ActiveGraceWindowTests(unittest.TestCase):
    def test_default_grace_bridges_io_wait_valleys(self):
        """A single caught heartbeat must keep the agent active long enough to
        bridge the gaps between intermittent process-watcher catches."""
        self.assertGreaterEqual(
            ACTIVE_GRACE_SECONDS,
            MIN_BRIDGE_SECONDS,
            "ACTIVE_GRACE_SECONDS is too short to bridge Claude's model-API "
            "waits; the agent will show Idle while working.",
        )

    def test_active_interval_for_event_uses_grace(self):
        start = utc_now()
        interval_start, interval_end = active_interval_for_event(start)
        self.assertEqual(interval_start, start)
        self.assertEqual(
            interval_end,
            start + timedelta(seconds=ACTIVE_GRACE_SECONDS),
        )


class ActiveGraceIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.sqlite")
        self.store = Store(self.db_path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _heartbeat(self, seconds_ago, **overrides):
        payload = {
            "type": "heartbeat",
            "session_id": "process-claude",
            "source": "process",
            "agent": "claude",
            "timestamp": isoformat_utc(utc_now() - timedelta(seconds=seconds_ago)),
            "metadata": {"reason": "cpu_or_running_state"},
        }
        payload.update(overrides)
        return payload

    def test_agent_stays_active_30s_after_last_process_catch(self):
        """Claude caught 30s ago (mid model-API wait) should still read as
        actively tracking, not Idle."""
        self.store.record_event(self._heartbeat(seconds_ago=30))
        summary = self.store.summary_for_date()
        tracking_agents = set(summary.get("status_active_agents") or [])
        self.assertIn(
            "claude",
            tracking_agents,
            "claude went Idle only 30s after the last process catch; grace "
            "window is too short.",
        )

    def test_truly_idle_agent_eventually_expires(self):
        """The bridge must stay bounded: an agent last caught well beyond the
        grace window should NOT be reported as actively tracking."""
        self.store.record_event(
            self._heartbeat(seconds_ago=ACTIVE_GRACE_SECONDS + 120)
        )
        summary = self.store.summary_for_date()
        tracking_agents = set(summary.get("status_active_agents") or [])
        self.assertNotIn(
            "claude",
            tracking_agents,
            "claude still reported active long after the grace window; the "
            "active bridge is unbounded.",
        )


if __name__ == "__main__":
    unittest.main()
