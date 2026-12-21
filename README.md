# YTGrab 5.0

Fast, native desktop downloader for **Windows** and **macOS** with a companion Chromium browser extension. Paste a link (or send it from your browser), pick a format or files, and download — **no Python, no `.venv`, and no setup scripts required**.

YTGrab 5.0 handles videos, audio, high-resolution images, full galleries, file-host albums, Mega folders, YouTube community posts, plain file links, and pages with embedded streams. The interface is fully bilingual (**Italian / English**) and supports both **Liquid Glass Light** and **Sculpted Dark** themes.

---

## Install

Download the latest native installer from **GitHub Releases**:

### Windows
1. Download `YTGrab_5.0.0_x64-setup.exe` (or `.msi`) from [Releases](https://github.com/bobocelli/everything-grabber/releases).
2. Run the installer (per-user install, no admin rights needed).
3. Open **YTGrab** → **Settings → Engines** and install the standalone engines (`yt-dlp`, `gallery-dl`, `ffmpeg`, `aria2c`, optional `deno`) with one click.

### macOS (Apple Silicon & Intel)
1. Download the Universal `.dmg` from [Releases](https://github.com/bobocelli/everything-grabber/releases).
2. Drag **YTGrab.app** into **Applications**.
3. If macOS Gatekeeper warns on first launch (unsigned personal build), right-click **YTGrab.app → Open**, or run `xattr -cr /Applications/YTGrab.app` once in Terminal.
4. Open **Settings → Engines** to install the standalone engines.

> YTGrab lives in the **system tray** (Windows) or **menu bar** (macOS) when closed so the browser extension can always reach it. Both *Close to tray* and *Start at login* can be toggled in **Settings**.

---

## Browser Extension (Chrome, Arc, Edge, Brave)

The unpacked Manifest V3 extension in `extension/` only talks to YTGrab on your own machine (`127.0.0.1`).

1. Open `chrome://extensions` (or your browser's extensions page).
2. Enable **Developer mode** (top right).
3. Click **Load unpacked** and select the `extension` folder from this repository.
4. In YTGrab, open **Settings → Browser Extension → Open pairing window (90s)**.
5. Click the YTGrab toolbar icon → **Connect**. Done.

**What the extension adds:**
- **Shortcut**: `Ctrl+Shift+Y` opens the popup from any tab.
- **Smart page scan**: detects live **HLS / DASH** streams (via `webRequest` + page scan), direct video/audio files, **high-res images & galleries** (`srcset`, `=s0`, `name=orig`), embedded players, and **SimpCity / XenForo** posts, pages, and threads.
- **Site-scoped login handoff**: on login-walled or bot-checked sites, click **Allow** once for that domain so YTGrab receives your browser cookies for that download only. Temporary cookie files are deleted immediately after each job and purged on startup/exit.
- **Save with Chrome**: lets the browser itself download direct media files from strict bot-checked sites.
- **Right-click menu**: *Send to YTGrab (Video)*, *(MP3)*, and *(Image)*.
- **Auto-sync**: matches the desktop app's language (IT/EN) and reloads itself automatically when the extension version bumps.

---

## What YTGrab Downloads

| Source | How YTGrab handles it |
|---|---|
| **YouTube & 1,800+ video sites** | Standalone `yt-dlp` with structured progress, format presets, and playlist picker. |
| **Images, galleries & social profiles** | Standalone `gallery-dl` + parallel Rust fetcher for X/Twitter, Instagram, Erome, Kemono, jpg5, imgbox, GoFile, Pixeldrain, and hundreds more. |
| **Bunkr** | Native Rust album & file resolver with API signing and automatic `gallery-dl` fallback. |
| **Mega** | Native Rust folder & file downloader (`mega.nz/folder/…#key`, `mega.nz/file/…#key`) with streaming AES-CTR decryption and block-aligned resume. |
| **YouTube Community Posts** | Native Rust extractor saving uncropped `=s0` originals. |
| **SimpCity / XenForo** | Extension-scanned bundles (post / page) or thread links, filtering out non-media links. |
| **Plain files & "Download" buttons** | Direct HEAD/Range probe + parallel `reqwest` downloader, plus HTML page sweep fallback for embedded streams and download buttons. |

**Format presets:**
- `Video · Best quality (MP4)` · `Video · 1080p (MP4)` · `Video · 720p (MP4)` · `Video · Original`
- `Audio · MP3 320 kbps` · `Audio · Best (M4A)`
- `Images · Original`

---

## Using the App

- **Home**: paste one or more links (or drop a link anywhere on the window; clipboard URLs are auto-detected on focus), choose format and playlist mode, and hit **Download** (`Enter`). The live status card shows active progress or your latest result.
- **Queue**: glass cards with real-time speed/progress, Stop, Retry, Remove, Open Folder, and an expandable log drawer. The queue is persisted to `queue.json` (cookies are never written to disk) and interrupted jobs are recovered on restart.
- **Picker Modal**: opens automatically for multi-item links (playlists, albums, Mega folders, profiles, galleries). Switch between **Grid** (great for images) and **List** views, filter by **Videos / Images / GIFs / Files**, search by name, and sort by size or duration.
- **Profile & Stats**: tracks files saved, day streak, total GB saved, weekly activity chart, top sites, and **Gemstones** — fully compatible with existing v4 `stats.json` files.
- **Settings**: download folder, language (`IT` / `EN`), theme (`Auto` / `Light` / `Dark`), Turbo (`aria2c`) & parallel job count, engine manager, extension pairing, tray & autostart, and leftover `.part` / `.aria2` cleanup.

**Keyboard shortcuts:** `Ctrl+1` / `Cmd+1` Home · `Ctrl+2` Queue · `Ctrl+3` Profile · `Ctrl+4` Settings · `Enter` Grab link.

**Folder & duplicate rules:**
- A single video/file lands directly in your download folder.
- Any download with 2+ files automatically creates its own subfolder.
- Files already present in the destination folder are skipped cleanly.

**Respectful limits:**
- YTGrab does not bypass Cloudflare/bot checks, rate limits, or Mega's free transfer quota — use your browser session via the extension instead.
- Instagram downloads are serialized (one job at a time) to avoid account throttling.

---

## Where Things Live

- **App data** (`config.json`, `stats.json`, `queue.json`):
  - Windows: `%APPDATA%\YTGrab\`
  - macOS: `~/Library/Application Support/YTGrab/`
- **Standalone engines** (`yt-dlp`, `gallery-dl`, `ffmpeg`, `ffprobe`, `aria2c`, `deno`):
  - Inside `bin/` under the app data directory above.

---

## Development & Building from Source

Requirements: **Node.js 22+**, **pnpm 10+**, and **Rust stable**.

```bash
pnpm install
pnpm dev              # Frontend only (Vite, with browser preview fallback)
pnpm tauri dev        # Full Tauri desktop app
pnpm build            # Type-check & build frontend
cargo test --manifest-path src-tauri/Cargo.toml --lib
pnpm tauri build      # Build native installer for current OS
```

### Automated Releases & Optional Auto-Updater

Pushing a version tag (e.g. `v5.0.0`) triggers `.github/workflows/release.yml`, which runs tests and builds draft GitHub Releases for **Windows** (`.exe` NSIS / `.msi`) and **macOS Universal** (`.dmg`).

To enable signed in-app auto-updates (`tauri-plugin-updater`):
1. Generate a signing keypair: `pnpm tauri signer generate -w ~/.tauri/ytgrab.key`
2. Paste the public key into `plugins.updater.pubkey` and set `"createUpdaterArtifacts": true` in `src-tauri/tauri.conf.json`.
3. Add `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` as GitHub repository secrets.
