"""Proper desktop window for ClipForge (not a browser tab).

Priority:
1. pywebview native window (bundled in the exe by PyInstaller).
2. Microsoft Edge app mode (--app=URL) — a standalone window with no
   address bar/tabs, using the Edge already on Windows.
3. Default browser (last resort only).

The dashboard server + automation loop run in a background thread either
way; closing the window exits the app.
"""
from __future__ import annotations
import os, shutil, subprocess, sys, time, urllib.request, webbrowser

URL = "http://127.0.0.1:8765"
TITLE = "ClipForge"
WIDTH, HEIGHT = 1180, 720  # compact tabbed dashboard, no scrolling

_EDGE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

# The live window/process, so Ctrl+Q (/api/quit) can close it.
_active = {"window": None, "proc": None, "closing": False}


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


def choose_mode(env=None, webview_ok=None, edge=None) -> str:
    """Return 'none' | 'browser' | 'webview' | 'edge'."""
    env = os.environ if env is None else env
    if env.get("CLIPFORGE_NO_WINDOW") == "1":
        return "none"
    forced = (env.get("CLIPFORGE_WINDOW") or "").strip().lower()
    if forced in ("none", "browser", "webview", "edge"):
        return forced
    if webview_ok is None:
        webview_ok = has_webview()
    if webview_ok:
        return "webview"
    if edge is None:
        edge = find_edge()
    if edge:
        return "edge"
    return "browser"


def edge_app_command(edge: str, url: str = URL, profile_dir: str | None = None) -> list[str]:
    cmd = [edge, f"--app={url}", f"--window-size={WIDTH},{HEIGHT}",
           "--no-first-run", "--disable-extensions"]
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
        try:
            import webview
            _active["window"] = webview.create_window(
                TITLE, url, width=WIDTH, height=HEIGHT, min_size=(900, 600))
            started = time.monotonic()
            try:
                webview.start()
            finally:
                _active["window"] = None
            if _active["closing"] or time.monotonic() - started >= 1.0:
                return "webview"
            mode = "edge" if find_edge() else "browser"  # quick-fail
        except Exception:
            _active["window"] = None
            if _active["closing"]:
                return "webview"
            mode = "edge" if find_edge() else "browser"  # fall through
    if mode == "edge":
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
