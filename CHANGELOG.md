# Changelog

All notable changes to YTGrab are documented in this file.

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
