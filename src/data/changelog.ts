import type { ResolvedLang } from "../types";

export interface LocalizedText {
  it: string;
  en: string;
}

export type HighlightCategory = "feature" | "ux" | "engine" | "security";

export interface ReleaseHighlight {
  category: HighlightCategory;
  title: LocalizedText;
  detail: LocalizedText;
}

export interface ReleaseEntry {
  version: string;
  date: string;
  tagline: LocalizedText;
  highlights: ReleaseHighlight[];
  added: LocalizedText[];
  changed?: LocalizedText[];
  fixed?: LocalizedText[];
}

export interface DiffHighlightItem extends ReleaseHighlight {
  version: string;
}

export interface VersionComparison {
  fromVersion: string;
  toVersion: string;
  swapped: boolean;
  sameVersion: boolean;
  releases: ReleaseEntry[];
  highlights: DiffHighlightItem[];
  totalAdded: number;
  totalChanged: number;
  totalFixed: number;
}

/**
 * Ordered newest -> oldest.
 * Keep in sync with CHANGELOG.md on every release.
 */
export const RELEASES: ReleaseEntry[] = [
  {
    version: "5.1.3",
    date: "2026-12-21",
    tagline: {
      it: "Download motori nativo Rust (fix curl 35 su Windows), Guida rapida in-app e pacchetto estensione nelle Release.",
      en: "Native Rust engine downloader (fixes Windows curl 35), in-app Quick Guide, and bundled extension zip in Releases.",
    },
    highlights: [
      {
        category: "engine",
        title: {
          it: "Download motori nativo (niente più curl exit code 35)",
          en: "Native Rust engine downloader (fixes curl exit code 35)",
        },
        detail: {
          it: "I motori standalone (yt-dlp, gallery-dl, FFmpeg, aria2c, Deno) ora vengono scaricati direttamente dal client HTTP nativo di Rust (rustls-tls), eliminando gli errori SSL/TLS di curl.exe su Windows con VPN o antivirus.",
          en: "Standalone engines (yt-dlp, gallery-dl, FFmpeg, aria2c, Deno) now download via OmniGrab's native Rust HTTP client (rustls-tls), eliminating Windows curl.exe SSL/TLS revocation failures.",
        },
      },
      {
        category: "feature",
        title: {
          it: "Guida rapida integrata in italiano e inglese",
          en: "Built-in bilingual Quick Guide",
        },
        detail: {
          it: "Nuova finestra Guida dalla barra laterale e dalle Impostazioni con istruzioni passo-passo per installare e abbinare l'estensione browser, gestire login/Cloudflare e usare le scorciatoie.",
          en: "New Quick Guide dialog from the sidebar and Settings with step-by-step browser extension installation & pairing instructions, login/Cloudflare tips, and keyboard shortcuts.",
        },
      },
      {
        category: "ux",
        title: {
          it: "OmniGrab-Extension.zip pronto nelle Release GitHub",
          en: "Ready-to-use OmniGrab-Extension.zip in GitHub Releases",
        },
        detail: {
          it: "Ogni release su GitHub allega automaticamente lo zip dell'estensione browser accanto agli installer Windows e macOS, così chi scarica l'app può aggiungerla in pochi secondi.",
          en: "Every GitHub Release now attaches a ready-to-unzip OmniGrab-Extension.zip right next to the Windows and macOS installers.",
        },
      },
      {
        category: "ux",
        title: {
          it: "Toggle IT / EN rapido in alto e formato automatico intelligente",
          en: "One-click IT / EN header toggle & smart Auto format",
        },
        detail: {
          it: "Nuovo selettore IT / EN sempre visibile nell'intestazione dell'app; nell'estensione e nel Selettore file le pagine di immagini non mostrano più un formato Audio/MP3 fuorviante ma rilevano automaticamente la qualità originale.",
          en: "Always-visible IT / EN switch in the app header; the browser extension and File Picker now automatically show Auto / Images · Original quality on photo pages instead of a misleading Audio/MP3 preset.",
        },
      },
    ],
    added: [
      {
        it: "Guida rapida in-app (Primi passi, Estensione, Siti e login, Scorciatoie e aiuti) con pulsanti per aprire le Release, copiare chrome://extensions e andare direttamente all'abbinamento.",
        en: "In-app Quick Guide (Quick start, Extension, Sites & login, Shortcuts & tips) with one-click buttons to open Releases, copy chrome://extensions, and jump straight to pairing.",
      },
      {
        it: "Toggle rapido IT / EN nell'intestazione dell'app.",
        en: "One-click IT / EN language toggle in the app header.",
      },
      {
        it: "Allegato automatico OmniGrab-Extension.zip in ogni GitHub Release.",
        en: "Automatic OmniGrab-Extension.zip attachment on every GitHub Release.",
      },
    ],
    changed: [
      {
        it: "Estensione browser (v5.1.3): opzione «Auto · Automatico per questa pagina» / «Auto · Immagini» e Selettore file intelligente che nasconde il menu Audio/Video quando tutti i file sono immagini.",
        en: "Browser extension (v5.1.3): smart \"Auto · Best for this page\" / \"Auto · Images\" option, and File Picker hides irrelevant Audio/Video format dropdowns when all items are images.",
      },
    ],
    fixed: [
      {
        it: "Risolti gli errori SSL/TLS (curl exit code 35) durante il download dei motori su Windows sostituendo curl.exe con il client HTTP nativo Rust (reqwest + rustls-tls) e fallback --ssl-no-revoke.",
        en: "Fixed SSL/TLS errors (curl exit code 35) when downloading engines on Windows by switching to native Rust reqwest (rustls-tls) with --ssl-no-revoke fallback.",
      },
      {
        it: "Risolto il pulsante menu hamburger visibile e inattivo su finestre desktop larghe (ora appare solo quando la finestra è stretta e apre il menu laterale).",
        en: "Fixed the hamburger menu button appearing inactive on wide desktop windows (now only shown on narrow windows where it toggles the sidebar drawer).",
      },
    ],
  },
  {
    version: "5.1.2",
    date: "2026-12-21",
    tagline: {
      it: "Fix download gallery-dl su Windows, stato motori Aggiornato ✓, errori chiari IT/EN e tooltip istantanei.",
      en: "Fixed gallery-dl Windows downloads, Up to date ✓ engine badges, clear IT/EN errors, and instant custom tooltips.",
    },
    highlights: [
      {
        category: "engine",
        title: {
          it: "Download gallery-dl ripristinato su Windows e macOS",
          en: "Fixed gallery-dl downloads on Windows & macOS",
        },
        detail: {
          it: "gallery-dl ha spostato gli eseguibili ufficiali su Codeberg: ora OmniGrab scarica automaticamente l'asset corretto da Codeberg con fallback su gdl-org/builds (risolvendo l'errore di download su Windows).",
          en: "gallery-dl moved official release binaries to Codeberg: OmniGrab now fetches the verified release from Codeberg with automatic fallback to gdl-org/builds on Windows, macOS, and Linux.",
        },
      },
      {
        category: "ux",
        title: {
          it: "Stato motori chiaro (Aggiornato ✓) e versione FFmpeg compatta",
          en: "Clear Up to date ✓ engine status & compact FFmpeg version",
        },
        detail: {
          it: "Dopo l'aggiornamento ogni motore mostra chiaramente il badge verde Aggiornato ✓ invece del pulsante Aggiorna, e la versione di FFmpeg è ora breve e leggibile.",
          en: "Once verified or updated, each engine clearly shows a green Up to date ✓ badge instead of keeping the Update button, and FFmpeg version strings are neatly shortened.",
        },
      },
      {
        category: "ux",
        title: {
          it: "Errori chiari in italiano e inglese",
          en: "Plain-language bilingual error messages",
        },
        detail: {
          it: "Eliminati i codici tecnici grezzi (come curl exit code 22): ogni errore di rete, server, permessi o antivirus viene spiegato in parole semplici con un suggerimento utile.",
          en: "Replaced raw technical codes (like curl exit code 22) with clear, actionable explanations in Italian and English for network, server, permission, and antivirus issues.",
        },
      },
      {
        category: "feature",
        title: {
          it: "Tooltip istantanei in stile Liquid Glass / Sculpted Dark",
          en: "Instant Liquid Glass / Sculpted Dark tooltips",
        },
        detail: {
          it: "Passando il mouse o navigando da tastiera su pulsanti, filtri e opzioni di tutta l'interfaccia compaiono tooltip istantanei coerenti con il tema che spiegano subito ogni funzione.",
          en: "Hovering or keyboard-focusing buttons, filters, and controls across the app now shows crisp, theme-matched instant tooltips explaining every action.",
        },
      },
    ],
    added: [
      {
        it: "Tooltip istantanei personalizzati in stile Liquid Glass / Sculpted Dark su Sidebar, Home, Coda, Selettore file, Statistiche e Impostazioni (IT/EN).",
        en: "Custom instant Liquid Glass / Sculpted Dark tooltips across Sidebar, Grab, Queue, Picker, Stats, and Settings (IT/EN).",
      },
      {
        it: "Download standalone automatico di gallery-dl anche su macOS tramite gdl-org/builds.",
        en: "Automatic standalone gallery-dl binary download on macOS via gdl-org/builds.",
      },
    ],
    changed: [
      {
        it: "I motori aggiornati mostrano il badge verde «Aggiornato ✓» al posto del tasto Aggiorna fino al prossimo ricontrollo.",
        en: "Updated engines display a green \"Up to date ✓\" pill instead of the Update button until rechecked.",
      },
      {
        it: "Stringhe di versione compatte per FFmpeg, aria2c e Deno nelle Impostazioni.",
        en: "Compact version strings for FFmpeg, aria2c, and Deno in Settings.",
      },
      {
        it: "Messaggi di errore bilingui molto più chiari e senza codici grezzi su motori, coda, selettore file e aggiornamenti app.",
        en: "Much clearer bilingual error messages without raw exit codes across engines, queue, picker, and app updates.",
      },
    ],
    fixed: [
      {
        it: "Risolto l'errore di download di gallery-dl su Windows aggiornando la sorgente ufficiale a Codeberg (mikf/gallery-dl) con fallback su GitHub (gdl-org/builds).",
        en: "Fixed gallery-dl download failure on Windows by switching to Codeberg's official mikf/gallery-dl release API with GitHub gdl-org/builds fallback.",
      },
      {
        it: "«Aggiorna tutti» ora segnala correttamente eventuali motori falliti invece di mostrare «Tutti i motori sono già aggiornati».",
        en: "\"Update all\" now accurately reports failed engines instead of showing \"All engines are already up to date\".",
      },
    ],
  },
  {
    version: "5.1.1",
    date: "2026-12-21",
    tagline: {
      it: "Aggiornamenti automatici firmati in-app e cronologia versioni interattiva.",
      en: "Signed in-app auto-updates and interactive version history.",
    },
    highlights: [
      {
        category: "security",
        title: {
          it: "Auto-updater firmato in-app",
          en: "Signed in-app auto-updater",
        },
        detail: {
          it: "OmniGrab verifica la firma crittografica delle nuove release su GitHub e si aggiorna con un clic direttamente dall'app, senza dover scaricare manualmente gli installer.",
          en: "OmniGrab verifies cryptographic signatures on GitHub Releases and installs updates in one click right inside the app—no manual installer downloads.",
        },
      },
      {
        category: "ux",
        title: {
          it: "Cronologia versioni e confronto differenze",
          en: "Version history & biggest-differences view",
        },
        detail: {
          it: "Nuova schermata accessibile dalla versione in sidebar o da Impostazioni per leggere tutte le novità e confrontare le differenze principali tra qualsiasi due versioni.",
          en: "New modal reachable from the sidebar version pill or Settings to browse every release and compare the biggest differences between any two versions.",
        },
      },
    ],
    added: [
      {
        it: "Aggiornamenti automatici firmati con chiave Ed25519 e artefatti `latest.json` su Windows e macOS.",
        en: "Signed in-app auto-updates with Ed25519 verification and `latest.json` artifacts on Windows & macOS.",
      },
      {
        it: "Schermata Cronologia versioni con vista «Differenze principali» per confrontare due versioni qualsiasi.",
        en: "Version History dialog with a \"Biggest differences\" mode to compare any two versions side by side.",
      },
    ],
  },
  {
    version: "5.1.0",
    date: "2026-12-21",
    tagline: {
      it: "Rebrand in OmniGrab, nuovo logo, aggiornamenti automatici motori e ricerca in coda.",
      en: "Rebrand to OmniGrab, sculpted dark logo, automatic engine updates, and Queue search.",
    },
    highlights: [
      {
        category: "ux",
        title: {
          it: "Nuovo nome OmniGrab e logo O+G",
          en: "Rebrand to OmniGrab & sculpted O+G logo",
        },
        detail: {
          it: "L'app e l'estensione diventano OmniGrab con un nuovo set completo di icone (Windows, macOS, tray ed estensione), mantenendo intatti dati e statistiche esistenti.",
          en: "App and browser extension renamed to OmniGrab with a full new sculpted-dark icon suite while preserving all existing user data and stats.",
        },
      },
      {
        category: "engine",
        title: {
          it: "Aggiornamento giornaliero automatico dei motori",
          en: "Daily automatic engine updates",
        },
        detail: {
          it: "Controlla i tag GitHub prima di scaricare e aggiorna yt-dlp e gallery-dl in background una volta al giorno quando la coda è libera.",
          en: "Checks GitHub release tags before downloading and silently updates yt-dlp & gallery-dl once a day when the queue is idle.",
        },
      },
      {
        category: "feature",
        title: {
          it: "Sottocartelle per tipo e ricerca live in Coda",
          en: "Per-type subfolders & live Queue search",
        },
        detail: {
          it: "Opzione per ordinare i file singoli in Video/, Images/ e Audio/, più barra di ricerca e filtro per sito in Coda senza perdere il focus.",
          en: "Optional Video/, Images/, and Audio/ routing for single files, plus live search and host filter in Queue without losing focus.",
        },
      },
    ],
    added: [
      {
        it: "Rebrand completo in OmniGrab con nuovo logo O+G Sculpted Dark + Fluent Blue per app, installer, tray ed estensione.",
        en: "Full rebrand to OmniGrab with the new O+G Sculpted Dark + Fluent Blue logo across app, installers, tray, and extension.",
      },
      {
        it: "Controllo intelligente versioni motori e aggiornamento giornaliero in background per yt-dlp e gallery-dl.",
        en: "Smart engine version checking and daily background auto-updates for yt-dlp and gallery-dl.",
      },
      {
        it: "Toggle opzionale per smistare i file singoli nelle sottocartelle Video/, Images/ e Audio/.",
        en: "Optional toggle to route loose single files into Video/, Images/, and Audio/ subfolders.",
      },
      {
        it: "Ricerca istantanea e filtro per sito/host nella schermata Coda.",
        en: "Live search box and site/host filter dropdown in the Queue view.",
      },
      {
        it: "UI per gli aggiornamenti in-app in Impostazioni e controllo silenzioso all'avvio.",
        en: "In-app updater UI in Settings and silent startup update check.",
      },
    ],
    changed: [
      {
        it: "Puliti i vecchi campi v4 inutilizzati dalla configurazione visibile (mantenuti automaticamente per compatibilità).",
        en: "Cleaned up unused legacy v4 config fields (still preserved automatically for backward compatibility).",
      },
    ],
  },
  {
    version: "5.0.0",
    date: "2026-12-21",
    tagline: {
      it: "Riscrittura nativa in Tauri v2 + Rust: zero Python, interfaccia ridisegnata ed estensione v5.",
      en: "Complete native Tauri v2 + Rust rewrite: zero Python, redesigned UI, and MV3 extension.",
    },
    highlights: [
      {
        category: "engine",
        title: {
          it: "App nativa Rust + Tauri v2 (niente più Python)",
          en: "Native Rust + Tauri v2 app (no Python needed)",
        },
        detail: {
          it: "Installer nativi per Windows (.exe/.msi) e macOS Universal (.dmg) con avvio istantaneo, tray di sistema e gestione automatica di yt-dlp, gallery-dl, ffmpeg e aria2c.",
          en: "Native installers for Windows (.exe/.msi) and macOS Universal (.dmg) with instant startup, system tray, and one-click standalone binaries.",
        },
      },
      {
        category: "engine",
        title: {
          it: "Motore modulare per video, immagini, gallerie e file",
          en: "Modular engine for video, images, galleries & files",
        },
        detail: {
          it: "Router intelligente con moduli nativi Rust per Bunkr, Mega (decifratura AES-CTR in streaming), Post YouTube (=s0 originali), HTML sweep e bundle dall'estensione.",
          en: "Smart URL router with native Rust modules for Bunkr, Mega (streaming AES-CTR), YouTube Community Posts (=s0 originals), HTML sweep, and extension bundles.",
        },
      },
      {
        category: "ux",
        title: {
          it: "Interfaccia Liquid Glass & Sculpted Dark + Selettore visuale",
          en: "Liquid Glass & Sculpted Dark UI + Visual Picker",
        },
        detail: {
          it: "UI bilingue IT/EN con temi Chiaro/Scuro, selettore a griglia/lista per scegliere file da gallerie e playlist, coda persistente e statistiche locali.",
          en: "Bilingual IT/EN interface with Light/Dark themes, Grid/List visual picker for galleries & playlists, persistent queue, and local stats.",
        },
      },
      {
        category: "feature",
        title: {
          it: "Estensione browser Manifest V3 rinnovata",
          en: "Overhauled Manifest V3 browser extension",
        },
        detail: {
          it: "Sniffer stream HLS/DASH, estrazione immagini ad alta risoluzione, scansione forum/gallerie, passaggio cookie per sito e «Salva con Chrome».",
          en: "HLS/DASH stream sniffer, high-res image & gallery extraction, forum/gallery scanning, site-scoped cookies, and \"Save with Chrome\".",
        },
      },
    ],
    added: [
      {
        it: "Installer nativi Windows (.exe / .msi) e macOS Universal (.dmg), tray/menu bar, avvio automatico e istanza singola.",
        en: "Native Windows (.exe / .msi) and macOS Universal (.dmg) installers, tray/menu bar, autostart, and single-instance handoff.",
      },
      {
        it: "Gestore motori standalone in-app (yt-dlp, gallery-dl, ffmpeg/ffprobe, aria2c, deno) senza Python.",
        en: "Standalone in-app engine manager (yt-dlp, gallery-dl, ffmpeg/ffprobe, aria2c, deno) with zero Python required.",
      },
      {
        it: "Moduli nativi Rust per Bunkr, Mega (AES-CTR), Post YouTube, sweep HTML e coda persistente con stop reale dei processi.",
        en: "Native Rust modules for Bunkr, Mega (AES-CTR), YouTube Posts, HTML sweep, and persistent queue with real process-tree stop.",
      },
      {
        it: "Selettore visuale Griglia/Lista con anteprime, filtri (Video, Immagini, GIF, Audio, File) e ordinamento.",
        en: "Visual Grid/List Picker modal with thumbnails, media filters (Videos, Images, GIFs, Audio, Files), and sorting.",
      },
      {
        it: "Estensione Chrome/Arc/Edge/Brave v5.0 bilingue con sniffer HLS/DASH e pairing sicuro su localhost.",
        en: "Bilingual Chrome/Arc/Edge/Brave v5.0 extension with HLS/DASH sniffer and token-authenticated localhost pairing.",
      },
    ],
  },
  {
    version: "4.0.1",
    date: "2026-12-01",
    tagline: {
      it: "Ultima generazione legacy YTGrab basata su Python/PySide6.",
      en: "Final legacy YTGrab generation built on Python/PySide6.",
    },
    highlights: [
      {
        category: "engine",
        title: {
          it: "Architettura legacy Python + script .bat",
          en: "Legacy Python + .bat script architecture",
        },
        detail: {
          it: "Richiedeva ambiente virtuale Python (.venv), script Setup.bat/Update.bat e wrapper monolitico su yt-dlp.",
          en: "Required a local Python virtual environment (.venv), Setup.bat/Update.bat scripts, and a monolithic yt-dlp wrapper.",
        },
      },
    ],
    added: [
      {
        it: "Base legacy desktop YTGrab 4.x (Python/PySide6) con statistiche locali compatibili con OmniGrab 5.",
        en: "Legacy YTGrab 4.x desktop baseline (Python/PySide6) with local stats compatible with OmniGrab 5.",
      },
    ],
  },
];

export function pickText(text: LocalizedText, lang: ResolvedLang): string {
  return text[lang];
}

export function getPreviousVersion(version: string): string {
  const idx = RELEASES.findIndex((r) => r.version === version);
  if (idx >= 0 && idx + 1 < RELEASES.length) {
    return RELEASES[idx + 1].version;
  }
  return RELEASES[Math.min(1, RELEASES.length - 1)]?.version ?? version;
}

export function compareReleases(fromVersion: string, toVersion: string): VersionComparison {
  const fromIdx = RELEASES.findIndex((r) => r.version === fromVersion);
  const toIdx = RELEASES.findIndex((r) => r.version === toVersion);

  if (fromIdx === -1 || toIdx === -1 || fromIdx === toIdx) {
    return {
      fromVersion,
      toVersion,
      swapped: false,
      sameVersion: true,
      releases: [],
      highlights: [],
      totalAdded: 0,
      totalChanged: 0,
      totalFixed: 0,
    };
  }

  // RELEASES is newest (0) -> oldest (N-1).
  // Upgrading means toIdx < fromIdx (newer target than base).
  const swapped = toIdx > fromIdx;
  const newerIdx = swapped ? fromIdx : toIdx;
  const olderIdx = swapped ? toIdx : fromIdx;

  // All releases introduced strictly after olderIdx up through newerIdx.
  const slice = RELEASES.slice(newerIdx, olderIdx);
  const highlights: DiffHighlightItem[] = [];
  let totalAdded = 0;
  let totalChanged = 0;
  let totalFixed = 0;

  for (const rel of slice) {
    totalAdded += rel.added.length;
    totalChanged += rel.changed?.length ?? 0;
    totalFixed += rel.fixed?.length ?? 0;
    for (const h of rel.highlights) {
      highlights.push({ ...h, version: rel.version });
    }
  }

  return {
    fromVersion: RELEASES[olderIdx].version,
    toVersion: RELEASES[newerIdx].version,
    swapped,
    sameVersion: false,
    releases: slice,
    highlights,
    totalAdded,
    totalChanged,
    totalFixed,
  };
}
