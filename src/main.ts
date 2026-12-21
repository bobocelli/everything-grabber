import "./styles.css";
import { api, isTauriRuntime } from "./api/client";
import { formatBytes, getMessages, resolveLanguage, type Messages } from "./i18n";
import type {
  ApiStatus,
  AppConfig,
  AppInfo,
  EngineInstallProgress,
  EngineStatus,
  JobExtras,
  QueueJob,
  StatsSnapshot,
  ThemePref,
  ViewId,
} from "./types";
import { icons } from "./ui/icons";
import { humanizeError } from "./ui/errors";
import { hideTooltip, initTooltips } from "./ui/tooltip";
import {
  applyTheme,
  defaultFormatForMode,
  escapeHtml,
  extractUrls,
  type FormatMode,
} from "./ui/utils";
import {
  createInitialChangelogState,
  renderChangelogDialogContent,
  type ChangelogModalState,
  type ChangelogTab,
} from "./views/changelog";
import {
  createInitialGuideState,
  renderGuideDialogContent,
  type GuideModalState,
  type GuideTab,
} from "./views/guide";
import { RELEASES, getPreviousVersion } from "./data/changelog";
import {
  renderHomeLiveRegion,
  renderHomeRouteHints,
  renderHomeView,
} from "./views/home";
import {
  createInitialPickerState,
  filterPickerItems,
  renderPickerDialogContent,
  type PickerFilter,
  type PickerSort,
  type PickerState,
  type PickerViewMode,
} from "./views/picker";
import { renderProfileView } from "./views/profile";
import { renderQueueList, renderQueueView, type QueueFilter } from "./views/queue";
import { renderSettingsView } from "./views/settings";

interface ToastItem {
  id: number;
  text: string;
  kind: "info" | "ok" | "error";
}

interface AppState {
  ready: boolean;
  view: ViewId;
  sidebarOpen: boolean;
  info: AppInfo;
  config: AppConfig;
  formats: string[];
  engines: EngineStatus[];
  engineProgress: Map<string, EngineInstallProgress>;
  enginesUpToDate: Set<string>;
  jobs: QueueJob[];
  stats: StatsSnapshot;
  apiStatus: ApiStatus;
  urlText: string;
  clipboardSuggestion: string | null;
  dismissedClipboard: string | null;
  queueFilter: QueueFilter;
  queueSearch: string;
  queueHostFilter: string;
  expandedLogIds: Set<number>;
  installingMissing: boolean;
  cleaningLeftovers: boolean;
  updaterConfigured: boolean;
  checkingUpdate: boolean;
  availableUpdate: { version: string; downloadAndInstall: () => Promise<void> } | null;
  installingUpdate: boolean;
  picker: PickerState;
  changelog: ChangelogModalState;
  guide: GuideModalState;
  toasts: ToastItem[];
}

let nextToastId = 1;
let pairingInterval: number | null = null;

const state: AppState = {
  ready: false,
  view: "home",
  sidebarOpen: false,
  info: { version: "5.0.0", os: "", arch: "", appDataDir: "", binDir: "" },
  config: {
    download_dir: "",
    format: "Video · Best quality (MP4)",
    playlist: false,
    cookies: "None",
    token: "",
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
  },
  formats: [],
  engines: [],
  engineProgress: new Map(),
  enginesUpToDate: new Set(),
  jobs: [],
  stats: {
    totals: { video: 0, gif: 0, picture: 0, audio: 0, other: 0, bytes: 0, files: 0 },
    today: { video: 0, gif: 0, picture: 0, audio: 0, other: 0, bytes: 0 },
    streak: 0,
    week: [],
    topHosts: [],
    gems: [],
    albums: 0,
    night: false,
    first: "",
    bestDayFiles: 0,
    bestDayBytes: 0,
  },
  apiStatus: { port: 8787, pairingLeft: 0, tokenConfigured: false },
  urlText: "",
  clipboardSuggestion: null,
  dismissedClipboard: null,
  queueFilter: "all",
  queueSearch: "",
  queueHostFilter: "",
  expandedLogIds: new Set(),
  installingMissing: false,
  cleaningLeftovers: false,
  updaterConfigured: false,
  checkingUpdate: false,
  availableUpdate: null,
  installingUpdate: false,
  picker: createInitialPickerState("Video · Best quality (MP4)"),
  changelog: createInitialChangelogState("5.1.3"),
  guide: createInitialGuideState(),
  toasts: [],
};

function currentMessages(): Messages {
  const resolved = resolveLanguage(state.config.language);
  document.documentElement.lang = resolved;
  return getMessages(resolved);
}

function pushToast(text: string, kind: "info" | "ok" | "error" = "info"): void {
  const id = nextToastId++;
  state.toasts.push({ id, text, kind });
  renderToasts();
  window.setTimeout(() => {
    state.toasts = state.toasts.filter((t) => t.id !== id);
    renderToasts();
  }, 3400);
}

function renderToasts(): void {
  const stack = document.getElementById("toast-stack");
  if (!stack) return;
  stack.innerHTML = state.toasts
    .map(
      (toast) => `
      <div class="toast ${toast.kind}" role="status">
        ${toast.kind === "error" ? icons.alert(15) : toast.kind === "ok" ? icons.check(15) : icons.sparkles(15)}
        <span>${escapeHtml(toast.text)}</span>
      </div>`,
    )
    .join("");
}

async function persistConfig(patch: Partial<AppConfig>, silent = false): Promise<void> {
  const next = { ...state.config, ...patch };
  state.config = next;
  if (patch.theme) {
    applyTheme(patch.theme);
  }
  try {
    state.config = await api.saveConfig(next);
    if (!silent) {
      pushToast(currentMessages().settings.savedToast, "ok");
    }
  } catch (err) {
    const t = currentMessages();
    pushToast(`${t.common.errorPrefix} ${humanizeError(err, t.lang)}`, "error");
  }
  renderApp();
}

function activeJobCount(): number {
  return state.jobs.filter((j) => j.state === "running" || j.state === "queued").length;
}

function headerMeta(t: Messages): { title: string; subtitle: string } {
  switch (state.view) {
    case "home":
      return { title: t.home.title, subtitle: t.home.subtitle };
    case "queue":
      return { title: t.queue.title, subtitle: t.queue.subtitle };
    case "profile":
      return { title: t.profile.title, subtitle: t.profile.subtitle };
    case "settings":
      return { title: t.settings.title, subtitle: t.settings.subtitle };
  }
}

let shellMounted = false;
let lastWindowTitle = "OmniGrab";
let queueRenderTimer: number | null = null;

function updateWindowTitle(): void {
  const active = state.jobs.filter((j) => j.state === "running" || j.state === "queued");
  let nextTitle = "OmniGrab";
  if (active.length > 0) {
    const running = active.find((j) => j.state === "running" && j.percent > 0);
    if (running) {
      const pct = Math.round(running.percent);
      nextTitle = active.length > 1 ? `${active.length} · ${pct}% · OmniGrab` : `${pct}% · OmniGrab`;
    } else {
      nextTitle = `${active.length} · OmniGrab`;
    }
  }
  if (nextTitle !== lastWindowTitle) {
    lastWindowTitle = nextTitle;
    void api.setWindowTitle(nextTitle);
  }
}

async function navigateTo(target: ViewId): Promise<void> {
  hideTooltip(true);
  state.view = target;
  state.sidebarOpen = false;
  renderApp();
  if (target === "profile") {
    state.stats = await api.getStats().catch(() => state.stats);
    if (state.view === "profile") renderApp();
  } else if (target === "settings") {
    const [eng, st] = await Promise.all([
      api.listEngines(false, false).catch(() => state.engines),
      api.getApiStatus().catch(() => state.apiStatus),
    ]);
    state.engines = eng;
    state.apiStatus = st;
    if (state.view === "settings") renderApp();
  }
}

function ensureShell(): boolean {
  const root = document.getElementById("app");
  if (!root) return false;
  if (shellMounted && document.getElementById("pane-scroll")) return true;

  const isPreview = !isTauriRuntime();
  root.innerHTML = `
    <div class="app-backdrop">
      <div class="glass-window">
        <div class="sidebar-scrim" id="sidebar-scrim"></div>

        <aside class="arc-sidebar" id="arc-sidebar" aria-label="Sidebar">
          <div class="brand-lockup">
            <div class="brand-tile">${icons.brand(20)}</div>
            <div class="brand-text">
              <span class="brand-title">OmniGrab</span>
              <button type="button" class="brand-ver brand-ver-btn" id="brand-ver">v${escapeHtml(state.info.version)}</button>
            </div>
          </div>

          <nav class="sidebar-nav" aria-label="Main navigation">
            <button type="button" class="nav-item" data-shell-nav="home">
              ${icons.download(16)}
              <span data-nav-label="home"></span>
            </button>
            <button type="button" class="nav-item" data-shell-nav="queue">
              ${icons.queue(16)}
              <span data-nav-label="queue"></span>
              <span id="nav-queue-badge"></span>
            </button>
            <button type="button" class="nav-item" data-shell-nav="profile">
              ${icons.profile(16)}
              <span data-nav-label="profile"></span>
            </button>
            <button type="button" class="nav-item" data-shell-nav="settings">
              ${icons.settings(16)}
              <span data-nav-label="settings"></span>
            </button>
          </nav>

          <div class="sidebar-spacer"></div>

          <footer class="sidebar-footer">
            ${isPreview ? `<div class="preview-notice" id="sidebar-preview-badge" data-sample="true"></div>` : ""}
            <button type="button" class="btn-glass-action" id="btn-sidebar-guide">
              ${icons.help(15)}
              <span id="sidebar-guide-label"></span>
            </button>
            <button type="button" class="btn-glass-action" id="btn-sidebar-downloads">
              ${icons.folder(15)}
              <span id="sidebar-downloads-label"></span>
            </button>
            <div class="status-chip" id="sidebar-ext-chip">
              <span class="status-dot" id="sidebar-ext-dot"></span>
              <span id="sidebar-ext-label"></span>
            </div>
          </footer>
        </aside>

        <main class="fluent-pane">
          <header class="pane-header">
            <div class="pane-header-left">
              <button type="button" class="btn-icon mobile-menu-btn" id="btn-mobile-menu">
                ${icons.menu(16)}
              </button>
              <div style="min-width:0;">
                <h1 class="pane-title" id="pane-title"></h1>
                <p class="pane-subtitle" id="pane-subtitle"></p>
              </div>
            </div>
            <div class="pane-header-actions">
              <button type="button" class="lang-switch-pill" id="btn-header-lang" aria-label="Switch language">
                <span class="lang-opt" data-lang-opt="it">IT</span>
                <span class="lang-sep">/</span>
                <span class="lang-opt" data-lang-opt="en">EN</span>
              </button>
            </div>
          </header>

          <div class="pane-scroll" id="pane-scroll"></div>
        </main>
      </div>
    </div>

    <dialog id="picker-dialog" class="picker-dialog" closedby="any" aria-labelledby="picker-dialog-title"></dialog>
    <dialog id="changelog-dialog" class="picker-dialog changelog-dialog" closedby="any" aria-labelledby="changelog-dialog-title"></dialog>
    <dialog id="guide-dialog" class="picker-dialog guide-dialog" closedby="any" aria-labelledby="guide-dialog-title"></dialog>
    <div class="toast-stack" id="toast-stack" aria-live="polite"></div>
  `;

  document.querySelectorAll<HTMLButtonElement>("[data-shell-nav]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.shellNav as ViewId;
      void navigateTo(target);
    });
  });

  document.getElementById("btn-mobile-menu")?.addEventListener("click", () => {
    state.sidebarOpen = !state.sidebarOpen;
    syncShellChrome();
  });

  document.getElementById("btn-header-lang")?.addEventListener("click", () => {
    const cur = resolveLanguage(state.config.language);
    const next = cur === "it" ? "en" : "it";
    void persistConfig({ language: next }, true);
  });

  document.getElementById("sidebar-scrim")?.addEventListener("click", () => {
    state.sidebarOpen = false;
    syncShellChrome();
  });

  document.getElementById("btn-sidebar-guide")?.addEventListener("click", () => {
    openGuide("start");
  });

  document.getElementById("btn-sidebar-downloads")?.addEventListener("click", () => {
    void api.openFolder(state.config.download_dir);
  });

  document.getElementById("brand-ver")?.addEventListener("click", () => {
    openChangelog("history");
  });

  shellMounted = true;
  return true;
}

function syncShellChrome(): void {
  const t = currentMessages();
  const hdr = headerMeta(t);
  const activeCount = activeJobCount();
  const extOnline = state.apiStatus.port > 0;

  const verEl = document.getElementById("brand-ver");
  if (verEl) {
    verEl.textContent = `v${state.info.version}`;
    verEl.dataset.tip = t.changelog.openTooltip;
    verEl.dataset.tipPos = "right";
    verEl.removeAttribute("title");
  }

  const scrim = document.getElementById("sidebar-scrim");
  const sidebar = document.getElementById("arc-sidebar");
  scrim?.classList.toggle("open", state.sidebarOpen);
  sidebar?.classList.toggle("open", state.sidebarOpen);

  const labels: Record<ViewId, string> = {
    home: t.nav.home,
    queue: t.nav.queue,
    profile: t.nav.profile,
    settings: t.nav.settings,
  };
  const navTips: Record<ViewId, string> = {
    home: t.tips.navHome,
    queue: t.tips.navQueue,
    profile: t.tips.navProfile,
    settings: t.tips.navSettings,
  };
  document.querySelectorAll<HTMLButtonElement>("[data-shell-nav]").forEach((btn) => {
    const id = btn.dataset.shellNav as ViewId;
    const isAct = state.view === id;
    btn.classList.toggle("active", isAct);
    btn.setAttribute("aria-current", isAct ? "page" : "false");
    btn.dataset.tip = navTips[id];
    btn.dataset.tipPos = "right";
    const lbl = btn.querySelector<HTMLElement>("[data-nav-label]");
    if (lbl) lbl.textContent = labels[id];
  });

  const badgeSlot = document.getElementById("nav-queue-badge");
  if (badgeSlot) {
    if (activeCount > 0) {
      badgeSlot.className = "nav-badge live";
      badgeSlot.textContent = String(activeCount);
    } else if (state.jobs.length > 0) {
      badgeSlot.className = "nav-badge";
      badgeSlot.textContent = String(state.jobs.length);
    } else {
      badgeSlot.className = "";
      badgeSlot.textContent = "";
    }
  }

  const previewBadge = document.getElementById("sidebar-preview-badge");
  if (previewBadge) previewBadge.textContent = t.nav.previewBadge;

  const guideBtn = document.getElementById("btn-sidebar-guide");
  if (guideBtn) {
    guideBtn.dataset.tip = t.tips.sidebarGuide;
    guideBtn.dataset.tipPos = "right";
  }
  const guideLabel = document.getElementById("sidebar-guide-label");
  if (guideLabel) guideLabel.textContent = t.nav.openGuide;

  const dlBtn = document.getElementById("btn-sidebar-downloads");
  if (dlBtn) {
    dlBtn.dataset.tip = t.tips.sidebarDownloads;
    dlBtn.dataset.tipPos = "right";
  }
  const dlLabel = document.getElementById("sidebar-downloads-label");
  if (dlLabel) dlLabel.textContent = t.nav.openDownloads;

  const extChip = document.getElementById("sidebar-ext-chip");
  const extDot = document.getElementById("sidebar-ext-dot");
  const extLabel = document.getElementById("sidebar-ext-label");
  if (extChip) {
    extChip.removeAttribute("title");
    extChip.dataset.tip = extOnline
      ? t.tips.sidebarExtOnline(state.apiStatus.port || 8787)
      : t.tips.sidebarExtOffline;
    extChip.dataset.tipPos = "right";
  }
  if (extDot) extDot.className = `status-dot ${extOnline ? "ok" : "warn"}`;
  if (extLabel) extLabel.textContent = extOnline ? t.nav.extensionReady : t.nav.extensionOffline;

  const menuBtn = document.getElementById("btn-mobile-menu");
  if (menuBtn) menuBtn.setAttribute("aria-label", t.nav.sidebarToggle);

  const langBtn = document.getElementById("btn-header-lang");
  if (langBtn) {
    langBtn.dataset.tip = t.nav.langSwitchTip;
    langBtn.dataset.tipPos = "bottom";
    langBtn.querySelectorAll<HTMLElement>("[data-lang-opt]").forEach((el) => {
      el.classList.toggle("active", el.dataset.langOpt === t.lang);
    });
  }

  const titleEl = document.getElementById("pane-title");
  const subEl = document.getElementById("pane-subtitle");
  if (titleEl) titleEl.textContent = hdr.title;
  if (subEl) subEl.textContent = hdr.subtitle;

  updateWindowTitle();
}

function patchHomeLiveRegion(): void {
  const region = document.getElementById("home-live-region");
  if (!region) {
    renderApp();
    return;
  }
  const t = currentMessages();
  region.innerHTML = renderHomeLiveRegion(
    {
      urlText: state.urlText,
      clipboardSuggestion: state.clipboardSuggestion,
      config: state.config,
      formats: state.formats,
      engines: state.engines,
      jobs: state.jobs,
      expandedLogIds: state.expandedLogIds,
      installingMissing: state.installingMissing,
    },
    t,
  );
  bindJobCardAndNavActions(region);
  syncShellChrome();
}

function patchQueueListRegion(): void {
  const region = document.getElementById("queue-list-region");
  if (!region) {
    renderApp();
    return;
  }
  const t = currentMessages();
  region.innerHTML = renderQueueList(
    {
      jobs: state.jobs,
      filter: state.queueFilter,
      search: state.queueSearch,
      hostFilter: state.queueHostFilter,
      expandedLogIds: state.expandedLogIds,
    },
    t,
  );
  bindJobCardAndNavActions(region);
  syncShellChrome();
}

function scheduleQueueRender(): void {
  syncShellChrome();
  const activeCount = activeJobCount();
  const flush = () => {
    queueRenderTimer = null;
    if (state.view === "home") {
      patchHomeLiveRegion();
    } else if (state.view === "queue") {
      patchQueueListRegion();
    }
  };
  if (activeCount === 0) {
    if (queueRenderTimer !== null) {
      window.clearTimeout(queueRenderTimer);
      queueRenderTimer = null;
    }
    flush();
    return;
  }
  if (queueRenderTimer === null) {
    queueRenderTimer = window.setTimeout(flush, 150);
  }
}

function renderApp(): void {
  if (!ensureShell()) return;

  const paneScroll = document.getElementById("pane-scroll");
  if (!paneScroll) return;

  const activeEl = document.activeElement as HTMLElement | null;
  const activeId = activeEl?.id ?? null;
  const selStart =
    activeEl instanceof HTMLTextAreaElement || activeEl instanceof HTMLInputElement
      ? activeEl.selectionStart
      : null;
  const selEnd =
    activeEl instanceof HTMLTextAreaElement || activeEl instanceof HTMLInputElement
      ? activeEl.selectionEnd
      : null;
  const prevScrollTop = paneScroll.scrollTop;

  const t = currentMessages();
  const isPreview = !isTauriRuntime();

  let viewHtml = "";
  if (state.view === "home") {
    viewHtml = renderHomeView(
      {
        urlText: state.urlText,
        clipboardSuggestion: state.clipboardSuggestion,
        config: state.config,
        formats: state.formats,
        engines: state.engines,
        jobs: state.jobs,
        expandedLogIds: state.expandedLogIds,
        installingMissing: state.installingMissing,
      },
      t,
    );
  } else if (state.view === "queue") {
    viewHtml = renderQueueView(
      {
        jobs: state.jobs,
        filter: state.queueFilter,
        search: state.queueSearch,
        hostFilter: state.queueHostFilter,
        expandedLogIds: state.expandedLogIds,
      },
      t,
    );
  } else if (state.view === "profile") {
    viewHtml = renderProfileView(state.stats, t, isPreview);
  } else {
    viewHtml = renderSettingsView(
      {
        info: state.info,
        config: state.config,
        formats: state.formats,
        engines: state.engines,
        engineProgress: state.engineProgress,
        enginesUpToDate: state.enginesUpToDate,
        apiStatus: state.apiStatus,
        cleaningLeftovers: state.cleaningLeftovers,
        updaterConfigured: state.updaterConfigured,
        checkingUpdate: state.checkingUpdate,
        availableUpdateVersion: state.availableUpdate?.version ?? null,
        installingUpdate: state.installingUpdate,
      },
      t,
    );
  }

  syncShellChrome();
  paneScroll.innerHTML = viewHtml;
  renderToasts();
  bindEvents();
  syncPickerDialog();
  syncChangelogDialog();
  syncGuideDialog();

  paneScroll.scrollTop = prevScrollTop;

  if (activeId) {
    const restored = document.getElementById(activeId);
    if (restored) {
      restored.focus({ preventScroll: true });
      if (
        (restored instanceof HTMLTextAreaElement || restored instanceof HTMLInputElement) &&
        selStart !== null &&
        selEnd !== null
      ) {
        try {
          restored.setSelectionRange(selStart, selEnd);
        } catch {
          // ignore for non-text inputs
        }
      }
    }
  }
}

function syncPickerDialog(): void {
  const dlg = document.getElementById("picker-dialog") as HTMLDialogElement | null;
  if (!dlg) return;

  if (!state.picker.open) {
    if (dlg.open) dlg.close();
    return;
  }

  dlg.innerHTML = renderPickerDialogContent(state.picker, state.formats, currentMessages());
  if (!dlg.open) {
    dlg.showModal();
  }
  bindPickerEvents(dlg);
}

async function openPickerForUrl(
  url: string,
  format: string,
  playlist: boolean,
  extras?: JobExtras,
): Promise<void> {
  state.picker = {
    ...createInitialPickerState(format),
    open: true,
    loading: true,
    url,
    format,
    playlist,
    extras,
  };
  syncPickerDialog();

  try {
    const result = await api.probeUrl(url, playlist, extras);
    const items = result.items ?? [];
    const imageCount = items.filter((i) => i.kind === "image" || i.kind === "gif").length;
    const defaultView: PickerViewMode =
      imageCount >= items.length / 2 ? "grid" : "list";
    const hasOnlyImages =
      items.length > 0 && items.every((i) => i.kind === "image" || i.kind === "gif");
    state.picker = {
      ...state.picker,
      loading: false,
      result,
      error: null,
      format: hasOnlyImages ? "Images · Original" : state.picker.format,
      viewMode: defaultView,
      selectedIds: new Set(items.map((i) => i.id)),
    };
  } catch (err) {
    state.picker = {
      ...state.picker,
      loading: false,
      result: null,
      error: humanizeError(err, currentMessages().lang),
    };
  }
  syncPickerDialog();
}

function closePicker(): void {
  state.picker.open = false;
  const dlg = document.getElementById("picker-dialog") as HTMLDialogElement | null;
  if (dlg && dlg.open) {
    dlg.close();
  }
}

function openChangelog(tab: ChangelogTab = "history", fromVersion?: string, toVersion?: string): void {
  const knownCurrent = RELEASES.some((r) => r.version === state.info.version)
    ? state.info.version
    : (RELEASES[0]?.version ?? state.info.version);
  const nextTo = toVersion ?? state.changelog.toVersion ?? knownCurrent;
  const nextFrom = fromVersion ?? state.changelog.fromVersion ?? getPreviousVersion(nextTo);
  state.changelog = {
    open: true,
    tab,
    fromVersion: nextFrom,
    toVersion: nextTo,
  };
  syncChangelogDialog();
}

function closeChangelog(): void {
  state.changelog.open = false;
  const dlg = document.getElementById("changelog-dialog") as HTMLDialogElement | null;
  if (dlg && dlg.open) {
    dlg.close();
  }
}

function openGuide(tab: GuideTab = "start"): void {
  hideTooltip(true);
  state.guide = { open: true, tab };
  syncGuideDialog();
}

function closeGuide(): void {
  state.guide.open = false;
  const dlg = document.getElementById("guide-dialog") as HTMLDialogElement | null;
  if (dlg && dlg.open) {
    dlg.close();
  }
}

function syncGuideDialog(): void {
  const dlg = document.getElementById("guide-dialog") as HTMLDialogElement | null;
  if (!dlg) return;
  if (!state.guide.open) {
    if (dlg.open) dlg.close();
    return;
  }
  const isMac =
    state.info.os.toLowerCase().includes("mac") ||
    navigator.platform.toLowerCase().includes("mac");
  dlg.innerHTML = renderGuideDialogContent(state.guide, currentMessages(), isMac);
  if (!dlg.open) {
    dlg.showModal();
  }
  bindGuideEvents(dlg);
}

function bindGuideEvents(dlg: HTMLDialogElement): void {
  dlg.oncancel = () => {
    state.guide.open = false;
  };
  dlg.onclose = () => {
    state.guide.open = false;
  };
  dlg.onclick = (e) => {
    if (e.target === dlg) closeGuide();
  };

  dlg.querySelector("#guide-close-btn")?.addEventListener("click", closeGuide);
  dlg.querySelector("#guide-done-btn")?.addEventListener("click", closeGuide);

  dlg.querySelectorAll<HTMLButtonElement>("[data-guide-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tab = btn.dataset.guideTab as GuideTab;
      if (tab) {
        state.guide.tab = tab;
        syncGuideDialog();
      }
    });
  });

  dlg.querySelectorAll<HTMLButtonElement>("[data-guide-open-url]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const url = btn.dataset.guideOpenUrl;
      if (url) void api.openExternalUrl(url);
    });
  });

  dlg.querySelectorAll<HTMLButtonElement>("[data-guide-copy]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const val = btn.dataset.guideCopy;
      if (!val || !navigator.clipboard?.writeText) return;
      try {
        await navigator.clipboard.writeText(val);
        pushToast(currentMessages().guide.copiedToast(val), "ok");
      } catch {
        // ignore
      }
    });
  });

  dlg.querySelectorAll<HTMLButtonElement>("[data-guide-goto]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const target = btn.dataset.guideGoto;
      closeGuide();
      if (target === "settings" || target === "settings-ext") {
        await navigateTo("settings");
        window.setTimeout(() => {
          const el =
            target === "settings-ext"
              ? document.getElementById("set-pair-ext")
              : document.getElementById("set-update-all-engines");
          el?.scrollIntoView({ behavior: "smooth", block: "center" });
        }, 80);
      }
    });
  });
}

async function runInstallAvailableUpdate(): Promise<void> {
  if (!state.availableUpdate) return;
  const t = currentMessages();
  state.installingUpdate = true;
  renderApp();
  try {
    await state.availableUpdate.downloadAndInstall();
  } catch (err) {
    state.installingUpdate = false;
    pushToast(`${t.common.errorPrefix} ${humanizeError(err, t.lang)}`, "error");
    renderApp();
  }
}

function syncChangelogDialog(): void {
  const dlg = document.getElementById("changelog-dialog") as HTMLDialogElement | null;
  if (!dlg) return;

  if (!state.changelog.open) {
    if (dlg.open) dlg.close();
    return;
  }

  dlg.innerHTML = renderChangelogDialogContent(
    state.changelog,
    state.info.version,
    state.availableUpdate?.version ?? null,
    state.installingUpdate,
    currentMessages(),
  );
  if (!dlg.open) {
    dlg.showModal();
  }
  bindChangelogEvents(dlg);
}

function bindChangelogEvents(dlg: HTMLDialogElement): void {
  dlg.onclose = () => {
    state.changelog.open = false;
    dlg.returnValue = "";
  };

  if (!("closedBy" in HTMLDialogElement.prototype)) {
    let pressedOutside = false;
    const isOutside = (e: PointerEvent) => {
      const r = dlg.getBoundingClientRect();
      return (
        e.clientX < r.left ||
        e.clientX > r.right ||
        e.clientY < r.top ||
        e.clientY > r.bottom
      );
    };
    dlg.onpointerdown = (e) => {
      pressedOutside = isOutside(e);
    };
    dlg.onpointerup = (e) => {
      if (pressedOutside && isOutside(e)) closeChangelog();
      pressedOutside = false;
    };
  }

  dlg.querySelector("#cl-close-btn")?.addEventListener("click", closeChangelog);
  dlg.querySelector("#cl-done-btn")?.addEventListener("click", closeChangelog);

  dlg.querySelectorAll<HTMLButtonElement>("[data-cl-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tab = btn.dataset.clTab as ChangelogTab;
      if (tab && tab !== state.changelog.tab) {
        state.changelog.tab = tab;
        syncChangelogDialog();
      }
    });
  });

  dlg.querySelector("#cl-jump-latest-diff")?.addEventListener("click", () => {
    if (RELEASES.length >= 2) {
      state.changelog.fromVersion = RELEASES[1].version;
      state.changelog.toVersion = RELEASES[0].version;
      state.changelog.tab = "diff";
      syncChangelogDialog();
    }
  });

  dlg.querySelectorAll<HTMLButtonElement>("[data-cl-compare-from]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const from = btn.dataset.clCompareFrom;
      const to = btn.dataset.clCompareTo;
      if (from && to) {
        state.changelog.fromVersion = from;
        state.changelog.toVersion = to;
        state.changelog.tab = "diff";
        syncChangelogDialog();
      }
    });
  });

  dlg.querySelector<HTMLSelectElement>("#cl-from-select")?.addEventListener("change", (e) => {
    state.changelog.fromVersion = (e.currentTarget as HTMLSelectElement).value;
    syncChangelogDialog();
  });

  dlg.querySelector<HTMLSelectElement>("#cl-to-select")?.addEventListener("change", (e) => {
    state.changelog.toVersion = (e.currentTarget as HTMLSelectElement).value;
    syncChangelogDialog();
  });

  dlg.querySelector("#cl-install-update-btn")?.addEventListener("click", () => {
    void runInstallAvailableUpdate();
  });
}

function bindPickerEvents(dlg: HTMLDialogElement): void {
  dlg.onclose = () => {
    state.picker.open = false;
    dlg.returnValue = "";
  };

  // Fallback light-dismiss for engines without closedBy support
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    let pressedOutside = false;
    const isOutside = (e: PointerEvent) => {
      const r = dlg.getBoundingClientRect();
      return (
        e.clientX < r.left ||
        e.clientX > r.right ||
        e.clientY < r.top ||
        e.clientY > r.bottom
      );
    };
    dlg.onpointerdown = (e) => {
      pressedOutside = isOutside(e);
    };
    dlg.onpointerup = (e) => {
      if (pressedOutside && isOutside(e)) closePicker();
    };
  }

  dlg.querySelector("#picker-close-btn")?.addEventListener("click", closePicker);
  dlg.querySelector("#picker-cancel-btn")?.addEventListener("click", closePicker);
  dlg.querySelector("#picker-retry-btn")?.addEventListener("click", () => {
    void openPickerForUrl(
      state.picker.url,
      state.picker.format,
      state.picker.playlist,
      state.picker.extras,
    );
  });

  dlg.querySelectorAll<HTMLButtonElement>("[data-picker-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.picker.filter = btn.dataset.pickerFilter as PickerFilter;
      syncPickerDialog();
    });
  });

  dlg.querySelectorAll<HTMLButtonElement>("[data-picker-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.picker.viewMode = btn.dataset.pickerView as PickerViewMode;
      syncPickerDialog();
    });
  });

  const searchInput = dlg.querySelector<HTMLInputElement>("#picker-search-input");
  searchInput?.addEventListener("input", () => {
    const pos = searchInput.selectionStart ?? searchInput.value.length;
    state.picker.search = searchInput.value;
    syncPickerDialog();
    const nextInput = dlg.querySelector<HTMLInputElement>("#picker-search-input");
    if (nextInput) {
      nextInput.focus();
      nextInput.setSelectionRange(pos, pos);
    }
  });

  dlg.querySelector<HTMLSelectElement>("#picker-sort-select")?.addEventListener("change", (e) => {
    state.picker.sort = (e.currentTarget as HTMLSelectElement).value as PickerSort;
    syncPickerDialog();
  });

  dlg.querySelector<HTMLSelectElement>("#picker-format-select")?.addEventListener("change", (e) => {
    state.picker.format = (e.currentTarget as HTMLSelectElement).value;
  });

  dlg.querySelector("#picker-select-visible")?.addEventListener("click", () => {
    for (const item of filterPickerItems(state.picker)) {
      state.picker.selectedIds.add(item.id);
    }
    syncPickerDialog();
  });

  dlg.querySelector("#picker-select-none")?.addEventListener("click", () => {
    state.picker.selectedIds.clear();
    syncPickerDialog();
  });

  dlg.querySelectorAll<HTMLButtonElement>("[data-picker-item]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.pickerItem;
      if (!id) return;
      if (state.picker.selectedIds.has(id)) {
        state.picker.selectedIds.delete(id);
      } else {
        state.picker.selectedIds.add(id);
      }
      syncPickerDialog();
    });
  });

  dlg.querySelector("#picker-confirm-btn")?.addEventListener("click", async () => {
    const items = (state.picker.result?.items ?? []).filter((i) =>
      state.picker.selectedIds.has(i.id),
    );
    if (items.length === 0) return;
    const extras: JobExtras = {
      ...(state.picker.extras ?? {}),
      title: state.picker.result?.title ?? state.picker.extras?.title,
      thumb: state.picker.result?.thumb ?? state.picker.extras?.thumb,
      selectedItems: items,
    };
    const url = state.picker.url;
    const format = state.picker.format;
    const playlist = state.picker.playlist;
    closePicker();
    try {
      await api.enqueueDownload(url, format, playlist, extras);
      state.urlText = "";
      pushToast(currentMessages().home.addedToQueue(1), "ok");
      state.jobs = await api.listQueue();
      renderApp();
    } catch (err) {
      pushToast(`${currentMessages().common.errorPrefix} ${String(err)}`, "error");
    }
  });
}

async function handleGrabNow(): Promise<void> {
  const t = currentMessages();
  const urls = extractUrls(state.urlText);
  if (urls.length === 0) {
    pushToast(t.home.invalidUrl, "error");
    return;
  }

  // Single URL + "Pick files first" enabled + likely multi or playlist -> open Picker
  if (urls.length === 1 && state.config.pick_files && state.config.playlist) {
    await openPickerForUrl(urls[0], state.config.format, state.config.playlist);
    return;
  }

  let added = 0;
  for (const url of urls) {
    try {
      await api.enqueueDownload(url, state.config.format, state.config.playlist);
      added += 1;
    } catch (err) {
      pushToast(`${t.common.errorPrefix} ${String(err)}`, "error");
    }
  }

  if (added > 0) {
    state.urlText = "";
    pushToast(t.home.addedToQueue(added), "ok");
    state.jobs = await api.listQueue();
    renderApp();
  }
}

async function checkClipboardForUrl(): Promise<void> {
  if (!navigator.clipboard?.readText) return;
  try {
    const text = (await navigator.clipboard.readText()).trim();
    const urls = extractUrls(text);
    if (
      urls.length > 0 &&
      urls[0] !== state.dismissedClipboard &&
      !state.urlText.includes(urls[0])
    ) {
      state.clipboardSuggestion = urls[0];
      if (state.view === "home") renderApp();
    }
  } catch {
    // Clipboard permission denied or unavailable — stay quiet
  }
}

function startPairingCountdown(): void {
  if (pairingInterval !== null) {
    window.clearInterval(pairingInterval);
  }
  pairingInterval = window.setInterval(async () => {
    try {
      state.apiStatus = await api.getApiStatus();
      if (state.apiStatus.pairingLeft <= 0 && pairingInterval !== null) {
        window.clearInterval(pairingInterval);
        pairingInterval = null;
      }
      if (state.view === "settings") renderApp();
    } catch {
      // ignore
    }
  }, 1000);
}

function bindJobCardAndNavActions(scope: ParentNode): void {
  const t = currentMessages();

  scope.querySelectorAll<HTMLButtonElement>("[data-nav]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.nav as ViewId;
      void navigateTo(target);
    });
  });

  scope.querySelectorAll<HTMLElement>("[data-dbl-open]").forEach((card) => {
    card.addEventListener("dblclick", (e) => {
      if ((e.target as HTMLElement).closest("button")) return;
      const path = card.dataset.dblOpen;
      if (path) void api.openFolder(path);
    });
  });

  scope.querySelectorAll<HTMLButtonElement>("[data-action]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const action = btn.dataset.action;
      const jobId = Number(btn.dataset.jobId);
      if (action === "cancel-job") {
        await api.cancelJob(jobId);
      } else if (action === "retry-job") {
        await api.retryJob(jobId);
      } else if (action === "remove-job") {
        await api.removeJob(jobId);
      } else if (action === "open-job-folder") {
        const path = btn.dataset.path;
        if (path) await api.openFolder(path);
      } else if (action === "toggle-logs") {
        if (state.expandedLogIds.has(jobId)) {
          state.expandedLogIds.delete(jobId);
        } else {
          state.expandedLogIds.add(jobId);
        }
        renderApp();
      } else if (action === "copy-logs") {
        const job = state.jobs.find((j) => j.id === jobId);
        if (job && navigator.clipboard?.writeText) {
          await navigator.clipboard.writeText(job.logs.join("\n"));
          pushToast(t.queue.logsCopied, "ok");
        }
      } else if (action === "copy-link") {
        const job = state.jobs.find((j) => j.id === jobId);
        if (job && navigator.clipboard?.writeText) {
          await navigator.clipboard.writeText(job.url);
          pushToast(t.queue.linkCopied, "ok");
        }
      } else if (action === "copy-error") {
        const job = state.jobs.find((j) => j.id === jobId);
        if (job?.error && navigator.clipboard?.writeText) {
          await navigator.clipboard.writeText(job.error);
          pushToast(t.queue.errorCopied, "ok");
        }
      }
    });
  });
}

function bindEvents(): void {
  const t = currentMessages();
  const pane = document.getElementById("pane-scroll");
  if (!pane) return;

  bindJobCardAndNavActions(pane);

  // Home view events — update route hints & CTA buttons in-place without re-rendering DOM while typing
  const urlInput = document.getElementById("url-input") as HTMLTextAreaElement | null;
  if (urlInput) {
    urlInput.addEventListener("input", () => {
      state.urlText = urlInput.value;
      const urls = extractUrls(state.urlText);
      const hintsEl = document.getElementById("home-route-hints");
      if (hintsEl) hintsEl.innerHTML = renderHomeRouteHints(state.urlText, t);
      const clearBtn = document.getElementById("btn-clear-url");
      if (clearBtn) clearBtn.style.display = state.urlText.trim() ? "" : "none";
      const pickBtn = document.getElementById("btn-pick-files") as HTMLButtonElement | null;
      if (pickBtn) pickBtn.disabled = urls.length !== 1;
      const grabBtn = document.getElementById("btn-grab-now") as HTMLButtonElement | null;
      if (grabBtn) grabBtn.disabled = urls.length === 0;
      const grabLbl = document.getElementById("btn-grab-label");
      if (grabLbl) grabLbl.textContent = urls.length > 1 ? t.home.grabCount(urls.length) : t.home.grabNow;
    });
    urlInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        void handleGrabNow();
      }
    });
  }

  const dropzone = document.getElementById("grab-dropzone");
  if (dropzone) {
    dropzone.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropzone.classList.add("drag-over");
    });
    dropzone.addEventListener("dragleave", () => {
      dropzone.classList.remove("drag-over");
    });
    dropzone.addEventListener("drop", async (e) => {
      e.preventDefault();
      dropzone.classList.remove("drag-over");
      const dt = e.dataTransfer;
      if (!dt) return;
      const text = dt.getData("text/uri-list") || dt.getData("text/plain");
      if (text) {
        state.urlText = state.urlText ? `${state.urlText.trim()}\n${text.trim()}` : text.trim();
        renderApp();
        return;
      }
      const file = dt.files?.[0];
      if (file && file.name.toLowerCase().endsWith(".txt")) {
        const content = await file.text();
        const urls = extractUrls(content);
        if (urls.length > 0) {
          state.urlText = urls.join("\n");
          renderApp();
        }
      }
    });
  }

  document.getElementById("btn-paste-url")?.addEventListener("click", async () => {
    try {
      const clip = (await navigator.clipboard.readText()).trim();
      if (clip) {
        state.urlText = state.urlText ? `${state.urlText.trim()}\n${clip}` : clip;
        state.clipboardSuggestion = null;
        renderApp();
      }
    } catch {
      urlInput?.focus();
    }
  });

  document.getElementById("btn-clear-url")?.addEventListener("click", () => {
    state.urlText = "";
    renderApp();
  });

  document.getElementById("btn-grab-clipboard")?.addEventListener("click", () => {
    if (state.clipboardSuggestion) {
      state.urlText = state.clipboardSuggestion;
      state.clipboardSuggestion = null;
      void handleGrabNow();
    }
  });

  document.getElementById("btn-use-clipboard")?.addEventListener("click", () => {
    if (state.clipboardSuggestion) {
      state.urlText = state.clipboardSuggestion;
      state.clipboardSuggestion = null;
      renderApp();
    }
  });

  document.getElementById("btn-dismiss-clipboard")?.addEventListener("click", () => {
    state.dismissedClipboard = state.clipboardSuggestion;
    state.clipboardSuggestion = null;
    renderApp();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.dataset.mode as FormatMode;
      const nextFmt = defaultFormatForMode(mode, state.formats);
      void persistConfig({ format: nextFmt }, true);
    });
  });

  document.getElementById("home-format-select")?.addEventListener("change", (e) => {
    const val = (e.currentTarget as HTMLSelectElement).value;
    void persistConfig({ format: val }, true);
  });

  document.getElementById("home-playlist-toggle")?.addEventListener("change", (e) => {
    void persistConfig({ playlist: (e.currentTarget as HTMLInputElement).checked }, true);
  });

  document.getElementById("home-pick-toggle")?.addEventListener("change", (e) => {
    void persistConfig({ pick_files: (e.currentTarget as HTMLInputElement).checked }, true);
  });

  document.getElementById("btn-change-dir")?.addEventListener("click", async () => {
    const picked = await api.pickDirectory(state.config.download_dir);
    if (picked) {
      await persistConfig({ download_dir: picked });
    }
  });

  document.getElementById("btn-pick-files")?.addEventListener("click", () => {
    const urls = extractUrls(state.urlText);
    if (urls.length === 1) {
      void openPickerForUrl(urls[0], state.config.format, state.config.playlist);
    }
  });

  document.getElementById("btn-grab-now")?.addEventListener("click", () => {
    void handleGrabNow();
  });

  document.getElementById("btn-install-missing")?.addEventListener("click", async () => {
    const missing = state.engines.filter((e) => e.required && !e.available);
    state.installingMissing = true;
    renderApp();
    for (const eng of missing) {
      try {
        await api.installEngine(eng.id);
        state.enginesUpToDate.add(eng.id);
      } catch (err) {
        pushToast(`${eng.name}: ${humanizeError(err, currentMessages().lang)}`, "error");
      }
    }
    state.engines = await api.listEngines();
    state.installingMissing = false;
    renderApp();
  });

  // Queue & JobCard actions
  document.querySelectorAll<HTMLButtonElement>("[data-queue-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.queueFilter = btn.dataset.queueFilter as QueueFilter;
      renderApp();
    });
  });

  const queueSearchInput = document.getElementById("queue-search-input") as HTMLInputElement | null;
  queueSearchInput?.addEventListener("input", () => {
    state.queueSearch = queueSearchInput.value;
    const clearBtn = document.getElementById("queue-search-clear");
    if (clearBtn) clearBtn.style.display = state.queueSearch ? "" : "none";
    patchQueueListRegion();
  });

  document.getElementById("queue-search-clear")?.addEventListener("click", () => {
    state.queueSearch = "";
    const input = document.getElementById("queue-search-input") as HTMLInputElement | null;
    if (input) {
      input.value = "";
      input.focus();
    }
    const clearBtn = document.getElementById("queue-search-clear");
    if (clearBtn) clearBtn.style.display = "none";
    patchQueueListRegion();
  });

  document.getElementById("queue-host-filter")?.addEventListener("change", (e) => {
    state.queueHostFilter = (e.currentTarget as HTMLSelectElement).value;
    patchQueueListRegion();
  });

  document.getElementById("btn-stop-all")?.addEventListener("click", async () => {
    await api.stopAllJobs();
    pushToast(t.queue.stoppedAll, "info");
  });

  document.getElementById("btn-clear-finished")?.addEventListener("click", async () => {
    const count = await api.clearFinishedJobs();
    if (count > 0) pushToast(t.queue.clearedCount(count), "ok");
  });

  // Settings events
  document.getElementById("set-browse-dir")?.addEventListener("click", async () => {
    const picked = await api.pickDirectory(state.config.download_dir);
    if (picked) await persistConfig({ download_dir: picked });
  });

  document.getElementById("set-open-dir")?.addEventListener("click", () => {
    void api.openFolder(state.config.download_dir);
  });

  document.getElementById("set-language")?.addEventListener("change", (e) => {
    const lang = (e.currentTarget as HTMLSelectElement).value as AppConfig["language"];
    void persistConfig({ language: lang });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-theme-pref]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const theme = btn.dataset.themePref as ThemePref;
      void persistConfig({ theme });
    });
  });

  document.getElementById("set-default-format")?.addEventListener("change", (e) => {
    void persistConfig({ format: (e.currentTarget as HTMLSelectElement).value });
  });

  document.getElementById("set-turbo")?.addEventListener("change", (e) => {
    void persistConfig({ turbo: (e.currentTarget as HTMLInputElement).checked });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-parallel]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const parallel = Number(btn.dataset.parallel);
      if (parallel >= 1 && parallel <= 8) void persistConfig({ parallel });
    });
  });

  document.getElementById("set-pick-files")?.addEventListener("change", (e) => {
    void persistConfig({ pick_files: (e.currentTarget as HTMLInputElement).checked });
  });

  document.getElementById("set-playlist")?.addEventListener("change", (e) => {
    void persistConfig({ playlist: (e.currentTarget as HTMLInputElement).checked });
  });

  document.getElementById("set-type-subfolders")?.addEventListener("change", (e) => {
    void persistConfig({ type_subfolders: (e.currentTarget as HTMLInputElement).checked });
  });

  document.getElementById("set-auto-update-engines")?.addEventListener("change", (e) => {
    void persistConfig({ auto_update: (e.currentTarget as HTMLInputElement).checked });
  });

  document.getElementById("set-clean-stop")?.addEventListener("change", (e) => {
    void persistConfig({ clean_on_stop: (e.currentTarget as HTMLInputElement).checked });
  });

  document.getElementById("set-cleanup-now")?.addEventListener("click", async () => {
    state.cleaningLeftovers = true;
    renderApp();
    try {
      const rep = await api.cleanupLeftoverFiles();
      if (rep.removedFiles > 0) {
        pushToast(
          t.settings.cleanupResult(rep.removedFiles, formatBytes(rep.freedBytes)),
          "ok",
        );
      } else {
        pushToast(t.settings.cleanupEmpty, "info");
      }
    } catch (err) {
      const msg = currentMessages();
      pushToast(`${msg.common.errorPrefix} ${humanizeError(err, msg.lang)}`, "error");
    } finally {
      state.cleaningLeftovers = false;
      renderApp();
    }
  });

  document.getElementById("set-yt-client")?.addEventListener("change", (e) => {
    void persistConfig({ yt_client: (e.currentTarget as HTMLSelectElement).value });
  });

  document.getElementById("set-cookies")?.addEventListener("change", (e) => {
    void persistConfig({ cookies: (e.currentTarget as HTMLSelectElement).value });
  });

  document.getElementById("set-update-all-engines")?.addEventListener("click", async () => {
    const updatable = state.engines.filter(
      (e) => e.canAutoInstall && (e.available || e.required),
    );
    const updatedNames: string[] = [];
    const failedNames: string[] = [];
    for (const eng of updatable) {
      state.engineProgress.set(eng.id, {
        engineId: eng.id,
        stage: "starting",
        percent: null,
        message: "…",
      });
      if (state.view === "settings") renderApp();
      try {
        const res = await api.updateEngineIfNeeded(eng.id);
        state.engineProgress.delete(eng.id);
        state.enginesUpToDate.add(eng.id);
        if (res.updated) updatedNames.push(res.status.name);
      } catch (err) {
        failedNames.push(eng.name);
        state.enginesUpToDate.delete(eng.id);
        state.engineProgress.set(eng.id, {
          engineId: eng.id,
          stage: "error",
          percent: null,
          message: humanizeError(err, currentMessages().lang),
        });
      }
    }
    state.engines = await api.listEngines(false, true);
    const msg = currentMessages();
    if (failedNames.length > 0) {
      pushToast(msg.settings.enginesUpdatePartialError(failedNames.join(", ")), "error");
    }
    if (updatedNames.length > 0) {
      pushToast(msg.settings.enginesUpdatedList(updatedNames.join(", ")), "ok");
    } else if (failedNames.length === 0) {
      pushToast(msg.settings.enginesAllUpToDate, "info");
    }
    if (state.view === "settings") renderApp();
  });

  document.getElementById("set-refresh-engines")?.addEventListener("click", async () => {
    state.enginesUpToDate.clear();
    state.engineProgress.clear();
    state.engines = await api.listEngines(false, true);
    renderApp();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-engine-install]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.engineInstall;
      if (!id) return;
      const existing = state.engines.find((e) => e.id === id);
      const wasAvailable = existing?.available ?? false;
      state.engineProgress.set(id, {
        engineId: id,
        stage: "starting",
        percent: null,
        message: "…",
      });
      renderApp();
      try {
        if (wasAvailable) {
          const res = await api.updateEngineIfNeeded(id);
          state.engineProgress.delete(id);
          state.enginesUpToDate.add(id);
          const msg = currentMessages();
          if (res.updated) {
            pushToast(msg.settings.engineUpdatedToast(res.status.name), "ok");
          } else {
            pushToast(msg.settings.engineUpToDateToast(res.status.name), "info");
          }
        } else {
          const st = await api.installEngine(id);
          state.engineProgress.delete(id);
          state.enginesUpToDate.add(id);
          pushToast(currentMessages().settings.engineUpdatedToast(st.name), "ok");
        }
      } catch (err) {
        const friendly = humanizeError(err, currentMessages().lang);
        state.enginesUpToDate.delete(id);
        state.engineProgress.set(id, {
          engineId: id,
          stage: "error",
          percent: null,
          message: friendly,
        });
        pushToast(`${existing?.name ?? id}: ${friendly}`, "error");
      }
      state.engines = await api.listEngines(false, true);
      renderApp();
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-engine-cancel]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.engineCancel;
      if (!id) return;
      await api.cancelEngineInstall(id);
      state.engineProgress.delete(id);
      state.engines = await api.listEngines();
      renderApp();
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-engine-uninstall]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.engineUninstall;
      if (!id) return;
      await api.uninstallEngine(id);
      state.engineProgress.delete(id);
      state.enginesUpToDate.delete(id);
      state.engines = await api.listEngines();
      renderApp();
    });
  });

  document.getElementById("set-ext-guide")?.addEventListener("click", () => {
    openGuide("extension");
  });

  document.getElementById("set-pair-ext")?.addEventListener("click", async () => {
    await api.openExtensionPairing(90);
    state.apiStatus = await api.getApiStatus();
    startPairingCountdown();
    renderApp();
  });

  document.getElementById("set-reset-token")?.addEventListener("click", async () => {
    await api.resetExtensionToken();
    state.apiStatus = await api.getApiStatus();
    pushToast(t.settings.tokenResetDone, "info");
    renderApp();
  });

  document.getElementById("set-tray")?.addEventListener("change", (e) => {
    void persistConfig({ tray: (e.currentTarget as HTMLInputElement).checked });
  });

  document.getElementById("set-autostart")?.addEventListener("change", async (e) => {
    const enabled = (e.currentTarget as HTMLInputElement).checked;
    try {
      await api.setAutostart(enabled);
      state.config.autostart = enabled;
      pushToast(t.settings.savedToast, "ok");
    } catch (err) {
      const msg = currentMessages();
      pushToast(`${msg.common.errorPrefix} ${humanizeError(err, msg.lang)}`, "error");
    }
    renderApp();
  });

  document.getElementById("set-check-app-update")?.addEventListener("click", async () => {
    state.checkingUpdate = true;
    renderApp();
    try {
      const found = await api.checkAppUpdate();
      state.availableUpdate = found;
      const msg = currentMessages();
      if (found) {
        pushToast(msg.settings.appUpdateAvailable(found.version), "ok");
      } else {
        pushToast(msg.settings.appUpToDate, "info");
      }
    } catch (err) {
      const msg = currentMessages();
      pushToast(`${msg.common.errorPrefix} ${humanizeError(err, msg.lang)}`, "error");
    } finally {
      state.checkingUpdate = false;
      renderApp();
    }
  });

  document.getElementById("set-open-changelog")?.addEventListener("click", () => {
    openChangelog("history");
  });

  document.getElementById("set-install-app-update")?.addEventListener("click", () => {
    void runInstallAvailableUpdate();
  });

  document.getElementById("set-open-appdata")?.addEventListener("click", () => {
    void api.openFolder(state.info.appDataDir);
  });
}

async function bootstrap(): Promise<void> {
  // Fast first paint: only load lightweight local state (< 5ms, zero subprocesses)
  const [info, config, formats, enginesFast, jobs] = await Promise.all([
    api.getAppInfo(),
    api.getConfig(),
    api.getFormats(),
    api.listEngines(true),
    api.listQueue(),
  ]);

  state.info = info;
  state.changelog = createInitialChangelogState(info.version);
  state.config = config;
  state.formats = formats;
  state.engines = enginesFast;
  state.jobs = jobs;
  state.ready = true;

  applyTheme(config.theme);
  initTooltips();
  renderApp();

  // Background hydration: API status + parallel engine version probe (stats stay lazy)
  void api.getApiStatus().then((st) => {
    state.apiStatus = st;
    syncShellChrome();
    if (state.view === "settings") renderApp();
  });

  void api.listEngines(false, false).then((probed) => {
    state.engines = probed;
    if (state.view === "settings" || state.view === "home") renderApp();
  });

  void api.hasUpdaterConfigured().then(async (configured) => {
    state.updaterConfigured = configured;
    if (configured) {
      try {
        const found = await api.checkAppUpdate();
        if (found) {
          state.availableUpdate = found;
          pushToast(currentMessages().settings.appUpdateAvailable(found.version), "info");
        }
      } catch {
        // Silent on startup if offline
      }
    }
    if (state.view === "settings") renderApp();
  });

  // React to OS theme changes when theme is "auto"
  window
    .matchMedia("(prefers-color-scheme: dark)")
    .addEventListener("change", () => {
      if (state.config.theme === "auto") {
        applyTheme("auto");
        if (state.view === "settings") renderApp();
      }
    });

  // Check clipboard when window regains focus
  window.addEventListener("focus", () => {
    if (state.view === "home") void checkClipboardForUrl();
  });

  // Keyboard shortcuts: Ctrl+1..4 (views), Ctrl+L (focus URL), Ctrl+Shift+V (paste & grab), Esc (clear/close)
  window.addEventListener("keydown", async (e) => {
    if (e.key === "Escape") {
      if (state.guide.open) {
        closeGuide();
        return;
      }
      if (state.changelog.open) {
        closeChangelog();
        return;
      }
      if (state.picker.open) {
        closePicker();
        return;
      }
      const active = document.activeElement;
      if (active instanceof HTMLTextAreaElement && active.id === "url-input" && state.urlText) {
        e.preventDefault();
        state.urlText = "";
        renderApp();
      }
      return;
    }

    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;

    const key = e.key.toLowerCase();
    if (key === "l") {
      e.preventDefault();
      if (state.view !== "home") {
        state.view = "home";
        renderApp();
      }
      const input = document.getElementById("url-input") as HTMLTextAreaElement | null;
      input?.focus();
      input?.select();
      return;
    }

    if (e.shiftKey && key === "v") {
      if (!navigator.clipboard?.readText) return;
      try {
        const clip = (await navigator.clipboard.readText()).trim();
        const urls = extractUrls(clip);
        if (urls.length > 0) {
          e.preventDefault();
          state.urlText = urls.join("\n");
          state.clipboardSuggestion = null;
          if (state.view !== "home") {
            state.view = "home";
            renderApp();
          }
          await handleGrabNow();
        }
      } catch {
        // ignore clipboard permission errors
      }
      return;
    }

    const map: Record<string, ViewId> = {
      "1": "home",
      "2": "queue",
      "3": "profile",
      "4": "settings",
    };
    const next = map[e.key];
    if (next) {
      e.preventDefault();
      void navigateTo(next);
    }
  });

  await api.onQueueUpdated((nextJobs) => {
    state.jobs = nextJobs;
    scheduleQueueRender();
  });

  await api.onEngineInstallProgress((prog) => {
    if (prog.stage === "error") {
      state.engineProgress.set(prog.engineId, {
        ...prog,
        message: humanizeError(prog.message, currentMessages().lang),
      });
    } else if (prog.stage === "done") {
      state.engineProgress.delete(prog.engineId);
      state.enginesUpToDate.add(prog.engineId);
    } else {
      state.engineProgress.set(prog.engineId, prog);
    }
    if (prog.stage === "done" || prog.stage === "cancelled") {
      void api.listEngines(false, true).then((list) => {
        state.engines = list;
        if (state.view === "settings" || state.view === "home") renderApp();
      });
    } else if (state.view === "settings") {
      renderApp();
    }
  });

  await api.onExtensionPaired(async () => {
    state.apiStatus = await api.getApiStatus();
    syncShellChrome();
    pushToast(currentMessages().settings.pairedToast, "ok");
    if (state.view === "settings") renderApp();
  });

  await api.onExtensionPickRequest((evt) => {
    void openPickerForUrl(evt.url, evt.format, evt.playlist, evt.extras);
  });

  await api.onEnginesAutoUpdated(async (names) => {
    state.engines = await api.listEngines(false, true);
    if (names.length > 0) {
      pushToast(currentMessages().settings.enginesAutoUpdatedToast(names.join(", ")), "ok");
    }
    if (state.view === "settings" || state.view === "home") renderApp();
  });
}

void bootstrap();
