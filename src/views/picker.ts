import { formatBytes, formatDuration, type Messages } from "../i18n";
import type { JobExtras, MediaKind, ProbeItem, ProbeResult } from "../types";
import { icons } from "../ui/icons";
import { escapeHtml } from "../ui/utils";

export type PickerFilter = "all" | "video" | "image" | "gif" | "audio" | "other";
export type PickerSort = "original" | "size" | "duration" | "name";
export type PickerViewMode = "grid" | "list";

export interface PickerState {
  open: boolean;
  loading: boolean;
  url: string;
  format: string;
  playlist: boolean;
  extras?: JobExtras;
  result: ProbeResult | null;
  error: string | null;
  selectedIds: Set<string>;
  filter: PickerFilter;
  search: string;
  sort: PickerSort;
  viewMode: PickerViewMode;
}

export function createInitialPickerState(defaultFormat: string): PickerState {
  return {
    open: false,
    loading: false,
    url: "",
    format: defaultFormat,
    playlist: false,
    result: null,
    error: null,
    selectedIds: new Set<string>(),
    filter: "all",
    search: "",
    sort: "original",
    viewMode: "grid",
  };
}

export function filterPickerItems(state: PickerState): ProbeItem[] {
  const items = state.result?.items ?? [];
  const q = state.search.trim().toLowerCase();

  let list = items.filter((item) => {
    if (state.filter === "video" && item.kind !== "video") return false;
    if (state.filter === "image" && item.kind !== "image") return false;
    if (state.filter === "gif" && item.kind !== "gif") return false;
    if (state.filter === "audio" && item.kind !== "audio") return false;
    if (state.filter === "other" && item.kind !== "file" && item.kind !== "other") {
      return false;
    }
    if (q) {
      const hay = `${item.title} ${item.ext} ${item.subpath ?? ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (state.sort === "size") {
    list = [...list].sort((a, b) => (b.sizeBytes ?? 0) - (a.sizeBytes ?? 0));
  } else if (state.sort === "duration") {
    list = [...list].sort((a, b) => (b.durationSecs ?? 0) - (a.durationSecs ?? 0));
  } else if (state.sort === "name") {
    list = [...list].sort((a, b) => a.title.localeCompare(b.title));
  }
  return list;
}

function kindIcon(kind: MediaKind, size = 22): string {
  switch (kind) {
    case "video":
      return icons.video(size);
    case "image":
    case "gif":
      return icons.image(size);
    case "audio":
      return icons.audio(size);
    default:
      return icons.file(size);
  }
}

export function renderPickerDialogContent(
  state: PickerState,
  formats: string[],
  t: Messages,
): string {
  const title = state.result?.title || t.picker.title;
  const sub = state.result?.author
    ? `${state.result.author} · ${state.url}`
    : state.url;

  const headerHtml = `
    <div class="picker-header">
      <div style="min-width:0;">
        <h1 id="picker-dialog-title" class="picker-title">${escapeHtml(title)}</h1>
        <p class="picker-sub" title="${escapeHtml(state.url)}">${escapeHtml(sub)}</p>
      </div>
      <button type="button" class="btn-icon" id="picker-close-btn" aria-label="${escapeHtml(t.picker.close)}" data-tip="${escapeHtml(t.picker.close)}">
        ${icons.x(16)}
      </button>
    </div>
  `;

  if (state.loading) {
    return `
      ${headerHtml}
      <div class="picker-loading">
        <div class="spinner" role="status" aria-label="${escapeHtml(t.picker.loadingTitle)}"></div>
        <h2 class="empty-title">${escapeHtml(t.picker.loadingTitle)}</h2>
        <p class="empty-desc">${escapeHtml(t.picker.loadingBody)}</p>
      </div>
      <div class="picker-footer">
        <span></span>
        <button type="button" class="btn-fluent-secondary" id="picker-cancel-btn">${escapeHtml(t.picker.cancel)}</button>
      </div>
    `;
  }

  if (state.error) {
    return `
      ${headerHtml}
      <div class="picker-loading">
        <div class="empty-icon-badge" style="background:var(--danger-soft);border-color:var(--danger-border);color:var(--danger);">
          ${icons.alert(22)}
        </div>
        <h2 class="empty-title">${escapeHtml(t.picker.errorTitle)}</h2>
        <p class="empty-desc">${escapeHtml(state.error)}</p>
        <button type="button" class="btn-fluent-secondary" id="picker-retry-btn" style="margin-top:8px;">
          ${icons.retry(14)} ${escapeHtml(t.picker.retryProbe)}
        </button>
      </div>
      <div class="picker-footer">
        <span></span>
        <button type="button" class="btn-fluent-secondary" id="picker-cancel-btn">${escapeHtml(t.picker.cancel)}</button>
      </div>
    `;
  }

  const allItems = state.result?.items ?? [];
  const visible = filterPickerItems(state);
  const counts = {
    all: allItems.length,
    video: allItems.filter((i) => i.kind === "video").length,
    image: allItems.filter((i) => i.kind === "image").length,
    gif: allItems.filter((i) => i.kind === "gif").length,
    audio: allItems.filter((i) => i.kind === "audio").length,
    other: allItems.filter((i) => i.kind === "file" || i.kind === "other").length,
  };

  const selectedItems = allItems.filter((i) => state.selectedIds.has(i.id));
  const selectedBytes = selectedItems.reduce((sum, i) => sum + (i.sizeBytes ?? 0), 0);
  const sizeText = selectedBytes > 0 ? formatBytes(selectedBytes) : "";

  const pill = (id: PickerFilter, label: string, count: number) =>
    count > 0 || id === "all"
      ? `<button type="button" class="btn-subtle ${state.filter === id ? "active" : ""}" data-picker-filter="${id}" style="height:28px;font-size:11.5px;">
           <span>${escapeHtml(label)}</span>
           <span class="mono tabular" style="opacity:0.75;">${count}</span>
         </button>`
      : "";

  const formatOptions = formats
    .map((f) => {
      const label = t.formats[f] ?? f;
      return `<option value="${escapeHtml(f)}" ${f === state.format ? "selected" : ""}>${escapeHtml(label)}</option>`;
    })
    .join("");
  const hasVideoOrAudio = allItems.some((i) => i.kind === "video" || i.kind === "audio");
  const hasOnlyImages =
    allItems.length > 0 && allItems.every((i) => i.kind === "image" || i.kind === "gif");

  let bodyHtml = "";
  if (allItems.length === 0) {
    bodyHtml = `<div class="empty-state"><p class="empty-desc">${escapeHtml(t.picker.noItems)}</p></div>`;
  } else if (visible.length === 0) {
    bodyHtml = `<div class="empty-state"><p class="empty-desc">${escapeHtml(t.picker.emptyFilter)}</p></div>`;
  } else if (state.viewMode === "grid") {
    bodyHtml = `<div class="picker-grid">
      ${visible
        .map((item) => {
          const checked = state.selectedIds.has(item.id);
          const badge = item.durationSecs
            ? formatDuration(item.durationSecs)
            : item.width && item.height
              ? `${item.width}×${item.height}`
              : item.ext.toUpperCase();
          return `
            <button type="button" class="picker-grid-card ${checked ? "selected" : ""}" data-picker-item="${escapeHtml(item.id)}" aria-pressed="${checked}">
              <div class="picker-thumb-box">
                ${
                  item.thumb
                    ? `<img src="${escapeHtml(item.thumb)}" alt="${escapeHtml(item.title)}" loading="lazy" />`
                    : kindIcon(item.kind, 24)
                }
                <span class="picker-check-pill">${checked ? icons.check(13) : ""}</span>
                ${badge ? `<span class="picker-thumb-badge tabular">${escapeHtml(badge)}</span>` : ""}
              </div>
              <div class="picker-card-meta">
                <span class="picker-card-title" title="${escapeHtml(item.title)}">${escapeHtml(item.title)}</span>
                <span class="picker-card-sub">
                  <span class="mono">${escapeHtml(item.ext.toUpperCase() || item.kind.toUpperCase())}</span>
                  <span class="mono tabular">${item.sizeBytes ? formatBytes(item.sizeBytes) : ""}</span>
                </span>
              </div>
            </button>
          `;
        })
        .join("")}
    </div>`;
  } else {
    bodyHtml = `<div class="picker-list">
      ${visible
        .map((item) => {
          const checked = state.selectedIds.has(item.id);
          const meta: string[] = [];
          if (item.ext) meta.push(item.ext.toUpperCase());
          if (item.width && item.height) meta.push(`${item.width}×${item.height}`);
          if (item.durationSecs) meta.push(formatDuration(item.durationSecs));
          if (item.sizeBytes) meta.push(formatBytes(item.sizeBytes));
          return `
            <button type="button" class="picker-list-row ${checked ? "selected" : ""}" data-picker-item="${escapeHtml(item.id)}" aria-pressed="${checked}">
              <span class="picker-list-check">${checked ? icons.check(12) : ""}</span>
              <span class="picker-list-thumb">
                ${
                  item.thumb
                    ? `<img src="${escapeHtml(item.thumb)}" alt="${escapeHtml(item.title)}" loading="lazy" />`
                    : kindIcon(item.kind, 15)
                }
              </span>
              <span class="job-title" style="font-size:12.5px;" title="${escapeHtml(item.title)}">${escapeHtml(item.title)}</span>
              <span class="mono tabular" style="font-size:11px;color:var(--text-muted);flex-shrink:0;">${escapeHtml(meta.join(" · "))}</span>
            </button>
          `;
        })
        .join("")}
    </div>`;
  }

  return `
    ${headerHtml}
    <div class="picker-toolbar">
      <div class="picker-toolbar-row">
        <div class="filter-pills">
          ${pill("all", t.picker.filterAll, counts.all)}
          ${pill("video", t.picker.filterVideo, counts.video)}
          ${pill("image", t.picker.filterImage, counts.image)}
          ${pill("gif", t.picker.filterGif, counts.gif)}
          ${pill("audio", t.picker.filterAudio, counts.audio)}
          ${pill("other", t.picker.filterOther, counts.other)}
        </div>
        <div class="segmented" role="group" aria-label="View mode">
          <button type="button" class="segmented-btn ${state.viewMode === "grid" ? "active" : ""}" data-picker-view="grid" aria-label="${escapeHtml(t.picker.viewGrid)}" data-tip="${escapeHtml(t.tips.pickerGrid)}">
            ${icons.grid(14)}
          </button>
          <button type="button" class="segmented-btn ${state.viewMode === "list" ? "active" : ""}" data-picker-view="list" aria-label="${escapeHtml(t.picker.viewList)}" data-tip="${escapeHtml(t.tips.pickerList)}">
            ${icons.list(14)}
          </button>
        </div>
      </div>

      <div class="picker-toolbar-row">
        <div class="picker-search-wrap">
          ${icons.search(14)}
          <input
            type="search"
            id="picker-search-input"
            class="picker-search"
            value="${escapeHtml(state.search)}"
            placeholder="${escapeHtml(t.picker.searchPlaceholder)}"
            aria-label="${escapeHtml(t.picker.searchPlaceholder)}"
          />
        </div>

        <select id="picker-sort-select" class="select-input" style="height:32px;font-size:12px;" aria-label="Sort" data-tip="${escapeHtml(t.tips.pickerSort)}">
          <option value="original" ${state.sort === "original" ? "selected" : ""}>${escapeHtml(t.picker.sortOriginal)}</option>
          <option value="size" ${state.sort === "size" ? "selected" : ""}>${escapeHtml(t.picker.sortSize)}</option>
          <option value="duration" ${state.sort === "duration" ? "selected" : ""}>${escapeHtml(t.picker.sortDuration)}</option>
          <option value="name" ${state.sort === "name" ? "selected" : ""}>${escapeHtml(t.picker.sortName)}</option>
        </select>

        <button type="button" class="btn-subtle" id="picker-select-visible" data-tip="${escapeHtml(t.tips.pickerSelectVisible)}" style="height:32px;">${escapeHtml(t.picker.selectVisible)}</button>
        <button type="button" class="btn-subtle" id="picker-select-none" data-tip="${escapeHtml(t.tips.pickerSelectNone)}" style="height:32px;">${escapeHtml(t.picker.selectNone)}</button>
      </div>
    </div>

    <div class="picker-body">${bodyHtml}</div>

    <div class="picker-footer">
      <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
        <span class="tabular" style="font-size:12.5px;font-weight:600;color:var(--text-secondary);">
          ${escapeHtml(t.picker.selectedSummary(selectedItems.length, allItems.length, sizeText))}
        </span>
        ${
          hasVideoOrAudio
            ? `<select id="picker-format-select" class="select-input" style="height:32px;font-size:12px;" aria-label="${escapeHtml(t.home.presetLabel)}">
                 ${formatOptions}
               </select>`
            : `<span class="badge done">${icons.image(12)} ${escapeHtml(
                hasOnlyImages
                  ? (t.formats["Images · Original"] ?? t.picker.originalFilesBadge)
                  : t.picker.originalFilesBadge,
              )}</span>`
        }
      </div>
      <div style="display:flex;gap:8px;">
        <button type="button" class="btn-fluent-secondary" id="picker-cancel-btn">${escapeHtml(t.picker.cancel)}</button>
        <button type="button" class="btn-fluent-primary" id="picker-confirm-btn" ${selectedItems.length > 0 ? "" : "disabled"}>
          ${icons.download(15)} ${escapeHtml(t.picker.downloadSelected(selectedItems.length))}
        </button>
      </div>
    </div>
  `;
}
