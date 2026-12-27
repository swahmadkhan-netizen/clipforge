"""Startup/crash log — the windowed exe has no console, so without
this every startup failure (import error, lock held by a zombie,
webview dying, updater loop) was invisible: 'opens then closes',
'not opening', nothing to diagnose.

Stdlib only, never raises. Log: <data_dir>/startup.log
(%LOCALAPPDATA%\\ClipForge\\startup.log on Windows).
"""
from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from pathlib import Path

_MAX_BYTES = 512 * 1024
_lock = threading.Lock()


def startup_log_path(data_dir=None) -> Path:
    override = (os.environ.get("CLIPFORGE_STARTUP_LOG") or "").strip()
    if override:
        return Path(override)
    if data_dir:
        return Path(data_dir) / "startup.log"
    lad = os.environ.get("LOCALAPPDATA")
    if lad:
        return Path(lad) / "ClipForge" / "startup.log"
    if os.name == "nt":
        return Path.home() / "AppData" / "Local" / "ClipForge" / "startup.log"
    return Path.home() / ".local" / "share" / "ClipForge" / "startup.log"


def log_startup(message, data_dir=None) -> None:
    """Append one timestamped line. Never raises."""
    try:
        path = startup_log_path(data_dir)
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                if path.is_file() and path.stat().st_size > _MAX_BYTES:
                    path.replace(path.with_suffix(".log.old"))
            except OSError:
                pass
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{stamp} pid={os.getpid()} {message}\n")
    except Exception:
        pass


def log_exception(context, data_dir=None, exc_info=None) -> None:
    try:
        tb = "".join(traceback.format_exception(
            *(exc_info or sys.exc_info())))
    except Exception:
        tb = "(traceback unavailable)"
    log_startup(f"ERROR {context}:\n{tb.rstrip()}", data_dir=data_dir)


def install_crash_hooks(data_dir=None) -> None:
    """Log uncaught main/thread exceptions instead of dying silently."""
    prev_sys = sys.excepthook

    def _sys_hook(exc_type, exc, tb):
        log_exception("uncaught exception", data_dir=data_dir,
                      exc_info=(exc_type, exc, tb))
        try:
            prev_sys(exc_type, exc, tb)
        except Exception:
            pass

    sys.excepthook = _sys_hook
    if hasattr(threading, "excepthook"):
        prev_thread = threading.excepthook

        def _thread_hook(args):
            log_exception(
                f"uncaught exception in thread "
                f"{getattr(args.thread, 'name', '?')}",
                data_dir=data_dir,
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
            try:
                prev_thread(args)
            except Exception:
                pass

        threading.excepthook = _thread_hook
