"""Startup robustness regressions (v2026.12.28.9): updater loop
guard, crash log, window quick-return, lock holder logging."""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clipforge import desktop, startuplog, updater
from clipforge.paths import SingleInstance

ROOT = Path(__file__).parent.parent


def fake_release(tag="v2026.12.29.1", size=4):
    return {"tag_name": tag, "assets": [
        {"name": "ClipForge.exe", "size": size,
         "browser_download_url": "https://example.test/ClipForge.exe"}]}


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class UpdaterLoopGuardTests(unittest.TestCase):
    def test_auto_apply_blocked_after_same_tag_attempt(self):
        with tempfile.TemporaryDirectory() as d:
            updater.record_update_attempt(d, "v2026.12.29.1")
            self.assertTrue(
                updater.loop_guard_blocks(d, "v2026.12.29.1"))
            st = updater.apply_update(
                d, fetch=lambda u: fake_release(), frozen=True,
                auto=True,
                opener=lambda req, timeout=0: FakeResp(b"MZxx"),
                popen=lambda cmd, **kw: self.fail("must not spawn"))
            self.assertEqual(st["status"], "loop_guard")
            self.assertFalse(st["update_available"])

    def test_newer_tag_not_blocked_and_manual_still_works(self):
        with tempfile.TemporaryDirectory() as d:
            updater.record_update_attempt(d, "v2026.12.29.1")
            self.assertFalse(
                updater.loop_guard_blocks(d, "v2026.12.30.1"))
            calls = []
            st = updater.apply_update(
                d, fetch=lambda u: fake_release(), frozen=True,
                auto=False,  # manual Settings apply overrides guard
                opener=lambda req, timeout=0: FakeResp(b"MZxx"),
                popen=lambda cmd, **kw: calls.append(cmd),
                target_exe=str(Path(d) / "ClipForge.exe"))
            self.assertEqual(st["status"], "restarting")
            self.assertEqual(len(calls), 1)

    def test_attempt_recorded_before_replace_and_helper_verifies(self):
        with tempfile.TemporaryDirectory() as d:
            st = updater.apply_update(
                d, fetch=lambda u: fake_release(), frozen=True,
                auto=True,
                opener=lambda req, timeout=0: FakeResp(b"MZxx"),
                popen=lambda cmd, **kw: None,
                target_exe=str(Path(d) / "ClipForge.exe"))
            self.assertEqual(st["status"], "restarting")
            attempt = updater.read_update_attempt(d)
            self.assertEqual(attempt["target_tag"], "v2026.12.29.1")
            script = (Path(d) / "update"
                      / "clipforge-update.ps1").read_text()
            self.assertIn("copy verified", script)
            self.assertIn(".bak", script)
            self.assertIn("CLIPFORGE_JUST_UPDATED", script)
            self.assertIn("update.log", script)
            # Next startup, still older than tag: guard blocks loop.
            st2 = updater.apply_update(
                d, fetch=lambda u: fake_release(), frozen=True,
                auto=True,
                opener=lambda req, timeout=0: FakeResp(b"MZxx"),
                popen=lambda cmd, **kw: self.fail("loop!"))
            self.assertEqual(st2["status"], "loop_guard")


class StartupLogTests(unittest.TestCase):
    def test_log_and_exception_written(self):
        with tempfile.TemporaryDirectory() as d:
            startuplog.log_startup("boot test", data_dir=d)
            try:
                raise RuntimeError("boom-startup")
            except RuntimeError:
                startuplog.log_exception("startup crash", data_dir=d)
            text = (Path(d) / "startup.log").read_text()
            self.assertIn("boot test", text)
            self.assertIn("boom-startup", text)
            self.assertIn("pid=", text)

    def test_app_logs_stages_and_keeps_external_window_alive(self):
        src = (ROOT / "clipforge_app.py").read_text(encoding="utf-8")
        self.assertIn("startup.log", src)
        self.assertIn("install_crash_hooks", src)
        self.assertIn("holder_pid", src)
        self.assertIn("edge-delegated", src)
        self.assertIn("CLIPFORGE_JUST_UPDATED", src)
        self.assertIn("log_exception", src)


class WindowQuickReturnTests(unittest.TestCase):
    def test_edge_delegation_reported_not_closed(self):
        proc = mock.Mock()
        proc.wait.return_value = 0  # launcher exits immediately
        with mock.patch.object(desktop, "find_edge",
                               return_value=r"C:\Edge\msedge.exe"), \
                mock.patch.object(desktop.subprocess, "Popen",
                                  return_value=proc):
            mode = desktop.open_window("http://127.0.0.1:8765",
                                       mode="edge")
        self.assertEqual(mode, "edge-delegated")

    def test_lock_holder_pid(self):
        with tempfile.TemporaryDirectory() as d:
            a = SingleInstance(d)
            self.assertTrue(a.acquire())
            self.assertEqual(a.holder_pid(), os.getpid())
            a.release()


if __name__ == "__main__":
    unittest.main()
