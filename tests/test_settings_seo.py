import json, os, shutil, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clipforge.automation import (load_settings, save_settings, public_settings,
                                  parse_video_link, queue_paste_link,
                                  process_pending_links, load_pending_links)
from clipforge.pipeline import JobQueue
from clipforge.seo import apply_seo, parse_tags
from clipforge.thumbnail import make_thumbnail, wrap_words, resolve_style
from clipforge.titles import thumbnail_text
from clipforge.youtube import build_payload


class TestSettingsSeo(unittest.TestCase):
    def test_defaults_us_english(self):
        with tempfile.TemporaryDirectory() as d:
            s = load_settings(d)
            self.assertEqual(s["seo"]["location"], "United States")
            self.assertEqual(s["seo"]["language"], "en-US")
            self.assertEqual(s["posts_per_day"], 10)
            self.assertEqual(s["thumbnail"]["words"], 3)

    def test_token_saved_masked_and_kept(self):
        with tempfile.TemporaryDirectory() as d:
            save_settings({"post_channel_name": "My Clips",
                           "youtube_access_token": "secret-token-123"}, d)
            pub = public_settings(load_settings(d))
            self.assertNotIn("youtube_access_token", pub)
            self.assertTrue(pub["youtube_token_set"])
            self.assertNotIn("secret-token-123", json.dumps(pub))
            save_settings({"youtube_access_token": ""}, d)  # blank = keep
            self.assertEqual(load_settings(d)["youtube_access_token"],
                             "secret-token-123")

    def test_seo_apply_and_payload(self):
        with tempfile.TemporaryDirectory() as d:
            s = save_settings({"post_channel_name": "My Clips",
                               "seo": {"playlist_name": "Best Clips"}}, d)
            job = apply_seo({"title": "He won $500,000?!",
                             "source_title": "Last To Leave Wins $500,000",
                             "source_url": "https://youtube.com/watch?v=x"}, s)
            self.assertIn("#shorts", job["title"])
            self.assertIn("#mrbeast", job["description"])
            self.assertIn("mrbeast clips", job["tags"])
            self.assertEqual(job["location"], "United States")
            p = build_payload(job)
            self.assertEqual(p["snippet"]["defaultLanguage"], "en-US")
            self.assertEqual(p["snippet"]["categoryId"], "24")
            self.assertEqual(p["recordingDetails"]["locationDescription"],
                             "United States")
            self.assertIn("latitude", p["recordingDetails"]["location"])
            self.assertEqual(p["_clipforge"]["playlist_name"], "Best Clips")
            self.assertEqual(parse_tags("a, b, a"), ["a", "b"])

    def test_parse_video_link_forms(self):
        for link in ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=5",
                     "https://youtu.be/dQw4w9WgXcQ",
                     "https://www.youtube.com/shorts/dQw4w9WgXcQ",
                     "dQw4w9WgXcQ"):
            self.assertEqual(parse_video_link(link)["video_id"], "dQw4w9WgXcQ")
        self.assertIsNone(parse_video_link("https://example.com/nope"))

    def test_paste_link_waits_then_queues(self):
        with tempfile.TemporaryDirectory() as d:
            q = JobQueue(d); s = save_settings({}, d)
            r = queue_paste_link(q, "https://youtu.be/dQw4w9WgXcQ", s, d,
                                 title_fetcher=lambda u: "Test Video")
            self.assertEqual(r["status"], "waiting_source")
            self.assertEqual(len(load_pending_links(d)), 1)
            self.assertTrue(load_settings(d)["auto"])  # auto untouched
            # Source appears -> pending retry queues clips (stub moment queue)
            os.makedirs(os.path.join(d, "inbox"), exist_ok=True)
            with open(os.path.join(d, "inbox", "dQw4w9WgXcQ.mp4"), "wb") as f:
                f.write(b"x" * 2048)  # a real (non-empty) source file
            import clipforge.automation as auto
            orig = auto.queue_clips_for_video
            auto.queue_clips_for_video = lambda *a, **k: [{"id": "x"}]
            try:
                out = process_pending_links(q, s, d)
            finally:
                auto.queue_clips_for_video = orig
            self.assertEqual(out["queued"], 1)
            self.assertEqual(load_pending_links(d), [])

    def test_thumbnail_words_and_style(self):
        self.assertEqual(len(thumbnail_text("He won $500,000", 2).split()), 2)
        self.assertLessEqual(len(thumbnail_text("a b c d e f", 4).split()), 4)
        self.assertEqual(wrap_words("ONE TWO THREE", 3), ["ONE TWO", "THREE"])
        style = resolve_style({"template": "red-alert", "words": 9})
        self.assertEqual(style["words"], 4)
        self.assertEqual(style["accent_color"], "#ff3b30")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg needed")
    def test_thumbnail_render(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "v.mp4"); out = os.path.join(d, "t.jpg")
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi",
                            "-i", "testsrc=size=720x1280:rate=10:duration=3",
                            "-c:v", "libx264", src],
                           capture_output=True, check=True)
            info = make_thumbnail(src, out, "$500,000 WON?!",
                                  {"template": "yellow-punch"})
            self.assertTrue(os.path.getsize(out) > 5000)
            self.assertEqual(info["size"], [1080, 1920])


if __name__ == "__main__":
    unittest.main()
