"""Window-hang regressions (v2026.12.28.10): pywebview/WebView2 hung
at 'opening window' and froze the PC. Windows defaults to Edge;
forced webview runs in a child killed on load timeout."""
import os, sys, time, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clipforge import desktop, updater
from clipforge.desktop import choose_mode, edge_app_command, open_webview_isolated, URL


class FakeProc:
    def __init__(self, marker=None, load_after=None, exit_code=None):
        self.marker, self.load_after, self.exit_code = marker, load_after, exit_code
        self.started = time.monotonic(); self.terminated = self.killed = False
    def poll(self):
        if self.terminated or self.killed:
            return -15
        if self.load_after is not None and time.monotonic() - self.started >= self.load_after:
            open(self.marker, "w").write("loaded"); self.load_after = None
        return self.exit_code
    def wait(self, timeout=None):
        return self.poll() if self.poll() is not None else 0
    def terminate(self): self.terminated = True
    def kill(self): self.killed = True


class WindowHangTests(unittest.TestCase):
    def test_windows_defaults_to_edge_not_webview(self):
        self.assertEqual(choose_mode({}, webview_ok=True, edge="msedge",
                                     platform="nt"), "edge")
        self.assertEqual(choose_mode({"CLIPFORGE_WINDOW": "webview"},
                                     webview_ok=True, edge="msedge",
                                     platform="nt"), "webview")
        self.assertEqual(choose_mode({}, webview_ok=True, edge="msedge",
                                     platform="posix"), "webview")

    def test_edge_resource_limits(self):
        cmd = edge_app_command(r"C:\msedge.exe", URL)
        for flag in ("--disable-gpu", "--disable-sync",
                     "--disable-background-networking",
                     "--renderer-process-limit=2"):
            self.assertIn(flag, cmd)

    def test_hung_webview_child_killed_on_timeout(self):
        proc = FakeProc()  # never loads, never exits = the freeze
        t0 = time.monotonic()
        ok = open_webview_isolated(URL, timeout=1.0,
                                   popen=lambda *a, **k: proc)
        self.assertFalse(ok)
        self.assertTrue(proc.terminated)
        self.assertLess(time.monotonic() - t0, 5)

    def test_loaded_webview_child_ok(self):
        holder = {}
        def popen(cmd, **k):
            holder["proc"] = FakeProc(marker=cmd[-1], load_after=0.1)
            return holder["proc"]
        self.assertTrue(open_webview_isolated(URL, timeout=5, popen=popen))
        self.assertFalse(holder["proc"].terminated)

    def test_quick_fail_webview_falls_back(self):
        proc = FakeProc(exit_code=1)
        self.assertFalse(open_webview_isolated(
            URL, timeout=5, popen=lambda *a, **k: proc))

    def test_version(self):
        self.assertEqual(updater.CURRENT_VERSION, "2026.12.28.10")


if __name__ == "__main__":
    unittest.main()
