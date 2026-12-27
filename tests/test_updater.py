import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clipforge import updater


def fake_release(tag="v2026.12.29.1", size=4):
    return {"tag_name": tag, "assets": [
        {"name": "ClipForge.exe", "size": size,
         "browser_download_url": "https://example.test/ClipForge.exe"}]}


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class UpdaterTests(unittest.TestCase):
    def test_version_compare(self):
        self.assertTrue(updater.is_newer("v2026.12.29", "2026.12.28.2"))
        self.assertTrue(updater.is_newer("2026.12.28.3", "2026.12.28.2"))
        self.assertFalse(updater.is_newer("2026.12.28.2", "2026.12.28.2"))
        self.assertFalse(updater.is_newer("v1.0", "2026.12.28.2"))
        self.assertFalse(updater.is_newer("", "2026.12.28.2"))

    def test_missing_repo_is_graceful(self):
        def fetch(url):
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
        st = updater.check_for_update(fetch=fetch)
        self.assertEqual(st["status"], "no_repo")
        self.assertFalse(st["update_available"])
        self.assertIn("swahmadkhan-netizen/clipforge", st["message"])

    def test_offline_is_graceful(self):
        def fetch(url):
            raise urllib.error.URLError("no dns")
        st = updater.check_for_update(fetch=fetch)
        self.assertEqual(st["status"], "error")
        self.assertFalse(st["update_available"])

    def test_up_to_date_and_no_asset(self):
        st = updater.check_for_update(
            fetch=lambda u: fake_release("v2026.12.28.2"))
        self.assertEqual(st["status"], "up_to_date")
        st = updater.check_for_update(fetch=lambda u: {
            "tag_name": "v2999.1.1", "assets": []})
        self.assertEqual(st["status"], "no_asset")

    def test_update_available(self):
        seen = []
        st = updater.check_for_update(
            fetch=lambda u: seen.append(u) or fake_release())
        self.assertTrue(st["update_available"])
        self.assertIn("repos/swahmadkhan-netizen/clipforge/releases/latest",
                      seen[0])

    def test_download_verifies_exe(self):
        with tempfile.TemporaryDirectory() as d:
            dest = updater.download_update(
                "https://example.test/ClipForge.exe", d, expected_size=4,
                opener=lambda req, timeout=0: FakeResp(b"MZxx"))
            self.assertEqual(dest.read_bytes(), b"MZxx")
            with self.assertRaises(IOError):
                updater.download_update(
                    "https://example.test/x", d, expected_size=99,
                    opener=lambda req, timeout=0: FakeResp(b"MZxx"))
            with self.assertRaises(IOError):
                updater.download_update(
                    "https://example.test/x", d,
                    opener=lambda req, timeout=0: FakeResp(b"nope"))

    def test_apply_frozen_downloads_and_spawns_replacer(self):
        with tempfile.TemporaryDirectory() as d:
            calls = []
            st = updater.apply_update(
                d, fetch=lambda u: fake_release(),
                opener=lambda req, timeout=0: FakeResp(b"MZxx"),
                popen=lambda cmd, **kw: calls.append(cmd),
                frozen=True, target_exe=str(Path(d) / "ClipForge.exe"))
            self.assertEqual(st["status"], "restarting")
            self.assertEqual(len(calls), 1)
            self.assertIn("powershell.exe", calls[0][0])
            script = Path(d) / "update" / "clipforge-update.ps1"
            text = script.read_text()
            self.assertIn("Wait-Process", text)
            self.assertIn("Copy-Item", text)
            self.assertIn("Start-Process", text)

    def test_apply_from_source_does_not_replace(self):
        with tempfile.TemporaryDirectory() as d:
            st = updater.apply_update(d, fetch=lambda u: fake_release(),
                                      frozen=False)
            self.assertEqual(st["status"], "dev_mode")

    def test_frontend_has_update_button(self):
        html = (Path(__file__).parent.parent / "frontend"
                / "index.html").read_text(encoding="utf-8")
        self.assertIn("Check for updates", html)
        self.assertIn("/api/update/check", html)
        self.assertIn("/api/update/apply", html)


if __name__ == "__main__":
    unittest.main()
