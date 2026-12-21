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
import {
  applyTheme,
  defaultFormatForMode,
  escapeHtml,
  extractUrls,
  type FormatMode,
} from "./ui/utils";
import { renderHomeView } from "./views/home";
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
import { renderQueueView, type QueueFilter } from "./views/queue";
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
  jobs: QueueJob[];
  stats: StatsSnapshot;
  apiStatus: ApiStatus;
  urlText: string;
  clipboardSuggestion: string | null;
  dismissedClipboard: string | null;
  queueFilter: QueueFilter;
  expandedLogIds: Set<number>;
  installingMissing: boolean;
  cleaningLeftovers: boolean;
  picker: PickerState;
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
    geometry: "",
    token: "",
    tray: true,
    autostart: false,
    turbo: true,
    parallel: 2,
    clean_on_stop: true,
    pick_files: true,
    yt_client: "Auto",
    impersonate_hosts: [],
    see_through: true,
    auto_update: true,
    last_update_check: 0,
    update_pending: false,
    language: "auto",
    theme: "auto",
    engine_paths: {},
  },
  formats: [],
  engines: [],
  engineProgress: new Map(),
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
  expandedLogIds: new Set(),
  installingMissing: false,
  cleaningLeftovers: false,
  picker: createInitialPickerState("Video · Best quality (MP4)"),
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
    pushToast(`${currentMessages().common.errorPrefix} ${String(err)}`, "error");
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

function renderApp(): void {
  const root = document.getElementById("app");
  if (!root) return;

  // Preserve textarea focus & cursor if user is typing in #url-input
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
  const scrollEl = root.querySelector<HTMLElement>(".pane-scroll");
  const prevScrollTop = scrollEl?.scrollTop ?? 0;

  const t = currentMessages();
  const isPreview = !isTauriRuntime();
  const activeCount = activeJobCount();
  const hdr = headerMeta(t);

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
        apiStatus: state.apiStatus,
        cleaningLeftovers: state.cleaningLeftovers,
      },
      t,
    );
  }

  const navBtn = (id: ViewId, icon: string, label: string, badgeHtml = "") => `
    <button type="button" class="nav-item ${state.view === id ? "active" : ""}" data-nav="${id}" aria-current="${state.view === id ? "page" : "false"}">
      ${icon}
      <span>${escapeHtml(label)}</span>
      ${badgeHtml}
    </button>
  `;

  const queueBadge =
    activeCount > 0
      ? `<span class="nav-badge live">${activeCount}</span>`
      : state.jobs.length > 0
        ? `<span class="nav-badge">${state.jobs.length}</span>`
        : "";

  const extOnline = state.apiStatus.port > 0;

  root.innerHTML = `
    <div class="app-backdrop">
      <div class="glass-window">
        <div class="sidebar-scrim ${state.sidebarOpen ? "open" : ""}" id="sidebar-scrim"></div>

        <aside class="arc-sidebar ${state.sidebarOpen ? "open" : ""}" aria-label="Sidebar">
          <div class="brand-lockup">
            <div class="brand-tile">${icons.brand(20)}</div>
            <div class="brand-text">
              <span class="brand-title">YTGrab</span>
              <span class="brand-ver">v${escapeHtml(state.info.version)}</span>
            </div>
          </div>

          <nav class="sidebar-nav" aria-label="Main navigation">
            ${navBtn("home", icons.download(16), t.nav.home)}
            ${navBtn("queue", icons.queue(16), t.nav.queue, queueBadge)}
            ${navBtn("profile", icons.profile(16), t.nav.profile)}
            ${navBtn("settings", icons.settings(16), t.nav.settings)}
          </nav>

          <div class="sidebar-spacer"></div>

          <footer class="sidebar-footer">
            ${isPreview ? `<div class="preview-notice" data-sample="true">${escapeHtml(t.nav.previewBadge)}</div>` : ""}
            <button type="button" class="btn-glass-action" id="btn-sidebar-downloads">
              ${icons.folder(15)}
              <span>${escapeHtml(t.nav.openDownloads)}</span>
            </button>
            <div class="status-chip" title="127.0.0.1:${state.apiStatus.port || 8787}">
              <span class="status-dot ${extOnline ? "ok" : "warn"}"></span>
              <span>${escapeHtml(extOnline ? t.nav.extensionReady : t.nav.extensionOffline)}</span>
            </div>
          </footer>
        </aside>

        <main class="fluent-pane">
          <header class="pane-header">
            <div class="pane-header-left">
              <button type="button" class="btn-icon mobile-menu-btn" id="btn-mobile-menu" aria-label="${escapeHtml(t.nav.sidebarToggle)}">
                ${icons.menu(16)}
              </button>
              <div style="min-width:0;">
                <h1 class="pane-title">${escapeHtml(hdr.title)}</h1>
                <p class="pane-subtitle">${escapeHtml(hdr.subtitle)}</p>
              </div>
            </div>
          </header>

          <div class="pane-scroll" id="pane-scroll">
            ${viewHtml}
          </div>
        </main>
      </div>
    </div>

    <dialog id="picker-dialog" class="picker-dialog" closedby="any" aria-labelledby="picker-dialog-title"></dialog>
    <div class="toast-stack" id="toast-stack" aria-live="polite"></div>
  `;

  renderToasts();
  bindEvents();
  syncPickerDialog();

  const nextScroll = document.getElementById("pane-scroll");
  if (nextScroll) nextScroll.scrollTop = prevScrollTop;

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
    state.picker = {
      ...state.picker,
      loading: false,
      result,
      error: null,
      viewMode: defaultView,
      selectedIds: new Set(items.map((i) => i.id)),
    };
  } catch (err) {
    state.picker = {
      ...state.picker,
      loading: false,
      result: null,
      error: String(err),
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

function bindEvents(): void {
  const t = currentMessages();

  // Sidebar navigation
  document.querySelectorAll<HTMLButtonElement>("[data-nav]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const target = btn.dataset.nav as ViewId;
      state.view = target;
      state.sidebarOpen = false;
      if (target === "profile") {
        state.stats = await api.getStats().catch(() => state.stats);
      } else if (target === "settings") {
        const [eng, st] = await Promise.all([
          api.listEngines().catch(() => state.engines),
          api.getApiStatus().catch(() => state.apiStatus),
        ]);
        state.engines = eng;
        state.apiStatus = st;
      }
      renderApp();
    });
  });

  document.getElementById("btn-mobile-menu")?.addEventListener("click", () => {
    state.sidebarOpen = !state.sidebarOpen;
    renderApp();
  });

  document.getElementById("sidebar-scrim")?.addEventListener("click", () => {
    state.sidebarOpen = false;
    renderApp();
  });

  document.getElementById("btn-sidebar-downloads")?.addEventListener("click", () => {
    void api.openFolder(state.config.download_dir);
  });

  // Home view events
  const urlInput = document.getElementById("url-input") as HTMLTextAreaElement | null;
  if (urlInput) {
    urlInput.addEventListener("input", () => {
      state.urlText = urlInput.value;
      renderApp();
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
      } catch (err) {
        pushToast(`${eng.name}: ${String(err)}`, "error");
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

  document.getElementById("btn-stop-all")?.addEventListener("click", async () => {
    await api.stopAllJobs();
    pushToast(t.queue.stoppedAll, "info");
  });

  document.getElementById("btn-clear-finished")?.addEventListener("click", async () => {
    const count = await api.clearFinishedJobs();
    if (count > 0) pushToast(t.queue.clearedCount(count), "ok");
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action]").forEach((btn) => {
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
      }
    });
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
      pushToast(`${t.common.errorPrefix} ${String(err)}`, "error");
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

  document.getElementById("set-refresh-engines")?.addEventListener("click", async () => {
    state.engines = await api.listEngines();
    renderApp();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-engine-install]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.engineInstall;
      if (!id) return;
      state.engineProgress.set(id, {
        engineId: id,
        stage: "starting",
        percent: null,
        message: "…",
      });
      renderApp();
      try {
        await api.installEngine(id);
        state.engineProgress.delete(id);
      } catch (err) {
        state.engineProgress.set(id, {
          engineId: id,
          stage: "error",
          percent: null,
          message: String(err),
        });
      }
      state.engines = await api.listEngines();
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
      state.engines = await api.listEngines();
      renderApp();
    });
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
      pushToast(`${t.common.errorPrefix} ${String(err)}`, "error");
    }
    renderApp();
  });

  document.getElementById("set-open-appdata")?.addEventListener("click", () => {
    void api.openFolder(state.info.appDataDir);
  });
}

async function bootstrap(): Promise<void> {
  const [info, config, formats, engines, jobs, stats, apiStatus] = await Promise.all([
    api.getAppInfo(),
    api.getConfig(),
    api.getFormats(),
    api.listEngines(),
    api.listQueue(),
    api.getStats(),
    api.getApiStatus(),
  ]);

  state.info = info;
  state.config = config;
  state.formats = formats;
  state.engines = engines;
  state.jobs = jobs;
  state.stats = stats;
  state.apiStatus = apiStatus;
  state.ready = true;

  applyTheme(config.theme);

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

  // Keyboard shortcuts: Ctrl+1..4 for views
  window.addEventListener("keydown", (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    const map: Record<string, ViewId> = {
      "1": "home",
      "2": "queue",
      "3": "profile",
      "4": "settings",
    };
    const next = map[e.key];
    if (next) {
      e.preventDefault();
      state.view = next;
      renderApp();
    }
  });

  await api.onQueueUpdated((nextJobs) => {
    state.jobs = nextJobs;
    if (state.view === "home" || state.view === "queue") {
      renderApp();
    }
  });

  await api.onEngineInstallProgress((prog) => {
    state.engineProgress.set(prog.engineId, prog);
    if (prog.stage === "done" || prog.stage === "cancelled") {
      void api.listEngines().then((list) => {
        state.engines = list;
        renderApp();
      });
    } else if (state.view === "settings") {
      renderApp();
    }
  });

  await api.onExtensionPaired(async () => {
    state.apiStatus = await api.getApiStatus();
    pushToast(currentMessages().settings.pairedToast, "ok");
    if (state.view === "settings") renderApp();
  });

  await api.onExtensionPickRequest((evt) => {
    void openPickerForUrl(evt.url, evt.format, evt.playlist, evt.extras);
  });

  renderApp();
}

void bootstrap();
