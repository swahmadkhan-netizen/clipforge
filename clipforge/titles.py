"""Auto title / thumbnail text / description from source + moment."""
from __future__ import annotations
import re

HOOK_TEMPLATES = [
    "He {verb} {stakes} 😱",
    "Last to {verb} wins {stakes}",
    "Nobody expected this ending…",
    "This should be impossible",
    "Wait for the end 👀",
]


def _stakes(title: str) -> str:
    m = re.search(r"\$[\d,]+(?:\.\d+)?[kKmM]?", title or "")
    return m.group(0) if m else "everything"


def make_title(source_title: str, moment: dict | None = None,
               transcript: str = "") -> str:
    base = re.sub(r"\s+", " ", (source_title or "Insane moment")).strip()
    stakes = _stakes(base)
    why = " ".join((moment or {}).get("why", []))
    if "reveal" in why and stakes != "everything":
        title = f"He won {stakes}?! 😱"
    elif re.search(r"last to", base, re.I):
        title = base[:70] + " — the ending 😱"
    elif stakes != "everything":
        title = f"{stakes} on the line… wait for it 👀"
    else:
        title = base[:80]
    return title[:100]


def thumbnail_text(title: str, max_words: int = 3) -> str:
    """Huge 2-4 word thumbnail text (centre-safe, readable tiny)."""
    max_words = max(2, min(4, int(max_words or 3)))
    stakes = _stakes(title)
    if stakes != "everything":
        words = [stakes, "WON?!"]
        extra = [w.upper() for w in re.findall(r"[A-Za-z']+", title)
                 if w.lower() not in ("the", "a", "to", "of", "and", "he", "she", "won")]
        extra += ["INSANE", "ENDING"]
        return " ".join((words + extra)[:max_words])
    words = [w for w in re.findall(r"[A-Za-z']+", title)
             if w.lower() not in ("the", "a", "to", "of", "and", "he", "she")]
    return " ".join(words[:max_words]).upper() or "WAIT FOR IT"


def make_description(title: str, source_url: str = "",
                     campaign: dict | None = None) -> str:
    lines = [title, ""]
    if source_url:
        lines.append(f"Full video: {source_url}")
    c = campaign or {}
    tags = str(c.get("required_hashtags", "")).strip()
    lines.append(tags or "#shorts #mrbeast #clips")
    if c.get("campaign_name"):
        lines.append("#ad")  # paid campaign disclosure
    return "\n".join(lines)
