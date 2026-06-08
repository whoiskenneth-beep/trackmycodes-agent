from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass
from datetime import timedelta

from .activity import isoformat_utc, parse_timestamp, utc_now
from .db import Store, default_bucket_id
from .input_watcher import (
    agent_process_cpu,
    app_process_cpu,
    frontmost_agent_target,
    hid_idle_seconds,
)
from .process_watcher import classify_agent_process, list_processes


WAITING_REASONS = {
    "approval_prompt",
    "confirmation_prompt",
    "permission_prompt",
    "waiting_for_approval",
    "waiting_for_confirmation",
    "waiting_for_user",
    "waiting_for_source",
}


@dataclass(frozen=True)
class WaitingActivity:
    app_name: str
    agent: str
    idle_seconds: float
    seconds_since_work: float
    last_work_source: str
    last_work_reason: str | None


def run_waiting_watcher(args: argparse.Namespace) -> int:
    from .cli import EventSink

    sink = EventSink(args.api, args.db)
    store = Store(args.db)
    bucket_id = args.bucket_id or default_bucket_id("waiting")
    active_sessions: dict[str, str] = {}

    print("TrackMyCodes waiting watcher is running.")
    print(f"Bucket: {bucket_id}")
    print(f"Waiting window: {args.waiting_window_seconds}s")

    try:
        while True:
            activities = detect_waiting_activities(
                store=store,
                idle_threshold_seconds=args.idle_threshold_seconds,
                busy_cpu_threshold=args.busy_cpu_threshold,
                waiting_window_seconds=args.waiting_window_seconds,
            )
            now = isoformat_utc(utc_now())
            active_agents = set()

            for activity in activities:
                active_agents.add(activity.agent)
                session_id = active_sessions.get(activity.agent)

                if session_id is None:
                    session_id = f"waiting-{activity.agent}-{int(time.time())}"
                    active_sessions[activity.agent] = session_id
                    sink.emit(
                        {
                            "type": "session_started",
                            "bucket_id": bucket_id,
                            "session_id": session_id,
                            "source": "waiting",
                            "agent": activity.agent,
                            "timestamp": now,
                            "metadata": {
                                "command": f"waiting for user/source: {activity.app_name}",
                                "bucket": {"watcher": "waiting"},
                            },
                        }
                    )

                sink.emit(
                    {
                        "type": "heartbeat",
                        "bucket_id": bucket_id,
                        "session_id": session_id,
                        "source": "waiting",
                        "agent": activity.agent,
                        "timestamp": now,
                        "metadata": {
                            "app_name": activity.app_name,
                            "idle_seconds": round(activity.idle_seconds, 3),
                            "seconds_since_work": round(activity.seconds_since_work, 3),
                            "last_work_source": activity.last_work_source,
                            "last_work_reason": activity.last_work_reason,
                            "active_grace_seconds": args.interval_seconds + 8,
                            "reason": "waiting_for_user_or_source",
                            "bucket": {"watcher": "waiting"},
                        },
                    }
                )

            for agent, session_id in sorted(list(active_sessions.items())):
                if agent in active_agents:
                    continue
                sink.emit(
                    {
                        "type": "session_ended",
                        "bucket_id": bucket_id,
                        "session_id": session_id,
                        "source": "waiting",
                        "agent": agent,
                        "timestamp": now,
                        "metadata": {"reason": "waiting_inactive"},
                    }
                )
                del active_sessions[agent]

            if args.once:
                return 0

            time.sleep(args.interval_seconds)
    except KeyboardInterrupt:
        return 0
    finally:
        now = isoformat_utc(utc_now())
        for agent, session_id in sorted(active_sessions.items()):
            sink.emit(
                {
                    "type": "session_ended",
                    "bucket_id": bucket_id,
                    "session_id": session_id,
                    "source": "waiting",
                    "agent": agent,
                    "timestamp": now,
                    "metadata": {"reason": "watcher_stopped"},
                }
            )
        store.close()
        sink.close()


def detect_waiting_activities(
    *,
    store: Store,
    idle_threshold_seconds: float,
    busy_cpu_threshold: float,
    waiting_window_seconds: float,
) -> list[WaitingActivity]:
    """Scan all running coding agents and report those parked at a prompt.

    An agent counts as waiting when it has a recent "waiting precursor" work
    event and its process is not busy. This is independent of which app is
    frontmost: a confirmation/approval prompt waits on the user no matter what
    window they are currently looking at.
    """
    idle_seconds = hid_idle_seconds()

    target = frontmost_agent_target()
    frontmost_agent = target.agent if target else None
    frontmost_app_name = target.app_name if target else None

    activities: list[WaitingActivity] = []
    for agent in _running_agents():
        # The frontmost agent has an app window we can attribute CPU to; for
        # everything else fall back to the agent-process CPU. Either way, a busy
        # process means the agent is working, not waiting.
        if agent == frontmost_agent and frontmost_app_name is not None:
            cpu = app_process_cpu(frontmost_app_name, agent)
            app_name = frontmost_app_name
        else:
            cpu = agent_process_cpu(agent)
            app_name = agent
        if cpu >= busy_cpu_threshold:
            continue

        last_work = last_recent_work_event(store, agent, waiting_window_seconds)
        if not last_work:
            continue

        activities.append(
            WaitingActivity(
                app_name=app_name,
                agent=agent,
                idle_seconds=idle_seconds,
                seconds_since_work=last_work["seconds_since_work"],
                last_work_source=last_work["source"],
                last_work_reason=last_work["reason"],
            )
        )

    return activities


def detect_waiting_activity(
    *,
    store: Store,
    idle_threshold_seconds: float,
    busy_cpu_threshold: float,
    waiting_window_seconds: float,
) -> WaitingActivity | None:
    """Backwards-compatible single-agent, frontmost-gated detection.

    Preserved for callers/tests that rely on the original behavior: only the
    frontmost coding agent is considered, and it must additionally pass the
    global HID-idle gate. The multi-agent, frontmost-independent logic lives in
    ``detect_waiting_activities``.
    """
    target = frontmost_agent_target()
    if not target:
        return None

    idle_seconds = hid_idle_seconds()
    if idle_seconds <= idle_threshold_seconds:
        return None

    if app_process_cpu(target.app_name, target.agent) >= busy_cpu_threshold:
        return None

    last_work = last_recent_work_event(store, target.agent, waiting_window_seconds)
    if not last_work:
        return None

    return WaitingActivity(
        app_name=target.app_name,
        agent=target.agent,
        idle_seconds=idle_seconds,
        seconds_since_work=last_work["seconds_since_work"],
        last_work_source=last_work["source"],
        last_work_reason=last_work["reason"],
    )


def _running_agents() -> set[str]:
    agents: set[str] = set()
    for sample in list_processes():
        agent = classify_agent_process(sample.command)
        if agent:
            agents.add(agent)
    return agents


def last_recent_work_event(
    store: Store,
    agent: str,
    waiting_window_seconds: float,
) -> dict[str, object] | None:
    cutoff = utc_now() - timedelta(seconds=waiting_window_seconds)
    with store._lock:
        rows = store.connection.execute(
            """
            SELECT source, event_type, occurred_at, metadata_json
              FROM events
             WHERE agent = ?
               AND source != 'waiting'
               AND event_type IN ('heartbeat', 'output_seen', 'file_changed')
               AND occurred_at >= ?
             ORDER BY occurred_at DESC, id DESC
             LIMIT 50
            """,
            (agent, isoformat_utc(cutoff)),
        ).fetchall()

    # Rows are newest-first. The single most recent relevant signal decides:
    # if it is a waiting precursor (an approval/confirmation prompt, or a CLI
    # output turn), the agent is parked. If it is genuine work or an explicit
    # resume marker, the agent has moved on since the last prompt and is no
    # longer waiting. This is what clears a stale prompt once the user responds:
    # any newer non-waiting work/resume event supersedes the precursor, instead
    # of the agent accruing "waiting" time until the window expires.
    for row in rows:
        source = row["source"]
        # User input is neither work nor a prompt; it never decides waiting.
        if source == "input":
            continue
        metadata = _loads(row["metadata_json"])
        event_type = row["event_type"]
        reason = metadata.get("reason")
        reason = str(reason) if reason is not None else None
        if not is_waiting_precursor(
            agent=agent,
            source=source,
            event_type=event_type,
            reason=reason,
        ):
            # Most recent relevant signal is genuine work / a resume marker.
            return None
        occurred_at = parse_timestamp(row["occurred_at"])
        return {
            "source": source,
            "reason": reason,
            "seconds_since_work": max(0.0, (utc_now() - occurred_at).total_seconds()),
        }
    return None


def is_waiting_precursor(
    *,
    agent: str,
    source: str,
    event_type: str,
    reason: str | None,
) -> bool:
    if source == "input":
        return False
    if str(reason or "") in WAITING_REASONS:
        return True
    if agent == "claude":
        # Do NOT treat a bare process heartbeat (cpu_or_running_state /
        # process_present) as a waiting signal. The process watcher only sees
        # that the Claude process exists and is idle on CPU — it cannot tell an
        # approval/confirmation prompt apart from an agent simply sitting idle
        # between turns. Because the Claude process is alive for the whole
        # session, inferring "waiting" from mere presence flagged Claude as
        # waiting continuously even when nothing required user action. A genuine
        # wait is surfaced via WAITING_REASONS (above) or a real CLI output turn.
        if source == "cli" and event_type == "output_seen":
            return True
    return False


def _loads(value: str) -> dict:
    try:
        parsed = json.loads(value or "{}")
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}
