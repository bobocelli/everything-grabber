export type LanguagePref = "auto" | "it" | "en";
export type ResolvedLang = "it" | "en";
export type ThemePref = "auto" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";
export type ViewId = "home" | "queue" | "profile" | "settings";

export interface AppInfo {
  version: string;
  os: string;
  arch: string;
  appDataDir: string;
  binDir: string;
}

export interface AppConfig {
  download_dir: string;
  format: string;
  playlist: boolean;
  cookies: string;
  token: string;
  tray: boolean;
  autostart: boolean;
  turbo: boolean;
  parallel: number;
  clean_on_stop: boolean;
  pick_files: boolean;
  yt_client: string;
  auto_update: boolean;
  last_update_check: number;
  language: LanguagePref;
  theme: ThemePref;
  type_subfolders: boolean;
  engine_paths: Record<string, string>;
  [key: string]: unknown;
}

export interface EngineUpdateResult {
  status: EngineStatus;
  updated: boolean;
}

export interface EngineStatus {
  id: string;
  name: string;
  description: string;
  required: boolean;
  available: boolean;
  source: "custom" | "managed" | "system" | "missing" | string;
  path: string | null;
  version: string | null;
  installing: boolean;
  canAutoInstall: boolean;
  canUninstall: boolean;
}

export interface EngineInstallProgress {
  engineId: string;
  stage:
    | "starting"
    | "downloading"
    | "extracting"
    | "verifying"
    | "done"
    | "error"
    | "cancelled"
    | string;
  percent: number | null;
  message: string;
}

export type RouteKind =
  | "bunkr_album"
  | "bunkr_file"
  | "mega_folder"
  | "mega_file"
  | "youtube_post"
  | "bundle"
  | "direct_image"
  | "direct_file"
  | "gallery"
  | "video"
  | "fallback";

export type MediaKind = "video" | "audio" | "image" | "gif" | "file" | "other";

export type JobState = "queued" | "running" | "done" | "error" | "cancelled";

export interface ProbeItem {
  id: string;
  title: string;
  url: string;
  thumb: string | null;
  ext: string;
  kind: MediaKind;
  sizeBytes: number | null;
  durationSecs: number | null;
  width: number | null;
  height: number | null;
  source: string;
  subpath: string | null;
  meta: Record<string, string>;
}

export interface ProbeResult {
  url: string;
  route: RouteKind;
  title: string;
  author: string | null;
  thumb: string | null;
  isCollection: boolean;
  items: ProbeItem[];
}

export interface JobExtras {
  cookies?: unknown[];
  userAgent?: string | null;
  referer?: string | null;
  title?: string | null;
  kind?: string | null;
  items?: string[] | null;
  thumb?: string | null;
  selectedItems?: ProbeItem[] | null;
}

export interface QueueJob {
  id: number;
  url: string;
  format: string;
  playlist: boolean;
  route: RouteKind;
  host: string;
  title: string;
  thumb: string | null;
  state: JobState;
  percent: number;
  downloadedBytes: number;
  totalBytes: number | null;
  speedBps: number | null;
  etaSecs: number | null;
  currentFile: string | null;
  completedFiles: number;
  totalFiles: number;
  status: string;
  error: string | null;
  destination: string | null;
  filesSaved: string[];
  logs: string[];
  createdAt: string;
  finishedAt: string | null;
  userAgent?: string | null;
  referer?: string | null;
  kind?: string | null;
  bundleItems?: string[] | null;
  selectedItems?: ProbeItem[] | null;
}

export interface DayStats {
  video: number;
  gif: number;
  picture: number;
  audio: number;
  other: number;
  bytes: number;
}

export interface TotalsView extends DayStats {
  files: number;
}

export interface WeekDayView {
  date: string;
  label: string;
  files: number;
}

export interface HostCountView {
  host: string;
  files: number;
}

export interface GemView {
  id: string;
  name: string;
  palette: string;
  owned: boolean;
  how: string;
}

export interface StatsSnapshot {
  totals: TotalsView;
  today: DayStats;
  streak: number;
  week: WeekDayView[];
  topHosts: HostCountView[];
  gems: GemView[];
  albums: number;
  night: boolean;
  first: string;
  bestDayFiles: number;
  bestDayBytes: number;
}

export interface ApiStatus {
  port: number;
  pairingLeft: number;
  tokenConfigured: boolean;
}

export interface CleanupReport {
  removedFiles: number;
  freedBytes: number;
}

export interface ExtensionPickEvent {
  url: string;
  format: string;
  playlist: boolean;
  extras: JobExtras;
}
