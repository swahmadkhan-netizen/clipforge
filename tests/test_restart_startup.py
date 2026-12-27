"""Ctrl+R reopen + slow-startup regressions (v2026.12.28.10)."""
import os, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clipforge import automation, downloader, server as server_mod, updater
from clipforge.paths import SingleInstance

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class RestartTests(unittest.TestCase):
    def test_spawn_replacement_detached_windows(self):
        calls = []
        server_mod.spawn_replacement(
            popen=lambda cmd, **kw: calls.append((cmd, kw)), _os_name="nt")
        cmd, kw = calls[0]
        flags = kw["creationflags"]
        self.assertTrue(flags & server_mod._DETACHED_PROCESS)
        self.assertTrue(flags & server_mod._CREATE_NEW_PROCESS_GROUP)
        self.assertTrue(flags & server_mod._CREATE_BREAKAWAY_FROM_JOB)
        self.assertIs(kw["stdin"], subprocess.DEVNULL)
        self.assertIs(kw["stdout"], subprocess.DEVNULL)
        self.assertIs(kw["stderr"], subprocess.DEVNULL)
        self.assertTrue(kw["close_fds"])
        self.assertEqual(kw["env"]["CLIPFORGE_RESTART"], "1")

    def test_spawn_replacement_breakaway_forbidden_falls_back(self):
        calls = []

        def popen(cmd, **kw):
            calls.append(kw)
            if kw["creationflags"] & server_mod._CREATE_BREAKAWAY_FROM_JOB:
                raise OSError("breakaway forbidden")
            return object()

        server_mod.spawn_replacement(popen=popen, _os_name="nt")
        self.assertEqual(len(calls), 2)
        self.assertFalse(
            calls[1]["creationflags"] & server_mod._CREATE_BREAKAWAY_FROM_JOB)
        self.assertTrue(calls[1]["creationflags"] & server_mod._DETACHED_PROCESS)

    def test_replacement_cwd_is_exe_dir_when_frozen(self):
        cwd = server_mod._replacement_cwd(
            executable=r"C:\Users\x\OneDrive\Desktop\ClipForge.exe",
            frozen=True)
        self.assertTrue(cwd.endswith("Desktop"))
        self.assertEqual(server_mod._replacement_cwd(frozen=False),
                         server_mod.ROOT)

    def test_lock_retry_waits_for_old_process_to_release(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = SingleInstance(d), SingleInstance(d)
            self.assertTrue(a.acquire())
            threading.Timer(0.4, a.release).start()
            t0 = time.monotonic()
            self.assertTrue(b.acquire_retry(timeout_s=5, poll_s=0.05))
            self.assertGreaterEqual(time.monotonic() - t0, 0.35)
            b.release()

    def test_lock_retry_gives_up_after_timeout(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = SingleInstance(d), SingleInstance(d)
            self.assertTrue(a.acquire())
            self.assertFalse(b.acquire_retry(timeout_s=0.3, poll_s=0.05))
            a.release()

    def test_app_watchdog_and_lock_retry_wired(self):
        with open(os.path.join(ROOT, "clipforge_app.py"),
                  encoding="utf-8") as f:
            src = f.read()
        self.assertIn("acquire_retry", src)
        self.assertIn("QUIT_WATCHDOG_S", src)
        self.assertIn("_hard_exit", src)
        self.assertIn("lock.release()", src)
        self.assertNotIn("wait_for_server", src)  # window first, no poll
        self.assertIn("delay_s=UPDATE_CHECK_DELAY_S", src)

    def test_update_helper_relaunch_marks_restart(self):
        from pathlib import Path
        script = updater._helper_script(123, Path("new.exe"), Path("old.exe"))
        self.assertIn("CLIPFORGE_RESTART", script)
        self.assertIn("Start-Process", script)


class StartupDeferralTests(unittest.TestCase):
    def test_auto_loop_first_cycle_deferred(self):
        loop = automation.AutoLoop(queue=mock.Mock(), data_dir=tempfile.mkdtemp())
        ran = threading.Event()
        with mock.patch.object(automation, "poll_once",
                               lambda *a, **k: ran.set() or {}), \
                mock.patch.object(automation, "load_settings",
                                  lambda d=None: {"auto": True,
                                                  "poll_minutes": 30}), \
                mock.patch.object(automation, "process_pending_links",
                                  lambda *a, **k: {}):
            loop.queue.run_all = lambda: None
            loop.start(initial_delay_s=0.6)
            time.sleep(0.2)
            self.assertFalse(ran.is_set())   # window gets startup first
            self.assertTrue(ran.wait(3))     # then watcher runs
            loop.stop()

    def test_create_server_defers_loop_by_default(self):
        with mock.patch.object(server_mod.LOOP, "start") as start, \
                mock.patch.object(server_mod, "load_settings",
                                  lambda: {"auto": True, "channel_name": "x",
                                           "posts_per_day": 10}), \
                mock.patch.object(server_mod, "log", lambda *a, **k: None):
            srv = server_mod.create_server(0)
            srv.server_close()
            start.assert_called_once_with(
                initial_delay_s=server_mod.STARTUP_LOOP_DELAY_S)
            self.assertGreaterEqual(server_mod.STARTUP_LOOP_DELAY_S, 10)

    def test_tools_status_cached_no_reimport(self):
        downloader._tools_cache = None
        with mock.patch.object(downloader, "yt_dlp_status",
                               return_value={"ok": True, "version": "1"}) as y, \
                mock.patch.object(downloader, "ffmpeg_status",
                                  return_value={"ok": True}):
            downloader.tools_status()
            downloader.tools_status()
            self.assertEqual(y.call_count, 1)
        downloader._tools_cache = None

    def test_version_bumped(self):
        self.assertEqual(updater.CURRENT_VERSION, "2026.12.28.10")
        self.assertTrue(updater.is_newer(updater.CURRENT_VERSION,
                                         "2026.12.28.7"))


if __name__ == "__main__":
    unittest.main()
