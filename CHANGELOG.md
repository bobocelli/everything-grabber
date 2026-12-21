# Changelog

All notable changes to OmniGrab (formerly YTGrab) are documented in this file.

## [5.1.3] — 2026-12-21

### Added
- **In-app Quick Guide modal (`IT`/`EN`)**: reachable anytime from the sidebar (*Guida rapida* / *Quick guide*) or Settings → Browser extension (*Setup guide*), covering one-click engine setup, step-by-step browser extension installation (`OmniGrab-Extension.zip`, `chrome://extensions` / `edge://extensions` copy buttons, 1-click pairing), site login & Cloudflare tips, keyboard shortcuts, and troubleshooting.
- **Quick `IT / EN` language toggle in the app header**: switch between Italian and English in one click from any view without opening Settings.
- **Bundled `OmniGrab-Extension.zip` in GitHub Releases**: release builds now automatically attach a ready-to-unzip browser extension package alongside the Windows and macOS installers.

### Changed
- **Smart Auto format in the browser extension & Picker**: the extension now defaults to **Auto · Best for this page** (or **Auto · Images (Original quality)** on image/YouTube Post pages) instead of showing a stale Audio/MP3 selection on photo pages; in the desktop File Picker, image-only collections now display an **Images · Original quality** badge instead of an irrelevant Audio/Video format dropdown.

### Fixed
- **Fixed `curl exit code 35` SSL/TLS errors on Windows**: replaced external `curl.exe` calls in the Engine Manager with OmniGrab's native Rust HTTP client (`reqwest` + `rustls-tls`) with byte-accurate progress and automatic retry, falling back to `curl --ssl-no-revoke` only for corporate/antivirus MITM proxies.
- **Fixed desktop hamburger menu button**: no longer appears as a non-functional button on wide desktop windows (only shown when the window is narrow enough to collapse the sidebar drawer).

## [5.1.2] — 2026-12-21

### Added
- **Custom instant tooltips (Liquid Glass / Sculpted Dark)**: hovering or focusing controls across Sidebar, Grab, Queue, Picker, Stats, and Settings now displays crisp, instant, theme-matched tooltips with directional arrows, viewport auto-flip, keyboard `Escape` dismissal, and full IT/EN copy.

### Changed
- **Clearer engine status in Settings**: updating an engine now checks if a newer version exists first and replaces the *Update* button with a green **Up to date ✓** (*Aggiornato ✓*) badge once confirmed. Shortened verbose FFmpeg, aria2c, and Deno version strings (e.g. `7.1.1` or `2026-12-20`) so engine rows stay clean and scannable.
- **Plain-language bilingual error messages (`IT`/`EN`)**: replaced raw technical errors (such as `curl exit status: exit code 22` or `os error 32`) across engine downloads, queue jobs, Picker, and app updates with clear, actionable explanations in Italian and English.

### Fixed
- **Fixed `gallery-dl` installation & updates on Windows (and added standalone macOS binary)**: switched from the deprecated GitHub `mikf/gallery-dl` binary URL (which returned HTTP 404 after `gallery-dl` moved release assets to Codeberg) to Codeberg's official `mikf/gallery-dl` release API with automatic fallback to `gdl-org/builds` (`gallery-dl_windows.exe`, `gallery-dl_macos`, `gallery-dl_linux`).
- **Fixed "Update all" engine feedback**: no longer reports "All engines are already up to date" when one of the engines failed to update.

## [5.1.1] — 2026-12-21

### Added
- **Signed in-app auto-updater**: enabled Ed25519 signing (`createUpdaterArtifacts: true` + `plugins.updater.pubkey`) so OmniGrab checks GitHub Releases (`latest.json`) and installs verified updates in one click on Windows and macOS.
- **Version History & Biggest Differences modal**: accessible from the sidebar version badge or Settings (*What's new*), with a full bilingual (`IT`/`EN`) release timeline and an interactive *Biggest differences* comparison view between any two versions.

## [5.1.0] — 2026-12-21

### Added
- **Rebrand to OmniGrab & new logo**: renamed the app and companion browser extension from *YTGrab* to **OmniGrab** to reflect full support for videos, audio, images, galleries, and files from 1,800+ sites, with a brand-new sculpted dark `O+G` capture-ring logo across Windows (`.ico`), macOS (`.icns`), system tray/menu bar, in-app sidebar SVG, and browser extension (`16/32/48/128` PNGs). Existing user data (`%APPDATA%\YTGrab` / `~/Library/Application Support/YTGrab`) and extension pairing remain 100% preserved.
- **Smart engine version check & daily background auto-update**: checks GitHub release tags before downloading so **Update all** skips up-to-date engines, and automatically updates managed `yt-dlp` and `gallery-dl` once per day in the background when no downloads are active (toggleable in Settings).
- **Optional per-type subfolders**: new Settings toggle to organize loose single files into `Video/`, `Images/`, and `Audio/` subfolders inside the download directory without affecting multi-file albums.
- **Queue search & site filter**: live search input and host dropdown in Queue with targeted list updates so typing never loses focus during active downloads.
- **In-app updater UI**: silent startup check and Settings *Check for updates / Install* controls, automatically enabled once updater signing keys are configured.

### Changed
- Cleaned up unused legacy v4 config fields (still preserved automatically in `config.json` for backward compatibility) and dead Gemstones copy.

## [5.0.0] — 2026-12-21

Complete rewrite from Python/PySide6 into a native **Tauri v2** desktop application (**Rust + Vanilla TypeScript + Vite**) for **Windows** and **macOS Universal**, with no Python or setup scripts required.

### Added
- **Native installers & packaging**: Windows (`.exe` NSIS / `.msi`) and macOS Universal (`.dmg`, Apple Silicon + Intel) via GitHub Releases, plus system tray / menu bar, close-to-tray, autostart, and single-instance handoff.
- **Standalone Engine Manager**: one-click install, update, and "Update all" for `yt-dlp`, `gallery-dl`, `ffmpeg`/`ffprobe`, `aria2c`, and optional `deno` inside app data `bin/`.
- **Modular Rust Download Engine**:
  - Smart URL router classifying Bunkr, Mega, YouTube Community Posts, extension bundles, direct images/files, galleries/social profiles, video sites, and HTML sweep fallback.
  - Native Rust modules for **Bunkr** (album parsing + API signing + `gallery-dl` fallback), **Mega** (streaming AES-CTR decryption + block-aligned resume), **YouTube Community Posts** (`=s0` uncropped originals), **HTML Page Sweep**, and **Extension Bundles** (SimpCity / XenForo).
  - Persistent queue (`queue.json`, never storing cookies), configurable concurrency, dedicated Instagram mutex, real process-tree Stop, single-vs-multi folder rule, skip-existing, and leftover `.part`/`.aria2` cleanup.
- **Liquid Glass Light & Sculpted Dark UI**: bilingual **Italian / English** interface with OS auto-detect, instant first paint (`< 1ms` fast engine check + background parallel version probing), live window title progress, 1-click "Download now" clipboard banner, mode-filtered format selector, double-click to open completed folders, Copy Link / Copy Error actions, and full keyboard shortcuts (`Ctrl+1..4`, `Ctrl+L`, `Ctrl+Shift+V`, `Esc`).
- **Visual Picker Modal**: Grid & List views, thumbnails, Videos / Images / GIFs / Audio / Files filters, search, and size/duration sorting.
- **Streamlined Stats view**: local-only summary (files saved, GB, today, day streak, media breakdown, 7-day chart, top sites), loaded lazily and compatible with existing v4 `stats.json`.
- **Browser Extension v5.0.0 (Manifest V3)**: redesigned popup matching Light/Dark themes and IT/EN copy, `webRequest` HLS/DASH stream sniffer, high-res image & gallery extraction, SimpCity/XenForo scanning, site-scoped cookie handoff, "Save with Chrome", bilingual context menus (Video / MP3 / Image), and automatic reload on version bump.
