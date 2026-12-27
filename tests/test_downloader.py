import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clipforge import downloader as dl
from clipforge.automation import poll_once, save_settings, find_source
from clipforge.pipeline import JobQueue
from clipforge.watcher import SeenStore

VID = {"video_id": "abc12345678", "title": "Last To Leave Wins",
       "url": "https://www.youtube.com/watch?v=abc12345678",
       "published": "", "channel": "MrBeast"}


class FakeYDL:
    def __init__(self, opts): self.opts = opts
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def download(self, urls):
        path = self.opts["outtmpl"].replace("%(ext)s", "mp4")
        with open(path, "wb") as f:
            f.write(b"x" * 2048)
    def extract_info(self, url, download=False):
        return {"duration": 900, "is_live": False, "title": "Long video"}


class TestDownloader(unittest.TestCase):
    def test_downloads_to_inbox(self):
        with tempfile.TemporaryDirectory() as d:
            path = dl.download_video(VID, d, ydl_factory=FakeYDL)
            self.assertTrue(path.endswith("abc12345678.mp4"))
            self.assertGreater(os.path.getsize(path), 0)
            # second call reuses the file, no re-download
            self.assertEqual(dl.download_video(VID, d, ydl_factory=None), path)

    def test_ffmpeg_guidance(self):
        missing = dl.ffmpeg_status(which=lambda _: None)
        self.assertFalse(missing["ok"])
        self.assertIn("winget install Gyan.FFmpeg", missing["guidance"])
        ok = dl.ffmpeg_status(which=lambda n: "/usr/bin/" + n)
        self.assertTrue(ok["ok"]); self.assertEqual(ok["guidance"], "")

    def test_find_source_auto_downloads(self):
        with tempfile.TemporaryDirectory() as d:
            got = find_source(VID, d, {"auto_download": True},
                              downloader=lambda v, dd: dl.download_video(
                                  v, dd, ydl_factory=FakeYDL))
            self.assertTrue(got.endswith(".mp4"))

    def test_backfill_fills_queue(self):
        # 3 existing (already-seen) long videos, clips_per_video=4,
        # posts/day=10 -> backfill queues 12 clips, no manual inbox.
        videos = [{**VID, "video_id": f"vid{i:08d}",
                   "url": f"https://www.youtube.com/watch?v=vid{i:08d}",
                   "title": f"Long video {i}"} for i in range(3)]
        with tempfile.TemporaryDirectory() as d:
            SeenStore(d).new_videos(videos)  # all already seen
            q = JobQueue(d)
            settings = save_settings({}, d)
            # stub moment detection via tiny fake source + patched probe
            import clipforge.automation as auto
            orig_probe, orig_mom = auto.probe_duration, auto.mom.find_moments
            auto.probe_duration = lambda p: 900.0
            auto.mom.find_moments = lambda *a, **k: [
                {"start_s": i * 60, "length_s": 45, "score": 9 - i,
                 "why": ["loud"]} for i in range(4)]
            try:
                summary = poll_once(
                    q, settings, d, fetch=lambda cid: videos,
                    downloader=lambda v, dd: dl.download_video(
                        v, dd, ydl_factory=FakeYDL),
                    info_fn=lambda url: {"duration_s": 900, "is_live": False})
            finally:
                auto.probe_duration, auto.mom.find_moments = orig_probe, orig_mom
            self.assertEqual(summary["new"], 0)
            self.assertGreaterEqual(summary["queued"], 10)
            self.assertEqual(summary["backfilled"], summary["queued"])
            self.assertEqual(len(q.jobs), summary["queued"])
            # second poll: today full + already queued -> nothing new
            summary2 = poll_once(q, settings, d, fetch=lambda cid: videos,
                                 downloader=lambda v, dd: None,
                                 info_fn=lambda url: {"duration_s": 900,
                                                      "is_live": False})
            self.assertEqual(summary2["queued"], 0)

    def test_beast_games_skipped_never_downloaded(self):
        beast = {**VID, "video_id": "beastgames1",
                 "title": "Beast Games: Season 3",
                 "url": "https://www.youtube.com/watch?v=beastgames1"}
        with tempfile.TemporaryDirectory() as d:
            q = JobQueue(d); settings = save_settings({}, d)
            downloads = []
            summary = poll_once(
                q, settings, d, fetch=lambda cid: [beast],
                downloader=lambda v, dd: downloads.append(v["video_id"])
                or dl.download_video(v, dd, ydl_factory=FakeYDL),
                info_fn=lambda url: {"duration_s": 900, "is_live": False})
            self.assertEqual(summary["skipped_beast_games"],
                             ["beastgames1"])
            self.assertNotIn("beastgames1", downloads)

    def test_shorts_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            q = JobQueue(d); settings = save_settings({}, d)
            summary = poll_once(q, settings, d, fetch=lambda cid: [VID],
                                downloader=lambda v, dd: "x.mp4",
                                info_fn=lambda url: {"duration_s": 30,
                                                     "is_live": False})
            self.assertEqual(summary["skipped_short"], [VID["video_id"]])
            self.assertEqual(summary["queued"], 0)


if __name__ == "__main__":
    unittest.main()
