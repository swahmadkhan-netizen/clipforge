"""Bundled source downloader (yt-dlp) + ffmpeg check.

ClipForge downloads the MrBeast long video itself — no manual inbox
files needed. Rights: MrBeast explicitly permits clipping/reacting to
his normal videos; Beast Games / Prime footage is campaign-only;
other creators only with permission (enforced by the job rights gate).

WinError 32 hardening (file locked by antivirus / ffmpeg / a second
download of the same video, even in %LOCALAPPDATA%):
- one in-process lock per video_id, so the watcher, a manual
  "check now" and a pasted link can never download the same file twice;
- every attempt downloads into its own unique temp folder, so a locked
  leftover can never collide with the next attempt;
- yt-dlp runs with nopart=True (--no-part): no .part file to rename;
- the finished file is moved into inbox/ with retry + delay, giving
  antivirus scanners time to release it;
- a lock failure retries the whole download after a delay, in a fresh
  unique folder;
- yt-dlp's internal ffmpeg merge is forced hidden (CREATE_NO_WINDOW).
"""
from __future__ import annotations
import glob, os, shutil, subprocess, sys, threading, time, uuid

from .subproc import CREATE_NO_WINDOW

FFMPEG_GUIDANCE = (
    "ffmpeg not found. Install it once: open PowerShell and paste "
    "`winget install Gyan.FFmpeg`, then close and reopen ClipForge. "
    "No winget? Download ffmpeg from https://www.gyan.dev/ffmpeg/builds/ "
    "and add its bin folder to PATH.")

_MEDIA_EXTS = (".mp4", ".mkv", ".webm", ".mov")
# Delays between whole-download retries after a file-lock failure.
_RETRY_DELAYS = (3, 8, 15)
# Delays between move-into-inbox retries (antivirus releasing the file).
_MOVE_DELAYS = (0.5, 1, 2, 4, 8)

_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


def download_lock(video_id: str) -> threading.RLock:
    """The one lock for a video. RLock: find_source -> download_video
    nesting on the same thread is fine, other threads wait."""
    with _locks_guard:
        return _locks.setdefault(str(video_id), threading.RLock())


def ffmpeg_status(which=shutil.which) -> dict:
    ffmpeg, ffprobe = which("ffmpeg"), which("ffprobe")
    ok = bool(ffmpeg and ffprobe)
    return {"ok": ok, "ffmpeg": ffmpeg or "", "ffprobe": ffprobe or "",
            "guidance": "" if ok else FFMPEG_GUIDANCE}


def yt_dlp_status() -> dict:
    try:
        import yt_dlp
        return {"ok": True, "version": yt_dlp.version.__version__}
    except Exception:
        return {"ok": False, "version": "",
                "guidance": "yt-dlp is bundled by build-exe.bat; rebuild "
                            "ClipForge to include it."}


_tools_cache = None
_tools_lock = threading.Lock()

def tools_status() -> dict:
    # Cached: importing yt_dlp is slow in the frozen exe and this is
    # called on every dashboard /api/state poll.
    global _tools_cache
    with _tools_lock:
        if _tools_cache is None:
            _tools_cache = {"ffmpeg": ffmpeg_status(),
                            "yt_dlp": yt_dlp_status()}
        return {k: dict(v) for k, v in _tools_cache.items()}


def _ydl_opts(out_template: str) -> dict:
    opts = {
        # Best video up to 1080p + best audio, merged to mp4.
        "format": "bv*[height<=1080]+ba/b[height<=1080]/b",
        "merge_output_format": "mp4",
        "outtmpl": out_template,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "retries": 3,
        "fragment_retries": 3,
        # --no-part: write straight to the final name inside the unique
        # temp folder. The .part -> final rename is exactly what
        # WinError 32 kills when antivirus/ffmpeg holds the file.
        "nopart": True,
        "continuedl": False,
        "overwrites": True,
    }
    ff = shutil.which("ffmpeg")
    if ff:
        opts["ffmpeg_location"] = os.path.dirname(ff)
    return opts


def _hide_yt_dlp_children(yt_dlp_module=None, _windows=None) -> bool:
    """Force CREATE_NO_WINDOW on processes yt-dlp spawns (ffmpeg merge).

    yt-dlp binds its Popen wrapper into several submodules at import
    time, so patch every loaded yt_dlp module still pointing at the
    original. Windows only, idempotent, never raises.
    """
    if not (os.name == "nt" if _windows is None else _windows):
        return False
    try:
        if yt_dlp_module is None:
            import yt_dlp as yt_dlp_module
        utils = getattr(yt_dlp_module, "utils", None)
        orig = getattr(utils, "Popen", None)
        if orig is None or getattr(orig, "_clipforge_hidden", False):
            return bool(orig is not None)

        def _hidden_kwargs(kwargs):
            kwargs["creationflags"] = (kwargs.get("creationflags", 0)
                                       | CREATE_NO_WINDOW)
            try:
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE
                kwargs.setdefault("startupinfo", startupinfo)
            except Exception:
                pass
            return kwargs

        # yt_dlp.utils.Popen is a CLASS (subprocess.Popen subclass)
        # with classmethods like Popen.run(...) that the ffmpeg
        # postprocessor calls. Replacing it with a plain function
        # breaks that: "'function' object has no attribute 'run'".
        # Subclass it instead, so run()/communicate()/everything
        # is inherited and only __init__ gains the hidden flags.
        if isinstance(orig, type):
            class hidden_popen(orig):  # noqa: N801 - drop-in Popen
                _clipforge_hidden = True

                def __init__(self, *args, **kwargs):
                    super().__init__(*args, **_hidden_kwargs(kwargs))
        else:
            def hidden_popen(*args, **kwargs):
                return orig(*args, **_hidden_kwargs(kwargs))

            # Preserve any attributes (e.g. run) the original had.
            for attr in dir(orig):
                if not attr.startswith("__") and \
                        not hasattr(hidden_popen, attr):
                    try:
                        setattr(hidden_popen, attr, getattr(orig, attr))
                    except Exception:
                        pass
            hidden_popen._clipforge_hidden = True

        try:
            utils.Popen = hidden_popen
        except Exception:
            pass
        for name, mod in list(sys.modules.items()):
            if mod is None or not name.startswith("yt_dlp"):
                continue
            try:
                if getattr(mod, "Popen", None) is orig:
                    mod.Popen = hidden_popen
            except Exception:
                continue
        return True
    except Exception:
        return False


def video_info(url: str, ydl_factory=None) -> dict:
    """Metadata only (duration / live / title) — no download."""
    if ydl_factory is None:
        import yt_dlp
        _hide_yt_dlp_children(yt_dlp)
        ydl_factory = yt_dlp.YoutubeDL
    with ydl_factory({"quiet": True, "no_warnings": True,
                      "noplaylist": True}) as ydl:
        info = ydl.extract_info(url, download=False) or {}
    return {"duration_s": float(info.get("duration") or 0),
            "is_live": bool(info.get("is_live")),
            "title": info.get("title") or ""}


def _is_lock_error(exc: BaseException) -> bool:
    """WinError 32/13 and friends: file held by AV / ffmpeg / sync."""
    for attr in ("winerror", "errno"):
        if getattr(exc, attr, None) in (13, 32):
            return True
    text = str(exc).lower()
    return any(marker in text for marker in (
        "winerror 32", "winerror 13", "errno 32", "errno 13",
        "being used by another process", "unable to rename",
        "permission denied", "access is denied", "file is locked",
        "sharing violation"))


def _existing_source(inbox: str, video_id: str) -> str | None:
    """Exact <video-id>.<ext> only — never a leftover <id>.f616.mp4
    separate-stream file or a .part from a failed merge."""
    for ext in _MEDIA_EXTS:
        path = os.path.join(inbox, video_id + ext)
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
    return None


def _cleanup_stale(inbox: str, video_id: str):
    """Best-effort removal of leftovers from earlier failed attempts.
    Locked files are ignored — unique temp names route around them."""
    patterns = [os.path.join(inbox, video_id + ".*.part"),
                os.path.join(inbox, video_id + ".*.ytdl"),
                os.path.join(inbox, video_id + ".f*.*")]
    for pattern in patterns:
        for path in glob.glob(pattern):
            if os.path.basename(path) == video_id + ".mp4":
                continue
            try:
                os.remove(path)
            except OSError:
                pass
    tmp_root = os.path.join(inbox, ".download-tmp")
    for path in glob.glob(os.path.join(tmp_root, video_id + "-*")):
        shutil.rmtree(path, ignore_errors=True)


def _move_into_inbox(src: str, inbox: str, video_id: str,
                     sleep=time.sleep) -> str:
    """Move the finished download to inbox/<video-id>.<ext>, retrying
    with delay while antivirus/ffmpeg still holds the file."""
    ext = os.path.splitext(src)[1].lower() or ".mp4"
    dst = os.path.join(inbox, video_id + ext)
    last: OSError | None = None
    for delay in (0,) + _MOVE_DELAYS:
        if delay:
            sleep(delay)
        existing = _existing_source(inbox, video_id)
        if existing:
            return existing
        try:
            os.replace(src, dst)
            return dst
        except OSError as e:
            last = e
            if not _is_lock_error(e):
                raise
    # Last resort: copy to a unique name, then rename that. A copy can
    # succeed while the source is held open for reading by a scanner.
    staging = os.path.join(
        inbox, f".{video_id}.{uuid.uuid4().hex[:12]}.tmp{ext}")
    try:
        shutil.copyfile(src, staging)
        for delay in (0,) + _MOVE_DELAYS:
            if delay:
                sleep(delay)
            existing = _existing_source(inbox, video_id)
            if existing:
                return existing
            try:
                os.replace(staging, dst)
                return dst
            except OSError as e:
                last = e
                if not _is_lock_error(e):
                    raise
    finally:
        try:
            os.remove(staging)
        except OSError:
            pass
    raise last or RuntimeError("could not move download into inbox")


def download_video(video: dict, data_dir: str, ydl_factory=None,
                   sleep=time.sleep, attempts: int = 4) -> str:
    """Download `video` into <data_dir>/inbox/<video-id>.mp4.

    Serialised per video, unique temp folder per attempt, no .part
    files, lock failures retried after a delay. Returns the file path.
    Raises RuntimeError with a clear message on failure.
    """
    video_id = str(video["video_id"])
    with download_lock(video_id):
        inbox = os.path.join(data_dir, "inbox")
        os.makedirs(inbox, exist_ok=True)
        existing = _existing_source(inbox, video_id)
        if existing:
            return existing
        if ydl_factory is None:
            try:
                import yt_dlp
            except Exception:
                raise RuntimeError(
                    "yt-dlp is not bundled in this build — rebuild with "
                    "build-exe.bat (it installs yt-dlp via pip).")
            _hide_yt_dlp_children(yt_dlp)
            ydl_factory = yt_dlp.YoutubeDL
        _cleanup_stale(inbox, video_id)
        last: BaseException | None = None
        for attempt in range(1, max(1, attempts) + 1):
            existing = _existing_source(inbox, video_id)
            if existing:
                return existing
            tmp_dir = os.path.join(
                inbox, ".download-tmp",
                f"{video_id}-{uuid.uuid4().hex[:12]}")
            os.makedirs(tmp_dir, exist_ok=True)
            try:
                template = os.path.join(tmp_dir, video_id + ".%(ext)s")
                with ydl_factory(_ydl_opts(template)) as ydl:
                    ydl.download([video["url"]])
                candidates = [
                    p for p in glob.glob(os.path.join(tmp_dir, "*"))
                    if os.path.isfile(p) and os.path.getsize(p) > 0
                    and os.path.splitext(p)[1].lower() in _MEDIA_EXTS
                    and not p.lower().endswith((".part", ".ytdl"))]
                if not candidates:
                    raise RuntimeError(
                        f"Download produced no file for {video['url']}")
                # Merged file is the big one; stray stream files lose.
                candidates.sort(key=os.path.getsize, reverse=True)
                return _move_into_inbox(candidates[0], inbox, video_id,
                                        sleep=sleep)
            except Exception as e:
                last = e
                if attempt >= attempts or not _is_lock_error(e):
                    break
                sleep(_RETRY_DELAYS[min(attempt - 1,
                                        len(_RETRY_DELAYS) - 1)])
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
        raise RuntimeError(
            f"Download failed for {video['url']}: {last}") from last
