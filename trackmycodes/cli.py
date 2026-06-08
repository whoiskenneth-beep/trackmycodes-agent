from __future__ import annotations

import argparse
import errno
import json
import os
import pty
import select
import shutil
import signal
import subprocess
import sys
import termios
import tty
import uuid
import webbrowser
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from .activity import isoformat_utc, utc_now
from .config import agent_is_enabled, load_settings, source_is_enabled, update_settings
from .db import Store
from .license import activate_license, can_record_events, deactivate_license, license_status, refresh_license
from .server import run_server
from .services import (
    configure_auto_start_services,
    install_services,
    restart_services,
    service_statuses,
    start_services,
    stop_services,
    uninstall_services,
)
from .updates import apply_update, cache_update_result, check_for_updates


DEFAULT_API = "http://127.0.0.1:8765/events"
KNOWN_AGENT_BINARIES = {
    "codex": "/Applications/Codex.app/Contents/Resources/codex",
}


def safe_cwd() -> str:
    try:
        return os.getcwd()
    except OSError:
        return str(Path.home())


class EventSink:
    def __init__(self, api_url: str = DEFAULT_API, db_path: str | None = None):
        self.api_url = api_url
        self.db_path = db_path
        self._store: Store | None = None

    def emit(self, payload: dict) -> None:
        source = str(payload.get("source") or "unknown")
        agent = str(payload.get("agent") or "unknown")
        if not source_is_enabled(source) or not agent_is_enabled(agent) or not can_record_events():
            return
        payload.setdefault("timestamp", isoformat_utc(utc_now()))
        body = json.dumps(payload).encode("utf-8")
        request = Request(
            self.api_url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=1.5) as response:
                response.read()
            return
        except (OSError, URLError):
            pass

        if self._store is None:
            self._store = Store(self.db_path)
        self._store.record_event(payload)

    def close(self) -> None:
        if self._store is not None:
            self._store.close()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in {
        "server",
        "track",
        "event",
        "claude-hook",
        "summary",
        "watch-processes",
        "watch-input",
        "watch-waiting",
        "run-services",
        "install",
        "uninstall",
        "start",
        "stop",
        "restart",
        "auto-start",
        "status",
        "open",
        "activate",
        "license",
        "update",
        "-h",
        "--help",
    }:
        command = argv
        return track_command(command=command, agent=Path(command[0]).name)

    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "handler"):
        parser.print_help()
        return 0
    return args.handler(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentwatch",
        description="Track active coding-agent time locally.",
    )
    subparsers = parser.add_subparsers(dest="command_name")

    server_parser = subparsers.add_parser("server", help="Run the local dashboard and API.")
    server_parser.add_argument("--host", default="127.0.0.1")
    server_parser.add_argument("--port", type=int, default=8765)
    server_parser.add_argument("--db", default=None, help="SQLite path. Defaults to ~/.trackmycodes.")
    server_parser.set_defaults(handler=handle_server)

    track_parser = subparsers.add_parser("track", help="Wrap and track an agent command.")
    track_parser.add_argument("--agent", default=None, help="Agent name shown in the dashboard.")
    track_parser.add_argument("--source", default="cli")
    track_parser.add_argument("--project", default=safe_cwd())
    track_parser.add_argument("--api", default=DEFAULT_API)
    track_parser.add_argument("--db", default=None)
    track_parser.add_argument("--heartbeat-seconds", type=float, default=30.0)
    track_parser.add_argument("command", nargs=argparse.REMAINDER)
    track_parser.set_defaults(handler=handle_track)

    event_parser = subparsers.add_parser("event", help="Send one collector event.")
    event_parser.add_argument("--type", required=True, dest="event_type")
    event_parser.add_argument(
        "--session-id",
        default=None,
        help="Session id. Omit for a one-off marker event that records no activity interval.",
    )
    event_parser.add_argument("--source", default="manual")
    event_parser.add_argument("--agent", default="manual")
    event_parser.add_argument(
        "--reason",
        default=None,
        help="Optional reason recorded in event metadata (e.g. approval_prompt).",
    )
    event_parser.add_argument("--project", default=safe_cwd())
    event_parser.add_argument("--api", default=DEFAULT_API)
    event_parser.add_argument("--db", default=None)
    event_parser.set_defaults(handler=handle_event)

    claude_hook_parser = subparsers.add_parser(
        "claude-hook",
        help="Bridge a Claude Code hook event (read from stdin) into a waiting marker.",
    )
    claude_hook_parser.set_defaults(handler=handle_claude_hook)

    summary_parser = subparsers.add_parser("summary", help="Print today's local summary as JSON.")
    summary_parser.add_argument("--db", default=None)
    summary_parser.set_defaults(handler=handle_summary)

    watcher_parser = subparsers.add_parser(
        "watch-processes",
        help="Watch macOS processes for active coding-agent work.",
    )
    watcher_parser.add_argument("--api", default=DEFAULT_API)
    watcher_parser.add_argument("--db", default=None)
    watcher_parser.add_argument("--bucket-id", default=None)
    watcher_parser.add_argument("--interval-seconds", type=float, default=5.0)
    watcher_parser.add_argument("--cpu-threshold", type=float, default=5.0)
    watcher_parser.add_argument(
        "--codex-ui-cpu-threshold",
        type=float,
        default=30.0,
        help="Count Codex desktop UI as active only when a renderer/app process is this busy.",
    )
    watcher_parser.add_argument(
        "--codex-ui-grace-seconds",
        type=float,
        default=15.0,
        help="Keep Codex UI-busy activity active this long after each busy renderer sample.",
    )
    watcher_parser.add_argument(
        "--gui-cpu-threshold",
        type=float,
        default=30.0,
        help=(
            "CPU%% bar for GUI/Electron agents (Cursor). Higher than --cpu-threshold "
            "so idle helper processes don't flicker the agent active."
        ),
    )
    watcher_parser.add_argument(
        "--network-threshold-bps",
        type=float,
        default=4096.0,
        help="Count an agent as working when its network throughput (in+out) meets this many bytes/sec.",
    )
    watcher_parser.add_argument(
        "--once",
        action="store_true",
        help="Scan once, emit current activity, and exit.",
    )
    watcher_parser.add_argument(
        "--count-idle",
        action="store_true",
        help="Count matching agent processes even when CPU/running-state activity is not visible.",
    )
    watcher_parser.set_defaults(handler=handle_watch_processes)

    input_parser = subparsers.add_parser(
        "watch-input",
        help="Watch frontmost macOS app input for active coding-agent work.",
    )
    input_parser.add_argument("--api", default=DEFAULT_API)
    input_parser.add_argument("--db", default=None)
    input_parser.add_argument("--bucket-id", default=None)
    input_parser.add_argument("--interval-seconds", type=float, default=2.0)
    input_parser.add_argument("--idle-threshold-seconds", type=float, default=4.0)
    input_parser.add_argument(
        "--once",
        action="store_true",
        help="Scan once, emit current input activity, and exit.",
    )
    input_parser.set_defaults(handler=handle_watch_input)

    waiting_parser = subparsers.add_parser(
        "watch-waiting",
        help="Watch for foreground waiting time after recent agent work.",
    )
    waiting_parser.add_argument("--api", default=DEFAULT_API)
    waiting_parser.add_argument("--db", default=None)
    waiting_parser.add_argument("--bucket-id", default=None)
    waiting_parser.add_argument("--interval-seconds", type=float, default=5.0)
    waiting_parser.add_argument("--idle-threshold-seconds", type=float, default=8.0)
    waiting_parser.add_argument("--busy-cpu-threshold", type=float, default=30.0)
    waiting_parser.add_argument("--waiting-window-seconds", type=float, default=240.0)
    waiting_parser.add_argument(
        "--once",
        action="store_true",
        help="Scan once, emit current waiting activity, and exit.",
    )
    waiting_parser.set_defaults(handler=handle_watch_waiting)

    run_services_parser = subparsers.add_parser("run-services", help="Run all TrackMyCodes background services.")
    run_services_parser.add_argument("--db", default=None)
    run_services_parser.set_defaults(handler=handle_run_services)

    install_parser = subparsers.add_parser("install", help="Install and start macOS LaunchAgents.")
    install_parser.add_argument("--binary", default=None, help="Path to the agentwatch executable.")
    install_parser.add_argument("--no-start", action="store_true", help="Write LaunchAgents without starting them.")
    install_parser.set_defaults(handler=handle_install)

    uninstall_parser = subparsers.add_parser("uninstall", help="Stop and remove macOS LaunchAgents.")
    uninstall_parser.add_argument("--delete-data", action="store_true", help="Also delete ~/.trackmycodes.")
    uninstall_parser.set_defaults(handler=handle_uninstall)

    start_parser = subparsers.add_parser("start", help="Start TrackMyCodes services for this login session.")
    start_parser.add_argument("--binary", default=None, help="Path to the agentwatch executable.")
    start_parser.set_defaults(handler=handle_start)
    subparsers.add_parser("stop", help="Stop TrackMyCodes services.").set_defaults(handler=handle_stop)
    subparsers.add_parser("restart", help="Restart TrackMyCodes services.").set_defaults(handler=handle_restart)
    auto_start_parser = subparsers.add_parser("auto-start", help="Configure helper auto-start at login.")
    auto_start_parser.add_argument("state", choices=["on", "off"])
    auto_start_parser.add_argument("--binary", default=None, help="Path to the agentwatch executable.")
    auto_start_parser.set_defaults(handler=handle_auto_start)
    subparsers.add_parser("status", help="Print service and license status as JSON.").set_defaults(handler=handle_status)
    subparsers.add_parser("open", help="Open the local dashboard.").set_defaults(handler=handle_open)

    activate_parser = subparsers.add_parser("activate", help="Activate a TrackMyCodes license key.")
    activate_parser.add_argument("license_key")
    activate_parser.set_defaults(handler=handle_activate)

    subparsers.add_parser("license", help="Print local license status as JSON.").set_defaults(handler=handle_license)

    update_parser = subparsers.add_parser("update", help="Update commands.")
    update_subparsers = update_parser.add_subparsers(dest="update_command")
    update_check_parser = update_subparsers.add_parser("check", help="Check for TrackMyCodes updates.")
    update_check_parser.add_argument("--manifest-url", default=None)
    update_check_parser.set_defaults(handler=handle_update_check)
    update_apply_parser = update_subparsers.add_parser("apply", help="Download and install the latest TrackMyCodes update.")
    update_apply_parser.add_argument("--manifest-url", default=None)
    update_apply_parser.set_defaults(handler=handle_update_apply)

    return parser


def handle_server(args: argparse.Namespace) -> int:
    run_server(args.host, args.port, args.db)
    return 0


def handle_track(args: argparse.Namespace) -> int:
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise SystemExit("agentwatch track needs a command, for example: agentwatch track -- codex")

    agent = args.agent or Path(command[0]).name
    return track_command(
        command=command,
        agent=agent,
        source=args.source,
        project_path=args.project,
        api=args.api,
        db_path=args.db,
        heartbeat_seconds=args.heartbeat_seconds,
    )


def handle_event(args: argparse.Namespace) -> int:
    sink = EventSink(args.api, args.db)
    metadata: dict = {"manual": True}
    reason = getattr(args, "reason", None)
    if reason:
        metadata["reason"] = reason
    try:
        sink.emit(
            {
                "type": args.event_type,
                "session_id": args.session_id,
                "source": args.source,
                "agent": args.agent,
                "project_path": args.project,
                "metadata": metadata,
            }
        )
    finally:
        sink.close()
    return 0


def handle_claude_hook(args: argparse.Namespace) -> int:
    from .claude_hook import run_claude_hook

    return run_claude_hook(sys.stdin.read())


def handle_summary(args: argparse.Namespace) -> int:
    store = Store(args.db)
    try:
        print(json.dumps(store.summary_for_date(), indent=2))
    finally:
        store.close()
    return 0


def handle_watch_processes(args: argparse.Namespace) -> int:
    from .process_watcher import run_process_watcher

    return run_process_watcher(args)


def handle_watch_input(args: argparse.Namespace) -> int:
    from .input_watcher import run_input_watcher

    return run_input_watcher(args)


def handle_watch_waiting(args: argparse.Namespace) -> int:
    from .waiting_watcher import run_waiting_watcher

    return run_waiting_watcher(args)


def handle_run_services(args: argparse.Namespace) -> int:
    from .supervisor import run_services

    return run_services(args.db)


def handle_install(args: argparse.Namespace) -> int:
    _print_json(install_services(binary_path=args.binary, start=not args.no_start))
    print("Dashboard: http://127.0.0.1:8765")
    return 0


def handle_uninstall(args: argparse.Namespace) -> int:
    _print_json(uninstall_services(delete_data=args.delete_data))
    return 0


def handle_start(args: argparse.Namespace) -> int:
    _print_json(start_services(binary_path=args.binary))
    return 0


def handle_stop(_args: argparse.Namespace) -> int:
    _print_json(stop_services())
    return 0


def handle_restart(_args: argparse.Namespace) -> int:
    _print_json(restart_services())
    return 0


def handle_auto_start(args: argparse.Namespace) -> int:
    _print_json(configure_auto_start_services(enabled=args.state == "on", binary_path=args.binary))
    return 0


def handle_status(_args: argparse.Namespace) -> int:
    _print_json({"license": license_status().to_dict(), "services": service_statuses()})
    return 0


def handle_open(_args: argparse.Namespace) -> int:
    settings = load_settings()
    webbrowser.open(str(settings.get("dashboard_url") or "http://127.0.0.1:8765"))
    return 0


def handle_activate(args: argparse.Namespace) -> int:
    _print_json(activate_license(args.license_key))
    return 0


def handle_license(_args: argparse.Namespace) -> int:
    _print_json(license_status().to_dict())
    return 0


def handle_update_check(args: argparse.Namespace) -> int:
    settings = load_settings()
    manifest_url = args.manifest_url or (settings.get("updates") or {}).get("manifest_url")
    result = check_for_updates(manifest_url)
    update_settings({"updates": {"last_checked_at": isoformat_utc(utc_now())}})
    _print_json(result.to_dict())
    return 0


def handle_update_apply(args: argparse.Namespace) -> int:
    settings = load_settings()
    manifest_url = args.manifest_url or (settings.get("updates") or {}).get("manifest_url")
    result = check_for_updates(manifest_url)
    if result.checked:
        cache_update_result(result)
    if not result.update_available:
        _print_json({"ok": False, "reason": "no_update", "error": result.error})
        return 0
    _print_json(apply_update(result))
    return 0


def track_command(
    *,
    command: list[str],
    agent: str,
    source: str = "cli",
    project_path: str | None = None,
    api: str = DEFAULT_API,
    db_path: str | None = None,
    heartbeat_seconds: float = 30.0,
) -> int:
    session_id = str(uuid.uuid4())
    project = project_path or os.getcwd()
    resolved_command = resolve_command(command)
    sink = EventSink(api, db_path)

    if should_use_pty():
        return track_interactive_command(
            command=resolved_command,
            display_command=command,
            session_id=session_id,
            agent=agent,
            source=source,
            project=project,
            sink=sink,
            heartbeat_seconds=heartbeat_seconds,
        )

    return track_piped_command(
        command=resolved_command,
        display_command=command,
        session_id=session_id,
        agent=agent,
        source=source,
        project=project,
        sink=sink,
        heartbeat_seconds=heartbeat_seconds,
    )


def resolve_command(command: list[str]) -> list[str]:
    if not command:
        return command

    executable = command[0]
    if shutil.which(executable):
        return command

    known = KNOWN_AGENT_BINARIES.get(executable)
    if known and Path(known).is_file():
        return [known, *command[1:]]

    return command


def should_use_pty() -> bool:
    return os.name == "posix" and sys.stdin.isatty() and sys.stdout.isatty()


def track_piped_command(
    *,
    command: list[str],
    display_command: list[str],
    session_id: str,
    agent: str,
    source: str,
    project: str,
    sink: EventSink,
    heartbeat_seconds: float,
) -> int:
    try:
        process = subprocess.Popen(
            command,
            cwd=project if Path(project).is_dir() else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=1,
            text=True,
        )
    except FileNotFoundError:
        sink.close()
        print(f"agentwatch: command not found: {command[0]}", file=sys.stderr)
        return 127

    sink.emit(
        {
            "type": "session_started",
            "session_id": session_id,
            "source": source,
            "agent": agent,
            "project_path": project,
            "metadata": {"command": display_command},
        }
    )

    def pipe_reader(stream, target, stream_name: str) -> None:
        for line in stream:
            target.write(line)
            target.flush()
            sink.emit(
                {
                    "type": "output_seen",
                    "session_id": session_id,
                    "source": source,
                    "agent": agent,
                    "project_path": project,
                    "metadata": {"stream": stream_name, "bytes": len(line.encode("utf-8"))},
                }
            )

    import threading

    stdout_thread = threading.Thread(target=pipe_reader, args=(process.stdout, sys.stdout, "stdout"), daemon=True)
    stderr_thread = threading.Thread(target=pipe_reader, args=(process.stderr, sys.stderr, "stderr"), daemon=True)
    stdout_thread.start()
    stderr_thread.start()

    exit_status = process.wait()
    stdout_thread.join(timeout=2)
    stderr_thread.join(timeout=2)
    if process.stdout:
        process.stdout.close()
    if process.stderr:
        process.stderr.close()
    sink.emit(
        {
            "type": "session_ended",
            "session_id": session_id,
            "source": source,
            "agent": agent,
            "project_path": project,
            "metadata": {
                "exit_status": exit_status,
                "ended_by": "process_exit",
            },
        }
    )
    sink.close()
    return exit_status


def track_interactive_command(
    *,
    command: list[str],
    display_command: list[str],
    session_id: str,
    agent: str,
    source: str,
    project: str,
    sink: EventSink,
    heartbeat_seconds: float,
) -> int:
    master_fd: int | None = None
    slave_fd: int | None = None
    stdin_fd = sys.stdin.fileno()
    stdout_fd = sys.stdout.fileno()
    old_stdin = termios.tcgetattr(stdin_fd)
    process: subprocess.Popen | None = None
    resize_handler = None
    previous_resize_handler = None

    try:
        master_fd, slave_fd = pty.openpty()
        set_pty_size(master_fd)

        process = subprocess.Popen(
            command,
            cwd=project if Path(project).is_dir() else None,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            close_fds=True,
        )
    except FileNotFoundError:
        sink.close()
        if master_fd is not None:
            os.close(master_fd)
        if slave_fd is not None:
            os.close(slave_fd)
        print(f"agentwatch: command not found: {display_command[0]}", file=sys.stderr)
        return 127

    os.close(slave_fd)
    slave_fd = None

    sink.emit(
        {
            "type": "session_started",
            "session_id": session_id,
            "source": source,
            "agent": agent,
            "project_path": project,
            "metadata": {"command": display_command, "tty": True},
        }
    )

    def handle_resize(_signum, _frame) -> None:
        if master_fd is not None:
            set_pty_size(master_fd)

    previous_resize_handler = signal.getsignal(signal.SIGWINCH)
    resize_handler = handle_resize
    signal.signal(signal.SIGWINCH, resize_handler)

    try:
        tty.setraw(stdin_fd)
        while process.poll() is None:
            readable, _, _ = select.select([master_fd, stdin_fd], [], [], 0.1)
            if master_fd in readable:
                chunk = read_pty(master_fd)
                if not chunk:
                    break
                os.write(stdout_fd, chunk)
                sink.emit(
                    {
                        "type": "output_seen",
                        "session_id": session_id,
                        "source": source,
                        "agent": agent,
                        "project_path": project,
                        "metadata": {"stream": "tty", "bytes": len(chunk)},
                    }
                )
            if stdin_fd in readable:
                user_input = os.read(stdin_fd, 4096)
                if user_input:
                    os.write(master_fd, user_input)
                    sink.emit(
                        {
                            "type": "heartbeat",
                            "session_id": session_id,
                            "source": source,
                            "agent": agent,
                            "project_path": project,
                            "metadata": {"stream": "stdin", "bytes": len(user_input), "tty": True},
                        }
                    )

        while True:
            chunk = read_pty(master_fd)
            if not chunk:
                break
            os.write(stdout_fd, chunk)
            sink.emit(
                {
                    "type": "output_seen",
                    "session_id": session_id,
                    "source": source,
                    "agent": agent,
                    "project_path": project,
                    "metadata": {"stream": "tty", "bytes": len(chunk)},
                }
            )
    finally:
        termios.tcsetattr(stdin_fd, termios.TCSADRAIN, old_stdin)
        signal.signal(signal.SIGWINCH, previous_resize_handler)
        if master_fd is not None:
            os.close(master_fd)
        if slave_fd is not None:
            os.close(slave_fd)

    exit_status = process.wait()
    sink.emit(
        {
            "type": "session_ended",
            "session_id": session_id,
            "source": source,
            "agent": agent,
            "project_path": project,
            "metadata": {
                "exit_status": exit_status,
                "ended_by": "process_exit",
                "tty": True,
            },
        }
    )
    sink.close()
    return exit_status


def read_pty(master_fd: int) -> bytes:
    try:
        return os.read(master_fd, 4096)
    except OSError as exc:
        if exc.errno == errno.EIO:
            return b""
        raise


def set_pty_size(master_fd: int) -> None:
    try:
        import fcntl
        import struct

        size = shutil.get_terminal_size(fallback=(120, 40))
        packed = struct.pack("HHHH", size.lines, size.columns, 0, 0)
        fcntl.ioctl(master_fd, termios.TIOCSWINSZ, packed)
    except OSError:
        return


def _print_json(payload: dict) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


if __name__ == "__main__":
    raise SystemExit(main())
