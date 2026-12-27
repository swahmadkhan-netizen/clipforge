"""Proper desktop window for ClipForge (not a browser tab).

Priority:
1. Microsoft Edge app mode on Windows (--app=URL) — standalone window,
   no address bar/tabs. pywebview/WebView2 hung at "opening window"
   and froze the PC (v.9 startup.log), so it is no longer the Windows
   default; Edge is a separate process that cannot block this one.
2. pywebview native window (non-Windows, or forced) — run in an
   isolated child process with a load timeout: if the page has not
   loaded in time the child is killed and Edge/browser takes over,
   so a hung WebView2 can never freeze ClipForge or the PC again.
3. Default browser (last resort only).

The dashboard server + automation loop run in a background thread either
way; closing the window exits the app.
"""
from __future__ import annotations
import os, shutil, subprocess, sys, tempfile, time, urllib.request, webbrowser
from pathlib import Path

URL = "http://127.0.0.1:8765"
TITLE = "ClipForge"
WIDTH, HEIGHT = 1180, 720  # compact tabbed dashboard, no scrolling
# Forced pywebview must prove the page loaded within this long, in a
# child process, or it is killed and Edge/browser opens instead.
WEBVIEW_TIMEOUT_S = 12.0

_EDGE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

# The live window/process, so Ctrl+Q (/api/quit) can close it.
_active = {"window": None, "proc": None, "closing": False}


def _log(message):
    try:
        from .startuplog import log_startup
        log_startup(message)
    except Exception:
        pass


def lower_priority() -> bool:
    """Run below normal priority so ClipForge can never starve the PC."""
    try:
        if os.name == "nt":
            import ctypes
            # BELOW_NORMAL_PRIORITY_CLASS
            return bool(ctypes.windll.kernel32.SetPriorityClass(
                ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000))
        os.nice(5)
        return True
    except Exception:
        return False


def close_window() -> bool:
    """Close the desktop window (Ctrl+Q). True if something was closed."""
    window, proc = _active["window"], _active["proc"]
    _active["window"] = _active["proc"] = None
    _active["closing"] = True
    if window is not None:
        try:
            window.destroy()
            return True
        except Exception:
            pass
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.terminate()
            return True
        except Exception:
            pass
    return False


def has_webview() -> bool:
    try:
        import webview  # noqa: F401
        return True
    except Exception:
        return False


def find_edge(exists=os.path.isfile, which=shutil.which) -> str | None:
    for p in _EDGE_PATHS:
        if exists(p):
            return p
    return which("msedge") or which("microsoft-edge")


def choose_mode(env=None, webview_ok=None, edge=None, platform=None) -> str:
    """Return 'none' | 'browser' | 'webview' | 'edge'.

    Windows default is Edge app mode, NOT pywebview: WebView2 hung
    inside webview.start() on the user's PC and froze the machine.
    Edge is already installed, runs out-of-process, and a hang there
    cannot block ClipForge. pywebview stays available when forced
    (CLIPFORGE_WINDOW=webview) behind the child-process timeout.
    """
    env = os.environ if env is None else env
    if env.get("CLIPFORGE_NO_WINDOW") == "1":
        return "none"
    forced = (env.get("CLIPFORGE_WINDOW") or "").strip().lower()
    if forced in ("none", "browser", "webview", "edge"):
        return forced
    if edge is None:
        edge = find_edge()
    if (platform or os.name) == "nt" and edge:
        return "edge"
    if webview_ok is None:
        webview_ok = has_webview()
    if webview_ok:
        return "webview"
    if edge:
        return "edge"
    return "browser"


def edge_app_command(edge: str, url: str = URL, profile_dir: str | None = None) -> list[str]:
    cmd = [edge, f"--app={url}", f"--window-size={WIDTH},{HEIGHT}",
           "--no-first-run", "--disable-extensions",
           # Resource limits: no GPU process, no sync/background
           # networking, few renderer processes for one dashboard.
           "--disable-gpu", "--disable-sync",
           "--disable-background-networking",
           "--renderer-process-limit=2"]
    if profile_dir:
        cmd.append(f"--user-data-dir={profile_dir}")
    return cmd


def wait_for_server(url: str = URL, timeout: float = 15.0,
                    opener=urllib.request.urlopen, sleep=time.sleep) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with opener(url, timeout=2) as r:
                if getattr(r, "status", 200) < 500:
                    return True
        except Exception:
            sleep(0.2)
    return False


def webview_child_command(url: str, marker: str) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--webview-child", url, marker]
    app = Path(__file__).resolve().parent.parent / "clipforge_app.py"
    return [sys.executable, str(app), "--webview-child", url, marker]


def run_webview_child(url: str, marker: str) -> int:
    """Child-process entry: pywebview window only, no server/lock.

    Writes `marker` once the page loads; the parent kills this whole
    process if that does not happen within WEBVIEW_TIMEOUT_S, so a
    hung WebView2 dies alone instead of freezing the app/PC.
    """
    lower_priority()
    os.environ.setdefault(
        "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--disable-gpu")
    import webview
    window = webview.create_window(TITLE, url, width=WIDTH, height=HEIGHT,
                                   min_size=(900, 600))
    def _loaded():
        try:
            Path(marker).write_text("loaded", encoding="utf-8")
        except Exception:
            pass
    try:
        window.events.loaded += _loaded
    except Exception:
        pass
    webview.start()
    return 0


def _kill_proc(proc) -> None:
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
                proc.wait(timeout=3)
    except Exception:
        pass


def open_webview_isolated(url: str, timeout: float | None = None,
                          popen=subprocess.Popen) -> bool:
    """True if the webview window loaded and later closed normally.

    False on timeout/quick-fail (caller falls back to Edge/browser).
    The parent never calls webview.start() itself, so it stays
    responsive and can kill a hung child.
    """
    if timeout is None:
        try:
            timeout = float(os.environ.get(
                "CLIPFORGE_WEBVIEW_TIMEOUT_S", WEBVIEW_TIMEOUT_S))
        except ValueError:
            timeout = WEBVIEW_TIMEOUT_S
    fd, marker = tempfile.mkstemp(prefix="clipforge-webview-")
    os.close(fd)
    os.unlink(marker)
    flags = 0
    if os.name == "nt":
        flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                 | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS",
                           0x00004000))
    env = dict(os.environ, CLIPFORGE_WEBVIEW_CHILD="1")
    try:
        proc = popen(webview_child_command(url, marker),
                     creationflags=flags, env=env)
    except Exception as e:
        _log(f"webview child spawn failed: {e}")
        return False
    _active["proc"] = proc
    deadline = time.monotonic() + max(1.0, timeout)
    loaded = False
    try:
        while time.monotonic() < deadline:
            if os.path.isfile(marker):
                loaded = True
                break
            if proc.poll() is not None:
                break
            if _active["closing"]:
                break
            time.sleep(0.2)
        if not loaded and not _active["closing"]:
            _log(f"webview child did not load in {timeout:.0f}s "
                 f"(poll={proc.poll()}); killing it, falling back")
            _kill_proc(proc)
            return False
        proc.wait()  # window open; block until user closes it
        return True
    finally:
        _active["proc"] = None
        try:
            os.unlink(marker)
        except OSError:
            pass


def open_window(url: str = URL, mode: str | None = None,
                profile_dir: str | None = None) -> str:
    """Open the desktop window and block until it closes. Returns mode used.

    A window that returns almost immediately without being asked to
    close did not really open (pywebview failed, or Edge delegated to
    an already-running Edge process and its launcher exited). That
    used to make main() shut the server down and hard-exit — the app
    "opened and closed" / never appeared. Now: webview quick-fail
    falls through to Edge/browser, and Edge delegation returns
    'edge-delegated' so the caller keeps the server alive.
    """
    mode = mode or choose_mode()
    if mode == "none":
        return mode
    _active["closing"] = False
    if mode == "webview":
        _log("opening window mode=webview (isolated child, timeout)")
        if open_webview_isolated(url):
            return "webview"
        if _active["closing"]:
            return "webview"
        mode = "edge" if find_edge() else "browser"  # timeout/quick-fail
    if mode == "edge":
        _log("opening window mode=edge")
        edge = find_edge()
        if edge:
            # CREATE_NO_WINDOW only (no hidden STARTUPINFO): Edge is a
            # GUI app and its window must show; this just stops any
            # console flashing behind it.
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) \
                if os.name == "nt" else 0
            proc = subprocess.Popen(edge_app_command(edge, url, profile_dir),
                                    creationflags=flags)
            _active["proc"] = proc
            started = time.monotonic()
            try:
                proc.wait()
            finally:
                _active["proc"] = None
            if not _active["closing"] and time.monotonic() - started < 2.0:
                return "edge-delegated"
            return "edge"
        mode = "browser"
    webbrowser.open(url)
    return "browser"
