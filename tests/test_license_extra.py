import io
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

from trackmycodes.license import license_status, save_license


class LicenseExtraTests(unittest.TestCase):
    def test_provider_status_is_passed_through(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            license_path = Path(tmpdir) / "license.json"
            # Backend surfaces the raw Stripe subscription status via
            # provider_status alongside the entitlement bucket.
            save_license(
                {
                    "status": "active",
                    "plan": "annual",
                    "provider_status": "active",
                    "license_key": "tmc_active_key_123456",
                    "last_checked_at": "2026-06-03T00:00:00Z",
                    "subscription_renews_at": "2026-06-10T00:00:00Z",
                },
                license_path,
            )
            status = license_status(license_path)
            self.assertTrue(status.entitled)
            self.assertEqual(status.to_dict()["provider_status"], "active")

    def test_provider_status_defaults_to_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            license_path = Path(tmpdir) / "license.json"
            save_license(
                {"status": "active", "plan": "lifetime", "license_key": "tmc_x", "last_checked_at": "2026-06-03T00:00:00Z"},
                license_path,
            )
            self.assertIsNone(license_status(license_path).to_dict()["provider_status"])


    def test_billing_portal_uses_stored_key(self) -> None:
        import trackmycodes.license as lic

        with tempfile.TemporaryDirectory() as tmpdir:
            license_path = Path(tmpdir) / "license.json"
            lic.save_license(
                {"status": "active", "license_key": "tmc_secret", "machine_id": "m"},
                license_path,
            )
            captured = {}

            def fake_post(url, payload):
                captured["url"] = url
                captured["payload"] = payload
                return {"url": "https://billing.stripe.test/session"}

            original = lic._post_json
            lic._post_json = fake_post
            try:
                out = lic.billing_portal_url(license_path, api_url="https://trackmy.codes/api")
            finally:
                lic._post_json = original
            self.assertEqual(out["url"], "https://billing.stripe.test/session")
            self.assertEqual(captured["url"], "https://trackmy.codes/api/billing-portal")
            self.assertEqual(captured["payload"], {"license_key": "tmc_secret"})

    def test_billing_portal_without_key_raises(self) -> None:
        import trackmycodes.license as lic

        with tempfile.TemporaryDirectory() as tmpdir:
            license_path = Path(tmpdir) / "license.json"
            lic.save_license({"status": "inactive", "machine_id": "m"}, license_path)
            with self.assertRaises(ValueError):
                lic.billing_portal_url(license_path, api_url="https://trackmy.codes/api")


    def test_refresh_sends_current_hardware_id_not_stored(self) -> None:
        # A license.json copied from another machine carries the original
        # machine_id. Refresh must send THIS machine's freshly-computed id so
        # the server's seat-limit check can reject the copy.
        import trackmycodes.license as lic

        with tempfile.TemporaryDirectory() as tmpdir:
            license_path = Path(tmpdir) / "license.json"
            lic.save_license(
                {
                    "status": "active",
                    "plan": "annual",
                    "license_key": "tmc_copied",
                    "machine_id": "ORIGINAL_MACHINE_FROM_OTHER_HOST",
                    "last_checked_at": "2026-06-03T00:00:00Z",
                },
                license_path,
            )
            captured = {}

            def fake_post(url, payload):
                captured["payload"] = payload
                return {"status": "active", "plan": "annual"}

            orig_post = lic._post_json
            orig_mid = lic.machine_id
            orig_load = lic.load_license
            orig_save = lic.save_license
            lic._post_json = fake_post
            lic.machine_id = lambda: "THIS_MACHINE_REAL_ID"
            # refresh_license uses the default license path; point it at our temp file.
            lic.load_license = lambda *a, **k: orig_load(license_path)
            lic.save_license = lambda data, *a, **k: orig_save(data, license_path)
            try:
                lic.refresh_license(api_url="https://trackmy.codes/api")
            finally:
                lic._post_json = orig_post
                lic.machine_id = orig_mid
                lic.load_license = orig_load
                lic.save_license = orig_save

            self.assertEqual(captured["payload"]["machine_id"], "THIS_MACHINE_REAL_ID")
            self.assertNotEqual(captured["payload"]["machine_id"], "ORIGINAL_MACHINE_FROM_OTHER_HOST")

    def test_post_json_surfaces_server_error_message(self) -> None:
        # A 409 seat-limit response from the backend should reach the user as
        # the server's helpful message, not a generic "HTTP Error 409".
        import trackmycodes.license as lic

        body = io.BytesIO(
            b'{"error": "This license is already activated on another machine. '
            b'Deactivate it there first, then activate here.", "code": "seat_limit_reached"}'
        )
        error = HTTPError(
            url="https://trackmy.codes/api/activate",
            code=409,
            msg="Conflict",
            hdrs=None,
            fp=body,
        )

        original = lic.urlopen
        lic.urlopen = lambda *args, **kwargs: (_ for _ in ()).throw(error)
        try:
            with self.assertRaises(ValueError) as ctx:
                lic._post_json("https://trackmy.codes/api/activate", {"license_key": "tmc_x"})
        finally:
            lic.urlopen = original
        self.assertIn("already activated on another machine", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
