"""Posting schedule: posts/day at chosen times, retries with backoff."""
from __future__ import annotations
import time
from datetime import datetime, timedelta, timezone


def next_slots(posts_per_day: int, times: list[str], count: int,
               now: datetime | None = None) -> list[datetime]:
    """Next `count` posting datetimes (local time) from HH:MM times."""
    now = now or datetime.now().astimezone()
    clean = sorted({t for t in times if _valid(t)}) or ["17:00"]
    per_day = max(1, min(posts_per_day, len(clean)))
    daily = clean[:per_day] if posts_per_day <= len(clean) else clean
    slots, day = [], now.date()
    while len(slots) < count:
        for t in daily:
            h, m = map(int, t.split(":"))
            dt = datetime(day.year, day.month, day.day, h, m,
                          tzinfo=now.tzinfo)
            if dt > now:
                slots.append(dt)
                if len(slots) >= count:
                    break
        day += timedelta(days=1)
    return slots


def _valid(t: str) -> bool:
    try:
        h, m = map(int, str(t).split(":"))
        return 0 <= h <= 23 and 0 <= m <= 59
    except Exception:
        return False


def assign_schedule(jobs: list[dict], posts_per_day: int,
                    times: list[str], now: datetime | None = None) -> list[dict]:
    """Give each unscheduled queued job a publish_at slot, in order."""
    pending = [j for j in jobs if j.get("status") in ("queued", "ready")
               and not j.get("publish_at")]
    slots = next_slots(posts_per_day, times, len(pending), now)
    for job, slot in zip(pending, slots):
        job["publish_at"] = slot.isoformat()
    return jobs


def retry_delay(attempt: int, base_s: float = 60) -> float:
    """Exponential backoff: 1m, 5m, 20m, capped 1h."""
    return min(base_s * (5 ** max(attempt - 1, 0)), 3600)


def due(job: dict, now_ts: float | None = None) -> bool:
    if job.get("next_retry_at", 0) > (now_ts or time.time()):
        return False
    return job.get("status") in ("queued", "ready")
