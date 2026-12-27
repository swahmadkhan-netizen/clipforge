import json, os, threading, unittest, urllib.request
from unittest import mock
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clipforge import desktop, server as server_mod

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class QuitTests(unittest.TestCase):
    def tearDown(self):
        server_mod.set_quit_handler(None)
        server_mod._quitting = False
        desktop._active["window"] = desktop._active["proc"] = None

    def test_frontend_ctrl_q_shortcut_without_hint_text(self):
        with open(os.path.join(ROOT, "frontend", "index.html"),
                  encoding="utf-8") as f:
            html = f.read()
        self.assertIn("addEventListener('keydown'", html)
        self.assertIn("e.ctrlKey", html)
        self.assertIn("k==='q'", html)
        self.assertIn("k==='r'", html)
        self.assertIn("/api/restart", html)
        self.assertNotIn("to restart", html)
        self.assertIn("/api/quit", html)
        # Shortcut works, but no hint text in the UI (user knows it).
        self.assertNotIn("to quit", html)
        self.assertNotIn("quit-hint", html)

    def test_api_quit_closes_window_and_shuts_down_server(self):
        closed = threading.Event()
        server_mod.set_quit_handler(closed.set)
        srv = server_mod.create_server(0)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/quit", data=b"{}",
            headers={"Content-Type": "application/json"}, method="POST")
        with mock.patch.object(server_mod, "log", lambda *a, **k: None), \
                urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(json.loads(r.read()),
                             {"ok": True, "quitting": True})
            self.assertTrue(closed.wait(5))       # window-close handler ran
            thread.join(5)
            self.assertFalse(thread.is_alive())    # server shut down cleanly
            # second quit is a no-op (guarded, no error, handler not re-run)
            calls = []
            server_mod.set_quit_handler(lambda: calls.append(1))
            server_mod._do_quit(srv)
            self.assertEqual(calls, [])

    def test_relaunch_command_exe_and_source(self):
        self.assertEqual(
            server_mod.relaunch_command(["--no-window"], r"C:\ClipForge.exe", True),
            [r"C:\ClipForge.exe", "--no-window"])
        cmd = server_mod.relaunch_command([], "/usr/bin/python3", False)
        self.assertTrue(cmd[1].endswith("clipforge_app.py"))

    def test_api_restart_spawns_replacement_and_shuts_down(self):
        spawned = []
        srv = server_mod.create_server(0)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/restart", data=b"{}",
            headers={"Content-Type": "application/json"}, method="POST")
        with mock.patch.object(server_mod, "log", lambda *a, **k: None), \
                mock.patch.object(server_mod, "spawn_replacement",
                                  lambda: spawned.append(1)), \
                urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(json.loads(r.read()),
                             {"ok": True, "restarting": True})
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(spawned, [1])

    def test_close_window_destroys_webview_window(self):
        window = mock.Mock()
        desktop._active["window"] = window
        self.assertTrue(desktop.close_window())
        window.destroy.assert_called_once_with()
        self.assertIsNone(desktop._active["window"])
        self.assertFalse(desktop.close_window())   # nothing left to close

    def test_close_window_terminates_edge_proc(self):
        proc = mock.Mock()
        proc.poll.return_value = None              # still running
        desktop._active["proc"] = proc
        self.assertTrue(desktop.close_window())
        proc.terminate.assert_called_once_with()
        self.assertIsNone(desktop._active["proc"])


if __name__ == "__main__":
    unittest.main()
