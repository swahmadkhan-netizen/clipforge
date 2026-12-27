"""SEO metadata: title/description templates, tags, playlist, location.

Every clip (automatic, manual, or pasted-link) gets the same SEO treatment
from Settings, so uploads are consistent and target the chosen audience
(default: United States, en-US).
"""
from __future__ import annotations
import re

DEFAULT_SEO = {
    "title_template": "{title} #shorts",
    "description_template": (
        "{title}\n\n"
        "The craziest moment from: {source_title}\n"
        "Full video: {source_url}\n\n"
        "Follow for daily clips!\n\n"
        "{hashtags}"
    ),
    "hashtags": "#shorts #mrbeast #clips #viral #challenge",
    "tags": "mrbeast, mrbeast clips, shorts, viral clips, challenge, "
            "mrbeast shorts, funny moments, best moments",
    "playlist_name": "MrBeast Clips",
    "playlist_id": "",
    "location": "United States",
    "language": "en-US",
    "category_id": "24",  # Entertainment
}

DEFAULT_THUMBNAIL = {
    "template": "yellow-punch",
    "text_color": "#ffd23f",
    "stroke_color": "#000000",
    "accent_color": "#ff3b30",
    "words": 3,            # huge words, clamped 2-4
    "font_scale": 1.0,     # 0.7 - 1.4
    "upload": True,        # set thumbnail via API after upload
}

THUMBNAIL_TEMPLATES = {
    "yellow-punch": {"text_color": "#ffd23f", "stroke_color": "#000000",
                     "accent_color": "#ff3b30"},
    "white-clean": {"text_color": "#ffffff", "stroke_color": "#000000",
                    "accent_color": "#ffd23f"},
    "red-alert": {"text_color": "#ffffff", "stroke_color": "#7a0000",
                  "accent_color": "#ff3b30"},
    "green-money": {"text_color": "#3ddc84", "stroke_color": "#000000",
                    "accent_color": "#ffd23f"},
}

# Recording-location coordinates for common targets (YouTube recordingDetails).
LOCATION_COORDS = {
    "united states": (39.8283, -98.5795), "usa": (39.8283, -98.5795),
    "us": (39.8283, -98.5795), "new york": (40.7128, -74.0060),
    "los angeles": (34.0522, -118.2437), "united kingdom": (54.0, -2.5),
    "canada": (56.1304, -106.3468), "australia": (-25.2744, 133.7751),
    "oman": (21.4735, 55.9754), "india": (20.5937, 78.9629),
}

CATEGORIES = {"1": "Film & Animation", "10": "Music", "17": "Sports",
              "20": "Gaming", "22": "People & Blogs", "23": "Comedy",
              "24": "Entertainment", "25": "News & Politics",
              "26": "Howto & Style", "27": "Education",
              "28": "Science & Technology"}


def parse_tags(tags) -> list[str]:
    if isinstance(tags, list):
        raw = tags
    else:
        raw = re.split(r"[,\n]", str(tags or ""))
    out, seen = [], set()
    for t in raw:
        t = str(t).strip().lstrip("#")
        if t and t.lower() not in seen:
            seen.add(t.lower()); out.append(t[:100])
    return out[:30]


def _render(template: str, values: dict) -> str:
    def sub(m):
        return str(values.get(m.group(1), ""))
    return re.sub(r"\{(\w+)\}", sub, template or "")


def apply_seo(job: dict, settings: dict) -> dict:
    """Fill job title/description/tags/playlist/location from Settings SEO.

    Idempotent-ish: the raw auto title is kept in job['base_title'] so
    re-applying never stacks templates.
    """
    seo = {**DEFAULT_SEO, **(settings.get("seo") or {})}
    thumb = {**DEFAULT_THUMBNAIL, **(settings.get("thumbnail") or {})}
    from .titles import make_title, thumbnail_text
    base = job.get("base_title") or job.get("title") or make_title(
        job.get("source_title", ""), {"why": job.get("moment_why", [])})
    job["base_title"] = base
    values = {
        "title": base, "source_title": job.get("source_title", ""),
        "source_url": job.get("source_url", ""),
        "channel": settings.get("post_channel_name", ""),
        "hashtags": seo.get("hashtags", ""),
        "location": seo.get("location", ""),
    }
    title = re.sub(r"\s+", " ", _render(seo["title_template"], values)).strip()
    job["title"] = (title or base)[:100]
    desc = _render(seo["description_template"], values)
    desc = re.sub(r"\n{3,}", "\n\n", desc).strip()
    campaign = job.get("vyro") or settings.get("vyro") or {}
    required = str(campaign.get("required_hashtags", "")).strip()
    if required and required.lower() not in desc.lower():
        desc += f"\n{required}"
    if campaign.get("campaign_name") and "#ad" not in desc.lower():
        desc += "\n#ad"
    job["description"] = desc[:5000]
    job["tags"] = parse_tags(seo.get("tags"))
    job["playlist_name"] = seo.get("playlist_name", "")
    job["playlist_id"] = seo.get("playlist_id", "")
    job["location"] = seo.get("location", "United States")
    job["language"] = seo.get("language", "en-US")
    job["category_id"] = str(seo.get("category_id", "24"))
    job["post_channel_name"] = settings.get("post_channel_name", "")
    job["post_channel_id"] = settings.get("post_channel_id", "")
    words = max(2, min(4, int(thumb.get("words", 3) or 3)))
    job["thumbnail_text"] = thumbnail_text(base, words)
    job["thumbnail"] = thumb
    job["privacy"] = job.get("privacy") or settings.get("privacy", "public")
    return job
