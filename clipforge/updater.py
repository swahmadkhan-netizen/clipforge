"""Auto-update from GitHub Releases — check, download, replace, restart.

Repo: swahmadkhan-netizen/clipforge (override CLIPFORGE_UPDATE_REPO).
On startup (frozen exe only) ClipForge checks the latest release; if its
tag is newer than the running version and it carries a ClipForge.exe
asset, the new exe is downloaded, a small helper script waits for this
process to exit, copies the new exe over the old one, and relaunches it.
No rebuild, no zip, no steps for the user.

Graceful when the repo/release does not exist yet (404), when offline,
or when running from source: status is reported, nothing breaks.
Disable with CLIPFORGE_NO_UPDATE=1.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = os.environ.get("CLIPFORGE_UPDATE_REPO",
                      "swahmadkhan-netizen/clipforge")
ASSET_NAME = "ClipForge.exe"
# Bump this with every release; the GitHub tag must be higher to update.
CURRENT_VERSION = "2026.12.28.10"

_state = {"status": "idle", "message": "Not checked yet.",
          "current": CURRENT_VERSION, "latest": None,
          "update_available": False, "repo": REPO}
_lock = threading.Lock()


def _set(**kw):
    with _lock:
        _state.update(kw)
        return dict(_state)


def update_state() -> dict:
    with _lock:
        return dict(_state)


# --- Update-loop guard -------------------------------------------------
# If a release tag is newer than the exe inside it (tag/exe mismatch,
# copy failed, wrong asset), every startup would download, replace,
# restart, still be older than the tag, and repeat forever:
# "opening and closing". Record each applied attempt; auto-update
# refuses to re-apply the same tag while still older than it.
# A newer tag, or a manual apply from Settings, still works.
ATTEMPT_GUARD_S = 7 * 24 * 3600


def _attempt_path(data_dir) -> Path:
    return Path(data_dir) / "update" / "update-state.json"


def read_update_attempt(data_dir) -> dict:
    try:
        return json.loads(_attempt_path(data_dir).read_text(
            encoding="utf-8")) or {}
    except Exception:
        return {}


def record_update_attempt(data_dir, tag, from_version=CURRENT_VERSION,
                          now=None) -> dict:
    prev = read_update_attempt(data_dir)
    attempts = int(prev.get("attempts") or 0) + 1 \
        if prev.get("target_tag") == tag else 1
    state = {"target_tag": tag, "from_version": from_version,
             "attempts": attempts, "attempted_at": now or time.time()}
    try:
        path = _attempt_path(data_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass
    return state


def loop_guard_blocks(data_dir, tag, current=CURRENT_VERSION,
                      now=None) -> bool:
    """True if auto-applying `tag` already failed to reach it."""
    if not tag or not is_newer(tag, current):
        return False
    prev = read_update_attempt(data_dir)
    if prev.get("target_tag") != tag:
        return False
    age = (now or time.time()) - float(prev.get("attempted_at") or 0)
    return age < ATTEMPT_GUARD_S


def parse_version(text) -> tuple:
    """'v2026.12.28.2-auto' -> (2026, 12, 28, 2); junk -> ()."""
    nums = re.findall(r"\d+", str(text or ""))
    return tuple(int(n) for n in nums)


def is_newer(latest, current=CURRENT_VERSION) -> bool:
    a, b = parse_version(latest), parse_version(current)
    if not a:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def _fetch_json(url, timeout=15):
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "ClipForge-updater"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def check_for_update(fetch=None, repo=None, current=CURRENT_VERSION) -> dict:
    """Ask GitHub for the latest release. Never raises."""
    repo = repo or REPO
    fetch = fetch or _fetch_json
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        rel = fetch(url)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return _set(status="no_repo", update_available=False,
                        latest=None,
                        message=(f"No releases yet at github.com/{repo} — "
                                 "auto-update will start working once the "
                                 "repo and a release exist."))
        return _set(status="error", update_available=False,
                    message=f"Update check failed (GitHub {e.code}).")
    except Exception as e:  # offline, DNS, timeout...
        return _set(status="error", update_available=False,
                    message=f"Update check failed: {e}")
    tag = (rel or {}).get("tag_name") or ""
    assets = (rel or {}).get("assets") or []
    asset = next((a for a in assets
                  if (a.get("name") or "").lower() == ASSET_NAME.lower()),
                 None)
    if not is_newer(tag, current):
        return _set(status="up_to_date", update_available=False,
                    latest=tag or None,
                    message=f"Up to date ({current}).")
    if not asset or not asset.get("browser_download_url"):
        return _set(status="no_asset", update_available=False, latest=tag,
                    message=(f"Release {tag} has no {ASSET_NAME} asset — "
                             "nothing to install."))
    return _set(status="update_available", update_available=True,
                latest=tag,
                download_url=asset["browser_download_url"],
                size=asset.get("size"),
                message=f"Update {tag} available (you have {current}).")


def download_update(url, dest_dir, expected_size=None, opener=None) -> Path:
    """Download the new exe into dest_dir, verifying size + MZ header."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (ASSET_NAME + ".new")
    tmp = dest_dir / (ASSET_NAME + ".part")
    opener = opener or urllib.request.urlopen
    req = urllib.request.Request(
        url, headers={"User-Agent": "ClipForge-updater",
                      "Accept": "application/octet-stream"})
    with opener(req, timeout=300) as r, open(tmp, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    size = tmp.stat().st_size
    if expected_size and size != int(expected_size):
        tmp.unlink(missing_ok=True)
        raise IOError(f"Download incomplete ({size} of {expected_size} bytes).")
    with open(tmp, "rb") as f:
        if f.read(2) != b"MZ":
            tmp.unlink(missing_ok=True)
            raise IOError("Downloaded file is not a Windows exe.")
    tmp.replace(dest)
    return dest


def _ps_quote(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _helper_script(pid: int, new_exe: Path, target_exe: Path,
                   tag: str = "") -> str:
    """PowerShell: wait for us to exit, replace the exe, relaunch it.

    Verifies the copy actually landed (size match) before deleting
    the download, backs the old exe up to ClipForge.exe.bak, and logs
    every step to update.log beside the download. Before, a failed
    copy still deleted the new exe and relaunched the old one, which
    then re-downloaded the same update forever (open/close loop).
    """
    log = Path(new_exe).parent / "update.log"
    return (
        f"$pidToWait = {int(pid)}\n"
        f"$new = {_ps_quote(new_exe)}\n"
        f"$target = {_ps_quote(target_exe)}\n"
        f"$log = {_ps_quote(log)}\n"
        "function Log($m) { try { Add-Content -LiteralPath $log "
        "-Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $m) } "
        "catch {} }\n"
        f"Log 'replacer start tag={tag} target=' + $target\n"
        "try { Wait-Process -Id $pidToWait -Timeout 120 "
        "-ErrorAction SilentlyContinue } catch {}\n"
        "Start-Sleep -Milliseconds 500\n"
        "$expected = 0\n"
        "try { $expected = (Get-Item -LiteralPath $new).Length } catch {}\n"
        "try { Copy-Item -LiteralPath $target "
        "-Destination ($target + '.bak') -Force -ErrorAction Stop } "
        "catch { Log ('backup failed: ' + $_.Exception.Message) }\n"
        "$copied = $false\n"
        "for ($i = 0; $i -lt 30; $i++) {\n"
        "  try { Copy-Item -LiteralPath $new -Destination $target "
        "-Force -ErrorAction Stop\n"
        "        if ((Get-Item -LiteralPath $target).Length -eq "
        "$expected) { $copied = $true; break } }\n"
        "  catch { Start-Sleep -Milliseconds 1000 }\n"
        "}\n"
        "Log ('copy verified=' + $copied)\n"
        "if ($copied) { Remove-Item -LiteralPath $new -Force "
        "-ErrorAction SilentlyContinue }\n"
        "$env:CLIPFORGE_RESTART = '1'\n"
        f"$env:CLIPFORGE_JUST_UPDATED = {_ps_quote(tag)}\n"
        "Start-Process -FilePath $target\n"
        "Log 'relaunched'\n"
        "Remove-Item -LiteralPath $PSCommandPath -Force "
        "-ErrorAction SilentlyContinue\n")


def spawn_replacer(new_exe, target_exe=None, pid=None, popen=None,
                   tag="") -> Path:
    """Write + launch the detached replace-and-restart helper (Windows)."""
    new_exe = Path(new_exe)
    target_exe = Path(target_exe or sys.executable)
    script = new_exe.parent / "clipforge-update.ps1"
    script.write_text(_helper_script(pid or os.getpid(), new_exe,
                                     target_exe, tag=tag),
                      encoding="utf-8")
    popen = popen or subprocess.Popen
    flags = 0
    if os.name == "nt":
        flags = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                 | getattr(subprocess, "DETACHED_PROCESS", 0)
                 | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
           "-WindowStyle", "Hidden", "-File", str(script)],
          creationflags=flags, close_fds=True)
    return script


def apply_update(data_dir, fetch=None, opener=None, popen=None,
                 frozen=None, target_exe=None, auto=False) -> dict:
    """Check -> download -> spawn replacer. Caller then quits the app.

    Returns state; on success status='restarting' and the helper will
    replace the exe and relaunch once this process exits.
    """
    frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    state = check_for_update(fetch=fetch)
    if not state.get("update_available"):
        return state
    if auto and loop_guard_blocks(data_dir, state.get("latest")):
        # Already applied this exact tag once and still running an
        # older version: tag/exe mismatch or failed replace. Never
        # loop open/close re-applying it; manual apply still allowed.
        return _set(status="loop_guard", update_available=False,
                    message=(f"Update {state.get('latest')} was already "
                             f"tried but this exe is still "
                             f"{CURRENT_VERSION} — auto-update paused "
                             "for that version to stop a restart loop. "
                             "Download ClipForge.exe from GitHub "
                             "Releases manually."))
    if not frozen:
        return _set(status="dev_mode",
                    message=(f"Update {state.get('latest')} exists, but "
                             "auto-replace only works in the built exe."))
    try:
        _set(status="downloading",
             message=f"Downloading update {state.get('latest')}…")
        new_exe = download_update(state["download_url"],
                                  Path(data_dir) / "update",
                                  expected_size=state.get("size"),
                                  opener=opener)
        # Record BEFORE replacing: if the new exe still reports an
        # older version than the tag, the guard above stops the loop.
        record_update_attempt(data_dir, state.get("latest"))
        spawn_replacer(new_exe, target_exe=target_exe, popen=popen,
                       tag=state.get("latest") or "")
    except Exception as e:
        return _set(status="error", message=f"Update failed: {e}")
    return _set(status="restarting", update_available=False,
                message=(f"Update {state.get('latest')} downloaded — "
                         "ClipForge will restart itself now."))


def startup_update_check(data_dir, on_restart=None, delay_s=5) -> threading.Thread:
    """Background startup check; auto-applies when a newer exe exists."""
    def run():
        if os.environ.get("CLIPFORGE_NO_UPDATE") == "1":
            _set(status="disabled", message="Auto-update is off.")
            return
        try:
            state = apply_update(data_dir, auto=True)
        except Exception as e:  # never let updating break startup
            _set(status="error", message=f"Update check failed: {e}")
            return
        if state.get("status") == "restarting" and on_restart:
            on_restart()

    t = threading.Timer(delay_s, run)
    t.daemon = True
    t.start()
    return t
