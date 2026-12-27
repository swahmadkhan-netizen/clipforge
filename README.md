# ClipForge v2 — Fully Automatic MrBeast Clipping

You connect once. After that it does everything itself:
**watch → find moments → cut → captions → SFX + music → polish → schedule → post.**

## How the automatic loop works

1. **Watcher** — polls the MrBeast channel RSS feed (official YouTube feed,
   no key needed) every 30 minutes for new long videos. Optional
   `YOUTUBE_API_KEY` (your own) adds public view/like stats for analysis.
2. **Source file** — ClipForge downloads it itself with bundled yt-dlp
   (per-video lock, unique temp folder, `--no-part`, lock failures
   retried after a delay — no WinError 32 rename failures, and
   ffmpeg never flashes a console window)
   (installed by `build-exe.bat` via pip, bundled into the exe). No manual
   inbox files needed. An inbox file or your `CLIPFORGE_DOWNLOAD_CMD`
   hook still win if present. If no new video is out, it **backfills**
   from the latest existing long videos (Shorts/live skipped) until
   today's queue reaches your posts/day (default 10).
3. **Moment detection** — audio energy + scene cuts + transcript keywords
   score every window; the top moments become clips automatically.
4. **Edit + polish** — vertical 1080×1920, karaoke captions (Whisper hook
   `CLIPFORGE_WHISPER_CMD` or title fallback), zoom punch-ins, hook text
   for the first 2.5s, synthesised SFX (whoosh/pop/riser/ding), original
   music bed ducked under the voice, loudness-normalised audio,
   auto title + thumbnail with huge text.
5. **Schedule + post** — slots from your posts/day + times settings;
   upload uses your own `YOUTUBE_ACCESS_TOKEN` OAuth token with
   `publishAt` scheduling. No token = dry-run payload, nothing posts.
   Failures retry with backoff (1m → 5m → 20m). Everything is logged.

## Rights — the honest version

- **MrBeast normal videos: he explicitly permits clipping/reacting** and
  pays clippers through **Vyro** campaigns.
- **Beast Games / Prime Video footage: campaign rules only.** Fill the
  Vyro campaign fields in the dashboard; the checklist verifies what it
  can (≤60s, hashtags, no duplicates/bots/impersonation, disclosure).
  Submit the posted link in your own Vyro account — ClipForge can't.
- **Other creators:** only with their permission.
- Earnings are never guaranteed; campaign rates/budgets change and clips
  must pass the campaign's view minimum and review.

## One-time setup (then nothing)

```powershell
cd C:\dev\clipforge; .\build-exe.bat
```
Builds `ClipForge.exe` onto your Desktop (OneDrive Desktop if it exists,
else `%USERPROFILE%\Desktop`; installs pywebview too). Double-clicking the
exe opens a **proper desktop app window** (pywebview native window; Edge
app mode as fallback) — not a browser tab. Closing the window exits, and
**Ctrl+Q** in the dashboard quits too (closes the window and shuts the
server down cleanly).
Its data (`ClipForgeData\`: settings, queue, inbox, clips) lives beside
the exe — never in the folder you launched it from — or in
`%LOCALAPPDATA%\ClipForge` if beside the exe is not writable.
Installer (Inno Setup 6):
```powershell
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer.iss
```
Needs ffmpeg once:
```powershell
winget install Gyan.FFmpeg
```
Run without building:
```powershell
cd C:\dev\clipforge; py clipforge_app.py
```
The compact tabbed dashboard (Home · Auto · Create · Queue · Vyro · Logs ·
Settings, no scrolling) opens in the app window. In **⚙️ Settings** the
channel ClipForge posts **to** is Rushbyte Clips. Click **🔗 Connect
YouTube** once: it uses your `client_secret.json` (beside ClipForge.exe,
in `C:\dev\clipforge`, or in `ClipForgeData` — never bundled in the zip),
opens Google sign-in in your browser, verifies the connected channel is
Rushbyte Clips, and saves access + refresh tokens only in local
`ClipForgeData/settings.json`, shown masked. ClipForge auto-refreshes its
token before every upload. SEO templates/tags/playlist, video location
(default **United States**, en-US) and thumbnail style are in Settings too.
Then leave it running — automatic mode is ON, 10 posts/day by default.

**Paste a link** (Create tab): paste any YouTube link and ClipForge
downloads it itself, queues clips, then resumes automatic watching. If a
download fails the link is remembered and retried automatically.

**Thumbnails:** auto-made per clip — huge 2–4 words, centre-safe, template
colours in Settings with live preview, previewed on Home and in Queue, and
uploaded with the video (thumbnails.set) plus playlist add where the API
allows.
(`py clipforge_app.py --no-window` runs server-only at
http://127.0.0.1:8765; `--browser` forces the old browser behaviour.)

Environment (set once, optional but needed for real posting):
- `YOUTUBE_ACCESS_TOKEN` — optional manual token; Connect YouTube is the normal way
- `YOUTUBE_API_KEY` — public stats for the analyser
- `CLIPFORGE_DOWNLOAD_CMD` — optional downloader hook override, `{url}` `{output}` (bundled yt-dlp is the default)
- `CLIPFORGE_WHISPER_CMD` — speech-to-text hook, `{input}` `{output}`

## Honest limits

- Windows exe/installer must be built on a Windows PC (scripts included);
  not built in the Linux workspace.
- Moment detection is a heuristic (loud + fast-cut + keyword-dense),
  not a guarantee of virality.
- Captions need the Whisper hook for real speech; without it, captions
  fall back to the title text.
- YouTube/Vyro can still claim, reject, or demonetise clips under their
  own policies; campaign briefs always win over these defaults.

## Tests

```powershell
py -m unittest discover tests
```

## Auto-update (no more zip / rebuild)

On startup ClipForge checks GitHub Releases at
`github.com/swahmadkhan-netizen/clipforge`. If the latest release tag is
newer than the running version and carries a `ClipForge.exe` asset, it
downloads the new exe, replaces itself, and restarts — you do nothing.
Settings also has a **⬆️ Check for updates** button. If the repo/release
does not exist yet, or you are offline, it just says so and carries on.
Disable with `CLIPFORGE_NO_UPDATE=1`; override the repo with
`CLIPFORGE_UPDATE_REPO=owner/name`.

To publish an update: bump `CURRENT_VERSION` in `clipforge/updater.py`,
build the exe, create a GitHub release with a higher tag (e.g.
`v2026.12.29.1`) and attach `ClipForge.exe`. Every installed ClipForge
picks it up on next launch.
