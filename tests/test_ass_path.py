"""Windows ass= filter path escaping (original_size parse bug).

On Windows the captions file lives at e.g.
C:\\Users\\swahm\\AppData\\Local\\ClipForge\\out\\<id>\\captions.ass and a
raw ``ass=<that path>`` made ffmpeg read everything after ``C:`` as the
``original_size`` option. The pipeline now passes a bare relative
filename with cwd=out_dir; ass_filter_arg also escapes absolute paths.
"""
import os
import shutil
import subprocess
import tempfile
import unittest

from clipforge.pipeline import ass_filter_arg

WIN_PATH = r"C:\Users\swahm\AppData\Local\ClipForge\out\a1cf74e979\captions.ass"


class TestAssFilterArg(unittest.TestCase):
    def test_windows_absolute_path_escaped(self):
        arg = ass_filter_arg(WIN_PATH)
        self.assertEqual(
            arg,
            r"ass='C\:/Users/swahm/AppData/Local/ClipForge/out/a1cf74e979/captions.ass'")
        # No raw drive colon / backslash separator left for the parser.
        self.assertNotIn("C:/", arg)
        self.assertNotIn("\\Users", arg)

    def test_relative_filename(self):
        self.assertEqual(ass_filter_arg("captions.ass"), "ass='captions.ass'")

    def test_apostrophe_and_posix_colon(self):
        self.assertEqual(ass_filter_arg("/tmp/o'brien/a:b.ass"),
                         r"ass='/tmp/o\'brien/a\:b.ass'")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_ffmpeg_parses_colon_path_and_relative_cwd(self):
        from clipforge import captions as cap
        with tempfile.TemporaryDirectory() as td:
            colon_dir = os.path.join(td, "a:b")
            os.makedirs(colon_dir)
            ass = os.path.join(colon_dir, "captions.ass")
            with open(ass, "w", encoding="utf-8") as f:
                f.write(cap.build_ass("hello world test", 2, 4))
            for vf, cwd in ((ass_filter_arg(ass), None),
                            (ass_filter_arg("captions.ass"), colon_dir)):
                out = os.path.join(td, "frame.png")
                r = subprocess.run(
                    ["ffmpeg", "-y", "-f", "lavfi", "-i",
                     "color=c=black:s=320x568:d=1", "-vf", vf,
                     "-frames:v", "1", "-update", "1", out],
                    capture_output=True, text=True, cwd=cwd)
                self.assertEqual(r.returncode, 0, r.stderr[-500:])
                self.assertNotIn("original_size", r.stderr)


if __name__ == "__main__":
    unittest.main()
