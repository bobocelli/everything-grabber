import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import { open as openDialog } from "@tauri-apps/plugin-dialog";
import type {
  ApiStatus,
  AppConfig,
  AppInfo,
  CleanupReport,
  EngineInstallProgress,
  EngineStatus,
  EngineUpdateResult,
  ExtensionPickEvent,
  JobExtras,
  ProbeResult,
  QueueJob,
  StatsSnapshot,
} from "../types";

export const isTauriRuntime = (): boolean =>
  typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

const DEFAULT_FORMATS = [
  "Video · Best quality (MP4)",
  "Video · 1080p (MP4)",
  "Video · 720p (MP4)",
  "Video · Original",
  "Audio · MP3 320 kbps",
  "Audio · Best (M4A)",
  "Images · Original",
];

// --- Realistic Preview Mock (only used when running in a standard browser outside Tauri) ---

let mockConfig: AppConfig = {
  download_dir: "C:\\Users\\Demo\\Downloads",
  format: "Video · Best quality (MP4)",
  playlist: false,
  cookies: "None",
  token: "preview-token-demo",
  tray: true,
  autostart: false,
  turbo: true,
  parallel: 2,
  clean_on_stop: true,
  pick_files: true,
  yt_client: "Auto",
  auto_update: true,
  last_update_check: 0,
  language: "auto",
  theme: "auto",
  type_subfolders: false,
  engine_paths: {},
};

let mockNextId = 4;
let mockPairingUntil = 0;

let mockEngines: EngineStatus[] = [
  {
    id: "yt-dlp",
    name: "yt-dlp",
    description: "Video & audio extractor (YouTube + 1,800 sites)",
    required: true,
    available: true,
    source: "managed",
    path: "C:\\Users\\Demo\\AppData\\Roaming\\YTGrab\\bin\\yt-dlp.exe",
    version: "2026.12.14",
    installing: false,
    canAutoInstall: true,
    canUninstall: true,
  },
  {
    id: "ffmpeg",
    name: "ffmpeg",
    description: "Audio/video stream merging and MP3 conversion",
    required: true,
    available: true,
    source: "managed",
    path: "C:\\Users\\Demo\\AppData\\Roaming\\YTGrab\\bin\\ffmpeg.exe",
    version: "7.1",
    installing: false,
    canAutoInstall: true,
    canUninstall: true,
  },
  {
    id: "gallery-dl",
    name: "gallery-dl",
    description: "Galleries, X/Instagram profiles, and high-res albums",
    required: false,
    available: true,
    source: "managed",
    path: "C:\\Users\\Demo\\AppData\\Roaming\\YTGrab\\bin\\gallery-dl.exe",
    version: "1.29.2",
    installing: false,
    canAutoInstall: true,
    canUninstall: true,
  },
  {
    id: "aria2c",
    name: "aria2c",
    description: "Multi-connection Turbo downloader for large files",
    required: false,
    available: false,
    source: "missing",
    path: null,
    version: null,
    installing: false,
    canAutoInstall: true,
    canUninstall: false,
  },
  {
    id: "deno",
    name: "deno",
    description: "Optional JS runtime for YouTube challenge solving",
    required: false,
    available: false,
    source: "missing",
    path: null,
    version: null,
    installing: false,
    canAutoInstall: true,
    canUninstall: false,
  },
];

let mockQueue: QueueJob[] = [
  {
    id: 3,
    url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    format: "Video · Best quality (MP4)",
    playlist: false,
    route: "video",
    host: "youtube.com",
    title: "Tauri v2 Native Desktop Architecture Deep Dive (4K)",
    thumb: null,
    state: "running",
    percent: 64.5,
    downloadedBytes: 98_400_000,
    totalBytes: 152_600_000,
    speedBps: 8_420_000,
    etaSecs: 7,
    currentFile: "Tauri v2 Native Desktop Architecture Deep Dive.mp4",
    completedFiles: 0,
    totalFiles: 1,
    status: "Downloading video stream",
    error: null,
    destination: "C:\\Users\\Demo\\Downloads",
    filesSaved: [],
    logs: [
      "[router] Classified as video (youtube.com)",
      "[yt-dlp] Fetching formats for 2160p MP4 + M4A",
      "[yt-dlp] Downloading 64.5% at 8.4 MB/s ETA 00:07",
    ],
    createdAt: new Date(Date.now() - 45_000).toISOString(),
    finishedAt: null,
  },
  {
    id: 2,
    url: "https://x.com/design_archive/status/189234567890",
    format: "Images · Original",
    playlist: true,
    route: "gallery",
    host: "x.com",
    title: "Swiss Editorial Posters — High-Res Set (12 images)",
    thumb: null,
    state: "done",
    percent: 100,
    downloadedBytes: 42_800_000,
    totalBytes: 42_800_000,
    speedBps: null,
    etaSecs: null,
    currentFile: null,
    completedFiles: 12,
    totalFiles: 12,
    status: "Saved 12 files",
    error: null,
    destination: "C:\\Users\\Demo\\Downloads\\Swiss Editorial Posters",
    filesSaved: Array.from({ length: 12 }, (_, i) => `poster_${i + 1}.jpg`),
    logs: [
      "[router] Classified as gallery (x.com)",
      "[direct] Downloaded 12/12 original images in 3.8s",
    ],
    createdAt: new Date(Date.now() - 600_000).toISOString(),
    finishedAt: new Date(Date.now() - 580_000).toISOString(),
  },
  {
    id: 1,
    url: "https://bunkr.si/a/example-album",
    format: "Video · Best quality (MP4)",
    playlist: true,
    route: "bunkr_album",
    host: "bunkr.si",
    title: "Bunkr Album #42",
    thumb: null,
    state: "error",
    percent: 25,
    downloadedBytes: 12_000_000,
    totalBytes: 48_000_000,
    speedBps: null,
    etaSecs: null,
    currentFile: null,
    completedFiles: 1,
    totalFiles: 4,
    status: "Failed",
    error: "Bunkr's file server is in maintenance — try again later.",
    destination: null,
    filesSaved: [],
    logs: [
      "[bunkr] Resolved 4 album items",
      "[bunkr] HTTP 503 maintenance response from CDN node",
    ],
    createdAt: new Date(Date.now() - 1_800_000).toISOString(),
    finishedAt: new Date(Date.now() - 1_780_000).toISOString(),
  },
];

const mockQueueListeners = new Set<(jobs: QueueJob[]) => void>();
const mockEngineListeners = new Set<(prog: EngineInstallProgress) => void>();

function notifyMockQueue(): void {
  const snapshot = mockQueue.map((j) => ({ ...j }));
  mockQueueListeners.forEach((cb) => cb(snapshot));
}

function makeMockStats(): StatsSnapshot {
  const today = new Date();
  const week = Array.from({ length: 7 }, (_, i) => {
    const d = new Date(today);
    d.setDate(today.getDate() - (6 - i));
    const counts = [6, 14, 9, 22, 11, 18, 15];
    return {
      date: d.toISOString().slice(0, 10),
      label: d.toLocaleDateString("en-US", { weekday: "short" }),
      files: counts[i],
    };
  });
  return {
    totals: {
      video: 48,
      gif: 14,
      picture: 162,
      audio: 23,
      other: 5,
      bytes: 12_840_000_000,
      files: 252,
    },
    today: { video: 3, gif: 1, picture: 10, audio: 1, other: 0, bytes: 640_000_000 },
    streak: 7,
    week,
    topHosts: [
      { host: "youtube.com", files: 94 },
      { host: "x.com", files: 78 },
      { host: "instagram.com", files: 41 },
      { host: "bunkr.si", files: 24 },
      { host: "mega.nz", files: 15 },
    ],
    gems: [
      { id: "first_light", name: "First Light", palette: "opal", owned: true, how: "your first download" },
      { id: "collector", name: "Collector", palette: "emerald", owned: true, how: "100 files" },
      { id: "hoarder", name: "Hoarder", palette: "sapphire", owned: true, how: "10 GB saved" },
      { id: "explorer", name: "Explorer", palette: "amethyst", owned: true, how: "5 different sites" },
      { id: "on_fire", name: "On Fire", palette: "fire", owned: true, how: "a 7-day streak" },
      { id: "night_owl", name: "Night Owl", palette: "night", owned: false, how: "a download after midnight" },
      { id: "album_hunter", name: "Album Hunter", palette: "rose", owned: true, how: "10 albums" },
      { id: "archivist", name: "Archivist", palette: "citrine", owned: false, how: "1,000 files" },
    ],
    albums: 14,
    night: false,
    first: "2026-10-12",
    bestDayFiles: 34,
    bestDayBytes: 2_450_000_000,
  };
}

export const api = {
  async getAppInfo(): Promise<AppInfo> {
    if (!isTauriRuntime()) {
      return {
        version: "5.1.3",
        os: "windows",
        arch: "x86_64",
        appDataDir: "C:\\Users\\Demo\\AppData\\Roaming\\YTGrab",
        binDir: "C:\\Users\\Demo\\AppData\\Roaming\\YTGrab\\bin",
      };
    }
    return invoke<AppInfo>("get_app_info");
  },

  async getConfig(): Promise<AppConfig> {
    if (!isTauriRuntime()) return { ...mockConfig };
    return invoke<AppConfig>("get_config");
  },

  async saveConfig(next: AppConfig): Promise<AppConfig> {
    if (!isTauriRuntime()) {
      mockConfig = { ...next };
      return { ...mockConfig };
    }
    return invoke<AppConfig>("save_config", { next });
  },

  async getStats(): Promise<StatsSnapshot> {
    if (!isTauriRuntime()) return makeMockStats();
    return invoke<StatsSnapshot>("get_stats");
  },

  async getFormats(): Promise<string[]> {
    if (!isTauriRuntime()) return [...DEFAULT_FORMATS];
    return invoke<string[]>("get_formats");
  },

  async listEngines(fast = false, force = false): Promise<EngineStatus[]> {
    if (!isTauriRuntime()) return mockEngines.map((e) => ({ ...e }));
    return invoke<EngineStatus[]>("list_engines", { fast, force });
  },

  async setWindowTitle(title: string): Promise<void> {
    document.title = title;
    if (!isTauriRuntime()) return;
    try {
      const { getCurrentWindow } = await import("@tauri-apps/api/window");
      await getCurrentWindow().setTitle(title);
    } catch {
      // ignore if window permission unavailable
    }
  },

  async installEngine(engineId: string): Promise<EngineStatus> {
    if (!isTauriRuntime()) {
      for (const pct of [20, 55, 90, 100]) {
        mockEngineListeners.forEach((cb) =>
          cb({
            engineId,
            stage: pct < 100 ? "downloading" : "done",
            percent: pct,
            message: pct < 100 ? "Downloading binary…" : "Installed",
          }),
        );
        await new Promise((r) => setTimeout(r, 140));
      }
      mockEngines = mockEngines.map((e) =>
        e.id === engineId
          ? { ...e, available: true, source: "managed", version: "latest", canUninstall: true }
          : e,
      );
      return mockEngines.find((e) => e.id === engineId)!;
    }
    return invoke<EngineStatus>("install_engine", { engineId });
  },

  async updateEngineIfNeeded(engineId: string): Promise<EngineUpdateResult> {
    if (!isTauriRuntime()) {
      const existing = mockEngines.find((e) => e.id === engineId);
      if (existing && existing.available) {
        return { status: existing, updated: false };
      }
      const status = await this.installEngine(engineId);
      return { status, updated: true };
    }
    return invoke<EngineUpdateResult>("update_engine_if_needed", { engineId });
  },

  async hasUpdaterConfigured(): Promise<boolean> {
    if (!isTauriRuntime()) return false;
    return invoke<boolean>("has_updater_configured");
  },

  async checkAppUpdate(): Promise<{
    version: string;
    body?: string;
    downloadAndInstall: () => Promise<void>;
  } | null> {
    if (!isTauriRuntime()) return null;
    const configured = await this.hasUpdaterConfigured();
    if (!configured) return null;
    const { check } = await import("@tauri-apps/plugin-updater");
    const update = await check();
    if (!update) return null;
    return {
      version: update.version,
      body: update.body,
      downloadAndInstall: async () => {
        await update.downloadAndInstall();
        const { relaunch } = await import("@tauri-apps/plugin-process");
        await relaunch();
      },
    };
  },

  async cancelEngineInstall(engineId: string): Promise<boolean> {
    if (!isTauriRuntime()) return true;
    return invoke<boolean>("cancel_engine_install", { engineId });
  },

  async uninstallEngine(engineId: string): Promise<EngineStatus> {
    if (!isTauriRuntime()) {
      mockEngines = mockEngines.map((e) =>
        e.id === engineId
          ? { ...e, available: false, source: "missing", version: null, canUninstall: false }
          : e,
      );
      return mockEngines.find((e) => e.id === engineId)!;
    }
    return invoke<EngineStatus>("uninstall_engine", { engineId });
  },

  async setAutostart(enabled: boolean): Promise<boolean> {
    if (!isTauriRuntime()) {
      mockConfig.autostart = enabled;
      return enabled;
    }
    return invoke<boolean>("set_autostart", { enabled });
  },

  async openFolder(path: string): Promise<void> {
    if (!isTauriRuntime()) return;
    await invoke("open_folder", { path });
  },

  async openExternalUrl(url: string): Promise<void> {
    if (!isTauriRuntime()) {
      window.open(url, "_blank", "noopener,noreferrer");
      return;
    }
    try {
      const { openUrl } = await import("@tauri-apps/plugin-opener");
      await openUrl(url);
    } catch {
      window.open(url, "_blank", "noopener,noreferrer");
    }
  },

  async pickDirectory(defaultPath?: string): Promise<string | null> {
    if (!isTauriRuntime()) return defaultPath ?? mockConfig.download_dir;
    const selected = await openDialog({
      directory: true,
      multiple: false,
      defaultPath,
    });
    return typeof selected === "string" ? selected : null;
  },

  async listQueue(): Promise<QueueJob[]> {
    if (!isTauriRuntime()) return mockQueue.map((j) => ({ ...j }));
    return invoke<QueueJob[]>("list_queue");
  },

  async probeUrl(
    url: string,
    playlist?: boolean,
    extras?: JobExtras,
  ): Promise<ProbeResult> {
    if (!isTauriRuntime()) {
      await new Promise((r) => setTimeout(r, 320));
      return {
        url,
        route: "gallery",
        title: "Sample Collection — Architecture & Motion Study",
        author: "studio_archive",
        thumb: null,
        isCollection: true,
        items: [
          {
            id: "1",
            title: "01_facade_daylight.jpg",
            url: `${url}#1`,
            thumb: null,
            ext: "jpg",
            kind: "image",
            sizeBytes: 4_820_000,
            durationSecs: null,
            width: 3840,
            height: 2560,
            source: "preview",
            subpath: null,
            meta: {},
          },
          {
            id: "2",
            title: "02_atrium_walkthrough.mp4",
            url: `${url}#2`,
            thumb: null,
            ext: "mp4",
            kind: "video",
            sizeBytes: 58_400_000,
            durationSecs: 142,
            width: 1920,
            height: 1080,
            source: "preview",
            subpath: null,
            meta: {},
          },
          {
            id: "3",
            title: "03_concrete_detail.png",
            url: `${url}#3`,
            thumb: null,
            ext: "png",
            kind: "image",
            sizeBytes: 9_120_000,
            durationSecs: null,
            width: 4000,
            height: 3000,
            source: "preview",
            subpath: null,
            meta: {},
          },
          {
            id: "4",
            title: "04_light_loop.gif",
            url: `${url}#4`,
            thumb: null,
            ext: "gif",
            kind: "gif",
            sizeBytes: 6_350_000,
            durationSecs: 6,
            width: 800,
            height: 600,
            source: "preview",
            subpath: null,
            meta: {},
          },
          {
            id: "5",
            title: "05_ambient_room_tone.mp3",
            url: `${url}#5`,
            thumb: null,
            ext: "mp3",
            kind: "audio",
            sizeBytes: 7_200_000,
            durationSecs: 185,
            width: null,
            height: null,
            source: "preview",
            subpath: null,
            meta: {},
          },
          {
            id: "6",
            title: "06_elevation_sheet.pdf",
            url: `${url}#6`,
            thumb: null,
            ext: "pdf",
            kind: "file",
            sizeBytes: 3_400_000,
            durationSecs: null,
            width: null,
            height: null,
            source: "preview",
            subpath: null,
            meta: {},
          },
        ],
      };
    }
    return invoke<ProbeResult>("probe_url", { url, playlist, extras });
  },

  async enqueueDownload(
    url: string,
    format?: string,
    playlist?: boolean,
    extras?: JobExtras,
  ): Promise<QueueJob> {
    if (!isTauriRuntime()) {
      let host = "web";
      try {
        host = new URL(url).hostname.replace(/^www\./, "");
      } catch {
        // ignore
      }
      const count = extras?.selectedItems?.length ?? 1;
      const job: QueueJob = {
        id: mockNextId++,
        url,
        format: format ?? mockConfig.format,
        playlist: playlist ?? false,
        route: count > 1 ? "gallery" : "video",
        host,
        title: extras?.title || url,
        thumb: extras?.thumb ?? null,
        state: "running",
        percent: 12,
        downloadedBytes: 2_400_000,
        totalBytes: 20_000_000,
        speedBps: 5_200_000,
        etaSecs: 4,
        currentFile: extras?.selectedItems?.[0]?.title ?? "media.mp4",
        completedFiles: 0,
        totalFiles: count,
        status: "Downloading…",
        error: null,
        destination: mockConfig.download_dir,
        filesSaved: [],
        logs: [`[preview] Queued ${url}`],
        createdAt: new Date().toISOString(),
        finishedAt: null,
      };
      mockQueue = [job, ...mockQueue];
      notifyMockQueue();
      return job;
    }
    return invoke<QueueJob>("enqueue_download", { url, format, playlist, extras });
  },

  async cancelJob(jobId: number): Promise<boolean> {
    if (!isTauriRuntime()) {
      mockQueue = mockQueue.map((j) =>
        j.id === jobId ? { ...j, state: "cancelled", speedBps: null, etaSecs: null } : j,
      );
      notifyMockQueue();
      return true;
    }
    return invoke<boolean>("cancel_job", { jobId });
  },

  async stopAllJobs(): Promise<void> {
    if (!isTauriRuntime()) {
      mockQueue = mockQueue.map((j) =>
        j.state === "running" || j.state === "queued"
          ? { ...j, state: "cancelled", speedBps: null, etaSecs: null }
          : j,
      );
      notifyMockQueue();
      return;
    }
    await invoke("stop_all_jobs");
  },

  async retryJob(jobId: number): Promise<boolean> {
    if (!isTauriRuntime()) {
      mockQueue = mockQueue.map((j) =>
        j.id === jobId ? { ...j, state: "queued", error: null, percent: 0 } : j,
      );
      notifyMockQueue();
      return true;
    }
    return invoke<boolean>("retry_job", { jobId });
  },

  async removeJob(jobId: number): Promise<boolean> {
    if (!isTauriRuntime()) {
      mockQueue = mockQueue.filter((j) => j.id !== jobId);
      notifyMockQueue();
      return true;
    }
    return invoke<boolean>("remove_job", { jobId });
  },

  async clearFinishedJobs(): Promise<number> {
    if (!isTauriRuntime()) {
      const before = mockQueue.length;
      mockQueue = mockQueue.filter((j) => j.state === "running" || j.state === "queued");
      notifyMockQueue();
      return before - mockQueue.length;
    }
    return invoke<number>("clear_finished_jobs");
  },

  async cleanupLeftoverFiles(): Promise<CleanupReport> {
    if (!isTauriRuntime()) {
      return { removedFiles: 2, freedBytes: 14_600_000 };
    }
    return invoke<CleanupReport>("cleanup_leftover_files");
  },

  async getApiStatus(): Promise<ApiStatus> {
    if (!isTauriRuntime()) {
      const left = Math.max(0, Math.ceil((mockPairingUntil - Date.now()) / 1000));
      return {
        port: 8787,
        pairingLeft: left,
        tokenConfigured: Boolean(mockConfig.token),
      };
    }
    return invoke<ApiStatus>("get_api_status");
  },

  async openExtensionPairing(seconds = 90): Promise<number> {
    if (!isTauriRuntime()) {
      mockPairingUntil = Date.now() + seconds * 1000;
      return seconds;
    }
    return invoke<number>("open_extension_pairing", { seconds });
  },

  async resetExtensionToken(): Promise<string> {
    if (!isTauriRuntime()) {
      mockConfig.token = "";
      return "";
    }
    return invoke<string>("reset_extension_token");
  },

  async onQueueUpdated(cb: (jobs: QueueJob[]) => void): Promise<UnlistenFn> {
    if (!isTauriRuntime()) {
      mockQueueListeners.add(cb);
      return () => mockQueueListeners.delete(cb);
    }
    return listen<QueueJob[]>("queue-updated", (e) => cb(e.payload));
  },

  async onEngineInstallProgress(
    cb: (prog: EngineInstallProgress) => void,
  ): Promise<UnlistenFn> {
    if (!isTauriRuntime()) {
      mockEngineListeners.add(cb);
      return () => mockEngineListeners.delete(cb);
    }
    return listen<EngineInstallProgress>("engine-install-progress", (e) => cb(e.payload));
  },

  async onExtensionPaired(cb: () => void): Promise<UnlistenFn> {
    if (!isTauriRuntime()) return () => {};
    return listen("extension-paired", () => cb());
  },

  async onExtensionPickRequest(
    cb: (evt: ExtensionPickEvent) => void,
  ): Promise<UnlistenFn> {
    if (!isTauriRuntime()) return () => {};
    return listen<ExtensionPickEvent>("extension-pick-request", (e) => cb(e.payload));
  },

  async onEnginesAutoUpdated(cb: (names: string[]) => void): Promise<UnlistenFn> {
    if (!isTauriRuntime()) return () => {};
    return listen<string[]>("engines-auto-updated", (e) => cb(e.payload));
  },
};
