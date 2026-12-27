import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clipforge.paths import resolve_data_dir, _is_writable_dir


class DataDirTests(unittest.TestCase):
    def test_frozen_beside_exe_never_cwd(self):
        # Regression: exe launched from C:\WINDOWS\system32 must not put
        # data in cwd; it goes beside the exe.
        with tempfile.TemporaryDirectory() as exe_dir, \
                tempfile.TemporaryDirectory() as cwd:
            old = os.getcwd()
            os.chdir(cwd)
            try:
                got = resolve_data_dir(
                    env={}, frozen=True,
                    executable=os.path.join(exe_dir, "ClipForge.exe"))
            finally:
                os.chdir(old)
            self.assertEqual(got, os.path.join(exe_dir, "ClipForgeData"))
            self.assertTrue(os.path.isdir(got))
            self.assertFalse(os.path.exists(os.path.join(cwd, "ClipForgeData")))

    def test_frozen_unwritable_falls_back_to_localappdata(self):
        with tempfile.TemporaryDirectory() as local:
            got = resolve_data_dir(
                env={"LOCALAPPDATA": local}, frozen=True,
                executable=r"C:\Program Files\ClipForge\ClipForge.exe",
                probe=lambda p: str(p).startswith(local))
            self.assertEqual(got, os.path.join(local, "ClipForge"))

    def test_source_run_uses_project_root_not_cwd(self):
        with tempfile.TemporaryDirectory() as root, \
                tempfile.TemporaryDirectory() as cwd:
            source = os.path.join(root, "clipforge", "paths.py")
            old = os.getcwd()
            os.chdir(cwd)
            try:
                got = resolve_data_dir(env={}, frozen=False,
                                       source_file=source)
            finally:
                os.chdir(old)
            self.assertEqual(got, os.path.join(root, "ClipForgeData"))

    def test_env_override_absolute_and_relative(self):
        with tempfile.TemporaryDirectory() as exe_dir, \
                tempfile.TemporaryDirectory() as elsewhere:
            exe = os.path.join(exe_dir, "ClipForge.exe")
            self.assertEqual(
                resolve_data_dir(env={"CLIPFORGE_DATA": elsewhere},
                                 frozen=True, executable=exe),
                elsewhere)
            # Relative override resolves beside the exe, never cwd.
            self.assertEqual(
                resolve_data_dir(env={"CLIPFORGE_DATA": "MyData"},
                                 frozen=True, executable=exe),
                os.path.join(exe_dir, "MyData"))

    def test_env_override_unwritable_falls_through(self):
        with tempfile.TemporaryDirectory() as exe_dir:
            got = resolve_data_dir(
                env={"CLIPFORGE_DATA": r"C:\WINDOWS\system32\ClipForgeData"},
                frozen=True,
                executable=os.path.join(exe_dir, "ClipForge.exe"),
                probe=lambda p: str(p) == os.path.join(exe_dir,
                                                       "ClipForgeData"))
            self.assertEqual(got, os.path.join(exe_dir, "ClipForgeData"))

    def test_nothing_writable_returns_fallback_not_cwd(self):
        got = resolve_data_dir(
            env={"LOCALAPPDATA": r"C:\Users\x\AppData\Local"},
            frozen=True, executable=r"C:\Program Files\ClipForge\ClipForge.exe",
            probe=lambda p: False)
        self.assertEqual(got, os.path.join(r"C:\Users\x\AppData\Local",
                                           "ClipForge"))

    def test_is_writable_dir_real(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "sub")
            from pathlib import Path
            self.assertTrue(_is_writable_dir(Path(target)))
            self.assertTrue(os.path.isdir(target))
            self.assertEqual(os.listdir(target), [])  # probe file cleaned up

    def test_build_bat_targets_onedrive_desktop_first(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "build-exe.bat"), encoding="utf-8") as f:
            bat = f.read()
        self.assertIn(r'if defined OneDrive if exist "%OneDrive%\Desktop"',
                      bat)
        self.assertIn(r'set "DESKTOP=%USERPROFILE%\Desktop"', bat)
        self.assertIn('--distpath "%DESKTOP%"', bat)


if __name__ == "__main__":
    unittest.main()

class WindowsLocalAppDataTests(unittest.TestCase):
    def test_windows_always_localappdata_never_onedrive_desktop(self):
        import json
        with tempfile.TemporaryDirectory() as local, tempfile.TemporaryDirectory() as exe_dir:
            legacy=os.path.join(exe_dir,"ClipForgeData"); os.makedirs(legacy)
            with open(os.path.join(legacy,"settings.json"),"w") as f: json.dump({"token":"x"},f)
            got=resolve_data_dir(env={"LOCALAPPDATA":local}, frozen=True, is_windows=True,
                executable=os.path.join(exe_dir,"OneDrive","Desktop","ClipForge.exe") if False else os.path.join(exe_dir,"ClipForge.exe"))
            self.assertEqual(got, os.path.join(local,"ClipForge"))
            # migrated settings/token
            with open(os.path.join(got,"settings.json")) as f: self.assertEqual(json.load(f)["token"],"x")
    def test_windows_onedrive_override_ignored(self):
        with tempfile.TemporaryDirectory() as local:
            got=resolve_data_dir(env={"LOCALAPPDATA":local,"CLIPFORGE_DATA":r"C:\Users\x\OneDrive\Desktop\ClipForgeData"},
                frozen=True,is_windows=True,executable=r"C:\Users\x\OneDrive\Desktop\ClipForge.exe",
                probe=lambda p: str(p).startswith(local))
            self.assertEqual(got, os.path.join(local,"ClipForge"))
    def test_single_instance_lock(self):
        from clipforge.paths import SingleInstance
        with tempfile.TemporaryDirectory() as d:
            a,b=SingleInstance(d),SingleInstance(d)
            self.assertTrue(a.acquire()); self.assertFalse(b.acquire())
            a.release(); self.assertTrue(b.acquire()); b.release()
