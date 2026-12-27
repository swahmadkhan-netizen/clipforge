"""Fully automatic loop: watch -> detect moments -> clip -> schedule -> post.

How a new long video becomes clips with zero clicks:
1. Watcher polls the channel RSS (official feed) for new uploads.
2. Source file: ClipForge downloads it itself with bundled yt-dlp
   (inbox file or your CLIPFORGE_DOWNLOAD_CMD hook still win if present).
   No manual inbox files needed.
3. Moment detection scores the video; top moments become jobs.
4. Jobs run automatically (clip, captions, thumbnail, title).
5. Scheduler assigns publish slots (posts/day at your times);
   upload uses your YOUTUBE_ACCESS_TOKEN, else dry-run payload.

Rights: MrBeast explicitly permits clipping/reacting to his normal
videos. Beast Games / Prime footage: campaign rules only (see vyro.py).
Other creators: only with their permission.
"""
from __future__ import annotations
import json, os, re, shlex, threading, time
import urllib.parse, urllib.request
from . import moments as mom
from . import seo as seo_mod
from . import titles as tit
from . import vyro
from . import downloader as dl
from .subproc import run_hidden
from .pipeline import JobQueue, probe_duration, DATA_DIR
from .scheduler import assign_schedule
from .watcher import SeenStore, fetch_rss, MRBEAST_CHANNEL_ID

DEFAULT_SETTINGS = {
    "auto": True,
    "channel_id": MRBEAST_CHANNEL_ID,
    "channel_name": "MrBeast",
    "poll_minutes": 30,
    "clips_per_video": 4,
    "clip_length_s": 45,
    "posts_per_day": 10,
    "post_times": ["08:00","10:00","12:00","14:00","16:00","18:00","19:30","21:00","22:30","23:30"],
    "privacy": "public",
    "upload": True,
    # Channel ClipForge posts TO (your channel) + your OAuth token.
    # Token is saved only in local settings.json and masked in the UI/API.
    "post_channel_name": "Rushbyte Clips",
    "post_channel_id": "UCRwqTGGfxr6ZXTOxVLz1MzA",
    "youtube_access_token": "",
    "youtube_refresh_token": "",
    "youtube_token_expiry": 0,
    "youtube_connected_channel_name": "",
    "youtube_connected_channel_id": "",
    "youtube_connected_channel_handle": "",
    "youtube_connected_at": 0,
    "seo": dict(seo_mod.DEFAULT_SEO),
    "thumbnail": dict(seo_mod.DEFAULT_THUMBNAIL),
    "auto_download": True, "backfill": True,
    "words_per_block": 4, "polish": True, "sfx": True, "music": True, "zoom": True,
    "vyro": vyro.default_campaign(),
}


# Beast Games / Prime footage is campaign-only, never auto-clipped.
_BEAST_GAMES_RE = re.compile(
    r"beast\s*games|beastgames|amazon\s+prime|prime\s+video|"
    r"\bon\s+prime\b", re.IGNORECASE)


def is_beast_games_or_prime(title: str) -> bool:
    return bool(_BEAST_GAMES_RE.search(title or ""))


# One watcher cycle at a time: the background loop and a manual
# "Check for new videos now" must never download/queue the same video
# twice (double downloads were a WinError 32 source). RLock so paste /
# pending-link handling can nest safely on the same thread.
_POLL_LOCK = threading.RLock()


def _deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_settings(data_dir: str = DATA_DIR) -> dict:
    try:
        with open(os.path.join(data_dir, "settings.json"), encoding="utf-8") as f:
            return _deep_merge(DEFAULT_SETTINGS, json.load(f))
    except Exception:
        return _deep_merge(DEFAULT_SETTINGS, {})


def save_settings(settings: dict, data_dir: str = DATA_DIR) -> dict:
    os.makedirs(data_dir, exist_ok=True)
    current = load_settings(data_dir)
    incoming = dict(settings or {})
    # Masked/blank token from the dashboard means "keep the saved one".
    token = str(incoming.get("youtube_access_token", "")).strip()
    if not token or set(token) <= {"•", "*", "…"}:
        incoming.pop("youtube_access_token", None)
    refresh = str(incoming.get("youtube_refresh_token", "")).strip()
    if not refresh or set(refresh) <= {"•", "*", "…"}:
        incoming.pop("youtube_refresh_token", None)
    merged = _deep_merge(current, incoming)
    with open(os.path.join(data_dir, "settings.json"), "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2)
    return merged


def public_settings(settings: dict) -> dict:
    """Settings for the dashboard/API — token never leaves the machine."""
    out = json.loads(json.dumps(settings))
    token = out.pop("youtube_access_token", "") or ""
    refresh = out.pop("youtube_refresh_token", "") or ""
    out["youtube_token_set"] = bool(token.strip() or refresh.strip())
    out["youtube_connected"] = bool(
        out.get("youtube_connected_channel_id") and refresh.strip())
    return out


def log(data_dir: str, message: str) -> str:
    os.makedirs(data_dir, exist_ok=True)
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {message}"
    with open(os.path.join(data_dir, "clipforge.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")
    return line


def read_logs(data_dir: str = DATA_DIR, limit: int = 100) -> list[str]:
    try:
        with open(os.path.join(data_dir, "clipforge.log"), encoding="utf-8") as f:
            return f.read().splitlines()[-limit:]
    except Exception:
        return []


def find_source(video: dict, data_dir: str, settings: dict | None = None,
                downloader=None) -> str | None:
    """Inbox file, else download hook, else bundled yt-dlp download.

    Held under the per-video download lock: a second caller for the
    same video waits, then finds the finished file instead of starting
    a competing download of it. Only an exact <video-id>.<ext> counts
    as downloaded — a leftover <id>.f616.mp4 stream file does not.
    """
    with dl.download_lock(video["video_id"]):
        inbox = os.path.join(data_dir, "inbox")
        os.makedirs(inbox, exist_ok=True)
        existing = dl._existing_source(inbox, video["video_id"])
        if existing:
            return existing
        cmd = os.environ.get("CLIPFORGE_DOWNLOAD_CMD", "").strip()
        if cmd:
            out = os.path.join(inbox, f"{video['video_id']}.mp4")
            full = (cmd.replace("{url}", shlex.quote(video["url"]))
                       .replace("{output}", shlex.quote(out)))
            run_hidden(full, shell=True, check=True, timeout=7200)
            if os.path.isfile(out) and os.path.getsize(out) > 0:
                return out
        if settings is None or settings.get("auto_download", True):
            fn = downloader or (lambda v, d: dl.download_video(v, d))
            try:
                log(data_dir, f"Downloading source: {video.get('title') or video['url']}")
                return fn(video, data_dir)
            except Exception as e:
                log(data_dir, f"Download failed ({video['video_id']}): {e}")
        return None


def queue_clips_for_video(queue: JobQueue, video: dict, source: str,
                          settings: dict, data_dir: str) -> list[dict]:
    duration = probe_duration(source)
    workdir = os.path.join(data_dir, "moments", video["video_id"])
    found = mom.find_moments(source, workdir, duration,
                             clip_len=float(settings["clip_length_s"]),
                             count=int(settings["clips_per_video"]))
    jobs = []
    for m in found:
        title = tit.make_title(video["title"], m)
        job = queue.add(seo_mod.apply_seo({
            "source": source, "source_url": video["url"],
            "source_title": video["title"], "video_id": video["video_id"],
            "start_s": m["start_s"], "length_s": m["length_s"],
            "moment_score": m["score"], "moment_why": m["why"],
            "title": title,
            "rights_confirmed": True,  # MrBeast permits clipping normal videos
            "source_type": "mrbeast",
            "upload": bool(settings.get("upload")),
            "privacy": settings.get("privacy", "public"),
            "vyro": settings.get("vyro"), "polish": settings.get("polish", True),
            "sfx": settings.get("sfx", True), "music": settings.get("music", True),
            "zoom": settings.get("zoom", True),
            "words_per_block": settings.get("words_per_block", 4),
            "auto": True,
        }, settings))
        jobs.append(job)
        log(data_dir, f"Queued clip {job['id']} @ {m['start_s']}s "
                      f"score {m['score']} ({', '.join(m['why'])}) — {title}")
    assign_schedule(queue.jobs, int(settings["posts_per_day"]),
                    settings["post_times"])
    queue._save()
    return jobs


def _active_today(queue: JobQueue) -> int:
    """Clips already queued/done today (local date) — the fill target."""
    today = time.strftime("%Y-%m-%d")
    n = 0
    for j in queue.jobs:
        if j.get("status") in ("failed",):
            continue
        if time.strftime("%Y-%m-%d", time.localtime(j.get("created_at", 0))) == today:
            n += 1
    return n


def poll_once(queue: JobQueue, settings: dict, data_dir: str = DATA_DIR,
              fetch=fetch_rss, downloader=None, info_fn=None) -> dict:
    """One watcher cycle: new videos first, then backfill latest long
    videos until today's queue reaches posts_per_day. Safe for tests.

    Serialised: background loop vs manual check can never overlap."""
    with _POLL_LOCK:
        return _poll_once_locked(queue, settings, data_dir, fetch=fetch,
                                 downloader=downloader, info_fn=info_fn)


def _poll_once_locked(queue: JobQueue, settings: dict,
                      data_dir: str = DATA_DIR, fetch=fetch_rss,
                      downloader=None, info_fn=None) -> dict:
    videos = fetch(settings["channel_id"])
    seen = SeenStore(data_dir)
    fresh = seen.new_videos(videos)
    fresh_ids = {v["video_id"] for v in fresh}
    summary = {"checked": len(videos), "new": len(fresh), "queued": 0,
               "backfilled": 0, "waiting_source": [], "skipped_short": [],
               "skipped_beast_games": []}
    already = {j.get("video_id") for j in queue.jobs if j.get("video_id")}
    target = int(settings.get("posts_per_day", 10))
    # New uploads first (RSS order = newest first), then older ones.
    candidates = [v for v in videos if v["video_id"] in fresh_ids] + \
                 [v for v in videos if v["video_id"] not in fresh_ids]
    for video in candidates:
        is_new = video["video_id"] in fresh_ids
        if video["video_id"] in already:
            continue
        if not is_new:
            if not settings.get("backfill", True):
                continue
            if _active_today(queue) >= target:
                break  # today is full; backfill again tomorrow
        if is_beast_games_or_prime(video.get("title", "")):
            summary["skipped_beast_games"].append(video["video_id"])
            log(data_dir, "Skipping Beast Games/Prime (campaign only): "
                          f"{video['title']}")
            continue
        if is_new:
            log(data_dir, f"New video: {video['title']} ({video['url']})")
        # Skip Shorts / live streams when metadata is available.
        if info_fn is not None or settings.get("auto_download", True):
            try:
                info = (info_fn or dl.video_info)(video["url"])
                if info.get("is_live") or 0 < info.get("duration_s", 0) <= 90:
                    summary["skipped_short"].append(video["video_id"])
                    log(data_dir, f"Skipping short/live: {video['title']}")
                    continue
            except Exception:
                pass  # metadata is best-effort; download will surface errors
        source = find_source(video, data_dir, settings, downloader)
        if not source:
            summary["waiting_source"].append(video["video_id"])
            log(data_dir, "Source download failed — will retry next cycle: "
                          f"{video['title']} ({video['url']})")
            continue
        jobs = queue_clips_for_video(queue, video, source, settings, data_dir)
        summary["queued"] += len(jobs)
        if not is_new:
            summary["backfilled"] += len(jobs)
            log(data_dir, f"Backfilled {len(jobs)} clip(s) from existing "
                          f"video: {video['title']}")
    return summary


class AutoLoop:
    """Background thread: poll watcher + run due jobs, forever."""
    def __init__(self, queue: JobQueue, data_dir: str = DATA_DIR):
        self.queue, self.data_dir = queue, data_dir
        self._stop = threading.Event()
        self.thread = None
        self.last_poll = None
        self.initial_delay_s = 0.0

    def start(self, initial_delay_s=0.0):
        if self.thread and self.thread.is_alive():
            return
        self._stop.clear()
        self.initial_delay_s = max(0.0, float(initial_delay_s or 0))
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        # Deferred first cycle: window shows first, watcher/download
        # work must not compete with startup (slow-open fix).
        delay = getattr(self, "initial_delay_s", 0.0)
        if delay and self._stop.wait(delay):
            return
        while not self._stop.is_set():
            try:
                settings = load_settings(self.data_dir)
            except Exception as e:
                log(self.data_dir, f"Settings error: {e}")
                self._stop.wait(60)
                continue
            if settings.get("auto"):
                try:
                    self.last_poll = poll_once(self.queue, settings, self.data_dir)
                except Exception as e:
                    log(self.data_dir, f"Watcher error: {e}")
                try:
                    process_pending_links(self.queue, settings, self.data_dir)
                except Exception as e:
                    log(self.data_dir, f"Pasted-link error: {e}")
                try:
                    self.queue.run_all()
                except Exception as e:
                    log(self.data_dir, f"Queue error: {e}")
            self._stop.wait(max(60, int(settings.get("poll_minutes", 30)) * 60))


# --- Paste a link -> clips -> back to automatic ---------------------------

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def parse_video_link(link: str) -> dict | None:
    """Accept watch/youtu.be/shorts/live/embed URLs or a raw video ID."""
    link = (link or "").strip()
    if _VIDEO_ID_RE.match(link):
        vid = link
    else:
        try:
            u = urllib.parse.urlparse(link if "://" in link else "https://" + link)
        except Exception:
            return None
        host = (u.hostname or "").lower().removeprefix("www.").removeprefix("m.")
        vid = ""
        if host == "youtu.be":
            vid = u.path.strip("/").split("/")[0]
        elif host in ("youtube.com", "youtube-nocookie.com"):
            parts = [p for p in u.path.split("/") if p]
            if parts and parts[0] in ("shorts", "live", "embed", "v") and len(parts) > 1:
                vid = parts[1]
            else:
                vid = urllib.parse.parse_qs(u.query).get("v", [""])[0]
        if not _VIDEO_ID_RE.match(vid or ""):
            return None
    return {"video_id": vid, "url": f"https://www.youtube.com/watch?v={vid}",
            "title": "", "channel": "", "published": ""}


def fetch_video_title(url: str, timeout: int = 15) -> str:
    """Public oEmbed title lookup (no key). Empty string on any failure."""
    try:
        q = urllib.parse.urlencode({"url": url, "format": "json"})
        req = urllib.request.Request(
            f"https://www.youtube.com/oembed?{q}",
            headers={"User-Agent": "ClipForge/2.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode()).get("title", "") or ""
    except Exception:
        return ""


def _pending_path(data_dir: str) -> str:
    return os.path.join(data_dir, "pending_links.json")


def load_pending_links(data_dir: str = DATA_DIR) -> list[dict]:
    try:
        with open(_pending_path(data_dir), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _save_pending_links(items: list[dict], data_dir: str):
    os.makedirs(data_dir, exist_ok=True)
    with open(_pending_path(data_dir), "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2)


def queue_paste_link(queue: JobQueue, link: str, settings: dict,
                     data_dir: str = DATA_DIR, clips: int | None = None,
                     title_fetcher=fetch_video_title) -> dict:
    """Queue clips from a pasted link, then automatic mode carries on.

    ClipForge downloads the source itself with bundled yt-dlp. If the
    download fails the link is remembered and retried every automatic
    cycle. Automatic watcher settings are never changed.
    """
    with _POLL_LOCK:
        return _queue_paste_link_locked(queue, link, settings, data_dir,
                                        clips=clips,
                                        title_fetcher=title_fetcher)


def _queue_paste_link_locked(queue: JobQueue, link: str, settings: dict,
                             data_dir: str = DATA_DIR,
                             clips: int | None = None,
                             title_fetcher=fetch_video_title) -> dict:
    video = parse_video_link(link)
    if not video:
        return {"ok": False, "error": "That doesn't look like a YouTube video link."}
    if not video["title"]:
        video["title"] = title_fetcher(video["url"]) or "Pasted video"
    run_settings = dict(settings)
    if clips:
        run_settings["clips_per_video"] = max(1, min(20, int(clips)))
    source = find_source(video, data_dir, settings)
    if not source:
        pending = [p for p in load_pending_links(data_dir)
                   if p["video_id"] != video["video_id"]]
        pending.append({**video, "clips": run_settings["clips_per_video"],
                        "added_at": time.time()})
        _save_pending_links(pending, data_dir)
        log(data_dir, f"Pasted link download failed, will retry: "
                      f"{video['title']} ({video['url']}). "
                      "Automatic mode continues.")
        return {"ok": True, "status": "waiting_source", "queued": 0,
                "video": video,
                "note": "Download failed this time — ClipForge will "
                        "retry automatically. Automatic mode stays ON."}
    jobs = queue_clips_for_video(queue, video, source, run_settings, data_dir)
    log(data_dir, f"Pasted link queued {len(jobs)} clip(s): {video['title']} "
                  "— resuming automatic mode.")
    return {"ok": True, "status": "queued", "queued": len(jobs),
            "video": video, "jobs": [j["id"] for j in jobs],
            "note": "Clips queued. Automatic mode continues as normal."}


def process_pending_links(queue: JobQueue, settings: dict,
                          data_dir: str = DATA_DIR) -> dict:
    """Retry pasted links waiting for a source file (called each cycle)."""
    with _POLL_LOCK:
        return _process_pending_links_locked(queue, settings, data_dir)


def _process_pending_links_locked(queue: JobQueue, settings: dict,
                                  data_dir: str = DATA_DIR) -> dict:
    pending = load_pending_links(data_dir)
    if not pending:
        return {"checked": 0, "queued": 0, "waiting": 0}
    still, queued = [], 0
    for item in pending:
        video = {k: item.get(k, "") for k in
                 ("video_id", "url", "title", "channel", "published")}
        source = find_source(video, data_dir, settings)
        if not source:
            still.append(item); continue
        run_settings = {**settings,
                        "clips_per_video": item.get("clips") or settings["clips_per_video"]}
        jobs = queue_clips_for_video(queue, video, source, run_settings, data_dir)
        queued += len(jobs)
        log(data_dir, f"Pasted link source found — queued {len(jobs)} clip(s): "
                      f"{video['title']}. Automatic mode continues.")
    _save_pending_links(still, data_dir)
    return {"checked": len(pending), "queued": queued, "waiting": len(still)}
