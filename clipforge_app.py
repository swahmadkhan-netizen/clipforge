"""ClipForge entry point (exe + python).

Opens a proper desktop window (pywebview native window; Edge app mode as
fallback) — not a browser tab. Server + automation run in the background;
closing the window or pressing Ctrl+Q in the dashboard exits cleanly.
Ctrl+R restarts: a detached replacement is spawned first, then this
process exits for real (watchdog below), and the replacement waits for
the single-instance lock instead of giving up as "already running".

Startup order (slow-open fix): lock -> bind server -> show window.
Watcher/downloads/queue and the update check are deferred well past
window-open so they never compete with it.

Flags/env: --no-window / CLIPFORGE_NO_WINDOW=1 (server only),
--browser (force browser), CLIPFORGE_WINDOW=webview|edge|browser|none.
"""
import os, sys, threading, time

from clipforge.desktop import close_window, open_window
from clipforge.paths import DATA_DIR, SingleInstance
from clipforge.server import create_server, set_quit_handler
from clipforge.updater import startup_update_check

# Update check waits this long after launch (window first).
UPDATE_CHECK_DELAY_S = 25.0
# If quit/restart has not exited the process by then (webview destroy
# hanging, non-daemon threads, blocked shutdown), exit hard so the
# lock/port are freed and Ctrl+R's replacement can actually open.
QUIT_WATCHDOG_S = 3.5


def _hard_exit(code=0):
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(code)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--no-window" in argv:
        os.environ["CLIPFORGE_NO_WINDOW"] = "1"
    if "--browser" in argv:
        os.environ["CLIPFORGE_WINDOW"] = "browser"

    # Restart/update replacement: old process may still be closing.
    # Wait/retry for its lock (up to 30s) instead of one fixed sleep
    # then a single try that silently exited and never reopened.
    restarting = os.environ.get("CLIPFORGE_RESTART") == "1" or bool(
        os.environ.get("CLIPFORGE_RESTART_DELAY"))
    lock = SingleInstance(DATA_DIR)
    if not lock.acquire_retry(timeout_s=30.0 if restarting else 5.0):
        print("ClipForge is already running.", flush=True)
        return 0
    os.environ.pop("CLIPFORGE_RESTART", None)
    os.environ.pop("CLIPFORGE_RESTART_DELAY", None)

    # Bind/listen happens in create_server; the automation loop's first
    # watcher/download cycle is deferred inside it. No wait-for-server
    # poll before the window: the listening socket queues the window's
    # first request until serve_forever picks it up.
    server = create_server(8765)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"

    # Ctrl+Q / Ctrl+R in the dashboard -> close window, stop server,
    # and guarantee the process actually exits (frees lock + port).
    quit_event = threading.Event()

    def _quit():
        if quit_event.is_set():
            return
        quit_event.set()
        watchdog = threading.Timer(QUIT_WATCHDOG_S, _hard_exit)
        watchdog.daemon = True
        watchdog.start()
        close_window()

    set_quit_handler(_quit)

    # Auto-update: deferred check; if a newer exe exists it is
    # downloaded, replaces this exe and restarts (graceful if no repo).
    startup_update_check(DATA_DIR, on_restart=_quit,
                         delay_s=UPDATE_CHECK_DELAY_S)

    if os.environ.get("CLIPFORGE_NO_WINDOW") == "1":
        print(f"ClipForge running (no window): {url} — Ctrl+Q in the "
              "dashboard or Ctrl+C here to quit", flush=True)
        try:
            quit_event.wait()
        except KeyboardInterrupt:
            pass
    else:
        profile = os.path.join(DATA_DIR, "edge-profile")
        open_window(url, profile_dir=profile)  # blocks until window closes

    # Window closed / quit requested: shut down without ever hanging
    # here holding the single-instance lock (a zombie process was why
    # relaunching sometimes opened nothing).
    def _shutdown():
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass

    t = threading.Thread(target=_shutdown, daemon=True)
    t.start()
    t.join(timeout=2.0)
    lock.release()
    _hard_exit(0)
    return 0  # unreachable; _hard_exit never returns


if __name__ == "__main__":
    raise SystemExit(main())
