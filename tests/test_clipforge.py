import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clipforge.analysis import analyse_clips
from clipforge.captions import build_ass, blocks_from_text
from clipforge.youtube import build_payload, upload
from clipforge.pipeline import process_job, JobQueue


class TestClipForge(unittest.TestCase):
    def test_analysis_patterns(self):
        r = analyse_clips([
            {"title": "Last to leave wins $500,000?", "views": 10_000_000, "likes": 800_000, "duration_s": 48},
            {"title": "I survived 50 hours buried alive", "views": 5_000_000, "likes": 300_000, "duration_s": 42},
            {"title": "boring vlog", "views": 100, "likes": 2, "duration_s": 300},
        ])
        self.assertEqual(r["count"], 3)
        self.assertIn("last", r["hook_words"])
        self.assertTrue(any("question" in p for p in r["patterns"]))

    def test_captions_ass(self):
        ass = build_ass("He survived fifty hours underground alone", 6)
        self.assertIn("[Events]", ass)
        self.assertIn(r"{\k", ass)
        self.assertIn("HE", ass)
        self.assertEqual(len(blocks_from_text("a b c d e f g h", 4)), 2)

    def test_youtube_dry_run(self):
        os.environ.pop("YOUTUBE_ACCESS_TOKEN", None)
        r = upload("nope.mp4", {"title": "Test clip"})
        self.assertEqual(r["status"], "dry_run_ok")
        self.assertEqual(build_payload({"title": "x"})["status"]["privacyStatus"], "private")

    def test_rights_gate(self):
        with self.assertRaises(ValueError):
            process_job({"id": "t1", "source": "x.mp4", "rights_confirmed": False})

    def test_queue_persists(self):
        with tempfile.TemporaryDirectory() as d:
            q = JobQueue(d)
            job = q.add({"title": "t", "source": "missing.mp4", "rights_confirmed": True, "max_attempts": 1})
            self.assertEqual(JobQueue(d).jobs[0]["id"], job["id"])
            q.run_all()
            self.assertEqual(q.jobs[0]["status"], "failed")  # missing source, queue survives


if __name__ == "__main__":
    unittest.main()
