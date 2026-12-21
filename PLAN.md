# YTGrab 5.0 — Overhaul Plan & Shared Memory

> **How to use this file (Token-Saving & Quality Rules)**: Every new chat must follow these rules:
> 1. **Rename the chat at the start** to match the phase/task being worked on (e.g. `Chat 4 — New UI, UX & Bilingual Copy (IT/EN)`).
> 2. **Read only this file (`PLAN.md`)** plus the 2–4 files relevant to its phase. Development happens on Git branch **`v5`** (`main` stays untouched with v4 until Chat 6). Legacy Python/bat files are already removed from `v5`; if you need to port a site-specific algorithm (e.g. Bunkr signing, Mega AES-CTR, YouTube post, SimpCity/XenForo selectors), inspect only the specific function from `main` via `git show main:ytgrab.pyw` (never read all 9,520 lines).
> 3. **Verify end-to-end before saying "done"**: never rely solely on `cargo test` / `pnpm build` — also run real functional checks (e.g. live HTTP/API requests, real download/file-system flow, or launching and inspecting the UI/extension) to confirm everything actually works.
> 4. **Close every phase cleanly**: update the **Progress Log** below, **commit and push** the changes, and **always give the user the ready-to-paste prompt for the next chat** at the end of the final reply.
> 5. **Challenge existing choices proactively**: if something currently in the app (UX, UI, engine, dependency, or workflow) isn't working well or a clearly better, simpler, or faster alternative exists, **tell the user directly and propose replacing it** rather than keeping legacy patterns just because they already exist.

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

- [x] **Chat 3 — Core Download Engine & Local Extension API** *(Done)*
  - Build `engine/router.rs`, `engine/queue.rs`, `engine/ytdlp.rs`, `engine/gallerydl.rs`, `engine/direct.rs` (fast parallel images/files), and `engine/prober.rs` (picker listing).
  - Port site-specific modules cleanly to Rust: `engine/bunkr.rs`, `engine/mega.rs`, `engine/yt_post.rs`, `engine/sweep.rs`, `engine/bundle.rs`.
  - Build `api.rs` (localhost `127.0.0.1:8787–8791` for the browser extension) + cookie file lifecycle (write temp, delete immediately after job & on startup).
  - Unit tests for router, filename sanitization, queue persistence, and error humanization (`it`/`en`).

- [x] **Chat 4 — New UI, UX & Bilingual Copy (`it` / `en`)** *(Done)*
  - Copy & adapt `D:\omniconverter\DESIGN.md` tokens into `src/styles.css` (Light + Dark mode, YTGrab accent).
  - Build `src/i18n/it.ts` and `src/i18n/en.ts` with clean, rewritten copy.
  - Build views:
    - **Home**: smart paste/drop bar, clipboard auto-detect, quick format/mode bar (Video / Audio / Images-Auto), live active status card.
    - **Queue**: glass cards, real-time speed/progress, pause/stop/retry/open folder, expandable log drawer.
    - **Picker Modal**: grid + list toggle (great for images!), thumbnail previews, checkboxes + quick filter pills (`Videos`, `Images`, `GIFs`, `Other`), search, sort by size/length.
    - **Profile & Stats**: saved files, streak, GB saved, Gemstones, weekly chart, top sites.
    - **Settings**: download dir, language (`IT`/`EN`), theme (`Auto`/`Light`/`Dark`), Turbo/parallelism, engine versions & updates, extension pairing, tray/autostart, leftover cleanup.

- [x] **Chat 5 — Browser Extension Overhaul (`extension/`)** *(Done)*
  - Redesign `popup.html`, `popup.css`, `popup.js` in the new Liquid Glass / Sculpted Dark style (with `it`/`en` support).
  - Upgrade `scan.js` + `background.js`: better HLS/DASH stream detection (optional `webRequest` or improved resource observer), **high-res image & gallery extraction** on any page, reliable SimpCity/XenForo scanning, "Save with Chrome", auto-reload sync with app.

- [x] **Chat 6 — Polish, Real-Site Testing, Docs & Release Merge** *(Done)*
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
  > Rinomina questa chat come `Chat 4 — New UI, UX & Bilingual Copy (IT/EN)`, leggi `PLAN.md` e `D:\omniconverter\DESIGN.md`, poi procedi con la **Chat 4 — New UI, UX & Bilingual Copy (IT/EN)**. Prima di concludere verifica il funzionamento reale dell'interfaccia, aggiorna `PLAN.md`, fai commit e push su `v5` e dammi il prompt per la Chat 5.
- **To start Chat 5**:
  > Rinomina questa chat come `Chat 5 — Browser Extension Overhaul`, leggi `PLAN.md` e i file in `extension/`, poi procedi con la **Chat 5 — Browser Extension Overhaul**. Prima di concludere verifica il funzionamento reale dell'estensione, aggiorna `PLAN.md`, fai commit e push su `v5` e dammi il prompt per la Chat 6.
- **To start Chat 6**:
  > Rinomina questa chat come `Chat 6 — Polish, Real-Site Testing, Docs & Release Merge`, leggi `PLAN.md` e procedi con la **Chat 6 — Polish, Cleanup & Docs**. Ecco i bug/note dai miei test: [incolla qui eventuali note].

---

## 5. Progress Log (Shared Memory)

- **2026-12-21 (Chat 1)**: Inspected `YTGrab` (v4.0.1, Python monolith) and `D:\omniconverter` (Tauri v2 + Rust + Vanilla TS + Vite + pnpm + GitHub Actions universal build + Liquid Glass / Sculpted Dark `DESIGN.md`). Agreed on 6-phase overhaul plan, bilingual IT/EN copy, first-class image & gallery support, and keeping/improving all existing site modules. Created `PLAN.md`.
- **2026-12-21 (Chat 2)**: Switched development to dedicated Git branch `v5` (keeping `main` intact with v4) and removed legacy v4 files (`ytgrab.pyw`, `Setup.bat`, `YTGrab.bat`, `Update.bat`, `setup.sh`, `requirements.txt`, `fonts/`) from `v5`. Scaffolded YTGrab 5.0 Tauri v2 project (`package.json`, `vite.config.ts`, `tsconfig.json`, `src-tauri/` with icons generated from `extension/icons/128.png`) and `.github/workflows/release.yml` (Windows NSIS/MSI + macOS Universal DMG + `tauri-plugin-updater`). Implemented legacy-compatible `config.rs` (`%APPDATA%\YTGrab\config.json` / `~/Library/Application Support/YTGrab/config.json`), `stats.rs` (`stats.json` + Gemstones), `engines.rs` (standalone binary manager for `yt-dlp`, `gallery-dl`, `ffmpeg`/`ffprobe`, `aria2c`, `deno` into `app_data_dir/bin/`), and `lib.rs` (system tray/menu bar, close-to-tray, single-instance handoff, autostart, IPC commands) plus placeholder UI (`index.html`, `src/main.ts`, `src/styles.css`). Verified `pnpm build` and `cargo test` (6/6 passing, 0 warnings). Note: before first signed release, generate updater keypair (`pnpm tauri signer generate`) and populate `plugins.updater.pubkey` in `src-tauri/tauri.conf.json` + GitHub repo secrets (`TAURI_SIGNING_PRIVATE_KEY`, `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`).
- **2026-12-21 (Chat 3)**: Built the full modular Rust download engine under `src-tauri/src/engine/` (`router.rs`, `queue.rs`, `prober.rs`, `direct.rs`, `ytdlp.rs`, `gallerydl.rs`, `cookies.rs`, `util.rs`) and ported all site-specific modules natively to Rust (`bunkr.rs` with album parsing, API signing & maintenance check; `mega.rs` with folder/file API, AES-ECB/CBC metadata decryption & streaming AES-CTR decryption with block-aligned resume; `yt_post.rs` with `=s0` uncropped originals & `SOCS=CAI`; `sweep.rs` HTML media/Download-button fallback; `bundle.rs` for extension-scanned page lists). Built `src-tauri/src/api.rs` (`axum` server on `127.0.0.1:8787–8791` with 90s pairing window, extension-origin CORS, token auth, `/ping`, `/state`, `/pair`, `/add`, `/cancel`, `/stop`, `/show`, `/folder`) and wired all queue, prober, cleanup, and extension-pairing IPC commands + events (`queue-updated`, `extension-paired`, `extension-pick-request`) in `src-tauri/src/lib.rs`. Temporary cookie files are purged on startup/exit and auto-deleted via RAII immediately after each job; `queue.json` persists jobs without ever writing cookies to disk and recovers interrupted jobs on restart; Instagram jobs are serialized with a dedicated mutex. Added chat-renaming rule to `PLAN.md`. Verified `cargo test --lib` (20/20 passing, including live HTTP end-to-end tests for extension API pairing/auth/queue and multi-file download + subfolder/skip-existing, 0 warnings) and `pnpm build`.
- **2026-12-21 (Chat 4)**: Built the full YTGrab 5.0 UI & UX in Vanilla TypeScript following `D:\omniconverter\DESIGN.md` (Liquid Glass Light Mode + Sculpted One Dark Pro Dark Mode, Fluent Blue `#0067C0` / `#58AEF5` accent, FOUC-free `<meta name="color-scheme">` bootstrap, responsive `< 900px` drawer, `prefers-reduced-motion`). Created modular frontend architecture: `src/types.ts`, bilingual dictionaries `src/i18n/{types,it,en,index}.ts` (OS auto-detect + instant switching), stroke SVG & Gemstone library `src/ui/icons.ts`, URL/route/theme helpers `src/ui/utils.ts`, unified Tauri IPC + browser preview client `src/api/client.ts`, and all five surfaces (`src/views/home.ts`, `src/views/queue.ts`, `src/views/jobCard.ts`, `src/views/picker.ts` using native `<dialog>` with `closedby="any"` + pointer fallback, `src/views/profile.ts`, `src/views/settings.ts`, `src/main.ts`). Verified `pnpm build`, `cargo test --lib` (20/20 passing), and live headless Chrome verification across all views, IT/EN switching, Light/Dark themes, Picker Grid/List/Filter/Download flow, Queue log drawer, Profile chart/gems, Settings cleanup, semantic landmarks, and 1280px/768px viewports (19/19 assertions passed, 0 runtime exceptions).
- **2026-12-21 (Chat 5)**: Overhauled the Manifest V3 browser extension (`extension/` v5.0.0) and synced desktop API metadata (`src-tauri/src/api.rs` now advertises `ext_version: "5.0.0"` on `/ping` and `language` on `/state`). Added shared bilingual `extension/i18n.js` (`it`/`en` synced with the desktop app + manual toggle), rebuilt `extension/popup.html`, `extension/popup.css`, and `extension/popup.js` in the Liquid Glass Light / Sculpted One Dark Pro Dark design system (FOUC-free `color-scheme`, Fluent Blue accent, progressive `@supports (appearance: base-select)` dropdown, accessible radio source picker, Save with Chrome for direct video/audio/image files). Upgraded `extension/background.js` (bilingual Video/MP3/Image context menus, ephemeral-safe `chrome.webRequest` HLS/DASH stream sniffer stored in `chrome.storage.session`, auto-reload on version bump) and `extension/scan.js` (HLS/DASH + JSON-LD extraction, high-res image & gallery extraction with `srcset`/`=s0`/`name=orig`/`.md.jpg` upgrading, reliable SimpCity/XenForo scanning excluding quotes). Verified `cargo test --lib` (20/20), `pnpm build`, JS syntax checks, and 41/41 live headless Chrome + local HTTP API end-to-end assertions (0 runtime errors).
- **2026-12-21 (Chat 6)**: Audited release packaging end-to-end and caught a release blocker in `src-tauri/tauri.conf.json` (`createUpdaterArtifacts: true` with empty `pubkey` / unset `TAURI_SIGNING_PRIVATE_KEY` fails `tauri build`); set `createUpdaterArtifacts: false` until signing keys are configured and verified the full Windows NSIS installer builds cleanly (`YTGrab_5.0.0_x64-setup.exe`, 5.79 MiB), alongside `pnpm build`, `cargo test --lib` (20/20), extension JS syntax checks, and live local API `/ping` verification on `127.0.0.1:8787`. Rewrote `README.md` for YTGrab 5.0 (GitHub Releases installers for Windows & macOS Universal, one-click engine manager, Manifest V3 extension, bilingual Liquid Glass / Sculpted Dark UI) and updated `CLAUDE.md` to reflect the Tauri v2 + Rust + Vanilla TS architecture. Merged `v5` into `main` and tagged `v5.0.0`.
- **2026-12-21 (Chat 6 — UX, UI & Startup Speed Polish)**:
  - **Startup speed**: Added `< 1ms` `list_statuses_fast()` + parallel `std::thread::scope` version probing with in-memory cache in `src-tauri/src/engines.rs`, made `list_engines` async (`spawn_blocking`), skipped `tauri_plugin_updater` init when `pubkey` is empty, made `bootstrap()` render immediately without blocking on subprocesses, and made Stats loading lazy.
  - **Runtime smoothness**: Kept app shell mounted once, eliminated full-DOM rebuilds while typing in `#url-input`, throttled `queue-updated` refreshes (150ms) with targeted `#home-live-region` patching, and added live progress in the window title.
  - **UX/UI wins**: 1-click "Download now" in clipboard banner, mode-filtered format dropdown on Home (hidden for Images), full keyboard shortcuts (`Ctrl+1..4`, `Ctrl+L`, `Ctrl+Shift+V`, `Esc`), double-click on completed cards to open folder, Copy Link & Copy Error buttons, 1-click "Update all" engines in Settings, collapsible Advanced section (`yt_client` + `cookies`), streamlined Stats view (renamed from Profile, removed gamified Gemstones UI while keeping `stats.json` compatible), and removed unused `android/` and `ios/` icon folders.
- **2026-12-21 (v5.1.0 — Background Engine Auto-Update, Per-Type Subfolders, Queue Search & Updater UI)**:
  - **Smart engine version check & daily background auto-update**: Added lightweight GitHub release redirect tag checking (`fetch_latest_github_tag` + `versions_match`) and `update_if_needed` in `src-tauri/src/engines.rs` so "Update all" and daily idle background checks (`yt-dlp` & `gallery-dl` every 24h when queue is idle, controlled by `auto_update` toggle in Settings) skip re-downloading already up-to-date engines. Emits `engines-auto-updated` toast when updated in background.
  - **Optional per-type subfolders**: Added `type_subfolders` toggle in Settings + `organize_single_file_by_type` in `src-tauri/src/engine/util.rs` & `queue.rs` to route loose single files into fixed `Video/`, `Images/`, `Audio/` folders inside `download_dir` without touching multi-file album folders or duplicating folders on language switch.
  - **Queue search & host filter**: Added live search input + clear button + site/host filter dropdown in `src/views/queue.ts`, with targeted `#queue-list-region` DOM patching so typing never loses focus during active downloads.
  - **In-app updater UI & config cleanup**: Added startup silent update check + Settings "Check for updates / Install" controls (automatically active once `plugins.updater.pubkey` is configured). Removed unused legacy v4 fields from explicit `AppConfig` (preserved automatically via `#[serde(flatten)] extra`) and dead Gemstones i18n strings.
  - Verified `pnpm build` and `cargo test --lib` (22/22 passing).

- **2026-12-21 (v5.1.0 — Rebrand to OmniGrab & New Logo)**:
  - Rebranded the desktop app, installers, UI, bilingual copy (`it`/`en`), browser extension (`v5.1.0`), GitHub Actions workflow, and documentation from *YTGrab* to **OmniGrab** while preserving legacy `%APPDATA%\YTGrab` / `~/Library/Application Support/YTGrab` data directories and backward-compatible extension pairing (`X-OmniGrab-Token` + `X-YTGrab-Token`, `ext_version: "5.1.0"`).
  - Designed a new **Sculpted Dark `O+G` Capture Ring** logo (Fluent Blue `#0067C0` / `#58AEF5`) and regenerated the complete icon suite (`src-tauri/icons/` `.ico`, `.icns`, PNGs, Windows Square/Store logos, optical-weight `extension/icons/{16,32,48,128}.png`, and monochrome `icons.brand` SVG in `src/ui/icons.ts`).
- **2026-12-21 (v5.1.1 — Signed Auto-Updater & Version History / Biggest Differences)**:
  - Configured Ed25519 Tauri updater public key (`plugins.updater.pubkey`) and enabled `createUpdaterArtifacts: true` in `src-tauri/tauri.conf.json` for signed Windows & macOS releases via GitHub Actions (`latest.json`).
  - Added bilingual (`it`/`en`) **Version History & Biggest Differences** native `<dialog>` modal (`src/data/changelog.ts`, `src/views/changelog.ts`), reachable from the clickable sidebar version badge and Settings *What's new*, letting users browse all releases or compare the biggest differences between any two versions.
  - Bumped app version to `5.1.1` across `package.json`, `src-tauri/Cargo.toml`, `src-tauri/tauri.conf.json`, `src/api/client.ts`, and `CHANGELOG.md`.
- **2026-12-21 (v5.1.2 — Fix gallery-dl, Clear Errors, Engine Status & Custom Tooltips)**:
  - **Fixed `gallery-dl` downloads**: `mikf/gallery-dl` moved release binaries to Codeberg (GitHub releases no longer include `.exe` assets, causing `curl exit code 22`). Updated `src-tauri/src/engines.rs` to resolve the official Codeberg release asset (`gallery-dl.exe` / `gallery-dl.bin`) with automatic fallback to `gdl-org/builds` (`gallery-dl_windows.exe`, `gallery-dl_macos`, `gallery-dl_linux`), also enabling standalone auto-install on macOS.
  - **Improved Settings engine UX**: added `format_engine_version` in `engines.rs` to shorten verbose FFmpeg/aria2c/Deno version banners (e.g. `7.1.1` or `2026-12-20`), made individual engine *Update* buttons check version first (`updateEngineIfNeeded`), replaced the *Update* button with a clear green **Aggiornato ✓ / Up to date ✓** pill once verified, and fixed *Update all* error reporting when a single engine fails.
  - **Plain-language bilingual errors (`IT`/`EN`)**: expanded `humanize_error` in `src-tauri/src/engine/util.rs`, replaced raw `curl exit status` strings in `engines.rs`, and added `src/ui/errors.ts` so every error across Settings, Queue, Picker, and Updater is human-readable and localized with zero raw technical codes.
  - **Custom instant tooltips**: built `src/ui/tooltip.ts` (top-layer `popover="manual"` + fixed fallback, WCAG 1.4.13 Escape/hover/focus compliant, 0ms warm-switching, directional arrow, viewport auto-flip) styled in Liquid Glass / Sculpted Dark and wired across Sidebar, Home, Queue, Job Cards, Picker, Stats, and Settings.
  - Bumped app version to `5.1.2` across `package.json`, `src-tauri/Cargo.toml`, `src-tauri/tauri.conf.json`, `src/api/client.ts`, `src/main.ts`, `CHANGELOG.md`, and `src/data/changelog.ts`.
- **2026-12-21 (v5.1.3 — Native Rust Engine Downloader, In-App Quick Guide & Release Extension Zip)**:
  - **Eliminated Windows `curl exit code 35`**: switched `src-tauri/src/engines.rs` from spawning external `curl.exe` to native Rust `reqwest` (`rustls-tls`) for GitHub/Codeberg release queries, tag checks, and streaming binary downloads (with automatic retry and `--ssl-no-revoke` fallback only for corporate/antivirus MITM proxies).
  - **Built-in bilingual Quick Guide (`src/views/guide.ts`)**: added a 4-tab `<dialog>` guide reachable from the sidebar footer (*Guida rapida / Quick guide*) and Settings → Browser extension (*Setup guide*), with step-by-step extension installation, 1-click copy for `chrome://extensions` / `edge://extensions`, direct jump to pairing, login/Cloudflare guidance, keyboard shortcuts, and troubleshooting.
  - **Bundled `OmniGrab-Extension.zip` in `.github/workflows/release.yml`**: automatically zips `extension/` and uploads `OmniGrab-Extension.zip` to every GitHub Release alongside the Windows & macOS installers.
  - Updated repository URLs to `bobocelli/omnigrab` and bumped version to `5.1.3`.

---

## 6. Post-5.0 Roadmap (`v5.1+`)

- [x] **Automatic background engine updates**: check `yt-dlp` and `gallery-dl` once per day when idle and update seamlessly without interrupting active downloads.
- [x] **Optional per-type subfolders**: optional setting to route single files into `Video/`, `Images/`, `Audio/` inside the download folder.
- [x] **Queue search & host filter**: quick search box and host filter in Queue to filter downloads by title, URL, or domain without losing focus.
- [x] **Signed in-app auto-updates**: Ed25519 keypair generated, `plugins.updater.pubkey` + `createUpdaterArtifacts: true` configured in `src-tauri/tauri.conf.json`, GitHub repo secrets set, and verified via `v5.1.1`.
- [x] **Version History & Biggest Differences UI**: in-app changelog modal with version-to-version key differences comparison (`IT`/`EN`).
- [x] **Rebrand — Nuovo nome & nuovo logo (incluso in `v5.1.0`)**: rinominato in **OmniGrab**, progettato il nuovo logo `O+G` Sculpted Dark + Fluent Blue e rigenerato l'intero set di icone (Windows `.ico`, macOS `.icns`, tray/menu bar, estensione browser `16/32/48/128`, SVG in-app, `README.md`, `CHANGELOG.md`, `CLAUDE.md`).
