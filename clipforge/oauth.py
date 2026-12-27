"""Connect YouTube: Google OAuth desktop flow, stdlib only.

Uses the user's own client_secret.json (downloaded from Google Cloud
Console). Searched beside the exe, in the project folder, and in the
data folder. Nothing secret is bundled with ClipForge.

Flow: Settings -> "Connect YouTube" -> Google sign-in opens in the
browser -> Google redirects to a one-shot local loopback server
(http://127.0.0.1:<port>/) -> code exchanged for access + refresh
tokens -> connected channel verified against the channel ClipForge
posts to (Rushbyte Clips by default) -> tokens saved only in local
ClipForgeData/settings.json, masked in the dashboard/API.

Scopes: youtube.upload (post clips, set thumbnails) + youtube
(read own channel, playlists). Access token auto-refreshes before
upload using the refresh token, so connecting is a one-time job.
"""
from __future__ import annotations

import base64
import glob
import hashlib
import json
import os
import secrets
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .paths import DATA_DIR

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
]
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true"
# Refresh a little early so an upload never starts on a dying token.
REFRESH_MARGIN_S = 120
CONNECT_TIMEOUT_S = 300

_lock = threading.Lock()
_status: dict = {"state": "idle", "message": "", "channel": None,
                 "auth_url": "", "updated_at": 0.0}


# --- client_secret.json discovery -----------------------------------------

def _candidate_dirs(data_dir: str, environ=None, exe_dir=None,
                    windows=None, dev_dir=None) -> list[Path]:
    env = os.environ if environ is None else environ
    is_windows = (os.name == "nt") if windows is None else windows
    dirs: list[Path] = []
    # Beside the exe (Desktop) and its ClipForgeData folder. Check
    # sys.executable AND argv[0]: frozen builds set both, and either
    # may be the real ClipForge.exe location.
    exe_candidates = []
    if exe_dir:
        exe_candidates.append(Path(exe_dir))
    if getattr(sys, "frozen", False):
        exe_candidates.append(Path(sys.executable).resolve().parent)
    if sys.argv and sys.argv[0]:
        exe_candidates.append(Path(sys.argv[0]).resolve().parent)
    for exe_parent in exe_candidates:
        dirs += [exe_parent, exe_parent / "ClipForgeData"]
    # Known project location on waqas's PC (frozen exe __file__ is a
    # temp folder, so this must be explicit).
    if dev_dir:
        dirs.append(Path(dev_dir))
    elif is_windows:
        dirs.append(Path(r"C:\dev\clipforge"))
    # User Desktop / Downloads, including OneDrive-redirected Desktop.
    homes = []
    for key in ("USERPROFILE", "OneDrive", "OneDriveConsumer",
                "OneDriveCommercial", "HOME"):
        if env.get(key):
            homes.append(Path(env[key]))
    try:
        homes.append(Path.home())
    except Exception:
        pass
    for home in homes:
        dirs += [home / "Desktop", home / "Downloads", home]
    # Project root (source runs), data folder and beside it.
    project = Path(__file__).resolve().parent.parent
    data = Path(data_dir)
    dirs += [project, data, data.resolve().parent,
             data.resolve().parent / "ClipForgeData"]
    seen, out = set(), []
    for d in dirs:
        try:
            key = str(d).replace("\\", "/").lower().rstrip("/")
        except Exception:
            continue
        if key and key not in seen:
            seen.add(key)
            out.append(d)
    if not out:  # never report an empty searched list
        out = [Path(data_dir or ".")]
    return out


def searched_paths(data_dir: str = DATA_DIR, **kw) -> list[str]:
    return [str(d) for d in _candidate_dirs(data_dir, **kw)]


def _candidate_secret_paths(data_dir: str = DATA_DIR, **kw) -> list[str]:
    """All client_secret candidates, best first, de-duplicated.

    Exact client_secret.json in every searched folder first, then
    Google's downloaded client_secret*.json name. Folders (a folder
    named client_secret.json is a real cause of Errno 13 on Windows)
    are included here so they can be reported as skipped, then
    filtered out by the readability check.
    """
    folders = _candidate_dirs(data_dir, **kw)
    paths: list[str] = []
    for folder in folders:
        paths.append(str(folder / "client_secret.json"))
    for folder in folders:
        try:
            paths += sorted(glob.glob(str(folder / "client_secret*.json")))
        except Exception:
            pass
    seen, out = set(), []
    for path in paths:
        key = path.replace("\\", "/").lower()
        if key not in seen:
            seen.add(key)
            out.append(path)
    return out


def load_client_config(path: str) -> dict:
    """Read one client_secret file. Clear error, never a raw Errno."""
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except PermissionError:
        raise ValueError(
            f"Could not read {path} (permission denied — it may be a "
            "folder, or a OneDrive file that is not downloaded). "
            "Put a readable copy in C:\\dev\\clipforge.")
    except IsADirectoryError:
        raise ValueError(
            f"Could not read {path} (it is a folder, not a file). "
            "Put the real client_secret.json file in C:\\dev\\clipforge.")
    except FileNotFoundError:
        raise ValueError(f"client_secret.json not found at {path}.")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError(
            f"Could not read {path}. Download it again from Google "
            "Cloud Console (Credentials -> OAuth client ID -> "
            "Desktop app) and put it in C:\\dev\\clipforge.")
    if not isinstance(raw, dict):
        raise ValueError(
            f"Could not read {path}. Download it again from Google "
            "Cloud Console (Credentials -> OAuth client ID -> "
            "Desktop app) and put it in C:\\dev\\clipforge.")
    cfg = raw.get("installed") or raw.get("web") or raw
    if not isinstance(cfg, dict) or not cfg.get("client_id") \
            or not cfg.get("client_secret"):
        raise ValueError("client_secret.json has no client_id/client_secret. "
                         "Download it again from Google Cloud Console "
                         "(Credentials -> OAuth client ID -> Desktop app).")
    return {
        "client_id": cfg["client_id"],
        "client_secret": cfg["client_secret"],
        "auth_uri": cfg.get("auth_uri") or AUTH_URL,
        "token_uri": cfg.get("token_uri") or TOKEN_URL,
    }


def _usable_secret(data_dir: str = DATA_DIR, **kw):
    """First readable, valid client_secret, skipping bad copies.

    An unreadable copy (OneDrive placeholder, folder with that name,
    permission denied, broken JSON) must never block a good copy in
    a later folder such as C:\\dev\\clipforge.
    Returns (path_or_None, config_or_None, skipped_paths).
    """
    skipped: list[str] = []
    for path in _candidate_secret_paths(data_dir, **kw):
        try:
            if not os.path.exists(path):
                continue
        except Exception:
            skipped.append(path)
            continue
        try:
            cfg = load_client_config(path)
        except Exception:
            skipped.append(path)
            continue
        return path, cfg, skipped
    return None, None, skipped


def find_client_secret(data_dir: str = DATA_DIR, **kw) -> str | None:
    """First readable, valid client_secret.json, or None.

    Unreadable/invalid copies are skipped, not returned.
    """
    path, _cfg, _skipped = _usable_secret(data_dir, **kw)
    return path


def skipped_client_secrets(data_dir: str = DATA_DIR, **kw) -> list[str]:
    """Copies that exist but could not be read/used (for the UI)."""
    _path, _cfg, skipped = _usable_secret(data_dir, **kw)
    return skipped


# --- settings storage (tokens never leave this PC) -------------------------

def _settings_path(data_dir: str) -> str:
    return os.path.join(data_dir, "settings.json")


def _read_settings(data_dir: str) -> dict:
    try:
        with open(_settings_path(data_dir), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _write_settings(data_dir: str, updates: dict) -> dict:
    os.makedirs(data_dir, exist_ok=True)
    settings = _read_settings(data_dir)
    settings.update(updates)
    tmp = _settings_path(data_dir) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)
    os.replace(tmp, _settings_path(data_dir))
    return settings


def connection_info(data_dir: str = DATA_DIR) -> dict:
    """Public connection state for the dashboard — no token values."""
    secret_path, _cfg, skipped = _usable_secret(data_dir)
    # Read settings/status after the scan, and re-read once if the
    # connect thread finished during it (avoids stale "not connected").
    s = _read_settings(data_dir)
    with _lock:
        status = dict(_status)
    if status["state"] == "connected" and not (
            s.get("youtube_refresh_token")
            or s.get("youtube_access_token")):
        s = _read_settings(data_dir)
    return {
        "client_secret_found": bool(secret_path),
        "client_secret_path": secret_path or "",
        "client_secret_searched_paths": searched_paths(data_dir),
        "client_secret_skipped_paths": skipped,
        "connected": bool(s.get("youtube_refresh_token")
                          or s.get("youtube_access_token")),
        "has_refresh_token": bool(s.get("youtube_refresh_token")),
        "channel_name": s.get("youtube_connected_channel_name", ""),
        "channel_id": s.get("youtube_connected_channel_id", ""),
        "channel_handle": s.get("youtube_connected_channel_handle", ""),
        "connected_at": s.get("youtube_connected_at", 0),
        "expected_channel_name": s.get("post_channel_name", "Rushbyte Clips"),
        "expected_channel_id": s.get(
            "post_channel_id", "UCRwqTGGfxr6ZXTOxVLz1MzA"),
        "flow_state": status["state"],
        "flow_message": status["message"],
        "auth_url": status["auth_url"] if status["state"] == "waiting" else "",
    }


def _set_status(state: str, message: str = "", channel=None,
                auth_url: str = "") -> None:
    with _lock:
        _status.update(state=state, message=message, channel=channel,
                       auth_url=auth_url, updated_at=time.time())


# --- HTTP helpers (injectable for tests) -----------------------------------

def _post_form(url: str, fields: dict) -> dict:
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def _get_json(url: str, access_token: str) -> dict:
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {access_token}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def fetch_my_channel(access_token: str, get_json=_get_json) -> dict:
    data = get_json(CHANNELS_URL, access_token)
    items = data.get("items") or []
    if not items:
        raise ValueError("Google signed in, but no YouTube channel was "
                         "found on that account. Sign in with the account "
                         "that owns Rushbyte Clips.")
    item = items[0]
    snippet = item.get("snippet") or {}
    return {"id": item.get("id", ""), "name": snippet.get("title", ""),
            "handle": snippet.get("customUrl", "")}


def build_auth_url(cfg: dict, redirect_uri: str, state: str,
                   code_challenge: str) -> str:
    params = {
        "client_id": cfg["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",   # refresh token
        "prompt": "consent",        # always return a refresh token
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return cfg["auth_uri"] + "?" + urllib.parse.urlencode(params)


def exchange_code(cfg: dict, code: str, redirect_uri: str,
                  code_verifier: str, post_form=_post_form) -> dict:
    return post_form(cfg["token_uri"], {
        "code": code,
        "client_id": cfg["client_id"],
        "client_secret": cfg["client_secret"],
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
        "code_verifier": code_verifier,
    })


def complete_connection(data_dir: str, cfg: dict, token_response: dict,
                        get_json=_get_json) -> dict:
    """Verify the channel, then save tokens. Wrong channel = not saved."""
    access = (token_response.get("access_token") or "").strip()
    if not access:
        raise ValueError("Google did not return an access token. "
                         "Click Connect YouTube and try again.")
    channel = fetch_my_channel(access, get_json=get_json)
    settings = _read_settings(data_dir)
    expected_id = (settings.get("post_channel_id")
                   or "UCRwqTGGfxr6ZXTOxVLz1MzA").strip()
    expected_name = settings.get("post_channel_name") or "Rushbyte Clips"
    if expected_id and channel["id"] != expected_id:
        raise ValueError(
            f"Connected channel is {channel['name'] or channel['id']}, "
            f"not {expected_name}. Nothing was saved. Click Connect "
            f"YouTube again and choose the {expected_name} account.")
    updates = {
        "youtube_access_token": access,
        "youtube_token_expiry": time.time()
        + float(token_response.get("expires_in") or 3600),
        "youtube_connected_channel_name": channel["name"],
        "youtube_connected_channel_id": channel["id"],
        "youtube_connected_channel_handle": channel["handle"],
        "youtube_connected_at": time.time(),
        "post_channel_name": channel["name"] or expected_name,
        "post_channel_id": channel["id"],
    }
    refresh = (token_response.get("refresh_token") or "").strip()
    if refresh:
        updates["youtube_refresh_token"] = refresh
    _write_settings(data_dir, updates)
    return channel


# --- connect flow (loopback redirect) ---------------------------------------

def start_connect(data_dir: str = DATA_DIR, open_browser=webbrowser.open,
                  post_form=_post_form, get_json=_get_json,
                  timeout_s: int = CONNECT_TIMEOUT_S) -> dict:
    secret_path, cfg, skipped = _usable_secret(data_dir)
    if not secret_path or cfg is None:
        if skipped:
            message = ("Found client_secret.json but could not read "
                       "it: " + "; ".join(skipped)
                       + ". Put a readable copy in C:\\dev\\clipforge, "
                         "then click Connect YouTube again.")
        else:
            message = ("client_secret.json not found. Searched: "
                       + "; ".join(searched_paths(data_dir))
                       + ". Put it in C:\\dev\\clipforge, then click "
                         "Connect YouTube again.")
        _set_status("error", message)
        return {"ok": False, "error": message,
                **connection_info(data_dir)}

    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    result: dict = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            query = urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query)
            code = (query.get("code") or [""])[0]
            error = (query.get("error") or [""])[0]
            got_state = (query.get("state") or [""])[0]
            if error:
                result["error"] = f"Google sign-in was cancelled ({error})."
            elif got_state != state or not code:
                result["error"] = ("Sign-in reply did not match. Click "
                                   "Connect YouTube and try again.")
            else:
                result["code"] = code
            ok = "code" in result
            body = ("<h2>ClipForge: YouTube connected ✓</h2>"
                    "<p>You can close this tab and go back to ClipForge.</p>"
                    if ok else
                    "<h2>ClipForge: sign-in not completed</h2>"
                    "<p>Close this tab and click Connect YouTube again.</p>")
            data = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = HTTPServer(("127.0.0.1", 0), Callback)
    redirect_uri = f"http://127.0.0.1:{server.server_address[1]}/"
    auth_url = build_auth_url(cfg, redirect_uri, state, challenge)
    _set_status("waiting",
                "Google sign-in opened in your browser. Choose the "
                "Rushbyte Clips account and allow access.",
                auth_url=auth_url)

    def run():
        try:
            server.timeout = timeout_s
            server.handle_request()  # one callback, then done
            if "code" not in result:
                raise ValueError(result.get(
                    "error", "Timed out waiting for Google sign-in. "
                             "Click Connect YouTube and try again."))
            tokens = exchange_code(cfg, result["code"], redirect_uri,
                                   verifier, post_form=post_form)
            channel = complete_connection(data_dir, cfg, tokens,
                                          get_json=get_json)
            _set_status("connected",
                        f"Connected ✓ {channel['name']} "
                        f"({channel['handle'] or channel['id']})",
                        channel=channel)
        except Exception as e:
            _set_status("error", str(e))
        finally:
            server.server_close()

    threading.Thread(target=run, daemon=True).start()
    try:
        open_browser(auth_url)
    except Exception:
        pass  # dashboard shows the link as a fallback
    return {"ok": True, "status": "waiting", "auth_url": auth_url,
            "message": _status["message"], **connection_info(data_dir)}


# --- auto-refresh before upload ----------------------------------------------

def get_valid_access_token(data_dir: str = DATA_DIR,
                           post_form=_post_form) -> str:
    """Fresh access token, refreshing first if it is about to expire.

    Falls back to the saved access token when there is no refresh token
    or client_secret.json. Returns "" when nothing is connected.
    """
    settings = _read_settings(data_dir)
    access = (settings.get("youtube_access_token") or "").strip()
    refresh = (settings.get("youtube_refresh_token") or "").strip()
    expiry = float(settings.get("youtube_token_expiry") or 0)
    if access and expiry > time.time() + REFRESH_MARGIN_S:
        return access
    if not refresh:
        return access
    _secret_path, cfg, _skipped = _usable_secret(data_dir)
    if cfg is None:
        return access
    tokens = post_form(cfg["token_uri"], {
        "client_id": cfg["client_id"],
        "client_secret": cfg["client_secret"],
        "refresh_token": refresh,
        "grant_type": "refresh_token",
    })
    new_access = (tokens.get("access_token") or "").strip()
    if not new_access:
        raise ValueError("YouTube token refresh failed. Open Settings "
                         "and click Connect YouTube again.")
    updates = {
        "youtube_access_token": new_access,
        "youtube_token_expiry": time.time()
        + float(tokens.get("expires_in") or 3600),
    }
    if tokens.get("refresh_token"):
        updates["youtube_refresh_token"] = tokens["refresh_token"]
    _write_settings(data_dir, updates)
    return new_access
