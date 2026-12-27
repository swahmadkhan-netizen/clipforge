"""Local dashboard server (stdlib only) + automatic loop."""
from __future__ import annotations
import json, ntpath, os, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .analysis import analyse_clips
from .automation import (AutoLoop, load_settings, save_settings,
                         public_settings, poll_once, read_logs, log,
                         queue_paste_link, load_pending_links)
from . import oauth as oauth_mod
from . import seo as seo_mod
from .pipeline import JobQueue, DATA_DIR
from .watcher import api_video_stats
from . import vyro as vyro_mod
from . import downloader as dl_mod
from . import updater as updater_mod

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION = updater_mod.CURRENT_VERSION
QUEUE = JobQueue()
LOOP = AutoLoop(QUEUE)

_quit_handler = None
_quitting = False
_quit_lock = threading.Lock()


def set_quit_handler(fn):
    """Register what /api/quit (Ctrl+Q) should close, e.g. the window."""
    global _quit_handler
    _quit_handler = fn


def relaunch_command(argv=None, executable=None, frozen=None):
    """Command to start a fresh ClipForge (exe or source)."""
    argv = list(sys.argv[1:] if argv is None else argv)
    executable = executable or sys.executable
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if frozen:
        return [executable] + argv
    return [executable, os.path.join(ROOT, "clipforge_app.py")] + argv


# Windows creation flags (values fixed by Win32; getattr fallback for tests
# running off Windows where subprocess lacks them).
_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def _replacement_cwd(executable=None, frozen=None):
    """Exe folder when frozen (ROOT is PyInstaller's temp _MEIPASS, which
    is deleted as the old process exits — a child started there can die
    or fail to start); project root from source."""
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if frozen:
        exe = executable or sys.executable
        if "\\" in exe or (len(exe) > 1 and exe[1] == ":"):
            return ntpath.dirname(exe)
        return os.path.dirname(os.path.abspath(exe))
    return ROOT


def spawn_replacement(popen=None, delay_s=0, _os_name=None):
    """Launch a fully detached replacement ClipForge (Ctrl+R).

    Detached + own process group + breakaway-from-job + DEVNULL stdio:
    the child must survive this process exiting. Before, it inherited
    stdio/handles and the dying parent's job/temp cwd, and the single
    fixed 1.5s delay raced the old process releasing the lock — the
    replacement exited as 'already running' and nothing reopened.
    Now the child itself waits/retry-acquires the lock (see
    clipforge_app), so no fixed delay is needed here.
    """
    popen = popen or subprocess.Popen
    env = dict(os.environ, CLIPFORGE_RESTART="1",
               CLIPFORGE_RESTART_DELAY=str(delay_s))
    kwargs = {"cwd": _replacement_cwd(), "env": env, "close_fds": True,
              "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
              "stderr": subprocess.DEVNULL}
    if (_os_name or os.name) == "nt":
        flags = _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP
        try:
            return popen(relaunch_command(),
                         creationflags=flags | _CREATE_BREAKAWAY_FROM_JOB,
                         **kwargs)
        except OSError:
            # Job object may forbid breakaway; detached alone still works.
            return popen(relaunch_command(), creationflags=flags, **kwargs)
    kwargs["start_new_session"] = True
    return popen(relaunch_command(), **kwargs)


def _do_restart(httpd, spawn=None):
    try:
        log(DATA_DIR, "ClipForge restarting (Ctrl+R)")
    except Exception:
        pass
    try:
        (spawn or spawn_replacement)()
    except Exception:
        pass
    _do_quit(httpd)


def _do_quit(httpd):
    """Close the desktop window and shut the server down cleanly, once."""
    global _quitting
    with _quit_lock:
        if _quitting:
            return
        _quitting = True
    try:
        log(DATA_DIR, "ClipForge quitting (Ctrl+Q)")
    except Exception:
        pass
    if _quit_handler is not None:
        try:
            _quit_handler()
        except Exception:
            pass
    try:
        httpd.shutdown()
    except Exception:
        pass
    try:
        httpd.server_close()
    except Exception:
        pass


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True  # quit never waits on a stuck request thread


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            path = os.path.join(ROOT, "frontend", "index.html")
            if not os.path.isfile(path):
                import sys
                path = os.path.join(getattr(sys, "_MEIPASS", ROOT),
                                    "frontend", "index.html")
            with open(path, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body)
        elif self.path == "/api/state":
            settings = load_settings()
            self._json({"version": VERSION, "jobs": QUEUE.jobs,
                        "settings": public_settings(settings),
                        "pending_links": load_pending_links(),
                        "youtube": oauth_mod.connection_info(DATA_DIR),
                        "logs": read_logs(limit=60),
                        "auto_running": bool(LOOP.thread and LOOP.thread.is_alive()),
                        "last_poll": LOOP.last_poll,
                        "tools": dl_mod.tools_status(),
                        "update": updater_mod.update_state(),
                        "vyro_checklist": vyro_mod.checklist(
                            {"length_s": settings["clip_length_s"]},
                            settings.get("vyro"))})
        elif self.path.startswith("/thumb/"):
            job_id = self.path[len("/thumb/"):].split("?")[0]
            path = os.path.join(DATA_DIR, "out", job_id, "thumbnail.jpg")
            if not job_id.replace("-", "").isalnum() or not os.path.isfile(path):
                return self._json({"error": "no thumbnail yet"}, 404)
            with open(path, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body)
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        try:
            data = self._body()
            if self.path == "/api/analyse":
                clips = data.get("clips", [])
                ids = [c["video_id"] for c in clips if c.get("video_id")]
                stats = api_video_stats(ids) if ids else {}
                for c in clips:
                    c.update(stats.get(c.get("video_id"), {}))
                self._json(analyse_clips(clips))
            elif self.path == "/api/jobs":
                if not data.get("rights_confirmed"):
                    return self._json({"error": "Confirm rights first."}, 400)
                settings = load_settings()
                data.setdefault("upload", settings.get("upload"))
                data.setdefault("polish", settings.get("polish", True))
                data.setdefault("words_per_block",
                                settings.get("words_per_block", 4))
                job = QUEUE.add(seo_mod.apply_seo(data, settings))
                threading.Thread(target=QUEUE.run_all, daemon=True).start()
                self._json(job)
            elif self.path == "/api/paste-link":
                if not data.get("rights_confirmed"):
                    return self._json({"error": "Confirm rights first."}, 400)
                result = queue_paste_link(
                    QUEUE, data.get("url", ""), load_settings(),
                    clips=data.get("clips"))
                if result.get("queued"):
                    threading.Thread(target=QUEUE.run_all, daemon=True).start()
                self._json(result, 200 if result.get("ok") else 400)
            elif self.path == "/api/youtube/connect":
                result = oauth_mod.start_connect(DATA_DIR)
                log(DATA_DIR, "Connect YouTube: " + (
                    "Google sign-in opened" if result.get("ok")
                    else result.get("error", "failed")))
                self._json(result, 200 if result.get("ok") else 400)
            elif self.path == "/api/update/check":
                self._json(updater_mod.check_for_update())
            elif self.path == "/api/update/apply":
                result = updater_mod.apply_update(DATA_DIR)
                self._json(result)
                if result.get("status") == "restarting":
                    log(DATA_DIR, "Auto-update downloaded - restarting")
                    threading.Thread(target=_do_quit,
                                     args=(self.server,), daemon=True).start()
            elif self.path == "/api/restart":
                self._json({"ok": True, "restarting": True})
                threading.Thread(target=_do_restart, args=(self.server,),
                                 daemon=True).start()
            elif self.path == "/api/quit":
                # Ctrl+Q: answer first, then close window + server.
                self._json({"ok": True, "quitting": True})
                threading.Thread(target=_do_quit, args=(self.server,),
                                 daemon=True).start()
            elif self.path == "/api/run":
                threading.Thread(target=QUEUE.run_all, daemon=True).start()
                self._json({"ok": True})
            elif self.path == "/api/poll":
                summary = poll_once(QUEUE, load_settings())
                threading.Thread(target=QUEUE.run_all, daemon=True).start()
                self._json(summary)
            elif self.path == "/api/settings":
                settings = save_settings(data)
                log(DATA_DIR, f"Settings saved: auto={settings['auto']} "
                              f"{settings['posts_per_day']} posts/day "
                              f"at {settings['post_times']}")
                if settings.get("auto"):
                    LOOP.start()
                self._json({"ok": True,
                            "settings": public_settings(settings)})
            else:
                self._json({"error": "not found"}, 404)
        except Exception as e:
            self._json({"error": str(e)}, 500)


# Watcher/download/queue work starts this long after launch so the
# window is shown and responsive first (slow-open fix). Manual
# "Check now" / Run queue / paste-link still act immediately.
STARTUP_LOOP_DELAY_S = 12.0


def create_server(port: int = 8765, loop_delay_s=None) -> ThreadingHTTPServer:
    """Dashboard server + automation loop (deferred if auto mode is on)."""
    try:
        settings = load_settings()
        if settings.get("auto"):
            LOOP.start(initial_delay_s=STARTUP_LOOP_DELAY_S
                       if loop_delay_s is None else loop_delay_s)
            log(DATA_DIR, "ClipForge started — automatic mode ON "
                          f"(watching {settings['channel_name']}, "
                          f"{settings['posts_per_day']} posts/day)")
    except Exception as e:
        # Dashboard must open even if automation/settings are broken.
        try:
            log(DATA_DIR, f"Automation start failed (dashboard still "
                          f"opens): {e}")
        except Exception:
            pass
    try:
        return DashboardServer(("127.0.0.1", port), Handler)
    except OSError:
        # Port taken (usually a stale older ClipForge still running):
        # use a free port so this build's dashboard/API is what opens,
        # never the stale server's.
        return DashboardServer(("127.0.0.1", 0), Handler)


def main(port: int = 8765):
    print(f"ClipForge dashboard: http://127.0.0.1:{port}")
    create_server(port).serve_forever()


if __name__ == "__main__":
    main()
