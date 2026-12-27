import os, sys, threading, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clipforge.desktop import (choose_mode, edge_app_command, find_edge,
                               wait_for_server, URL)


class DesktopTests(unittest.TestCase):
    def test_webview_preferred(self):
        self.assertEqual(choose_mode({}, webview_ok=True, edge="msedge"), "webview")

    def test_edge_fallback(self):
        self.assertEqual(choose_mode({}, webview_ok=False, edge="msedge"), "edge")

    def test_browser_last_resort(self):
        self.assertEqual(choose_mode({}, webview_ok=False, edge=None), "browser")

    def test_no_window_and_forced(self):
        self.assertEqual(choose_mode({"CLIPFORGE_NO_WINDOW": "1"},
                                     webview_ok=True), "none")
        self.assertEqual(choose_mode({"CLIPFORGE_WINDOW": "edge"},
                                     webview_ok=True), "edge")

    def test_edge_app_command(self):
        cmd = edge_app_command(r"C:\msedge.exe", URL, r"C:\data\edge-profile")
        self.assertIn(f"--app={URL}", cmd)
        self.assertTrue(any(c.startswith("--window-size=") for c in cmd))
        self.assertIn(r"--user-data-dir=C:\data\edge-profile", cmd)

    def test_find_edge(self):
        self.assertEqual(find_edge(exists=lambda p: True,
                                   which=lambda n: None),
                         r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        self.assertIsNone(find_edge(exists=lambda p: False,
                                    which=lambda n: None))

    def test_wait_for_server_real(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            self.assertTrue(wait_for_server(f"http://127.0.0.1:{port}/",
                                            timeout=5))
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
