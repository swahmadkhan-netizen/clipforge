"""YouTube upload: dry-run payload by default.

Real upload ONLY with the user's own OAuth access token — saved in
Settings (locally, masked in the dashboard) or YOUTUBE_ACCESS_TOKEN env.
No token = no upload, just the exact payload that would be sent, including
SEO title/description/tags, language, category, recording location
(default United States), playlist, and thumbnail plan.

After a real upload, where the API allows, ClipForge also:
- sets the custom thumbnail (thumbnails.set), and
- adds the video to the playlist (playlistItems.insert; creates the
  playlist by name first if no playlist ID was given).
Each step reports its own status; a thumbnail/playlist failure never
fails the upload itself.
"""
from __future__ import annotations
import json, os, urllib.request, urllib.parse
from .seo import LOCATION_COORDS


def build_payload(job: dict) -> dict:
    title = (job.get("title") or "Untitled clip")[:100]
    language = job.get("language") or "en-US"
    location = job.get("location") or "United States"
    coords = LOCATION_COORDS.get(str(location).strip().lower())
    recording = {"locationDescription": location}
    if coords:
        recording["location"] = {"latitude": coords[0], "longitude": coords[1],
                                 "altitude": 0.0}
    return {
        "snippet": {
            "title": title,
            "description": job.get("description") or f"{title}\n\n#shorts",
            "tags": job.get("tags") or ["shorts"],
            "categoryId": str(job.get("category_id") or "24"),
            "defaultLanguage": language,
            "defaultAudioLanguage": language,
        },
        "status": {"privacyStatus": ("private" if job.get("publish_at")
                                     else job.get("privacy", "private")),
                   "selfDeclaredMadeForKids": False,
                   **({"publishAt": job["publish_at"]} if job.get("publish_at") else {})},
        "recordingDetails": recording,
        # Not part of videos.insert — ClipForge applies these after upload.
        "_clipforge": {
            "post_channel_name": job.get("post_channel_name", ""),
            "post_channel_id": job.get("post_channel_id", ""),
            "playlist_name": job.get("playlist_name", ""),
            "playlist_id": job.get("playlist_id", ""),
            "location": location, "language": language,
            "thumbnail_text": job.get("thumbnail_text", ""),
            "thumbnail_upload": bool((job.get("thumbnail") or {}).get("upload", True)),
        },
    }


def _api(token: str, method: str, url: str, body=None,
         content_type="application/json; charset=UTF-8") -> dict:
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}", "Content-Type": content_type})
    with urllib.request.urlopen(req, timeout=300) as r:
        raw = r.read()
        return json.loads(raw.decode()) if raw else {}


def set_thumbnail(token: str, video_id: str, thumb_path: str) -> dict:
    with open(thumb_path, "rb") as f:
        data = f.read()
    q = urllib.parse.urlencode({"uploadType": "media", "videoId": video_id})
    _api(token, "POST",
         f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?{q}",
         data, "image/jpeg")
    return {"status": "thumbnail_set"}


def add_to_playlist(token: str, video_id: str, playlist_id: str = "",
                    playlist_name: str = "", privacy: str = "public") -> dict:
    if not playlist_id and playlist_name:
        created = _api(token, "POST",
                       "https://www.googleapis.com/youtube/v3/playlists"
                       "?part=snippet,status",
                       {"snippet": {"title": playlist_name,
                                    "description": "Clips made with ClipForge"},
                        "status": {"privacyStatus": privacy}})
        playlist_id = created.get("id", "")
    if not playlist_id:
        return {"status": "no_playlist"}
    _api(token, "POST",
         "https://www.googleapis.com/youtube/v3/playlistItems?part=snippet",
         {"snippet": {"playlistId": playlist_id,
                      "resourceId": {"kind": "youtube#video",
                                     "videoId": video_id}}})
    return {"status": "added_to_playlist", "playlist_id": playlist_id}


def upload(video_path: str, job: dict, token: str = "",
           thumbnail_path: str = "") -> dict:
    payload = build_payload(job)
    token = (token or os.environ.get("YOUTUBE_ACCESS_TOKEN", "")).strip()
    if not token:
        return {"status": "dry_run_ok", "payload": payload,
                "note": "Add your YouTube token in Settings (or "
                        "YOUTUBE_ACCESS_TOKEN) for a real upload."}
    api_payload = {k: v for k, v in payload.items() if not k.startswith("_")}
    size = os.path.getsize(video_path)
    req = urllib.request.Request(
        "https://www.googleapis.com/upload/youtube/v3/videos"
        "?uploadType=resumable&part=snippet,status,recordingDetails",
        data=json.dumps(api_payload).encode(), method="POST",
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json; charset=UTF-8",
                 "X-Upload-Content-Length": str(size),
                 "X-Upload-Content-Type": "video/mp4"})
    with urllib.request.urlopen(req, timeout=60) as r:
        session_url = r.headers["Location"]
    with open(video_path, "rb") as f:
        data = f.read()
    req2 = urllib.request.Request(session_url, data=data, method="PUT",
                                  headers={"Content-Type": "video/mp4"})
    with urllib.request.urlopen(req2, timeout=3600) as r:
        result = json.loads(r.read().decode())
    video_id = result.get("id")
    out = {"status": "uploaded", "video_id": video_id,
           "url": f"https://youtube.com/shorts/{video_id}", "payload": payload}
    meta = payload["_clipforge"]
    if thumbnail_path and meta["thumbnail_upload"] and os.path.isfile(thumbnail_path):
        try:
            out["thumbnail"] = set_thumbnail(token, video_id, thumbnail_path)
        except Exception as e:  # never fail the upload over a thumbnail
            out["thumbnail"] = {"status": "thumbnail_failed", "error": str(e)[:300]}
    if meta["playlist_id"] or meta["playlist_name"]:
        try:
            out["playlist"] = add_to_playlist(
                token, video_id, meta["playlist_id"], meta["playlist_name"],
                job.get("privacy", "public"))
        except Exception as e:
            out["playlist"] = {"status": "playlist_failed", "error": str(e)[:300]}
    return out
