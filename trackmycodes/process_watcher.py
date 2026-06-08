from __future__ import annotations

import argparse
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .activity import isoformat_utc, utc_now
from .db import default_bucket_id

# Network throughput (bytes/sec, in+out combined) above which an agent counts
# as actively working. Set above idle background chatter — e.g. the Codex
# desktop app's telemetry/keep-alive traffic measures only a few hundred B/s —
# while comfortably below an in-flight model request/response stream.
DEFAULT_NETWORK_THRESHOLD_BPS = 4096.0

# Electron GUI IDEs (Cursor, etc.) run many helper processes — GPU, renderer,
# plugin host — that idle with light background work (repaint, indexing,
# telemetry), so the 5%/running-state heuristic tuned for lean CLI agents trips
# constantly and flickers them active<->idle while the user does nothing. GUI
# agents instead require a high sustained CPU bar, ignore the momentary "R"
# running state, and must persist across consecutive polls (see
# ``apply_activity_debounce``). The network-throughput signal is still honored,
# so a streaming AI response counts regardless of CPU.
GUI_AGENTS = frozenset({"cursor"})
DEFAULT_GUI_CPU_THRESHOLD = 30.0
# Consecutive active polls a GUI agent must accumulate before it counts as
# active. Idle Electron spikes show up as isolated single-poll blips; genuine
# work sustains across polls. 2 polls (~10s at the default 5s interval) clears
# the noise while keeping the start-of-work delay short.
GUI_DEBOUNCE_POLLS = 2


@dataclass(frozen=True)
class ProcessSample:
    pid: int
    ppid: int
    cpu: float
    stat: str
    command: str


@dataclass(frozen=True)
class AgentActivity:
    agent: str
    session_id: str
    project_path: str | None
    active_pids: list[int]
    active_cpu: float
    process_count: int
    reason: str


def run_process_watcher(args: argparse.Namespace) -> int:
    from .cli import EventSink

    sink = EventSink(args.api, args.db)
    bucket_id = args.bucket_id or default_bucket_id("process")
    known_sessions: dict[str, str] = {}
    threshold_bps = getattr(args, "network_threshold_bps", DEFAULT_NETWORK_THRESHOLD_BPS)
    gui_cpu_threshold = getattr(args, "gui_cpu_threshold", DEFAULT_GUI_CPU_THRESHOLD)
    prev_net_totals: dict[str, tuple[int, int]] = {}
    prev_net_at: float | None = None
    debounce_counts: dict[str, int] = {}
    required_by_agent = {agent: GUI_DEBOUNCE_POLLS for agent in GUI_AGENTS}
    print("TrackMyCodes process watcher is running.")
    print(f"Bucket: {bucket_id}")
    print(f"CPU threshold: {args.cpu_threshold}%")
    print(f"GUI CPU threshold: {gui_cpu_threshold}% (agents: {', '.join(sorted(GUI_AGENTS))})")
    print(f"Network threshold: {threshold_bps} B/s")

    try:
        while True:
            now_monotonic = time.monotonic()
            elapsed = (now_monotonic - prev_net_at) if prev_net_at is not None else 0.0
            net_active, prev_net_totals = network_active_agents(
                pids_by_agent=agent_pid_map(),
                prev_totals=prev_net_totals,
                elapsed_seconds=elapsed,
                threshold_bps=threshold_bps,
            )
            prev_net_at = now_monotonic
            activities = detect_agent_activity(
                cpu_threshold=args.cpu_threshold,
                codex_ui_cpu_threshold=args.codex_ui_cpu_threshold,
                gui_cpu_threshold=gui_cpu_threshold,
                count_idle=args.count_idle,
                network_active_agents=net_active,
            )
            activities, debounce_counts = apply_activity_debounce(
                activities, debounce_counts, required_by_agent=required_by_agent
            )
            now = isoformat_utc(utc_now())
            active_agents = {activity.agent for activity in activities}

            for activity in activities:
                session_id = known_sessions.get(activity.agent)
                if session_id is None:
                    session_id = f"process-{activity.agent}-{int(time.time())}"
                    known_sessions[activity.agent] = session_id
                    sink.emit(
                        {
                            "type": "session_started",
                            "bucket_id": bucket_id,
                            "session_id": session_id,
                            "source": "process",
                            "agent": activity.agent,
                            "project_path": activity.project_path,
                            "timestamp": now,
                            "metadata": {
                                "command": f"process watcher: {activity.agent}",
                                "bucket": {"watcher": "process"},
                            },
                        }
                    )

                sink.emit(
                    {
                        "type": "heartbeat",
                        "bucket_id": bucket_id,
                        "session_id": session_id,
                        "source": "process",
                        "agent": activity.agent,
                        "project_path": activity.project_path,
                        "timestamp": now,
                        "metadata": {
                            "active_pids": activity.active_pids,
                            "active_cpu": round(activity.active_cpu, 2),
                            "process_count": activity.process_count,
                            "reason": activity.reason,
                            **(
                                {"active_grace_seconds": args.codex_ui_grace_seconds}
                                if activity.reason == "codex_ui_busy"
                                else {}
                            ),
                            "bucket": {"watcher": "process"},
                        },
                    }
                )

            for agent, session_id in sorted(list(known_sessions.items())):
                if agent in active_agents:
                    continue
                sink.emit(
                    {
                        "type": "session_ended",
                        "bucket_id": bucket_id,
                        "session_id": session_id,
                        "source": "process",
                        "agent": agent,
                        "timestamp": now,
                        "metadata": {"reason": "process_inactive_or_gone"},
                    }
                )
                del known_sessions[agent]

            if args.once:
                return 0

            time.sleep(args.interval_seconds)
    except KeyboardInterrupt:
        return 0
    finally:
        now = isoformat_utc(utc_now())
        for agent, session_id in sorted(known_sessions.items()):
            sink.emit(
                {
                    "type": "session_ended",
                    "bucket_id": bucket_id,
                    "session_id": session_id,
                    "source": "process",
                    "agent": agent,
                    "timestamp": now,
                    "metadata": {"reason": "watcher_stopped"},
                }
            )
        sink.close()


def detect_agent_activity(
    *,
    cpu_threshold: float = 5.0,
    codex_ui_cpu_threshold: float = 30.0,
    gui_cpu_threshold: float = DEFAULT_GUI_CPU_THRESHOLD,
    count_idle: bool = False,
    network_active_agents: frozenset[str] | set[str] = frozenset(),
) -> list[AgentActivity]:
    grouped: dict[str, list[ProcessSample]] = {}
    codex_ui_samples: list[ProcessSample] = []
    for sample in list_processes():
        agent = classify_agent_process(sample.command)
        if agent:
            grouped.setdefault(agent, []).append(sample)
        elif is_codex_ui_busy_process(sample.command):
            codex_ui_samples.append(sample)

    if "codex" not in grouped:
        active_ui = [
            sample
            for sample in codex_ui_samples
            if sample.cpu >= codex_ui_cpu_threshold
        ]
        if active_ui:
            return [
                AgentActivity(
                    agent="codex",
                    session_id="process-codex",
                    project_path=infer_project_path(active_ui),
                    active_pids=[sample.pid for sample in active_ui],
                    active_cpu=sum(sample.cpu for sample in active_ui),
                    process_count=len(codex_ui_samples),
                    reason="codex_ui_busy",
                )
            ]

    activities = []
    emitted_agents: set[str] = set()
    for agent, samples in sorted(grouped.items()):
        # GUI/Electron agents (Cursor) idle far above a CLI agent's near-zero
        # floor, so they need a high CPU bar and must not count on the momentary
        # "R" running state — otherwise idle background helpers flicker them
        # active. See GUI_AGENTS.
        is_gui = agent in GUI_AGENTS
        agent_cpu_threshold = gui_cpu_threshold if is_gui else cpu_threshold
        honor_running_state = not is_gui
        active = [
            sample
            for sample in samples
            if count_idle
            or sample.cpu >= agent_cpu_threshold
            or (honor_running_state and "R" in sample.stat)
        ]

        if agent == "codex":
            active_ui = [
                sample
                for sample in codex_ui_samples
                if sample.cpu >= codex_ui_cpu_threshold
            ]
            active = [*active, *active_ui]

        # Network throughput catches I/O-bound agents (notably Claude Code and
        # Codex) that block on the model API at near-zero CPU in an "S"
        # (sleeping) state, so they are never seen by the CPU/running-state path
        # above. When the agent has live data flowing it is working, regardless
        # of CPU usage or which window is frontmost.
        network_active = agent in network_active_agents
        if network_active and not active:
            active = list(samples)
            if agent == "codex":
                active = [*active, *codex_ui_samples]

        if not active:
            continue

        active_cpu = sum(sample.cpu for sample in active)
        all_quiet = all(
            sample.cpu < agent_cpu_threshold
            and (not honor_running_state or "R" not in sample.stat)
            for sample in active
        )
        if count_idle:
            reason = "process_present"
        elif network_active and all_quiet:
            # Attribute to the network signal only when nothing else (CPU spike /
            # running state / busy UI renderer) already marked the agent active.
            reason = "network_active"
        elif agent == "codex" and any(
            is_codex_ui_busy_process(sample.command) for sample in active
        ):
            reason = "codex_ui_busy"
        else:
            reason = "cpu_or_running_state"
        activities.append(
            AgentActivity(
                agent=agent,
                session_id=f"process-{agent}",
                project_path=infer_project_path(samples),
                active_pids=[sample.pid for sample in active],
                active_cpu=active_cpu,
                process_count=len(samples),
                reason=reason,
            )
        )
        emitted_agents.add(agent)

    # A network-active agent may have no CPU/running-state process group at all
    # (e.g. only the Codex desktop UI is running, idle on CPU but streaming a
    # response). Emit it from whatever processes we can attribute to it.
    for agent in sorted(set(network_active_agents) - emitted_agents):
        if agent == "codex" and codex_ui_samples:
            active = list(codex_ui_samples)
        else:
            continue
        activities.append(
            AgentActivity(
                agent=agent,
                session_id=f"process-{agent}",
                project_path=infer_project_path(active),
                active_pids=[sample.pid for sample in active],
                active_cpu=sum(sample.cpu for sample in active),
                process_count=len(active),
                reason="network_active",
            )
        )
    return activities


def apply_activity_debounce(
    activities: list[AgentActivity],
    counts: dict[str, int],
    *,
    required_by_agent: dict[str, int],
) -> tuple[list[AgentActivity], dict[str, int]]:
    """Suppress an agent's activity until it persists across consecutive polls.

    Stateless agents like CLI watchers want ``required_by_agent`` of 1 (active on
    the first catch). GUI agents (Cursor) use a higher count so isolated idle
    spikes — which show up as single-poll blips with quiet polls in between —
    never confirm, while genuine sustained work does.

    ``counts`` holds the running consecutive-active tally per agent; pass the
    returned dict back on the next call. Agents absent from ``activities`` are
    dropped (reset to zero), so a quiet poll restarts the count.
    """
    updated: dict[str, int] = {}
    confirmed: list[AgentActivity] = []
    for activity in activities:
        agent = activity.agent
        updated[agent] = counts.get(agent, 0) + 1
        if updated[agent] >= required_by_agent.get(agent, 1):
            confirmed.append(activity)
    return confirmed, updated


def list_processes() -> list[ProcessSample]:
    output = subprocess.check_output(
        ["ps", "-axo", "pid=,ppid=,pcpu=,stat=,command="],
        text=True,
    )
    samples = []
    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 4)
        if len(parts) < 5:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            cpu = float(parts[2])
        except ValueError:
            continue
        samples.append(
            ProcessSample(
                pid=pid,
                ppid=ppid,
                cpu=cpu,
                stat=parts[3],
                command=parts[4],
            )
        )
    return samples


def agent_pid_map() -> dict[str, list[int]]:
    """Map each running coding agent to the PIDs we attribute to it.

    Mirrors the grouping in :func:`detect_agent_activity`, including the Codex
    desktop UI/app-server processes (which classify as ``None`` but carry the
    app's network traffic), so network throughput can be summed per agent.
    """
    mapping: dict[str, list[int]] = {}
    for sample in list_processes():
        agent = classify_agent_process(sample.command)
        if agent is None and is_codex_ui_busy_process(sample.command):
            agent = "codex"
        if agent:
            mapping.setdefault(agent, []).append(sample.pid)
    return mapping


def read_network_bytes(pids: list[int]) -> dict[int, tuple[int, int]]:
    """Return ``{pid: (bytes_in, bytes_out)}`` cumulative counters for ``pids``.

    Uses ``nettop`` (a single sample); counters are cumulative, so callers diff
    successive reads to derive throughput. Must never crash the watcher: any
    ``nettop`` failure returns an empty mapping.
    """
    wanted = {pid for pid in pids if pid > 0}
    if not wanted:
        return {}
    try:
        output = subprocess.check_output(
            ["nettop", "-P", "-x", "-L", "1"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except (subprocess.SubprocessError, OSError):
        # nettop missing, timed out, or errored.
        return {}

    result: dict[int, tuple[int, int]] = {}
    for line in output.splitlines():
        parts = line.split(",")
        if len(parts) < 6:
            continue
        name = parts[1].strip()
        if not name or "." not in name:
            continue
        try:
            pid = int(name.rsplit(".", 1)[1])
            bytes_in = int(parts[4])
            bytes_out = int(parts[5])
        except ValueError:
            continue
        if pid in wanted:
            result[pid] = (bytes_in, bytes_out)
    return result


def network_active_agents(
    *,
    pids_by_agent: dict[str, list[int]],
    prev_totals: dict[str, tuple[int, int]],
    elapsed_seconds: float,
    threshold_bps: float,
    reader=read_network_bytes,
) -> tuple[set[str], dict[str, tuple[int, int]]]:
    """Determine which agents have live network throughput above the noise floor.

    Reads current per-PID byte counters, sums them per agent, and compares to
    ``prev_totals`` over ``elapsed_seconds`` to derive a throughput. An agent is
    "active" when its combined in+out throughput meets ``threshold_bps`` (set
    above idle background chatter, e.g. Codex telemetry keep-alives).

    Returns ``(active_agents, current_totals)``; pass ``current_totals`` back as
    ``prev_totals`` on the next call. On the first call (no prior totals or zero
    elapsed) no agent is reported active.
    """
    all_pids = [pid for pids in pids_by_agent.values() for pid in pids]
    current_by_pid = reader(all_pids) if all_pids else {}

    current_totals: dict[str, tuple[int, int]] = {}
    for agent, pids in pids_by_agent.items():
        bytes_in = sum(current_by_pid.get(pid, (0, 0))[0] for pid in pids)
        bytes_out = sum(current_by_pid.get(pid, (0, 0))[1] for pid in pids)
        current_totals[agent] = (bytes_in, bytes_out)

    active: set[str] = set()
    if elapsed_seconds and elapsed_seconds > 0:
        for agent, (bytes_in, bytes_out) in current_totals.items():
            prev = prev_totals.get(agent)
            if prev is None:
                continue
            # Counters reset if a process restarts (PID reuse); clamp at 0.
            delta = max(0, bytes_in - prev[0]) + max(0, bytes_out - prev[1])
            if delta / elapsed_seconds >= threshold_bps:
                active.add(agent)
    return active, current_totals


def classify_agent_process(command: str) -> str | None:
    command_lower = command.lower()
    executable = Path(command.split()[0]).name.lower() if command.split() else ""

    if "agentwatch" in command_lower or "trackmycodes" in command_lower:
        return None
    if "codex computer use.app" in command_lower:
        return None
    if "/applications/codex.app/contents/frameworks/" in command_lower:
        return None
    if "/applications/codex.app/contents/macos/codex" in command_lower:
        return None
    if "/applications/claude.app/" in command_lower:
        return None
    if "/applications/antigravity.app/contents/frameworks/" in command_lower:
        return None
    if "/applications/antigravity.app/contents/macos/antigravity" in command_lower:
        return None
    if (
        "codex app-server --analytics-default-enabled" in command_lower
        and "/.vscode/extensions/openai." in command_lower
    ):
        return "codex"
    if "codex app-server --analytics-default-enabled" in command_lower:
        return None
    if "codex app-server --listen" in command_lower:
        return "codex"
    if executable == "codex":
        return "codex"
    if "/applications/codex.app/contents/resources/codex" in command_lower:
        return "codex"
    if executable in {"claude", "claude-code"}:
        return "claude"
    if "@anthropic-ai/claude-code" in command_lower:
        return "claude"
    if "claude-code" in command_lower:
        return "claude"
    if "/claude" in command_lower and "claude code" in command_lower:
        return "claude"
    if "/applications/cursor.app/" in command_lower:
        return "cursor"
    if "/applications/windsurf.app/" in command_lower:
        return "windsurf"
    if "/applications/antigravity.app/contents/resources/bin/language_server" in command_lower:
        return "antigravity"
    return None


def is_codex_ui_busy_process(command: str) -> bool:
    command_lower = command.lower()
    if "/applications/codex.app/contents/frameworks/codex helper (renderer).app/" in command_lower:
        return True
    if "codex app-server --analytics-default-enabled" in command_lower:
        return True
    return False


def infer_project_path(samples: list[ProcessSample]) -> str | None:
    for sample in samples:
        for token in sample.command.split():
            if token.startswith("/Users/") and Path(token).is_dir():
                return token
    return None
