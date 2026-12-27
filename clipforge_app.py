"""ClipForge entry point (exe + python).

Opens a proper desktop window (pywebview native window; Edge app mode as
fallback) — not a browser tab. Server + automation run in the background;
closing the window or pressing Ctrl+Q in the dashboard exits cleanly.

Flags/env: --no-window / CLIPFORGE_NO_WINDOW=1 (server only),
--browser (force browser), CLIPFORGE_WINDOW=webview|edge|browser|none.
"""
import os, sys, threading, time

from clipforge.desktop import URL, close_window, open_window, wait_for_server
from clipforge.paths import DATA_DIR, SingleInstance
from clipforge.server import create_server, set_quit_handler
from clipforge.updater import startup_update_check


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--no-window" in argv:
        os.environ["CLIPFORGE_NO_WINDOW"] = "1"
    if "--browser" in argv:
        os.environ["CLIPFORGE_WINDOW"] = "browser"

    delay = float(os.environ.get("CLIPFORGE_RESTART_DELAY") or 0)
    if delay:
        time.sleep(min(delay, 10))  # let old process release lock/port
    lock = SingleInstance(DATA_DIR)
    if not lock.acquire():
        print("ClipForge is already running.", flush=True)
        return 0
    server = create_server(8765)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    wait_for_server(url)

    # Ctrl+Q in the dashboard -> /api/quit -> close window, stop server.
    quit_event = threading.Event()

    def _quit():
        quit_event.set()
        close_window()

    set_quit_handler(_quit)

    # Auto-update: check GitHub releases; if a newer exe exists it is
    # downloaded, replaces this exe and restarts (graceful if no repo).
    startup_update_check(DATA_DIR, on_restart=_quit)

    if os.environ.get("CLIPFORGE_NO_WINDOW") == "1":
        print(f"ClipForge running (no window): {url} — Ctrl+Q in the "
              "dashboard or Ctrl+C here to quit", flush=True)
        try:
            quit_event.wait()
        except KeyboardInterrupt:
            pass
        server.shutdown()
        server.server_close()
        return 0

    profile = os.path.join(DATA_DIR, "edge-profile")
    open_window(url, profile_dir=profile)  # blocks until window closes
    server.shutdown()
    server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
