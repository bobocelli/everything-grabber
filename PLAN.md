# YTGrab 5.0 — Overhaul Plan & Shared Memory

> **How to use this file (Token-Saving Rule)**: Every new chat starts by reading **only this file** (`PLAN.md`) plus the 2–4 files relevant to its phase. Development happens on Git branch **`v5`** (`main` stays untouched with v4 until Chat 6). Legacy Python/bat files are already removed from `v5`; if you need to port a site-specific algorithm (e.g. Bunkr signing, Mega AES-CTR, YouTube post, SimpCity/XenForo selectors), inspect only the specific function from `main` via `git show main:ytgrab.pyw` (never read all 9,520 lines). Update the **Progress Log** at the bottom when finishing a phase.

---

## 1. Target Architecture (Modelled on `D:\omniconverter`)

- **Runtime & Packaging**: **Tauri v2** (Rust backend `src-tauri/` + Vanilla TypeScript + Vite frontend `src/`, package manager `pnpm`).
  - **No Python, no `.venv`, no `.bat` scripts** required by the user.
  - Native installers for **Windows** (`.exe` NSIS / `.msi`, Italian + English) and **macOS Universal** (`.dmg` / `.app`, Apple Silicon + Intel).
  - Automated releases via `.github/workflows/release.yml` (`tauri-apps/tauri-action@v0` on `v*` tags) + in-app auto-update (`tauri-plugin-updater`).
  - System tray (Windows) / Menu bar (macOS), autostart toggle, single-instance handoff.
- **Languages (i18n)**: **Italian (`it`) + English (`en`)** — auto-detected from OS, switchable anytime in Settings. All UI copy, statuses, and errors rewritten from scratch to be short, plain, and consistent.
- **Visual Design**: Based on `D:\omniconverter\DESIGN.md` (**Liquid Glass Light Mode** + **Sculpted Dark Mode**), customized with YTGrab's own accent palette. Clean, fast, tactile UI with full support for both Light and Dark themes.
- **Features to Keep, Improve & Expand**:
  - Video & audio downloads (YouTube + 1,800+ sites, format/quality presets, playlist picker, metadata/chapters).
  - **First-class Image & Gallery downloading** (single images, direct image URLs, full galleries/albums, X/Instagram profiles & posts, high-res originals, visual grid/list picker with Videos / Images / GIFs / Files filters).
  - **Dedicated native Rust modules** for: Bunkr (albums/files), Mega (folders/files with streaming AES-CTR decryption), YouTube Community Posts (`=s0` originals), Plain Files & "Download" button follower, HTML Page Sweep fallback, Extension Bundles (SimpCity / XenForo posts & pages).
  - **Browser Extension** (`extension/`, Manifest V3, Chrome/Arc/Edge/Brave): redesigned popup matching the new UI, improved stream (HLS/DASH) & high-res image detection, site-scoped cookie/login handoff, "Save with Chrome" for bot-checked sites, auto-reload on version bump.
  - **Profile, Stats & Gemstones**: preserved and modernized (`stats.json` compatible with existing user stats).
  - **Respectful limits**: never build workarounds for Cloudflare/bot checks, rate limits, or Mega quotas (use the user's browser session); keep Instagram requests slow & serialized (1 job at a time).

---

## 2. Clean Engine Architecture (Replacing the `yt-dlp` Monolith)

Instead of wrapping everything as fake extractors inside `yt-dlp`, the Rust backend (`src-tauri/src/`) splits cleanly into:

1. **`engines.rs` — Standalone Binary Manager**:
   - Auto-downloads, verifies, and updates standalone binaries into app data `bin/` (no Python needed):
     - `yt-dlp` (official standalone executable)
     - `gallery-dl` (official standalone executable)
     - `ffmpeg` / `ffprobe`
     - `aria2c` (Turbo multi-connection downloads)
     - `deno` (optional JS challenge runtime for YouTube)
2. **`engine/router.rs` — Smart URL Router**:
   - Classifies every incoming URL cleanly before launching any tool:
     - `Bunkr` → native Rust Bunkr resolver (with `gallery-dl` fallback)
     - `Mega` → native Rust Mega API + streaming AES-CTR downloader
     - `YoutubePost` → native Rust YouTube Community Post extractor (`=s0` originals)
     - `Bundle` → extension-scanned page media list (SimpCity, XenForo, etc.)
     - `DirectImage / DirectFile` → HEAD/Range probe → native Rust parallel `reqwest` downloader
     - `Gallery / SocialImages` (X profiles/posts, Instagram stories/profiles, Erome, Kemono, jpg5, imgbox, GoFile, Pixeldrain, etc.) → `gallery-dl` binary + native parallel fetcher
     - `Video` (YouTube & 1,800+ sites) → `yt-dlp` binary (`--dump-json` for picker, structured progress output)
     - `Fallback` → native HTML page sweep (media streams + Download button)
3. **`engine/queue.rs` — Persistent Queue & Job Runner**:
   - Persists queue state to disk (`queue.json`) so unfinished/queued items survive restarts.
   - Configurable concurrency (e.g. 2–4 parallel jobs, with an Instagram mutex lock).
   - **Real Stop**: kills the exact child process / process tree cleanly and optionally removes `.part` / `.aria2` leftovers.
   - **Folder rule**: single file lands loose in download dir; 2+ files always get a subfolder. Existing files are skipped cleanly.
4. **`api.rs` — Local Extension Server (`127.0.0.1:8787–8791`)**:
   - Token-authenticated, 90s pairing window, extension-origin CORS only.
   - Endpoints: `/ping`, `/state`, `/pair`, `/add`, `/cancel`, `/stop`, `/show`, `/folder`.
5. **`config.rs` & `stats.rs`**:
   - Compatible with existing app data folders (`%APPDATA%\YTGrab` on Windows, `~/Library/Application Support/YTGrab` on macOS).

---

## 3. Execution Roadmap (6 Dedicated Chats)

Open a **fresh chat** for each phase below to keep context small and save tokens.

- [x] **Chat 1 — Architecture & Blueprint** *(Done)*
  - Audited legacy `ytgrab.pyw` + `extension/` + `D:\omniconverter`.
  - Locked Tauri v2 stack, bilingual `it`/`en` support, Liquid Glass + Sculpted Dark design system, and modular Rust engine.
  - Created `PLAN.md`.

- [x] **Chat 2 — App Skeleton, Binary Manager & Windows/macOS Build** *(Done)*
  - Scaffold Tauri v2 project (`package.json`, `vite.config.ts`, `tsconfig.json`, `src-tauri/`), mirroring `D:\omniconverter`.
  - Add `.github/workflows/release.yml` (Windows NSIS/MSI + macOS Universal DMG) and `tauri-plugin-updater`.
  - Implement `config.rs`, `stats.rs`, tray/menu bar, single-instance lock, autostart, and `engines.rs` (auto-download/check `yt-dlp`, `gallery-dl`, `ffmpeg`, `aria2c`).
  - Minimal placeholder UI to verify `pnpm build` & `cargo test` pass.

- [ ] **Chat 3 — Core Download Engine & Local Extension API**
  - Build `engine/router.rs`, `engine/queue.rs`, `engine/ytdlp.rs`, `engine/gallerydl.rs`, `engine/direct.rs` (fast parallel images/files), and `engine/prober.rs` (picker listing).
  - Port site-specific modules cleanly to Rust: `engine/bunkr.rs`, `engine/mega.rs`, `engine/yt_post.rs`, `engine/sweep.rs`, `engine/bundle.rs`.
  - Build `api.rs` (localhost `127.0.0.1:8787–8791` for the browser extension) + cookie file lifecycle (write temp, delete immediately after job & on startup).
  - Unit tests for router, filename sanitization, queue persistence, and error humanization (`it`/`en`).

- [ ] **Chat 4 — New UI, UX & Bilingual Copy (`it` / `en`)**
  - Copy & adapt `D:\omniconverter\DESIGN.md` tokens into `src/styles.css` (Light + Dark mode, YTGrab accent).
  - Build `src/i18n/it.ts` and `src/i18n/en.ts` with clean, rewritten copy.
  - Build views:
    - **Home**: smart paste/drop bar, clipboard auto-detect, quick format/mode bar (Video / Audio / Images-Auto), live active status card.
    - **Queue**: glass cards, real-time speed/progress, pause/stop/retry/open folder, expandable log drawer.
    - **Picker Modal**: grid + list toggle (great for images!), thumbnail previews, checkboxes + quick filter pills (`Videos`, `Images`, `GIFs`, `Other`), search, sort by size/length.
    - **Profile & Stats**: saved files, streak, GB saved, Gemstones, weekly chart, top sites.
    - **Settings**: download dir, language (`IT`/`EN`), theme (`Auto`/`Light`/`Dark`), Turbo/parallelism, engine versions & updates, extension pairing, tray/autostart, leftover cleanup.

- [ ] **Chat 5 — Browser Extension Overhaul (`extension/`)**
  - Redesign `popup.html`, `popup.css`, `popup.js` in the new Liquid Glass / Sculpted Dark style (with `it`/`en` support).
  - Upgrade `scan.js` + `background.js`: better HLS/DASH stream detection (optional `webRequest` or improved resource observer), **high-res image & gallery extraction** on any page, reliable SimpCity/XenForo scanning, "Save with Chrome", auto-reload sync with app.

- [ ] **Chat 6 — Polish, Real-Site Testing, Docs & Release Merge**
  - Fix bugs from real-world Windows & macOS testing.
  - Rewrite `README.md` (clean install via GitHub Releases installers for Windows & macOS) and update `CLAUDE.md`.
  - Merge branch `v5` into `main` and push tag `v5.0.0` to trigger the Windows + macOS Universal release workflow.

---

## 4. Starter Prompts for Next Chats (Copy-Paste)

- **To start Chat 2**:
  > Leggi `PLAN.md` e procedi con la **Chat 2 — App Skeleton, Binary Manager & Windows/macOS Build**. Prendi come riferimento di configurazione Tauri v2 `D:\omniconverter` (`package.json`, `src-tauri/Cargo.toml`, `src-tauri/tauri.conf.json`, `.github/workflows/release.yml`). Alla fine aggiorna il Progress Log in `PLAN.md`.
- **To start Chat 3**:
  > Leggi `PLAN.md` e procedi con la **Chat 3 — Core Download Engine & Local Extension API**. Siamo sul branch `v5`: per consultare singole funzioni legacy (es. Bunkr, Mega, YouTube post) usa `git show main:ytgrab.pyw` solo sulle righe necessarie, mai per intero. Alla fine aggiorna `PLAN.md`.
- **To start Chat 4**:
  > Leggi `PLAN.md` e `D:\omniconverter\DESIGN.md`, poi procedi con la **Chat 4 — New UI, UX & Bilingual Copy (IT/EN)**. Alla fine aggiorna `PLAN.md`.
- **To start Chat 5**:
  > Leggi `PLAN.md` e i file in `extension/`, poi procedi con la **Chat 5 — Browser Extension Overhaul**. Alla fine aggiorna `PLAN.md`.
- **To start Chat 6**:
  > Leggi `PLAN.md` e procedi con la **Chat 6 — Polish, Cleanup & Docs**. Ecco i bug/note dai miei test: [incolla qui eventuali note].

---

## 5. Progress Log (Shared Memory)

- **2026-12-21 (Chat 1)**: Inspected `YTGrab` (v4.0.1, Python monolith) and `D:\omniconverter` (Tauri v2 + Rust + Vanilla TS + Vite + pnpm + GitHub Actions universal build + Liquid Glass / Sculpted Dark `DESIGN.md`). Agreed on 6-phase overhaul plan, bilingual IT/EN copy, first-class image & gallery support, and keeping/improving all existing site modules. Created `PLAN.md`.
- **2026-12-21 (Chat 2)**: Switched development to dedicated Git branch `v5` (keeping `main` intact with v4) and removed legacy v4 files (`ytgrab.pyw`, `Setup.bat`, `YTGrab.bat`, `Update.bat`, `setup.sh`, `requirements.txt`, `fonts/`) from `v5`. Scaffolded YTGrab 5.0 Tauri v2 project (`package.json`, `vite.config.ts`, `tsconfig.json`, `src-tauri/` with icons generated from `extension/icons/128.png`) and `.github/workflows/release.yml` (Windows NSIS/MSI + macOS Universal DMG + `tauri-plugin-updater`). Implemented legacy-compatible `config.rs` (`%APPDATA%\YTGrab\config.json` / `~/Library/Application Support/YTGrab/config.json`), `stats.rs` (`stats.json` + Gemstones), `engines.rs` (standalone binary manager for `yt-dlp`, `gallery-dl`, `ffmpeg`/`ffprobe`, `aria2c`, `deno` into `app_data_dir/bin/`), and `lib.rs` (system tray/menu bar, close-to-tray, single-instance handoff, autostart, IPC commands) plus placeholder UI (`index.html`, `src/main.ts`, `src/styles.css`). Verified `pnpm build` and `cargo test` (6/6 passing, 0 warnings). Note: before first signed release, generate updater keypair (`pnpm tauri signer generate`) and populate `plugins.updater.pubkey` in `src-tauri/tauri.conf.json` + GitHub repo secrets (`TAURI_SIGNING_PRIVATE_KEY`, `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`).
  - **Next up**: Chat 3 (Core Download Engine + site modules + local extension API `127.0.0.1:8787–8791`).
