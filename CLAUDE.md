# YTGrab — context for Claude

Personal desktop downloader (Windows + macOS) plus a Chromium browser extension.
Repo: https://github.com/bobocelli/everything-grabber (private, SHA-1, branch `main`).
Windows copy lives in `C:\Tools\YTGrab`; the Mac copy is cloned to `~/YTGrab`.

## Files

- `ytgrab.pyw` — the whole app (PySide6, ~9.5k lines). `APP_VERSION` near the top.
- `extension/` — Manifest V3 extension: `popup.html/css/js` (UI), `background.js`
  (talks to the app over localhost, self-reload alarm), `scan.js` (reads media
  from the open page, e.g. SimpCity posts), `manifest.json` (`"version"`).
- `requirements.txt` — yt-dlp[default,curl-cffi], gallery-dl, PySide6-Essentials, pycryptodomex.
- `Setup.bat` / `YTGrab.bat` / `Update.bat` — Windows. `setup.sh` — Mac (Homebrew,
  venv, builds `~/Applications/YTGrab.app`). Run it as `bash setup.sh`.
- `README.md` — user-facing docs for every feature; keep it updated.

## How it works (short)

- Downloads go through yt-dlp; gallery-dl is plugged in as an extra reader for
  image/album sites (X, Instagram, Bunkr, Erome, jpg5, goonbox, ...).
- Own readers inside `ytgrab.pyw` for: YouTube community posts (`=s0` originals),
  Mega folders/files (AES-CTR decrypt while downloading), extension "bundles"
  (media list scanned from the page by the extension).
- Picker: a link with 2+ items opens a list (thumbnails, size, length,
  Videos/GIFs/Pictures checkboxes). One item downloads straight away.
- Multi-file downloads always get their own folder; single files go loose.
- The extension sends the page URL plus the user's cookies for that site (after
  ALLOW). "Save with Chrome" lets the browser download files from bot-checked sites.
- Stats in `stats.json` (profile page, gemstones). App data: `%APPDATA%\YTGrab`
  on Windows, `~/Library/Application Support/YTGrab` on Mac.
- Self-update: the app runs `git fetch` every 30 min, shows a pop-up, then
  `git pull --ff-only` + pip install + restart. The extension reloads itself when
  its files on disk get a newer `"version"`.

## Look (since 4.0)

"Opal" style: near-black stone cave backdrop `#050605`, glowing iridescent gem,
mint accents `#C9F5DD` / `#8AE4C1`, glass cards, pill buttons, floating pill tab
bar (Home / Queue / Profile), ring logo. Custom widgets are painted with QPainter
(QSS can't round buttons fully).

## Working rules

- After a change: bump `APP_VERSION` (and the extension `"version"` if the
  extension changed), check `python -m py_compile ytgrab.pyw`, restart the
  user's running YTGrab, update README.
- Commit with the trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Push from the user's terminal (run_in_terminal), not the sandboxed shell: only
  the user's terminal has their GitHub login. Pushing is what delivers updates
  to the Mac.
- Never build workarounds for Cloudflare/bot checks, rate limits or download
  quotas (e.g. Mega's free limit). Use the user's own browser session instead.
- Instagram: keep requests slow (gallery-dl sleeps), one Instagram job at a time,
  reuse the picker's list instead of re-reading a profile.

## About the user

- Not a developer. Writes casually in English or Italian; reply in their language,
  in plain words, short.
- Tests things themselves on real sites and pastes screenshots/logs. Sometimes
  says "don't test, just add it": then only compile-check.
- Uses a Windows PC and a MacBook (browser: Arc/Chromium).

## Open tasks

- Redesign the extension popup (`extension/popup.*`) in the Opal style to match
  the app. Agreed for the next session.
- Mac setup not yet confirmed working; follow up on any errors the user pastes.
