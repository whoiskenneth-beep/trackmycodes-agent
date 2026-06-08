from __future__ import annotations

import json
import mimetypes
import csv
import threading
import time
from io import StringIO
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .activity import isoformat_utc, utc_now
from .config import agent_is_enabled, load_settings, source_is_enabled, update_settings
from .db import Store
from .license import activate_license, billing_portal_url, deactivate_license, license_status, refresh_license
from .services import (
    configure_auto_start_services,
    install_services,
    restart_services,
    service_statuses,
    start_services,
    stop_services,
    uninstall_services,
)
from .updates import (
    apply_update,
    cache_update_result,
    check_for_updates,
    should_auto_check,
    UpdateError,
)


PACKAGE_WEB_ROOT = Path(__file__).resolve().parent / "web"
DEV_WEB_ROOT = Path(__file__).resolve().parent.parent / "web"
WEB_ROOT = PACKAGE_WEB_ROOT if PACKAGE_WEB_ROOT.exists() else DEV_WEB_ROOT


class TrackMyCodesHandler(BaseHTTPRequestHandler):
    store: Store

    server_version = "TrackMyCodes/0.1"

    def do_OPTIONS(self) -> None:
        self._send_empty(HTTPStatus.NO_CONTENT)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self._send_json(
                {
                    "ok": True,
                    "now": isoformat_utc(utc_now()),
                    "license": license_status().to_dict(),
                    "services": service_statuses(),
                }
            )
            return

        if parsed.path == "/settings":
            self._send_json(load_settings())
            return

        if parsed.path == "/license":
            self._send_json(license_status().to_dict())
            return

        if parsed.path == "/updates/check":
            settings = load_settings()
            manifest_url = (settings.get("updates") or {}).get("manifest_url")
            result = check_for_updates(manifest_url)
            if result.checked:
                cache_update_result(result)
            else:
                update_settings({"updates": {"last_checked_at": isoformat_utc(utc_now())}})
            self._send_json(result.to_dict())
            return

        if parsed.path == "/export":
            params = parse_qs(parsed.query)
            export_format = params.get("format", ["json"])[0]
            payload = self.store.export_data()
            if export_format == "csv":
                self._send_text(_export_csv(payload), "text/csv")
                return
            self._send_json(payload)
            return

        if parsed.path == "/summary/today":
            self._send_json(self.store.summary_for_date())
            return

        if parsed.path == "/summary":
            params = parse_qs(parsed.query)
            date_label = params.get("date", [None])[0]
            try:
                self._send_json(self.store.summary_for_date(date_label))
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/history":
            params = parse_qs(parsed.query)
            try:
                self._send_json(_history_payload(self.store, params))
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/sessions":
            params = parse_qs(parsed.query)
            date_label = params.get("date", [None])[0]
            limit = _optional_int(params.get("limit", [None])[0])
            offset = _optional_int(params.get("offset", [None])[0]) or 0
            if limit is not None:
                limit = max(1, min(limit, 100))
            try:
                self._send_json(self.store.sessions_for_date(date_label, limit=limit, offset=offset))
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/buckets":
            self._send_json(self.store.buckets())
            return

        if parsed.path == "/events/recent":
            params = parse_qs(parsed.query)
            limit = int(params.get("limit", ["50"])[0])
            self._send_json(self.store.recent_events(max(1, min(limit, 250))))
            return

        if parsed.path in {"/", "/index.html"}:
            self._send_static(WEB_ROOT / "index.html")
            return

        static_path = (WEB_ROOT / parsed.path.lstrip("/")).resolve()
        if WEB_ROOT in static_path.parents and static_path.is_file():
            self._send_static(static_path)
            return

        self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/license/activate":
            try:
                payload = self._read_json()
                self._send_json(activate_license(str(payload.get("license_key") or "")))
            except (ValueError, OSError) as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/license/deactivate":
            self._send_json(deactivate_license())
            return

        if parsed.path == "/license/refresh":
            try:
                self._send_json(refresh_license())
            except (ValueError, OSError) as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_GATEWAY)
            return

        if parsed.path == "/license/portal":
            try:
                self._send_json(billing_portal_url())
            except (ValueError, OSError) as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_GATEWAY)
            return

        if parsed.path.startswith("/control/"):
            action = parsed.path.rsplit("/", 1)[-1]
            self._send_json(_control(action))
            return

        if parsed.path == "/data/delete":
            self._send_json(self.store.delete_activity_data())
            return

        if parsed.path == "/updates/apply":
            settings = load_settings()
            manifest_url = (settings.get("updates") or {}).get("manifest_url")
            result = check_for_updates(manifest_url)
            if result.checked:
                cache_update_result(result)
            if not result.update_available:
                self._send_json({"ok": False, "reason": "no_update", "error": result.error})
                return
            try:
                self._send_json(apply_update(result))
            except UpdateError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_GATEWAY)
            except OSError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        if parsed.path not in {"/events", "/heartbeat"}:
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return

        try:
            payload = self._read_json()
            if parsed.path == "/heartbeat":
                payload.setdefault("type", "heartbeat")
            source = str(payload.get("source") or "unknown")
            agent = str(payload.get("agent") or "unknown")
            if not license_status().entitled:
                self._send_json({"ok": False, "reason": "license_not_entitled"}, status=HTTPStatus.PAYMENT_REQUIRED)
                return
            if not source_is_enabled(source):
                self._send_json({"ok": False, "reason": "source_disabled"})
                return
            if not agent_is_enabled(agent):
                self._send_json({"ok": False, "reason": "agent_disabled"})
                return
            result = self.store.record_event(payload)
        except (json.JSONDecodeError, ValueError) as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        self._send_json(result, status=HTTPStatus.CREATED)

    def do_PUT(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/settings":
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        try:
            payload = self._read_json()
            if not isinstance(payload, dict):
                raise ValueError("Settings payload must be an object.")
            self._send_json(update_settings(payload))
        except (json.JSONDecodeError, ValueError) as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

    def log_message(self, format: str, *args: object) -> None:
        return

    def _send_static(self, path: Path) -> None:
        content = path.read_bytes()
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self._send_common_headers(content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, payload: dict, status: HTTPStatus = HTTPStatus.OK) -> None:
        content = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self._send_common_headers("application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _send_text(self, content: str, content_type: str, status: HTTPStatus = HTTPStatus.OK) -> None:
        encoded = content.encode("utf-8")
        self.send_response(status)
        self._send_common_headers(content_type)
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _send_empty(self, status: HTTPStatus) -> None:
        self.send_response(status)
        self._send_common_headers("text/plain")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send_common_headers(self, content_type: str) -> None:
        self.send_header("Content-Type", content_type)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")

    def _read_json(self) -> dict:
        content_length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(content_length).decode("utf-8")
        payload = json.loads(body or "{}")
        if not isinstance(payload, dict):
            raise ValueError("JSON payload must be an object.")
        return payload


def _auto_check_loop() -> None:
    while True:
        try:
            settings = load_settings()
            updates_settings = settings.get("updates") or {}
            if should_auto_check(updates_settings, utc_now()):
                result = check_for_updates(updates_settings.get("manifest_url"))
                if result.checked:
                    cache_update_result(result)
        except Exception:
            pass
        time.sleep(3600)


def run_server(host: str, port: int, db_path: str | None = None) -> None:
    store = Store(db_path)
    handler = type("Handler", (TrackMyCodesHandler,), {"store": store})
    httpd = ThreadingHTTPServer((host, port), handler)
    print(f"TrackMyCodes is running at http://{host}:{port}")
    print(f"SQLite database: {store.path}")
    threading.Thread(target=_auto_check_loop, name="auto-check", daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping TrackMyCodes.")
    finally:
        httpd.server_close()
        store.close()


def _optional_int(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _history_payload(store: Store, params: dict[str, list[str]]) -> dict:
    start_label = params.get("start", [None])[0] or None
    end_label = params.get("end", [None])[0] or None
    return store.history_for_range(start_label, end_label)


def _control(action: str) -> dict:
    if action == "start":
        return start_services()
    if action == "stop":
        return stop_services()
    if action == "install":
        return install_services()
    if action == "uninstall":
        return uninstall_services()
    if action == "auto-start-on":
        return configure_auto_start_services(enabled=True)
    if action == "auto-start-off":
        return configure_auto_start_services(enabled=False)
    if action == "restart":
        return restart_services()
    if action == "pause":
        return update_settings({"paused": True})
    if action == "resume":
        return update_settings({"paused": False})
    return {"ok": False, "error": f"Unsupported control action: {action}"}


def _export_csv(payload: dict) -> str:
    output = StringIO()
    writer = csv.writer(output)
    for table, rows in payload.items():
        writer.writerow([table])
        if not rows:
            writer.writerow([])
            continue
        keys = sorted({key for row in rows for key in row.keys()})
        writer.writerow(keys)
        for row in rows:
            writer.writerow([json.dumps(row.get(key), sort_keys=True) if isinstance(row.get(key), (dict, list)) else row.get(key) for key in keys])
        writer.writerow([])
    return output.getvalue()
