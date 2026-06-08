import json
import tempfile
import unittest
from pathlib import Path

from trackmycodes.config import load_settings


class BillingUrlTests(unittest.TestCase):
    def test_stale_persisted_domain_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            cfg.write_text(json.dumps({
                "billing": {
                    "site_url": "https://trackmycodes.com",
                    "checkout_url": "https://trackmycodes.com/pricing",
                    "portal_url": "",
                    "docs_url": "https://trackmycodes.com/docs",
                    "download_url": "https://trackmycodes.com/download",
                }
            }))
            billing = load_settings(cfg)["billing"]
            self.assertEqual(billing["site_url"], "https://trackmy.codes")
            self.assertEqual(billing["portal_url"], "https://trackmy.codes/billing")
            self.assertEqual(billing["checkout_url"], "https://trackmy.codes/pricing")


if __name__ == "__main__":
    unittest.main()
