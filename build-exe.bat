@echo off
REM Build ClipForge.exe on Windows (one click / one command)
REM Installs pywebview so the exe opens a proper desktop window.
cd /d %~dp0
REM Build onto the visible Desktop: OneDrive Desktop if it exists
REM (that is the Desktop Windows shows when OneDrive folder backup is on),
REM otherwise the normal user Desktop.
set "DESKTOP=%USERPROFILE%\Desktop"
if defined OneDrive if exist "%OneDrive%\Desktop" set "DESKTOP=%OneDrive%\Desktop"
REM Close running ClipForge so the exe can be replaced (avoids PermissionError)
taskkill /IM ClipForge.exe /F >nul 2>&1
timeout /t 1 /nobreak >nul
py -m pip install --upgrade pyinstaller pywebview Pillow yt-dlp || goto :fail
py -m PyInstaller --clean --noconfirm --distpath "%DESKTOP%" clipforge.spec || goto :fail
echo.
echo Done: %DESKTOP%\ClipForge.exe
echo Double-click it - it opens as a desktop app window, not a browser.
echo Its data lives in %%LOCALAPPDATA%%\ClipForge (never OneDrive).
echo Needs ffmpeg once for clipping: winget install Gyan.FFmpeg (the app also tells you if it is missing)
pause
exit /b 0
:fail
echo Build failed. Check Python is installed: winget install Python.Python.3.12
pause
exit /b 1
