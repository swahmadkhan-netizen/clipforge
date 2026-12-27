"""Watch a YouTube channel for new long videos — official routes only.

Routes (no scraping, no evasion):
1. YouTube RSS feed: https://www.youtube.com/feeds/videos.xml?channel_id=UC...
   Public, no key needed. Gives latest ~15 uploads.
2. YouTube Data API v3 with the user's own YOUTUBE_API_KEY (optional):
   richer metadata (duration, view counts) for pattern analysis.

Seen-video state persists in ClipForgeData/seen.json so each new video is
queued exactly once.
"""
from __future__ import annotations
import json, os, re, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

NS = {"atom": "http://www.w3.org/2005/Atom",
      "yt": "http://www.youtube.com/xml/schemas/2015",
      "media": "http://search.yahoo.com/mrss/"}

# MrBeast main channel (public channel ID)
MRBEAST_CHANNEL_ID = "UCX6OQ3DkcsbYNE6H8uQQuVA"


def rss_url(channel_id: str) -> str:
    return f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"


def parse_rss(xml_text: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    out = []
    for e in root.findall("atom:entry", NS):
        vid = e.findtext("yt:videoId", default="", namespaces=NS)
        if not vid:
            continue
        out.append({
            "video_id": vid,
            "title": e.findtext("atom:title", default="", namespaces=NS),
            "url": f"https://www.youtube.com/watch?v={vid}",
            "published": e.findtext("atom:published", default="", namespaces=NS),
            "channel": e.findtext("atom:author/atom:name", default="", namespaces=NS),
        })
    return out


def fetch_rss(channel_id: str, timeout: int = 30) -> list[dict]:
    req = urllib.request.Request(rss_url(channel_id),
                                 headers={"User-Agent": "ClipForge/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return parse_rss(r.read().decode("utf-8", "ignore"))


def fetch_api_videos(channel_id: str, api_key: str | None = None,
                     max_results: int = 10) -> list[dict]:
    """Optional Data API route. Needs user's own YOUTUBE_API_KEY."""
    key = api_key or os.environ.get("YOUTUBE_API_KEY", "")
    if not key:
        return []
    q = urllib.parse.urlencode({
        "key": key, "channelId": channel_id, "part": "snippet",
        "order": "date", "type": "video", "maxResults": max_results})
    with urllib.request.urlopen(
            f"https://www.googleapis.com/youtube/v3/search?{q}", timeout=30) as r:
        data = json.loads(r.read().decode())
    out = []
    for item in data.get("items", []):
        vid = item.get("id", {}).get("videoId")
        if vid:
            out.append({"video_id": vid,
                        "title": item["snippet"]["title"],
                        "url": f"https://www.youtube.com/watch?v={vid}",
                        "published": item["snippet"]["publishedAt"],
                        "channel": item["snippet"]["channelTitle"]})
    return out


def api_video_stats(video_ids: list[str], api_key: str | None = None) -> dict:
    """Public view/like counts + durations via Data API (user's key)."""
    key = api_key or os.environ.get("YOUTUBE_API_KEY", "")
    if not key or not video_ids:
        return {}
    q = urllib.parse.urlencode({
        "key": key, "part": "statistics,contentDetails,snippet",
        "id": ",".join(video_ids[:50])})
    with urllib.request.urlopen(
            f"https://www.googleapis.com/youtube/v3/videos?{q}", timeout=30) as r:
        data = json.loads(r.read().decode())
    stats = {}
    for item in data.get("items", []):
        dur = item.get("contentDetails", {}).get("duration", "")
        stats[item["id"]] = {
            "title": item["snippet"]["title"],
            "views": int(item.get("statistics", {}).get("viewCount", 0)),
            "likes": int(item.get("statistics", {}).get("likeCount", 0)),
            "duration_s": _iso8601_seconds(dur),
        }
    return stats


def _iso8601_seconds(s: str) -> int:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return 0
    h, mi, sec = (int(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + sec


class SeenStore:
    def __init__(self, data_dir: str):
        os.makedirs(data_dir, exist_ok=True)
        self.path = os.path.join(data_dir, "seen.json")
        try:
            with open(self.path, encoding="utf-8") as f:
                self.seen = set(json.load(f))
        except Exception:
            self.seen = set()

    def new_videos(self, videos: list[dict], mark: bool = True) -> list[dict]:
        fresh = [v for v in videos if v["video_id"] not in self.seen]
        if mark:
            self.seen.update(v["video_id"] for v in fresh)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(sorted(self.seen), f, indent=2)
        return fresh
