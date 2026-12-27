"""Automatic moment detection: find the clip-worthy seconds in a long video.

Signals combined (all local, ffmpeg-based):
- Audio energy: RMS loudness per 0.5s — shouts, reveals, reactions spike.
- Scene cuts: ffmpeg scene-change detection — fast cutting = high stakes.
- Transcript keywords: money / win / survive / impossible / last / secret...
  (when a transcript with rough timing is available)

Windows of the target clip length are scored; top non-overlapping moments
are returned. This is a heuristic ranker, not magic — it finds loud,
fast, keyword-dense moments, which is exactly what viral clips are made of.
"""
from __future__ import annotations
import math, os, re, struct, wave
from .subproc import run_hidden

KEYWORDS = {
    "money": 3, "dollar": 3, "win": 3, "won": 3, "survive": 3, "survived": 3,
    "impossible": 3, "last": 2, "secret": 2, "challenge": 2, "never": 2,
    "biggest": 2, "million": 3, "free": 2, "stop": 2, "wait": 2,
    "oh": 1, "wow": 2, "crazy": 2, "insane": 2, "only": 1, "first": 1,
    "hours": 1, "days": 1, "vs": 1, "lose": 2, "lost": 2, "eliminated": 3,
}


def audio_energy(video_path: str, workdir: str, bucket_s: float = 0.5) -> list[float]:
    """RMS energy per bucket, normalised 0..1."""
    wav = os.path.join(workdir, "energy.wav")
    run_hidden(["ffmpeg", "-y", "-v", "quiet", "-i", video_path,
                    "-vn", "-ac", "1", "-ar", "8000", wav],
                   check=True, timeout=3600)
    with wave.open(wav, "rb") as w:
        rate, n = w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    samples = struct.unpack(f"<{len(raw)//2}h", raw[: len(raw) // 2 * 2])
    per = max(1, int(rate * bucket_s))
    energies = []
    for i in range(0, len(samples), per):
        chunk = samples[i:i + per]
        if chunk:
            energies.append(math.sqrt(sum(s * s for s in chunk) / len(chunk)))
    peak = max(energies) if energies else 1
    return [round(e / peak, 4) if peak else 0 for e in energies]


def scene_cuts(video_path: str, threshold: float = 0.35) -> list[float]:
    """Timestamps (s) of scene changes via ffmpeg."""
    r = run_hidden(
        ["ffmpeg", "-i", video_path, "-vf",
         f"select='gt(scene,{threshold})',metadata=print",
         "-an", "-f", "null", "-"],
        capture_output=True, text=True, timeout=3600)
    return [float(m) for m in re.findall(r"pts_time:([\d.]+)", r.stderr)]


def keyword_score(text: str) -> float:
    words = re.findall(r"[a-z']+", (text or "").lower())
    return float(sum(KEYWORDS.get(w, 0) for w in words))


def score_windows(duration_s: float, energies: list[float], cuts: list[float],
                  clip_len: float = 45, bucket_s: float = 0.5,
                  transcript: str = "") -> list[dict]:
    """Score every possible clip window; return ranked moments."""
    if duration_s <= clip_len:
        return [{"start_s": 0.0, "length_s": round(duration_s, 1),
                 "score": 1.0, "why": ["whole video fits one clip"]}]
    kw = keyword_score(transcript)
    moments = []
    step = 2.0
    t = 0.0
    while t + clip_len <= duration_s + 0.01:
        i0, i1 = int(t / bucket_s), int((t + clip_len) / bucket_s)
        window = energies[i0:i1] or [0]
        energy = sum(window) / len(window)
        peak = max(window)
        cut_count = sum(1 for c in cuts if t <= c < t + clip_len)
        cut_rate = min(cut_count / max(clip_len / 3, 1), 1.0)  # cut/3s = max
        # hook: energy in first 2 seconds of the clip
        hook = sum(window[:4]) / max(len(window[:4]), 1)
        score = round(energy * 3 + peak * 2 + cut_rate * 2 + hook * 2
                      + min(kw, 20) / 20, 3)
        why = []
        if peak > 0.8: why.append("loud reaction/reveal")
        if cut_rate > 0.5: why.append("fast cutting")
        if hook > 0.5: why.append("strong first-2s hook")
        if kw >= 6: why.append("keyword-dense speech")
        moments.append({"start_s": round(t, 1), "length_s": clip_len,
                        "score": score, "why": why or ["steady energy"]})
        t += step
    moments.sort(key=lambda m: m["score"], reverse=True)
    # de-overlap: keep moments at least clip_len/2 apart
    picked = []
    for m in moments:
        if all(abs(m["start_s"] - p["start_s"]) >= clip_len / 2 for p in picked):
            picked.append(m)
    return picked


def find_moments(video_path: str, workdir: str, duration_s: float,
                 clip_len: float = 45, count: int = 4,
                 transcript: str = "") -> list[dict]:
    os.makedirs(workdir, exist_ok=True)
    energies = audio_energy(video_path, workdir)
    try:
        cuts = scene_cuts(video_path)
    except Exception:
        cuts = []
    return score_windows(duration_s, energies, cuts, clip_len,
                         transcript=transcript)[:count]
