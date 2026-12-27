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

Robust startup (.9): the windowed exe has no console, so every stage
and every crash is written to %LOCALAPPDATA%\\ClipForge\\startup.log.
Imports happen inside main() under that logger — an import failure
used to be a silent "not opening". A window mode that returns
immediately (browser fallback, Edge delegating to a running Edge)
no longer shuts the server down under the user.

Flags/env: --no-window / CLIPFORGE_NO_WINDOW=1 (server only),
--browser (force browser), CLIPFORGE_WINDOW=webview|edge|browser|none.
"""
import os
import sys
import threading


def _boot_log(message):
    """Earliest-possible log, before any clipforge import can fail."""
    try:
        from clipforge.startuplog import log_startup
        log_startup(message, data_dir=os.environ.get("CLIPFORGE_DATA"))
    except Exception:
        try:
            import time
            lad = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
            folder = os.path.join(lad, "ClipForge")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "startup.log"), "a",
                      encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} "
                        f"pid={os.getpid()} {message}\n")
        except Exception:
            pass


# Update check waits this long after launch (window first).
UPDATE_CHECK_DELAY_S = 60.0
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


def _main_inner(argv) -> int:
    from clipforge.desktop import close_window, lower_priority, open_window
    lower_priority()  # never starve/freeze the PC
    from clipforge.paths import DATA_DIR, SingleInstance
    from clipforge.server import create_server, set_quit_handler
    from clipforge.startuplog import (install_crash_hooks, log_exception,
                                      log_startup)
    from clipforge.updater import CURRENT_VERSION, startup_update_check

    def log(message):
        log_startup(message, data_dir=DATA_DIR)

    install_crash_hooks(DATA_DIR)
    log(f"start version={CURRENT_VERSION} frozen="
        f"{bool(getattr(sys, 'frozen', False))} exe={sys.executable} "
        f"argv={argv} restart_env={os.environ.get('CLIPFORGE_RESTART')} "
        f"just_updated={os.environ.get('CLIPFORGE_JUST_UPDATED')}")

    just_updated = (os.environ.get("CLIPFORGE_JUST_UPDATED") or "").strip()
    if just_updated:
        from clipforge.updater import is_newer
        if is_newer(just_updated, CURRENT_VERSION):
            # Tag/exe mismatch: replacer relaunched an exe older than
            # the release tag. The updater loop guard (attempt state)
            # stops auto-update re-applying that tag forever.
            log(f"WARNING update mismatch: tag {just_updated} but exe "
                f"is {CURRENT_VERSION}; auto-update loop guard armed")

    # Restart/update replacement: old process may still be closing.
    # Wait/retry for its lock (up to 30s) instead of one fixed sleep
    # then a single try that silently exited and never reopened.
    restarting = os.environ.get("CLIPFORGE_RESTART") == "1" or bool(
        os.environ.get("CLIPFORGE_RESTART_DELAY"))
    lock = SingleInstance(DATA_DIR)
    if not lock.acquire_retry(timeout_s=30.0 if restarting else 10.0):
        log(f"exit: single-instance lock held by pid="
            f"{lock.holder_pid()} (already running or zombie); "
            "this launch opens nothing")
        print("ClipForge is already running.", flush=True)
        return 0
    log("lock acquired")
    os.environ.pop("CLIPFORGE_RESTART", None)
    os.environ.pop("CLIPFORGE_RESTART_DELAY", None)
    os.environ.pop("CLIPFORGE_JUST_UPDATED", None)

    # Bind/listen happens in create_server; the automation loop's first
    # watcher/download cycle is deferred inside it. No wait-for-server
    # poll before the window: the listening socket queues the window's
    # first request until serve_forever picks it up.
    server = create_server(8765)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    log(f"server listening {url}")

    # Ctrl+Q / Ctrl+R in the dashboard -> close window, stop server,
    # and guarantee the process actually exits (frees lock + port).
    quit_event = threading.Event()

    def _watchdog_exit():
        log("watchdog: quit did not exit in time, hard exit")
        try:
            lock.release()
        except Exception:
            pass
        _hard_exit(0)

    def _quit():
        if quit_event.is_set():
            return
        quit_event.set()
        log("quit requested")
        watchdog = threading.Timer(QUIT_WATCHDOG_S, _watchdog_exit)
        watchdog.daemon = True
        watchdog.start()
        close_window()

    set_quit_handler(_quit)

    # Auto-update: deferred check; if a newer exe exists it is
    # downloaded, replaces this exe and restarts (graceful if no repo,
    # loop-guarded if that tag was already tried and mismatched).
    startup_update_check(DATA_DIR, on_restart=_quit,
                         delay_s=UPDATE_CHECK_DELAY_S)

    if os.environ.get("CLIPFORGE_NO_WINDOW") == "1":
        print(f"ClipForge running (no window): {url} — Ctrl+Q in the "
              "dashboard or Ctrl+C here to quit", flush=True)
        log("no-window mode, waiting for quit")
        try:
            quit_event.wait()
        except KeyboardInterrupt:
            pass
    else:
        profile = os.path.join(DATA_DIR, "edge-profile")
        log("opening window")
        mode = open_window(url, profile_dir=profile)  # blocks till close
        log(f"window returned mode={mode} quit={quit_event.is_set()}")
        if mode in ("browser", "edge-delegated") \
                and not quit_event.is_set():
            # Dashboard is alive in a browser/Edge window this process
            # does not own. Exiting here killed the server under it
            # ("opens then closes"). Stay up until Ctrl+Q.
            log("keeping server alive for external window; "
                "Ctrl+Q in dashboard to quit")
            try:
                quit_event.wait()
            except KeyboardInterrupt:
                pass

    # Window closed / quit requested: shut down without ever hanging
    # here holding the single-instance lock (a zombie process was why
    # relaunching sometimes opened nothing).
    def _shutdown():
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            log_exception("server shutdown", data_dir=DATA_DIR)

    t = threading.Thread(target=_shutdown, daemon=True)
    t.start()
    t.join(timeout=2.0)
    lock.release()
    log("exit clean")
    _hard_exit(0)
    return 0  # unreachable; _hard_exit never returns


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--webview-child"] and len(argv) >= 3:
        # Isolated pywebview child: window only, no lock/server/update.
        # Parent kills us if the page does not load in time.
        try:
            from clipforge.desktop import run_webview_child
            return run_webview_child(argv[1], argv[2])
        except BaseException:
            _boot_log("webview child crash")
            return 1
    if "--no-window" in argv:
        os.environ["CLIPFORGE_NO_WINDOW"] = "1"
    if "--browser" in argv:
        os.environ["CLIPFORGE_WINDOW"] = "browser"
    _boot_log(f"boot argv={argv}")
    try:
        return _main_inner(argv)
    except SystemExit:
        raise
    except BaseException:
        # Windowed exe: without this, a startup crash is invisible.
        try:
            from clipforge.startuplog import log_exception
            log_exception("startup crash")
        except Exception:
            import traceback
            _boot_log("startup crash:\n" + traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
