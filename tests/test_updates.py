from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from trackmycodes import updates
from trackmycodes.config import load_settings
from trackmycodes.updates import apply_update, check_for_updates, download_and_verify, should_auto_check, UpdateCheck, UpdateError


class _FakeResponse:
    def __init__(self, body: str) -> None:
        self._body = body.encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


class CheckForUpdatesTests(unittest.TestCase):
    def test_parses_app_fields_and_flags_update(self) -> None:
        manifest = {
            "version": "0.2.0",
            "required": True,
            "download_url": "https://x/trackmycodes-0.2.0.whl",
            "checksum_sha256": "deadbeef",
            "app_url": "https://x/TrackMyCodes-0.2.0.app.zip",
            "app_checksum_sha256": "feedface",
            "release_notes": "notes",
        }
        with patch.object(updates, "urlopen", return_value=_FakeResponse(json.dumps(manifest))):
            result = check_for_updates("https://x/api/releases", current_version="0.1.0")
        self.assertTrue(result.checked)
        self.assertTrue(result.update_available)
        self.assertTrue(result.required)
        self.assertEqual(result.latest_version, "0.2.0")
        self.assertEqual(result.app_url, "https://x/TrackMyCodes-0.2.0.app.zip")
        self.assertEqual(result.app_checksum_sha256, "feedface")
        d = result.to_dict()
        self.assertEqual(d["app_url"], "https://x/TrackMyCodes-0.2.0.app.zip")
        self.assertEqual(d["app_checksum_sha256"], "feedface")

    def test_default_manifest_url_is_api_releases(self) -> None:
        self.assertEqual(
            updates.DEFAULT_RELEASE_MANIFEST_URL,
            "https://trackmy.codes/api/releases",
        )


class ConfigDefaultsTests(unittest.TestCase):
    def test_updates_defaults_include_cache_and_interval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(Path(tmp) / "config.json")
        upd = settings["updates"]
        self.assertEqual(upd["check_interval_hours"], 24)
        self.assertTrue(upd["check_automatically"])
        self.assertFalse(upd["update_available"])
        for key in (
            "latest_version",
            "latest_download_url",
            "latest_checksum_sha256",
            "latest_app_url",
            "latest_app_checksum_sha256",
            "latest_release_notes",
        ):
            self.assertIn(key, upd)
            self.assertIsNone(upd[key])


class DownloadVerifyTests(unittest.TestCase):
    def _write(self, path: Path, data: bytes) -> str:
        path.write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    def test_downloads_and_verifies_checksum(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.bin"
            digest = self._write(src, b"hello-wheel")
            dest = Path(tmp) / "out" / "dl.bin"
            result = download_and_verify(src.as_uri(), digest, dest)
            self.assertEqual(result, dest)
            self.assertEqual(dest.read_bytes(), b"hello-wheel")

    def test_checksum_mismatch_raises_and_cleans_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.bin"
            self._write(src, b"hello-wheel")
            dest = Path(tmp) / "dl.bin"
            with self.assertRaises(UpdateError):
                download_and_verify(src.as_uri(), "0" * 64, dest)
            self.assertFalse(dest.exists())


class ApplyUpdateTests(unittest.TestCase):
    def _result(self, **kw) -> UpdateCheck:
        base = dict(
            current_version="0.1.0",
            latest_version="0.2.0",
            update_available=True,
            required=False,
            download_url="https://x/w.whl",
            checksum_sha256="aa",
            app_url="https://x/a.app.zip",
            app_checksum_sha256="bb",
            release_notes=None,
            checked=True,
        )
        base.update(kw)
        return UpdateCheck(**base)

    def test_apply_runs_steps_in_order(self) -> None:
        calls = []
        with patch.object(updates, "download_and_verify", side_effect=lambda url, c, dest: Path(dest)) as dl, \
             patch.object(updates, "install_wheel", side_effect=lambda p: calls.append("install")) as iw, \
             patch.object(updates, "swap_app", side_effect=lambda p: calls.append("swap")) as sa, \
             patch.object(updates, "trigger_restart", side_effect=lambda: calls.append("restart")) as tr:
            outcome = apply_update(self._result())
        self.assertTrue(outcome["ok"])
        self.assertEqual(outcome["version"], "0.2.0")
        self.assertEqual(calls, ["install", "swap", "restart"])
        self.assertEqual(dl.call_count, 2)

    def test_apply_without_app_url_skips_swap(self) -> None:
        calls = []
        with patch.object(updates, "download_and_verify", side_effect=lambda url, c, dest: Path(dest)), \
             patch.object(updates, "install_wheel", side_effect=lambda p: calls.append("install")), \
             patch.object(updates, "swap_app", side_effect=lambda p: calls.append("swap")), \
             patch.object(updates, "trigger_restart", side_effect=lambda: calls.append("restart")):
            apply_update(self._result(app_url=None, app_checksum_sha256=None))
        self.assertEqual(calls, ["install", "restart"])

    def test_apply_aborts_without_download_url(self) -> None:
        with self.assertRaises(UpdateError):
            apply_update(self._result(download_url=None))

    def test_apply_refuses_unverified_wheel(self) -> None:
        with self.assertRaises(UpdateError):
            apply_update(self._result(checksum_sha256=""))

    def test_apply_refuses_unverified_app(self) -> None:
        with self.assertRaises(UpdateError):
            apply_update(self._result(app_checksum_sha256=""))


class InstallWheelTests(unittest.TestCase):
    def test_user_agentwatch_prefers_venv_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            venv_dir = Path(tmp) / "venv"
            agentwatch = venv_dir / "bin" / "agentwatch"
            agentwatch.parent.mkdir(parents=True)
            agentwatch.write_text("#!/bin/sh\n", encoding="utf-8")
            with patch.object(updates, "VENV_DIR", venv_dir):
                self.assertEqual(updates._user_agentwatch(), str(agentwatch))

    def test_install_wheel_installs_into_venv_without_user_site(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            venv_dir = Path(tmp) / "venv"
            python = venv_dir / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.write_text("#!/bin/sh\n", encoding="utf-8")
            wheel = Path(tmp) / "trackmycodes.whl"
            wheel.write_text("wheel", encoding="utf-8")
            with patch.object(updates, "VENV_DIR", venv_dir), \
                 patch.object(updates.subprocess, "run") as run:
                updates.install_wheel(wheel)
        self.assertEqual(run.call_count, 2)
        install_cmd = run.call_args_list[1].args[0]
        self.assertEqual(install_cmd[0], str(python))
        self.assertIn("install", install_cmd)
        self.assertNotIn("--user", install_cmd)


class AutoCheckGatingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 6, 2, 12, 0, tzinfo=timezone.utc)

    def test_skips_when_toggle_off(self) -> None:
        self.assertFalse(should_auto_check({"check_automatically": False}, self.now))

    def test_checks_when_never_checked(self) -> None:
        self.assertTrue(
            should_auto_check({"check_automatically": True, "last_checked_at": None}, self.now)
        )

    def test_skips_when_recently_checked(self) -> None:
        last = (self.now - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
        self.assertFalse(
            should_auto_check(
                {"check_automatically": True, "check_interval_hours": 24, "last_checked_at": last},
                self.now,
            )
        )

    def test_checks_when_interval_elapsed(self) -> None:
        last = (self.now - timedelta(hours=25)).isoformat().replace("+00:00", "Z")
        self.assertTrue(
            should_auto_check(
                {"check_automatically": True, "check_interval_hours": 24, "last_checked_at": last},
                self.now,
            )
        )


class ServerWiringTests(unittest.TestCase):
    def test_server_exposes_auto_check_loop_and_apply_import(self) -> None:
        from trackmycodes import server as tmc_server
        self.assertTrue(hasattr(tmc_server, "_auto_check_loop"))
        self.assertTrue(hasattr(tmc_server, "apply_update"))


class CliApplyTests(unittest.TestCase):
    def test_update_apply_invokes_apply_update(self) -> None:
        import argparse
        from trackmycodes import cli as tmc_cli
        fake_result = MagicMock(checked=True, update_available=True)
        with patch.object(tmc_cli, "check_for_updates", return_value=fake_result), \
             patch.object(tmc_cli, "cache_update_result"), \
             patch.object(tmc_cli, "apply_update", return_value={"ok": True, "version": "0.2.0"}) as au, \
             patch.object(tmc_cli, "_print_json"):
            rc = tmc_cli.handle_update_apply(argparse.Namespace(manifest_url=None))
        self.assertEqual(rc, 0)
        au.assert_called_once_with(fake_result)


if __name__ == "__main__":
    unittest.main()
