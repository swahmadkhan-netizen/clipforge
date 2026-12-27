import os, sys, tempfile, threading, time, types, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clipforge import downloader as dl
from clipforge import subproc
from clipforge.automation import find_source

VID = {"video_id": "abc12345678", "title": "Last To Leave Wins",
       "url": "https://www.youtube.com/watch?v=abc12345678",
       "published": "", "channel": "MrBeast"}


def write_out(opts, size=2048):
    path = opts["outtmpl"].replace("%(ext)s", "mp4")
    with open(path, "wb") as f:
        f.write(b"x" * size)
    return path


class RecordingYDL:
    templates = []

    def __init__(self, opts):
        self.opts = opts
        RecordingYDL.templates.append(opts["outtmpl"])

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def download(self, urls):
        write_out(self.opts)


class TestNoPartUniqueTemp(unittest.TestCase):
    def test_opts_nopart_unique_tmp(self):
        RecordingYDL.templates = []
        with tempfile.TemporaryDirectory() as d:
            path = dl.download_video(VID, d, ydl_factory=RecordingYDL)
            self.assertEqual(path, os.path.join(
                d, "inbox", "abc12345678.mp4"))
            self.assertTrue(os.path.isfile(path))
            template = RecordingYDL.templates[0]
            self.assertIn(".download-tmp", template)
            self.assertIn("%(ext)s", template)
            self.assertNotEqual(
                template, os.path.join(d, "inbox", "abc12345678.mp4"))
        opts = dl._ydl_opts("x.%(ext)s")
        self.assertTrue(opts["nopart"])          # --no-part
        self.assertFalse(opts["continuedl"])
        self.assertTrue(opts["overwrites"])


class FlakyYDL:
    calls = 0
    templates = []

    def __init__(self, opts):
        self.opts = opts
        FlakyYDL.templates.append(opts["outtmpl"])

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def download(self, urls):
        FlakyYDL.calls += 1
        if FlakyYDL.calls == 1:
            err = OSError("Unable to rename file: [WinError 32] The "
                          "process cannot access the file because it is "
                          "being used by another process")
            err.winerror = 32
            raise err
        write_out(self.opts)


class TestLockRetry(unittest.TestCase):
    def test_winerror32_retries_with_delay_fresh_temp(self):
        FlakyYDL.calls = 0
        FlakyYDL.templates = []
        sleeps = []
        with tempfile.TemporaryDirectory() as d:
            path = dl.download_video(VID, d, ydl_factory=FlakyYDL,
                                     sleep=sleeps.append)
            self.assertTrue(os.path.isfile(path))
        self.assertEqual(FlakyYDL.calls, 2)
        self.assertEqual(sleeps, [3])  # delay before retry
        self.assertNotEqual(FlakyYDL.templates[0], FlakyYDL.templates[1])

    def test_non_lock_error_not_retried(self):
        class BadYDL(RecordingYDL):
            calls = 0

            def download(self, urls):
                BadYDL.calls += 1
                raise RuntimeError("Video unavailable")
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError):
                dl.download_video(VID, d, ydl_factory=BadYDL,
                                  sleep=lambda s: None)
        self.assertEqual(BadYDL.calls, 1)

    def test_move_retries_while_locked(self):
        real_replace = os.replace
        state = {"calls": 0}

        def flaky_replace(src, dst):
            state["calls"] += 1
            if state["calls"] == 1:
                err = PermissionError("[WinError 32] being used by "
                                      "another process")
                err.winerror = 32
                raise err
            return real_replace(src, dst)

        sleeps = []
        with tempfile.TemporaryDirectory() as d:
            inbox = os.path.join(d, "inbox")
            os.makedirs(inbox)
            src = os.path.join(d, "tmp.mp4")
            with open(src, "wb") as f:
                f.write(b"x" * 100)
            with mock.patch.object(dl.os, "replace", flaky_replace):
                dst = dl._move_into_inbox(src, inbox, VID["video_id"],
                                          sleep=sleeps.append)
            self.assertTrue(os.path.isfile(dst))
        self.assertIn(0.5, sleeps)


class SlowYDL:
    active = 0
    peak = 0
    calls = 0
    guard = threading.Lock()

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def download(self, urls):
        with SlowYDL.guard:
            SlowYDL.active += 1
            SlowYDL.calls += 1
            SlowYDL.peak = max(SlowYDL.peak, SlowYDL.active)
        time.sleep(0.2)
        write_out(self.opts)
        with SlowYDL.guard:
            SlowYDL.active -= 1


class TestPerVideoLock(unittest.TestCase):
    def test_same_video_never_downloads_twice_at_once(self):
        SlowYDL.active = SlowYDL.peak = SlowYDL.calls = 0
        results, errors = [], []

        def run(data_dir):
            try:
                results.append(dl.download_video(
                    VID, data_dir, ydl_factory=SlowYDL))
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        with tempfile.TemporaryDirectory() as d:
            threads = [threading.Thread(target=run, args=(d,))
                       for _ in range(3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
            self.assertFalse(errors)
            self.assertEqual(len(results), 3)
            self.assertEqual(len(set(results)), 1)
        self.assertEqual(SlowYDL.peak, 1)   # serialised
        self.assertEqual(SlowYDL.calls, 1)  # others reuse finished file

    def test_find_source_ignores_leftover_stream_file(self):
        with tempfile.TemporaryDirectory() as d:
            inbox = os.path.join(d, "inbox")
            os.makedirs(inbox)
            leftover = os.path.join(inbox, "abc12345678.f616.mp4")
            with open(leftover, "wb") as f:
                f.write(b"video-only, no audio")
            got = find_source(
                VID, d, {"auto_download": True},
                downloader=lambda v, dd: dl.download_video(
                    v, dd, ydl_factory=RecordingYDL))
            self.assertEqual(got, os.path.join(inbox, "abc12345678.mp4"))
            self.assertFalse(os.path.exists(leftover))  # stale cleaned


class TestHiddenWindows(unittest.TestCase):
    def test_hidden_kwargs_windows_only(self):
        win = subproc.hidden_kwargs("win32")
        self.assertEqual(win["creationflags"], subproc.CREATE_NO_WINDOW)
        self.assertEqual(subproc.hidden_kwargs("linux"), {})
        self.assertEqual(subproc.hidden_kwargs("darwin"), {})

    def test_run_hidden_merges_creationflags(self):
        with mock.patch.object(
                subproc, "hidden_kwargs",
                return_value={"creationflags": subproc.CREATE_NO_WINDOW}):
            with mock.patch.object(subproc.subprocess, "run") as run:
                subproc.run_hidden(["ffmpeg", "-version"],
                                   capture_output=True)
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["creationflags"],
                         subproc.CREATE_NO_WINDOW)

    def test_no_bare_subprocess_run_for_ffmpeg(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for name in ("pipeline", "moments", "polish", "thumbnail",
                     "captions", "automation"):
            with open(os.path.join(root, "clipforge", name + ".py"),
                      encoding="utf-8") as f:
                src = f.read()
            self.assertNotIn("subprocess.run", src, name)
            self.assertIn("run_hidden", src, name)

    def test_yt_dlp_children_hidden(self):
        # Real yt_dlp.utils.Popen is a CLASS with a run() classmethod
        # the ffmpeg postprocessor calls. The patch must preserve it
        # (regression: "'function' object has no attribute 'run'").
        seen = {}

        class OrigPopen:
            def __init__(self, *args, **kwargs):
                seen.update(kwargs)

            @classmethod
            def run(cls, *args, **kwargs):
                return cls(*args, **kwargs)

        fake = types.SimpleNamespace(
            utils=types.SimpleNamespace(Popen=OrigPopen))
        submod = types.SimpleNamespace(Popen=OrigPopen)
        with mock.patch.dict(sys.modules,
                             {"yt_dlp.postprocessor.ffmpeg": submod}):
            self.assertTrue(dl._hide_yt_dlp_children(fake, _windows=True))
            # submodule + utils references were patched, run() intact
            self.assertIsNot(submod.Popen, OrigPopen)
            self.assertIs(fake.utils.Popen, submod.Popen)
            self.assertTrue(issubclass(submod.Popen, OrigPopen))
            proc = submod.Popen.run(["ffmpeg", "-version"])
            self.assertIsInstance(proc, OrigPopen)
        self.assertTrue(seen["creationflags"] & subproc.CREATE_NO_WINDOW)
        # Idempotent: second call does not re-wrap.
        self.assertTrue(dl._hide_yt_dlp_children(fake, _windows=True))
        self.assertIs(fake.utils.Popen, submod.Popen)

    def test_beast_games_prime_skipped(self):
        from clipforge.automation import is_beast_games_or_prime
        for title in ("Beast Games: Season 3", "BEAST GAMES Episode 1",
                      "#BeastGames finale", "Watch on Amazon Prime",
                      "New Prime Video show", "Streaming on Prime now"):
            self.assertTrue(is_beast_games_or_prime(title), title)
        for title in ("I Recreated Video Games in Real Life",
                      "Rock Paper Scissors Trapdoors", "Guess The Flag",
                      "Last To Leave Wins $500,000"):
            self.assertFalse(is_beast_games_or_prime(title), title)


class TestVersionBump(unittest.TestCase):
    def test_version_bumped(self):
        from clipforge import updater
        self.assertEqual(updater.CURRENT_VERSION, "2026.12.28.10")
        self.assertTrue(updater.is_newer(updater.CURRENT_VERSION,
                                         "2026.12.28.5"))


if __name__ == "__main__":
    unittest.main()
