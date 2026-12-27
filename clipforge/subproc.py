"""Run child processes without flashing console windows on Windows.

ClipForge is a windowed (console=False) exe, so every console child
(ffmpeg, ffprobe, whisper/download hooks, yt-dlp's ffmpeg merge) would
otherwise pop up its own black console window. CREATE_NO_WINDOW plus a
hidden STARTUPINFO keeps them invisible. No-op off Windows.
"""
from __future__ import annotations
import os, subprocess, sys

# Win32 CREATE_NO_WINDOW (also subprocess.CREATE_NO_WINDOW on Windows).
CREATE_NO_WINDOW = 0x08000000


def _is_windows(platform: str | None = None) -> bool:
    return (platform or sys.platform).startswith("win") or os.name == "nt" \
        if platform is None else platform.startswith("win")


def hidden_kwargs(platform: str | None = None) -> dict:
    """subprocess kwargs that hide the child's console on Windows."""
    if not _is_windows(platform):
        return {}
    kwargs: dict = {"creationflags": CREATE_NO_WINDOW}
    try:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE
        kwargs["startupinfo"] = startupinfo
    except Exception:
        pass  # creationflags alone still hides the window
    return kwargs


def run_hidden(*args, **kwargs):
    """subprocess.run with no console window on Windows."""
    for k, v in hidden_kwargs().items():
        if k == "creationflags":
            kwargs[k] = kwargs.get(k, 0) | v
        else:
            kwargs.setdefault(k, v)
    return subprocess.run(*args, **kwargs)


def popen_hidden(*args, **kwargs):
    """subprocess.Popen with no console window on Windows."""
    for k, v in hidden_kwargs().items():
        if k == "creationflags":
            kwargs[k] = kwargs.get(k, 0) | v
        else:
            kwargs.setdefault(k, v)
    return subprocess.Popen(*args, **kwargs)
