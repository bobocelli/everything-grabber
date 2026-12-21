# OmniGrab

Fast, native desktop downloader for **Windows** and **macOS**, paired with a companion Chromium browser extension.

Paste a link or send it straight from your browser, choose a format or pick individual files from a gallery or playlist, and download — **no Python, no `.venv`, and no setup scripts required**.

Built with **Tauri v2** (Rust + TypeScript), OmniGrab supports **1,800+ sites** across video, audio, high-resolution images, full galleries, file-host albums, Mega folders, YouTube community posts, plain files, and embedded web streams. The interface is bilingual (**Italian / English**) with **Liquid Glass Light** and **Sculpted Dark** themes.

---

## Highlights

- **Video, audio, images, galleries & files** — one unified app powered by a modular Rust engine plus standalone managed binaries (`yt-dlp`, `gallery-dl`, `ffmpeg`, `aria2c`, optional `deno`) installed and updated with one click.
- **Visual Picker modal** — switch between **Grid** and **List** views for playlists, albums, profiles, and galleries; filter by Videos, Images, GIFs, Audio, or Files; search and sort before downloading.
- **Companion browser extension (Manifest V3)** — detects live HLS/DASH streams, high-resolution images, galleries, and forum posts/threads; supports site-scoped login handoff and *Save with Chrome* for strict bot-checked sites.
- **Smart organization** — single files land cleanly in your download folder (or optional `Video/`, `Images/`, `Audio/` subfolders), multi-file albums automatically get their own folder, and existing files are skipped.
- **Fast & persistent** — instant startup, persistent download queue (`queue.json`), real process-tree Stop, live search & host filter in Queue, daily idle background engine updates, and local-only Stats.
- **Respectful by design** — never bypasses Cloudflare/bot checks, rate limits, or transfer quotas (uses your own browser session via the extension instead); temporary cookies are deleted immediately after each job.

---

## Install

Download the latest native installer from [GitHub Releases](https://github.com/bobocelli/omnigrab/releases/latest):

### Windows
1. Download the `*-setup.exe` (or `.msi`) installer.
2. Run it (per-user install, no admin rights required).
3. Open **OmniGrab** → **Settings → Engines** and install the standalone engines with one click.

### macOS (Apple Silicon & Intel)
1. Download the Universal `.dmg` from Releases.
2. Drag **OmniGrab.app** into **Applications**.
3. If macOS Gatekeeper warns on first launch (unsigned build), right-click **OmniGrab.app → Open**, or run `xattr -cr /Applications/OmniGrab.app` once in Terminal.
4. Open **Settings → Engines** to install the standalone engines.

> OmniGrab stays in the **system tray** (Windows) or **menu bar** (macOS) when closed so the browser extension can always reach it. Both *Close to tray* and *Start at login* can be toggled in **Settings**.

---

## Browser Extension (Chrome, Arc, Edge, Brave)

The unpacked Manifest V3 extension (`OmniGrab-Extension.zip` on [GitHub Releases](https://github.com/bobocelli/omnigrab/releases/latest), or `extension/` in this repository) communicates strictly with OmniGrab on your local machine (`127.0.0.1`).

1. Download and unzip `OmniGrab-Extension.zip` into a permanent folder (keep it on disk — your browser loads the extension from it).
2. Open `chrome://extensions` (or `edge://extensions` / `brave://extensions`) and enable **Developer mode**.
3. Click **Load unpacked** and select the extracted folder (containing `manifest.json`).
4. In OmniGrab, open **Settings → Browser Extension → Start pairing (90s)** (or follow the built-in **Quick guide** from the sidebar).
5. Click the OmniGrab toolbar icon → **Pair**.

**Included features:**
- `Ctrl+Shift+Y` shortcut to open the popup on any tab.
- Automatic detection of HLS/DASH streams (`webRequest` + page scan), direct video/audio files, high-res images & galleries (`srcset`, `=s0`, `name=orig`), embedded players, and SimpCity / XenForo posts, pages, and threads.
- Site-scoped login handoff (opt-in per domain; temporary cookie files are deleted immediately after each job).
- *Save with Chrome* for direct files behind strict bot checks, bilingual right-click menus (*Video / MP3 / Image*), and automatic reload on version updates.

---

## Supported Sources

| Source | How OmniGrab handles it |
|---|---|
| **YouTube & 1,800+ video sites** | Standalone `yt-dlp` with structured progress, format presets, and playlist picker. |
| **Images, galleries & social profiles** | Standalone `gallery-dl` + parallel Rust fetcher (X/Twitter, Instagram, Erome, Kemono, jpg5, imgbox, GoFile, Pixeldrain, and hundreds more). |
| **Bunkr** | Native Rust album & file resolver with API signing and automatic `gallery-dl` fallback. |
| **Mega** | Native Rust folder & file downloader with streaming AES-CTR decryption and block-aligned resume. |
| **YouTube Community Posts** | Native Rust extractor saving uncropped `=s0` originals. |
| **SimpCity / XenForo** | Extension-scanned bundles (post / page) or thread links, filtering out non-media noise. |
| **Direct files & "Download" buttons** | Direct HEAD/Range probe + parallel `reqwest` downloader, plus HTML page sweep fallback. |

**Format presets:**
- `Video · Best quality (MP4)` · `Video · 1080p (MP4)` · `Video · 720p (MP4)` · `Video · Original`
- `Audio · MP3 320 kbps` · `Audio · Best (M4A)`
- `Images · Original`

---

## Keyboard Shortcuts

- `Ctrl/Cmd+1..4` — Switch views (Grab / Queue / Stats / Settings)
- `Ctrl/Cmd+L` — Focus URL input
- `Ctrl/Cmd+Shift+V` — Paste & download immediately
- `Enter` — Start download
- `Esc` — Close picker or clear URL input

---

## Data & Engines Location

- **App data** (`config.json`, `stats.json`, `queue.json` — kept under `YTGrab` for seamless upgrade compatibility with earlier versions):
  - Windows: `%APPDATA%\YTGrab\`
  - macOS: `~/Library/Application Support/YTGrab/`
- **Managed standalone engines** (`yt-dlp`, `gallery-dl`, `ffmpeg`, `ffprobe`, `aria2c`, `deno`):
  - Stored inside `bin/` under the app data folder above.

---

## Development

Requirements: **Node.js 22+**, **pnpm 10+**, and **Rust stable**.

```bash
pnpm install
pnpm dev              # Frontend only (Vite, with browser preview fallback)
pnpm tauri dev        # Full Tauri desktop app
pnpm build            # Type-check & build frontend
cargo test --manifest-path src-tauri/Cargo.toml --lib
pnpm tauri build      # Build native installer for current OS
```

See [CHANGELOG.md](CHANGELOG.md) for release history.
