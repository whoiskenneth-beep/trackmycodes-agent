from __future__ import annotations

import argparse
import re
import subprocess
import time
from dataclasses import dataclass

from .activity import ACTIVE_GRACE_SECONDS, isoformat_utc, utc_now
from .db import default_bucket_id
from .process_watcher import ProcessSample, classify_agent_process, list_processes


APP_TO_AGENT = {
    "Codex": "codex",
    "Cursor": "cursor",
    "Windsurf": "windsurf",
    "Antigravity": "antigravity",
    "Visual Studio Code": "vscode",
}

VSCODE_APP_NAMES = {"Code", "Visual Studio Code"}

# The "Claude" desktop app name is shared by Claude chat and Claude Code, so it
# is handled separately: only count it when a Claude Code process is running.
CLAUDE_APP_NAME = "Claude"

TERMINAL_APP_NAMES = {
    "Alacritty",
    "Ghostty",
    "iTerm",
    "iTerm2",
    "kitty",
    "Terminal",
    "Warp",
    "WezTerm",
}

TERMINAL_AGENT_CANDIDATES = ("claude", "codex")
EDITOR_AGENT_CANDIDATES = ("codex",)


@dataclass(frozen=True)
class InputActivity:
    app_name: str
    agent: str
    idle_seconds: float
    ui_cpu: float
    reason: str


@dataclass(frozen=True)
class FrontmostAgentTarget:
    app_name: str
    agent: str


def run_input_watcher(args: argparse.Namespace) -> int:
    from .cli import EventSink

    sink = EventSink(args.api, args.db)
    bucket_id = args.bucket_id or default_bucket_id("input")
    active_sessions: dict[str, str] = {}
    last_input_at_by_agent: dict[str, float] = {}

    print("TrackMyCodes input watcher is running.")
    print(f"Bucket: {bucket_id}")
    print(f"Idle threshold: {args.idle_threshold_seconds}s")

    try:
        while True:
            activity = detect_input_activity(
                idle_threshold_seconds=args.idle_threshold_seconds,
                last_input_at_by_agent=last_input_at_by_agent,
            )
            now = isoformat_utc(utc_now())
            active_agents = set()

            if activity:
                active_agents.add(activity.agent)
                session_id = active_sessions.get(activity.agent)

                if session_id is None:
                    session_id = f"input-{activity.agent}-{int(time.time())}"
                    active_sessions[activity.agent] = session_id
                    sink.emit(
                        {
                            "type": "session_started",
                            "bucket_id": bucket_id,
                            "session_id": session_id,
                            "source": "input",
                            "agent": activity.agent,
                            "timestamp": now,
                            "metadata": {
                                "command": f"frontmost input: {activity.app_name}",
                                "bucket": {"watcher": "input"},
                            },
                        }
                    )

                sink.emit(
                    {
                        "type": "heartbeat",
                        "bucket_id": bucket_id,
                        "session_id": session_id,
                        "source": "input",
                        "agent": activity.agent,
                        "timestamp": now,
                        "metadata": {
                            "app_name": activity.app_name,
                            "idle_seconds": round(activity.idle_seconds, 3),
                            "input_timeout_seconds": ACTIVE_GRACE_SECONDS,
                            "ui_cpu": round(activity.ui_cpu, 2),
                            "reason": activity.reason,
                            "bucket": {"watcher": "input"},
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
                        "source": "input",
                        "agent": agent,
                        "timestamp": now,
                        "metadata": {"reason": "frontmost_input_inactive"},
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
                    "source": "input",
                    "agent": agent,
                    "timestamp": now,
                    "metadata": {"reason": "watcher_stopped"},
                }
            )
        sink.close()


def detect_input_activity(
    *,
    idle_threshold_seconds: float,
    last_input_at_by_agent: dict[str, float],
) -> InputActivity | None:
    target = frontmost_agent_target()
    if not target:
        return None

    idle_seconds = hid_idle_seconds()
    ui_cpu = app_process_cpu(target.app_name, target.agent)
    now = time.monotonic()

    if idle_seconds <= idle_threshold_seconds:
        last_input_at_by_agent[target.agent] = now
        return InputActivity(
            app_name=target.app_name,
            agent=target.agent,
            idle_seconds=idle_seconds,
            ui_cpu=ui_cpu,
            reason="recent_user_input",
        )

    return None


def frontmost_agent_target() -> FrontmostAgentTarget | None:
    app_name = frontmost_app_name()
    if not app_name:
        return None

    if app_name == CLAUDE_APP_NAME:
        # Claude chat and Claude Code share this app name; only the latter runs
        # a Claude Code process, so use that to avoid counting plain chat usage.
        if claude_code_running():
            return FrontmostAgentTarget(app_name=app_name, agent="claude")
        return None

    if app_name in VSCODE_APP_NAMES:
        editor_agent = infer_editor_agent()
        if editor_agent:
            return FrontmostAgentTarget(app_name=app_name, agent=editor_agent)

    agent = APP_TO_AGENT.get(app_name)
    if agent:
        return FrontmostAgentTarget(app_name=app_name, agent=agent)

    if app_name in TERMINAL_APP_NAMES:
        terminal_agent = infer_terminal_agent()
        if terminal_agent:
            return FrontmostAgentTarget(app_name=app_name, agent=terminal_agent)

    return None


def claude_code_running() -> bool:
    return any(
        classify_agent_process(sample.command) == "claude"
        for sample in list_processes()
    )


def infer_terminal_agent(terminal_pid: int | None = None) -> str | None:
    if terminal_pid is None:
        terminal_pid = frontmost_app_pid()
    return infer_agent_in_process_tree(
        agent_candidates=TERMINAL_AGENT_CANDIDATES,
        root_pid=terminal_pid,
        allow_unscoped=True,
    )


def infer_editor_agent(editor_pid: int | None = None) -> str | None:
    if editor_pid is None:
        editor_pid = frontmost_app_pid()
    return infer_agent_in_process_tree(
        agent_candidates=EDITOR_AGENT_CANDIDATES,
        root_pid=editor_pid,
        allow_unscoped=False,
    )


def infer_agent_in_process_tree(
    *,
    agent_candidates: tuple[str, ...],
    root_pid: int | None,
    allow_unscoped: bool,
) -> str | None:
    if root_pid is None and not allow_unscoped:
        return None

    samples = list_processes()
    by_pid = {sample.pid: sample for sample in samples}

    def in_root_tree(start: ProcessSample) -> bool:
        # Without a root PID we cannot scope; terminals keep the broad behavior
        # rather than dropping tracking entirely.
        if root_pid is None:
            return allow_unscoped
        current: ProcessSample | None = start
        seen: set[int] = set()
        while current is not None and current.pid not in seen:
            if current.pid == root_pid or current.ppid == root_pid:
                return True
            seen.add(current.pid)
            current = by_pid.get(current.ppid)
        return False

    candidates: dict[str, list[ProcessSample]] = {}
    for sample in samples:
        agent = classify_agent_process(sample.command)
        if agent in agent_candidates and in_root_tree(sample):
            candidates.setdefault(agent, []).append(sample)

    if not candidates:
        return None

    for agent in agent_candidates:
        scoped = candidates.get(agent, [])
        if any(sample.cpu >= 1.0 or "R" in sample.stat for sample in scoped):
            return agent

    for agent in agent_candidates:
        if candidates.get(agent):
            return agent

    return None


def frontmost_app_name() -> str | None:
    try:
        asn = subprocess.check_output(["lsappinfo", "front"], text=True, timeout=1).strip()
        if asn:
            output = subprocess.check_output(
                ["lsappinfo", "info", "-only", "name", asn],
                text=True,
                timeout=1,
            )
            match = re.search(r'"LSDisplayName"="([^"]+)"', output)
            if match:
                return match.group(1)
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def frontmost_app_pid() -> int | None:
    try:
        asn = subprocess.check_output(["lsappinfo", "front"], text=True, timeout=1).strip()
        if asn:
            output = subprocess.check_output(
                ["lsappinfo", "info", "-only", "pid", asn],
                text=True,
                timeout=1,
            )
            match = re.search(r'"pid"\s*=\s*(\d+)', output)
            if match:
                return int(match.group(1))
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def hid_idle_seconds() -> float:
    try:
        output = subprocess.check_output(
            ["ioreg", "-c", "IOHIDSystem"],
            text=True,
            timeout=1,
        )
    except (OSError, subprocess.SubprocessError):
        return float("inf")

    match = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', output)
    if not match:
        return float("inf")
    return int(match.group(1)) / 1_000_000_000


def app_process_cpu(app_name: str, agent: str | None = None) -> float:
    if app_name == "Claude":
        return agent_process_cpu("claude")
    if app_name == "Codex":
        markers = (
            "/Applications/Codex.app/Contents/MacOS/Codex",
            "/Applications/Codex.app/Contents/Frameworks/Codex Helper",
            "/Applications/Codex.app/Contents/Resources/codex app-server --analytics-default-enabled",
        )
    elif app_name == "Cursor":
        markers = ("/Applications/Cursor.app/",)
    elif app_name == "Windsurf":
        markers = ("/Applications/Windsurf.app/",)
    elif app_name == "Antigravity":
        markers = ("/Applications/Antigravity.app/",)
    elif app_name in VSCODE_APP_NAMES and agent == "codex":
        return agent_process_cpu("codex")
    elif app_name in VSCODE_APP_NAMES:
        markers = ("/Applications/Visual Studio Code.app/",)
    elif app_name in TERMINAL_APP_NAMES and agent:
        return agent_process_cpu(agent)
    else:
        return 0.0

    total = 0.0
    for sample in list_processes():
        if any(marker in sample.command for marker in markers):
            total += sample.cpu
    return total


def agent_process_cpu(agent: str) -> float:
    total = 0.0
    for sample in list_processes():
        if classify_agent_process(sample.command) == agent:
            total += sample.cpu
    return total
