# PyInstaller spec — build on Windows:  pyinstaller clipforge.spec
# Bundles pywebview so ClipForge.exe opens a proper desktop window.
# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [("frontend", "frontend")]
binaries = []
hiddenimports = []
try:
    _d, _b, _h = collect_all("webview")
    datas += _d
    binaries += _b
    hiddenimports += _h + ["webview", "webview.platforms.winforms", "clr"]
except Exception:
    pass  # no pywebview installed: exe falls back to Edge app mode
try:
    _d, _b, _h = collect_all("yt_dlp")
    datas += _d; binaries += _b; hiddenimports += _h + ["yt_dlp"]
except Exception:
    pass  # yt-dlp missing: app reports it clearly in Settings/Home

a = Analysis(
    ["clipforge_app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="ClipForge",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # desktop app: no console window behind the app window
    icon="frontend/icon.ico",
)
