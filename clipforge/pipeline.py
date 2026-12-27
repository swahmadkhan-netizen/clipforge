"""Automatic clip pipeline: cut -> vertical -> captions -> thumbnail -> post.

Rights: MrBeast explicitly permits clipping/reacting to his normal videos.
Beast Games / Prime footage only inside a live Vyro campaign. Other
creators only with permission. A job runs only when rights_confirmed.
"""
from __future__ import annotations
import json, os, time, uuid
from . import captions as cap
from . import oauth as oauth_mod
from . import youtube as yt
from . import vyro as vyro_mod
from .scheduler import retry_delay, due
from . import polish as polish_mod
from . import thumbnail as thumb_mod
from .paths import DATA_DIR, resolve_data_dir  # noqa: F401  (re-exported)
from .subproc import run_hidden


def _run(cmd, cwd=None):
    r = run_hidden(cmd, capture_output=True, text=True, timeout=3600, cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {r.stderr[-800:]}")
    return r


def ass_filter_arg(path: str) -> str:
    """ffmpeg ``ass=`` filter arg for a subtitle path, Windows-safe.

    A raw absolute Windows path breaks the filtergraph parser: the drive
    colon in ``C:\\Users\\...\\captions.ass`` is read as the option
    separator, so the rest of the path is parsed as ``original_size``
    ("Unable to parse original_size option value Usersswahm...").
    Forward slashes + a backslash-escaped colon inside single quotes
    parse correctly (verified against ffmpeg). Callers should still
    prefer a bare relative filename with ``cwd=`` set to its folder,
    which avoids the drive letter entirely.
    """
    p = str(path).replace("\\", "/")
    p = p.replace("'", r"\'").replace(":", r"\:")
    return f"ass='{p}'"


def probe_duration(path: str) -> float:
    r = _run(["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
              "-of", "csv=p=0", path])
    return float(r.stdout.strip())


def process_job(job: dict, data_dir: str = DATA_DIR) -> dict:
    if not job.get("rights_confirmed"):
        raise ValueError("Rights not confirmed: MrBeast normal videos are permitted; Beast Games needs a campaign; other creators need permission.")
    src = job["source"]
    if not os.path.isfile(src):
        raise FileNotFoundError(f"Source not found: {src}")
    start = float(job.get("start_s", 0)); length = float(job.get("length_s", 45))
    out_dir = os.path.join(data_dir, "out", job["id"]); os.makedirs(out_dir, exist_ok=True)
    raw = os.path.join(out_dir, "clip-raw.mp4")
    # 1) Cut + vertical 1080x1920 centre crop, loudness-normalised audio
    _run(["ffmpeg", "-y", "-ss", str(start), "-i", src, "-t", str(length),
          "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920",
          "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
          "-c:v", "libx264", "-crf", "18", "-preset", "veryfast",
          "-c:a", "aac", "-b:a", "160k", raw])
    duration = probe_duration(raw)
    # 2) Captions: Whisper hook -> manual transcript -> title fallback
    text = cap.transcribe(raw, out_dir) or job.get("transcript") or job.get("title", "")
    final = os.path.join(out_dir, "final.mp4")
    ass_path = os.path.join(out_dir, "captions.ass")
    if text.strip():
        with open(ass_path, "w", encoding="utf-8") as f:
            f.write(cap.build_ass(text, duration, int(job.get('words_per_block', 4) or 4)))
        # Relative subtitle filename + cwd: no drive colon/backslashes
        # reach the filtergraph parser at all (Windows original_size bug).
        _run(["ffmpeg", "-y", "-i", raw, "-vf",
              ass_filter_arg(os.path.basename(ass_path)),
              "-c:v", "libx264", "-crf", "18", "-preset", "veryfast",
              "-c:a", "copy", final], cwd=out_dir)
    else:
        os.replace(raw, final)
    # 2b) Auto-polish: SFX + ducked music bed + zoom punch-ins + hook text
    polish_info = None
    if job.get("polish", True):
        polished = os.path.join(out_dir, "polished.mp4")
        polish_info = polish_mod.polish(
            final, polished, out_dir, duration,
            hook_text=job.get("hook_text") or job.get("thumbnail_text") or "",
            sfx=job.get("sfx", True), music=job.get("music", True),
            zoom=job.get("zoom", True))
        os.replace(polished, final)
    # 3) Auto thumbnail: huge 2-4 words, centre safe zone, Settings style
    thumb = os.path.join(out_dir, "thumbnail.jpg")
    thumb_info = thumb_mod.make_thumbnail(
        final, thumb, job.get("thumbnail_text") or job.get("title", ""),
        job.get("thumbnail"))
    # 4) YouTube payload / upload (dry-run unless connected).
    # Auto-refreshes the access token first; tokens live only in local
    # settings.json, never in the job/report.
    token = ""
    try:
        token = oauth_mod.get_valid_access_token(data_dir)
    except Exception:
        token = ""
    upload = yt.upload(final, job, token=token, thumbnail_path=thumb) \
        if job.get("upload") else {
            "status": "not_requested", "payload": yt.build_payload(job)}
    report = {"id": job["id"], "final": final, "thumbnail": thumb,
              "duration_s": round(duration, 2), "captions": bool(text.strip()), "polish": polish_info,
              "thumbnail_info": thumb_info,
              "upload": upload, "vyro_checklist": vyro_mod.checklist(job),
              "publish_at": job.get("publish_at"), "finished_at": time.time()}
    with open(os.path.join(out_dir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    return report


class JobQueue:
    """Persistent JSON queue, processed one job at a time."""
    def __init__(self, data_dir: str = DATA_DIR):
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.path = os.path.join(data_dir, "jobs.json")
        self.jobs = self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []

    def _save(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.jobs, f, indent=2)

    def add(self, job: dict) -> dict:
        job = {**job, "id": uuid.uuid4().hex[:10], "status": "queued",
               "created_at": time.time()}
        self.jobs.append(job); self._save(); return job

    def run_next(self) -> dict | None:
        for job in self.jobs:
            if due(job):
                job["status"] = "running"; self._save()
                try:
                    job["report"] = process_job(job, self.data_dir)
                    job["status"] = "done"; job.pop("error", None)
                except Exception as e:  # retry with backoff, keep queue alive
                    job["attempts"] = int(job.get("attempts", 0)) + 1
                    job["error"] = str(e)
                    if job["attempts"] < int(job.get("max_attempts", 3)):
                        job["status"] = "queued"
                        job["next_retry_at"] = time.time() + retry_delay(job["attempts"])
                    else:
                        job["status"] = "failed"
                self._save(); return job
        return None

    def run_all(self):
        while self.run_next():
            pass
