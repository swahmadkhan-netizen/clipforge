"""Data directory: on Windows always %LOCALAPPDATA%\\ClipForge.

Never OneDrive/Desktop (sync locks files -> WinError 32 on yt-dlp rename),
never cwd (system32 PermissionError). Legacy settings beside the exe are
migrated once. CLIPFORGE_DATA override honoured unless it points at OneDrive.
"""
from __future__ import annotations
import os, shutil, sys, tempfile, time
from pathlib import Path

MIGRATE_FILES = ("settings.json","jobs.json","seen.json","pending_links.json")

def _is_writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        fd, probe = tempfile.mkstemp(dir=str(path), prefix=".write-test-")
        try: os.write(fd, b"ok")
        finally: os.close(fd); os.unlink(probe)
        return True
    except OSError:
        return False

def _is_onedrive(path) -> bool:
    return any(p.lower().startswith("onedrive") for p in Path(str(path)).parts)

def _local_dir(env) -> Path:
    lad = env.get("LOCALAPPDATA")
    if lad: return Path(os.path.expandvars(lad)) / "ClipForge"
    return Path.home() / "AppData" / "Local" / "ClipForge"

def _fallback_dir(env) -> Path:
    if env.get("LOCALAPPDATA") or os.name == "nt": return _local_dir(env)
    return Path.home() / ".local" / "share" / "ClipForge"

def _base_dir(frozen, executable, source_file) -> Path:
    if frozen: return Path(executable).resolve().parent
    return Path(source_file).resolve().parent.parent

def migrate_legacy(dest: Path, legacy_dirs) -> list[str]:
    """Copy settings/token etc. from legacy dirs if dest lacks them."""
    copied=[]
    try: dest.mkdir(parents=True, exist_ok=True)
    except OSError: return copied
    for legacy in legacy_dirs:
        legacy=Path(legacy)
        if legacy.resolve()==dest.resolve() if legacy.exists() else False: continue
        for name in MIGRATE_FILES:
            src, dst = legacy/name, dest/name
            if dst.exists() or not src.is_file(): continue
            try:
                shutil.copy2(src,dst); copied.append(name)
            except OSError:
                pass
    return copied

def resolve_data_dir(env=None, frozen=None, executable=None, source_file=None, probe=None, is_windows=None) -> str:
    env=os.environ if env is None else env
    frozen=bool(getattr(sys,"frozen",False)) if frozen is None else frozen
    executable=sys.executable if executable is None else executable
    source_file=__file__ if source_file is None else source_file
    probe=_is_writable_dir if probe is None else probe
    if is_windows is None: is_windows = (os.name=="nt")
    base=_base_dir(frozen,executable,source_file)
    legacy=[base/"ClipForgeData", base]
    if is_windows:
        legacy.append(Path(r"C:\dev\clipforge\ClipForgeData"))
    candidates=[]
    override=(env.get("CLIPFORGE_DATA") or "").strip()
    if override:
        p=Path(os.path.expandvars(os.path.expanduser(override)))
        if not p.is_absolute(): p=base/p
        if not _is_onedrive(p): candidates.append(p)
    if is_windows:
        candidates.append(_local_dir(env))  # always, never Desktop/OneDrive
    else:
        candidates.append(base/"ClipForgeData")
        candidates.append(_fallback_dir(env))
    seen=[]
    for c in candidates:
        if c not in seen: seen.append(c)
    for c in seen:
        if probe(c):
            migrate_legacy(c, legacy)
            return str(c)
    return str(seen[-1])

class SingleInstance:
    """Hold an OS file lock for process lifetime; second start exits."""
    def __init__(self, data_dir=None):
        self.path=Path(data_dir or DATA_DIR)/"clipforge.lock"
        self._fh=None; self.acquired=False
    def acquire(self) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fh=open(self.path,"a+")
            try:
                if os.name=="nt":
                    import msvcrt; fh.seek(0); msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl; fcntl.flock(fh.fileno(), fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:
                fh.close(); return False
            fh.seek(0); fh.truncate(); fh.write(str(os.getpid())); fh.flush()
            self._fh=fh; self.acquired=True; return True
        except OSError:
            return True  # never block startup on lock-file errors
    def acquire_retry(self, timeout_s=20.0, poll_s=0.25, sleep=time.sleep, clock=time.monotonic) -> bool:
        """Wait for a previous ClipForge to exit (Ctrl+R / update restart).

        The old process may need a few seconds to close its window and
        release this lock; a single try made the replacement exit as
        'already running' and nothing reopened."""
        deadline = clock() + max(0.0, timeout_s)
        while True:
            if self.acquire():
                return True
            if clock() >= deadline:
                return False
            sleep(min(poll_s, max(0.0, deadline - clock())))
    def holder_pid(self):
        """PID written by whoever holds the lock (for startup log)."""
        try:
            return int(self.path.read_text(encoding="utf-8").strip())
        except Exception:
            return None
    def release(self):
        if self._fh:
            try: self._fh.close()
            except OSError: pass
            self._fh=None; self.acquired=False

DATA_DIR = resolve_data_dir()
