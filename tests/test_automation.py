import os, sys, tempfile, unittest
from datetime import datetime, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clipforge.watcher import parse_rss, SeenStore, rss_url
from clipforge.moments import score_windows, keyword_score
from clipforge.scheduler import next_slots, assign_schedule, retry_delay
from clipforge.vyro import checklist
from clipforge.titles import make_title, thumbnail_text, make_description
from clipforge.automation import poll_once, load_settings, save_settings
from clipforge.pipeline import JobQueue
from clipforge.youtube import build_payload

RSS = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"
 xmlns:yt="http://www.youtube.com/xml/schemas/2015">
 <entry><yt:videoId>abc123</yt:videoId><title>Last To Leave Wins $500,000</title>
 <published>2026-12-27T10:00:00+00:00</published>
 <author><name>MrBeast</name></author></entry></feed>"""


class TestAuto(unittest.TestCase):
    def test_rss_parse_and_seen(self):
        vids = parse_rss(RSS)
        self.assertEqual(vids[0]["video_id"], "abc123")
        self.assertIn("channel_id=UC", rss_url("UCx"))
        with tempfile.TemporaryDirectory() as d:
            store = SeenStore(d)
            self.assertEqual(len(store.new_videos(vids)), 1)
            self.assertEqual(len(SeenStore(d).new_videos(vids)), 0)  # once only

    def test_moment_scoring_picks_loud_window(self):
        energies = [0.1] * 200 + [1.0] * 60 + [0.1] * 200  # loud at 100-130s
        moments = score_windows(230, energies, cuts=[105, 110, 115, 120],
                                clip_len=45, transcript="win money survive")
        self.assertTrue(60 <= moments[0]["start_s"] <= 110)
        self.assertGreater(keyword_score("win $500,000 money"), 0)

    def test_scheduler_slots(self):
        now = datetime(2026, 12, 27, 11, 0, tzinfo=timezone.utc)
        slots = next_slots(3, ["12:00", "17:00", "21:00"], 4, now)
        self.assertEqual([s.hour for s in slots], [12, 17, 21, 12])
        jobs = [{"status": "queued"}, {"status": "queued"}]
        assign_schedule(jobs, 2, ["12:00", "17:00"], now)
        self.assertTrue(all(j["publish_at"] for j in jobs))
        self.assertLess(retry_delay(1), retry_delay(2))

    def test_vyro_checklist(self):
        ok = checklist({"length_s": 45, "title": "He won #BeastGames",
                        "tags": ["shorts"], "source_type": "beast_games"},
                       {"campaign_name": "Beast Games S3",
                        "required_hashtags": "#BeastGames"})
        self.assertTrue(ok["passed"])
        bad = checklist({"length_s": 90, "source_type": "beast_games"}, {})
        self.assertFalse(bad["passed"])

    def test_titles(self):
        t = make_title("Last To Leave Wins $500,000", {"why": ["loud reaction/reveal"]})
        self.assertIn("$500,000", t)
        self.assertIn("$500,000", thumbnail_text(t))
        self.assertIn("#ad", make_description(t, "https://youtu.be/x",
                                              {"campaign_name": "Vyro"}))

    def test_publish_at_payload(self):
        p = build_payload({"title": "x", "publish_at": "2026-12-28T12:00:00+04:00",
                           "privacy": "public"})
        self.assertEqual(p["status"]["publishAt"], "2026-12-28T12:00:00+04:00")
        self.assertEqual(p["status"]["privacyStatus"], "private")  # required by YT

    def test_poll_once_waits_for_source(self):
        with tempfile.TemporaryDirectory() as d:
            q = JobQueue(d)
            settings = save_settings({}, d)
            summary = poll_once(q, settings, d, fetch=lambda cid: parse_rss(RSS))
            self.assertEqual(summary["new"], 1)
            self.assertEqual(summary["waiting_source"], ["abc123"])
            self.assertEqual(load_settings(d)["posts_per_day"], 10)


if __name__ == "__main__":
    unittest.main()


class TestPolish(unittest.TestCase):
    def test_sfx_plan_and_synth(self):
        from clipforge.polish import sfx_plan, synth_sfx, synth_music
        plan = sfx_plan(45)
        self.assertEqual(plan[0][0], "whoosh")
        self.assertEqual(plan[-1][0], "ding")
        with tempfile.TemporaryDirectory() as d:
            for kind in ("whoosh", "ding", "pop", "riser"):
                p = synth_sfx(kind, os.path.join(d, kind + ".wav"))
                self.assertGreater(os.path.getsize(p), 1000)
            m = synth_music(3, os.path.join(d, "music.wav"))
            self.assertGreater(os.path.getsize(m), 10000)
