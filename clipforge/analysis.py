"""Analyse viral-clip data the user supplies (manual / public export).

No scraping, no evasion: paste titles, views, likes, durations you can see
publicly, and ClipForge extracts the patterns worth copying *in style* —
never the footage itself.
"""
from __future__ import annotations
import re
from collections import Counter

HOOK_WORDS = ["last", "survive", "win", "money", "challenge", "impossible",
              "secret", "never", "stop", "wait", "free", "vs", "hours",
              "days", "biggest", "smallest", "only", "first"]


def analyse_clips(clips: list[dict]) -> dict:
    """clips: [{title, views, likes, duration_s, channel}] -> patterns."""
    if not clips:
        return {"count": 0, "patterns": [], "advice": ["Add viral clips you found publicly."]}
    scored = []
    for c in clips:
        views = max(int(c.get("views") or 0), 0)
        likes = max(int(c.get("likes") or 0), 0)
        dur = float(c.get("duration_s") or 0)
        like_rate = likes / views if views else 0
        score = views * (0.5 + like_rate)
        scored.append({**c, "views": views, "likes": likes, "duration_s": dur,
                       "like_rate": round(like_rate, 4), "score": round(score)})
    scored.sort(key=lambda x: x["score"], reverse=True)
    top = scored[:max(1, len(scored) // 2)]
    durations = [c["duration_s"] for c in top if c["duration_s"]]
    avg_dur = round(sum(durations) / len(durations), 1) if durations else 45
    words = Counter()
    for c in top:
        for w in re.findall(r"[a-z']+", str(c.get("title", "")).lower()):
            if w in HOOK_WORDS:
                words[w] += 1
    patterns = [f"Top clips average {avg_dur}s — aim {max(20, avg_dur-10):.0f}–{avg_dur+10:.0f}s."]
    if words:
        patterns.append("Hook words in winners: " + ", ".join(w for w, _ in words.most_common(6)))
    q = sum(1 for c in top if "?" in str(c.get("title", "")))
    if q:
        patterns.append(f"{q}/{len(top)} winners use a question title.")
    nums = sum(1 for c in top if re.search(r"\d", str(c.get("title", ""))))
    if nums:
        patterns.append(f"{nums}/{len(top)} winners put a number/money figure in the title.")
    return {
        "count": len(scored), "ranked": scored, "avg_winner_duration_s": avg_dur,
        "hook_words": [w for w, _ in words.most_common(8)], "patterns": patterns,
        "advice": [
            "Hook in first 2 seconds: state the stakes, no intro.",
            "New twist every 3–4 seconds; re-hook near 15s.",
            "Captions: 3–5 huge words, centre-lower safe zone, word highlight.",
            "MrBeast permits clipping his normal videos; Beast Games only via campaign.",
        ],
    }
