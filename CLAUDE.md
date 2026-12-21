# OmniGrab 5.1 — Context for AI Agents

Personal native desktop downloader (**Windows** + **macOS Universal**) built with **Tauri v2** (Rust backend + Vanilla TypeScript / Vite frontend + `pnpm`), plus a companion Manifest V3 Chromium browser extension.

- **Repo**: `https://github.com/bobocelli/everything-grabber` (private, main branch `main`)
- **Local workspace (Windows)**: `D:\YTGrab`
- **Design system**: Liquid Glass Light Mode + Sculpted One Dark Pro Dark Mode, Fluent Blue accent (`#0067C0` / `#58AEF5`), bilingual **Italian (`it`) / English (`en`)**.

---

## Project Layout

- `src/` — Vanilla TypeScript + Vite frontend:
  - `main.ts` — app shell (mounted once), instant startup, keyboard shortcuts (`Ctrl/Cmd+1..4`, `Ctrl/Cmd+L`, `Ctrl/Cmd+Shift+V`, `Esc`), live window title, IPC event listeners.
  - `styles.css` — Liquid Glass Light + Sculpted Dark tokens & responsive layout.
  - `types.ts` — shared TypeScript types mirroring Rust IPC payloads.
  - `api/client.ts` — Tauri IPC wrapper with browser-preview fallback.
  - `i18n/{types,it,en,index}.ts` — bilingual IT/EN copy & OS locale auto-detect.
  - `ui/{icons,utils}.ts` — stroke SVG icons, URL/route/theme helpers.
  - `views/{home,queue,jobCard,picker,profile,settings}.ts` — Grab, Queue, streamlined Stats (lazy-loaded, no Gemstones UI), Settings (with collapsible Advanced), and native `<dialog>` Picker modal.
- `src-tauri/` — Tauri v2 Rust backend:
  - `tauri.conf.json`, `Cargo.toml`, `capabilities/default.json`.
  - `src/lib.rs` — Tauri setup, tray/menu bar, close-to-tray, single-instance handoff, autostart, IPC commands, events (`queue-updated`, `extension-paired`, `extension-pick-request`, `engine-install-progress`).
  - `src/config.rs` — legacy-compatible `config.json` in `%APPDATA%\YTGrab` / `~/Library/Application Support/YTGrab`.
  - `src/stats.rs` — legacy-compatible `stats.json`, streaks, weekly chart, Gemstones.
  - `src/engines.rs` — standalone binary manager (`yt-dlp`, `gallery-dl`, `ffmpeg`/`ffprobe`, `aria2c`, `deno`) in `app_data_dir/bin/`.
  - `src/api.rs` — local `axum` HTTP server (`127.0.0.1:8787–8791`), token auth, 90s pairing window, extension-origin CORS, endpoints `/ping`, `/state`, `/pair`, `/add`, `/cancel`, `/stop`, `/show`, `/folder`.
  - `src/engine/` — modular download engine:
    - `router.rs` — classifies URLs (`Bunkr`, `Mega`, `YoutubePost`, `Bundle`, `DirectImage`/`DirectFile`, `Gallery`/`SocialImages`, `Video`, `Fallback`).
    - `queue.rs` — persistent `queue.json` (never writes cookies), configurable concurrency, dedicated Instagram mutex, real process-tree Stop.
    - `prober.rs` — multi-item probing for the Picker modal.
    - `ytdlp.rs`, `gallerydl.rs`, `direct.rs` — core downloaders.
    - `bunkr.rs`, `mega.rs`, `yt_post.rs`, `sweep.rs`, `bundle.rs` — native Rust site modules.
    - `cookies.rs` — RAII temp cookie files (deleted immediately after job & purged on startup/exit).
    - `util.rs` — filename sanitization, single-vs-multi folder rule, leftover cleanup, bilingual error humanization.
- `extension/` — Manifest V3 Chromium extension (`v5.1.0`, branded **OmniGrab**):
  - `manifest.json`, `i18n.js`, `background.js` (context menus, `webRequest` HLS/DASH sniffer in `chrome.storage.session`, auto-reload), `scan.js` (HLS/DASH, JSON-LD, high-res images/galleries, SimpCity/XenForo), `popup.{html,css,js}`.
- `.github/workflows/release.yml` — builds Windows (`.exe`/`.msi`) and macOS Universal (`.dmg`) draft releases on `v*` tags via `tauri-apps/tauri-action@v0`.
- `PLAN.md` — v5 overhaul blueprint and phase progress log.
- `README.md` — user-facing documentation; keep it updated when features change.

---

## Working Rules

- **Version bumps**: keep version in sync across `package.json`, `src-tauri/Cargo.toml`, `src-tauri/tauri.conf.json`, and (when the extension changes) `extension/manifest.json` + `EXT_VERSION` in `src-tauri/src/api.rs`.
- **Verification before committing**:
  - `pnpm build` (TypeScript + Vite production build)
  - `cargo test --manifest-path src-tauri/Cargo.toml --lib` (Rust unit + live HTTP/FS tests)
  - `node --check extension/background.js extension/i18n.js extension/popup.js extension/scan.js` (if extension touched)
  - Run a real functional check when changing UI, API, or download flows.
- **Updater signing**: `createUpdaterArtifacts` in `src-tauri/tauri.conf.json` is `false` until a Tauri signing keypair is generated (`pnpm tauri signer generate`) and `plugins.updater.pubkey` + GitHub secrets (`TAURI_SIGNING_PRIVATE_KEY`, `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`) are configured. Do not set `createUpdaterArtifacts: true` without those secrets or GitHub Actions will fail.
- **Respectful limits**: never build workarounds for Cloudflare/bot checks, rate limits, or download quotas (e.g. Mega's free limit). Use the user's own browser session via the extension instead.
- **Instagram**: keep requests slow and serialized (one Instagram job at a time via the queue's Instagram mutex).
- **Folder rule**: single file lands loose in `download_dir`; 2+ files always get a subfolder. Existing files are skipped.
- **Challenge what exists**: if any current feature, UI pattern, engine, or workflow isn't working well or a clearly better/faster alternative exists, proactively tell the user and propose replacing or removing it.

---

## About the User

- Not a developer. Writes casually in Italian or English; reply in their language, in plain words, concisely.
- Tests things themselves on real sites and shares screenshots/logs.
- Uses a Windows PC and a MacBook (Chromium browsers such as Arc/Chrome).
