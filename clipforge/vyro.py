"""Vyro campaign support: fields + rules checklist.

MrBeast explicitly permits clipping/reacting to his normal videos, and Vyro
(his clipping platform) pays per-view for campaign clips. Beast Games /
Prime Video footage is different: only clip it inside a live campaign and
follow that campaign's brief exactly.

ClipForge cannot submit to Vyro for you (that needs your Vyro account) —
it prepares the clip, checks the rules it can check, and records the
campaign fields so submission is one paste.
"""
from __future__ import annotations

CAMPAIGN_FIELDS = ["campaign_name", "campaign_url", "rate_per_1k_views",
                   "min_views", "required_hashtags", "required_handles",
                   "platforms", "deadline", "footage_source"]


def default_campaign() -> dict:
    return {f: "" for f in CAMPAIGN_FIELDS} | {
        "min_views": 5000, "platforms": ["youtube"]}


def checklist(job: dict, campaign: dict | None = None) -> dict:
    """Check everything checkable locally against common Vyro rules."""
    c = {**default_campaign(), **(campaign or job.get("vyro") or {})}
    length = float(job.get("length_s") or 0)
    title = job.get("title") or ""
    tags = " ".join(job.get("tags") or [])
    required = [h for h in str(c.get("required_hashtags", "")).split() if h]
    checks = [
        {"rule": "Clip is 60s or under (Shorts limit with claims)",
         "ok": 0 < length <= 60},
        {"rule": "English captions burned in", "ok": bool(job.get("captions", True))},
        {"rule": "Not a duplicate / someone else's clip",
         "ok": not job.get("duplicate")},
        {"rule": "No bots, fake views, or paid boosting",
         "ok": not job.get("boosted")},
        {"rule": "No impersonation (don't pose as MrBeast)",
         "ok": "official" not in title.lower()},
        {"rule": "Required campaign hashtags present",
         "ok": all(h.lower() in (title + " " + tags).lower() for h in required)},
        {"rule": "Beast Games/Prime footage only inside a live campaign",
         "ok": (job.get("source_type") != "beast_games"
                or bool(c.get("campaign_name")))},
        {"rule": "Ad/paid-partnership disclosure added where brief requires",
         "ok": bool(job.get("disclosure", True))},
    ]
    return {"campaign": c, "checks": checks,
            "passed": all(ch["ok"] for ch in checks),
            "note": "Submit the posted link in your own Vyro account; "
                    "ClipForge cannot submit for you."}
