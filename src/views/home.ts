import type { Messages } from "../i18n";
import type { AppConfig, EngineStatus, QueueJob } from "../types";
import { icons } from "../ui/icons";
import { escapeHtml, extractUrls, guessRouteHint, modeForFormat } from "../ui/utils";
import { renderJobCard } from "./jobCard";

export interface HomeViewState {
  urlText: string;
  clipboardSuggestion: string | null;
  config: AppConfig;
  formats: string[];
  engines: EngineStatus[];
  jobs: QueueJob[];
  expandedLogIds: Set<number>;
  installingMissing: boolean;
}

export function renderHomeRouteHints(urlText: string, t: Messages): string {
  const urls = extractUrls(urlText);
  if (urls.length === 1) {
    const hint = guessRouteHint(urls[0]);
    const label = t.routes[hint.route] ?? hint.route;
    return `<div class="route-pills">
      <span class="badge running">${icons.link(11)} ${escapeHtml(label)}</span>
      ${hint.host ? `<span class="badge mono">${escapeHtml(hint.host)}</span>` : ""}
    </div>`;
  }
  if (urls.length > 1) {
    return `<div class="route-pills">
      <span class="badge running tabular">${icons.link(11)} ${escapeHtml(t.home.multiUrlCount(urls.length))}</span>
    </div>`;
  }
  return `<span>${escapeHtml(t.home.dropHint)}</span>`;
}

export function renderHomeLiveRegion(state: HomeViewState, t: Messages): string {
  const activeJobs = state.jobs.filter((j) => j.state === "running" || j.state === "queued");
  const recentDone = state.jobs
    .filter((j) => j.state === "done" || j.state === "error")
    .slice(0, 3);

  const liveHtml =
    activeJobs.length > 0
      ? `<div class="job-list">
           ${activeJobs
             .map((j) =>
               renderJobCard(j, t, {
                 expandedLogs: state.expandedLogIds.has(j.id),
                 compact: true,
               }),
             )
             .join("")}
         </div>`
      : `<div class="empty-state">
           <div class="empty-icon-badge">${icons.download(22)}</div>
           <h3 class="empty-title">${escapeHtml(t.home.liveEmptyTitle)}</h3>
           <p class="empty-desc">${escapeHtml(t.home.liveEmptyBody)}</p>
         </div>`;

  const recentHtml =
    recentDone.length > 0
      ? `<div class="section-header" style="margin-top:6px;">
           <h2 class="section-title">${escapeHtml(t.home.recentSection)}</h2>
           <button type="button" class="btn-subtle" data-nav="queue">${escapeHtml(t.home.viewAllQueue)}</button>
         </div>
         <div class="job-list">
           ${recentDone
             .map((j) =>
               renderJobCard(j, t, {
                 expandedLogs: false,
                 compact: true,
               }),
             )
             .join("")}
         </div>`
      : "";

  return `
    <div class="section-header">
      <h2 class="section-title">
        ${escapeHtml(t.home.liveSection)}
        ${activeJobs.length > 0 ? `<span class="badge running tabular">${activeJobs.length}</span>` : ""}
      </h2>
      ${
        state.jobs.length > 0
          ? `<button type="button" class="btn-subtle" data-nav="queue">${escapeHtml(t.home.viewAllQueue)}</button>`
          : ""
      }
    </div>
    ${liveHtml}
    ${recentHtml}
  `;
}

export function renderHomeView(state: HomeViewState, t: Messages): string {
  const urls = extractUrls(state.urlText);
  const currentMode = modeForFormat(state.config.format);
  const missingRequired = state.engines.filter((e) => e.required && !e.available);

  const missingBanner =
    missingRequired.length > 0
      ? `<div class="accent-panel warn" role="status">
           <div>
             <strong>${escapeHtml(t.home.missingEnginesTitle)}</strong>
             <div style="font-size:12px;color:var(--text-secondary);margin-top:2px;">
               ${escapeHtml(t.home.missingEnginesBody(missingRequired.map((e) => e.name).join(", ")))}
             </div>
           </div>
           <button type="button" class="btn-fluent-primary" id="btn-install-missing" ${state.installingMissing ? "disabled" : ""}>
             ${icons.download(15)} ${escapeHtml(t.home.installEnginesBtn)}
           </button>
         </div>`
      : "";

  const clipboardBanner =
    state.clipboardSuggestion && !state.urlText.includes(state.clipboardSuggestion)
      ? `<div class="clipboard-banner">
           <div class="clipboard-banner-url">
             ${icons.clipboard(14)}
             <span>${escapeHtml(t.home.clipboardFound)}:</span>
             <code title="${escapeHtml(state.clipboardSuggestion)}">${escapeHtml(state.clipboardSuggestion)}</code>
           </div>
           <div style="display:flex;gap:6px;flex-shrink:0;">
             <button type="button" class="btn-subtle active" id="btn-grab-clipboard" data-tip="${escapeHtml(t.tips.clipboardGrab)}">${icons.download(13)} ${escapeHtml(t.home.clipboardGrab)}</button>
             <button type="button" class="btn-subtle" id="btn-use-clipboard" data-tip="${escapeHtml(t.tips.clipboardUse)}">${escapeHtml(t.home.clipboardUse)}</button>
             <button type="button" class="btn-icon" id="btn-dismiss-clipboard" aria-label="${escapeHtml(t.home.clipboardDismiss)}" data-tip="${escapeHtml(t.tips.clipboardDismiss)}">${icons.x(14)}</button>
           </div>
         </div>`
      : "";

  const routeHintsHtml = renderHomeRouteHints(state.urlText, t);

  const modeFormats = state.formats.filter((f) => modeForFormat(f) === currentMode);
  const formatOptions = (modeFormats.length > 0 ? modeFormats : state.formats)
    .map((f) => {
      const label = t.formats[f] ?? f;
      const sel = f === state.config.format ? "selected" : "";
      return `<option value="${escapeHtml(f)}" ${sel}>${escapeHtml(label)}</option>`;
    })
    .join("");
  const showFormatSelect = modeFormats.length > 1;

  const canPick = urls.length === 1;
  const grabLabel = urls.length > 1 ? t.home.grabCount(urls.length) : t.home.grabNow;

  return `
    ${missingBanner}

    <section class="card grab-card" id="grab-dropzone">
      ${clipboardBanner}

      <div class="url-input-wrap">
        <div class="url-input-header">
          <label for="url-input" class="eyebrow">${escapeHtml(t.home.urlLabel)}</label>
          <div style="display:flex;gap:6px;">
            <button type="button" class="btn-subtle" id="btn-paste-url" data-tip="${escapeHtml(t.tips.pasteUrl)}">${icons.clipboard(13)} ${escapeHtml(t.home.pasteBtn)}</button>
            <button type="button" class="btn-subtle" id="btn-clear-url" data-tip="${escapeHtml(t.tips.clearUrl)}" ${state.urlText.trim() ? "" : 'style="display:none;"'}>${icons.x(13)} ${escapeHtml(t.home.clearBtn)}</button>
          </div>
        </div>
        <textarea
          id="url-input"
          class="url-textarea"
          rows="2"
          placeholder="${escapeHtml(t.home.urlPlaceholder)}"
          spellcheck="false"
        >${escapeHtml(state.urlText)}</textarea>
        <div class="url-meta-row" id="home-route-hints">
          ${routeHintsHtml}
        </div>
      </div>

      <div class="grab-controls-row">
        <div class="segmented" role="group" aria-label="${escapeHtml(t.home.presetLabel)}">
          <button type="button" class="segmented-btn ${currentMode === "video" ? "active" : ""}" data-mode="video" data-tip="${escapeHtml(t.tips.modeVideo)}">
            ${icons.video(14)} ${escapeHtml(t.home.modeVideo)}
          </button>
          <button type="button" class="segmented-btn ${currentMode === "audio" ? "active" : ""}" data-mode="audio" data-tip="${escapeHtml(t.tips.modeAudio)}">
            ${icons.audio(14)} ${escapeHtml(t.home.modeAudio)}
          </button>
          <button type="button" class="segmented-btn ${currentMode === "images" ? "active" : ""}" data-mode="images" data-tip="${escapeHtml(t.tips.modeImages)}">
            ${icons.image(14)} ${escapeHtml(t.home.modeImages)}
          </button>
        </div>

        ${
          showFormatSelect
            ? `<label class="sr-only" for="home-format-select">${escapeHtml(t.home.presetLabel)}</label>
               <select id="home-format-select" class="select-input" data-tip="${escapeHtml(t.tips.formatSelect)}">
                 ${formatOptions}
               </select>`
            : ""
        }

        <label class="toggle-chip" data-tip="${escapeHtml(t.tips.playlistToggle)}">
          <input type="checkbox" id="home-playlist-toggle" ${state.config.playlist ? "checked" : ""} />
          <span>${escapeHtml(t.home.playlistToggle)}</span>
        </label>

        <label class="toggle-chip" data-tip="${escapeHtml(t.tips.pickToggle)}">
          <input type="checkbox" id="home-pick-toggle" ${state.config.pick_files ? "checked" : ""} />
          <span>${escapeHtml(t.home.pickToggle)}</span>
        </label>
      </div>

      <div class="grab-footer-row">
        <div class="dest-pill">
          ${icons.folder(15)}
          <span>${escapeHtml(t.home.saveTo)}:</span>
          <span class="dest-path" data-tip="${escapeHtml(state.config.download_dir)}">${escapeHtml(state.config.download_dir)}</span>
          <button type="button" class="btn-subtle" id="btn-change-dir" data-tip="${escapeHtml(t.tips.changeFolder)}" style="height:26px;padding:0 9px;font-size:11.5px;">${escapeHtml(t.home.changeFolder)}</button>
        </div>

        <div class="grab-cta-group">
          <button type="button" class="btn-fluent-secondary" id="btn-pick-files" data-tip="${escapeHtml(t.tips.pickFilesBtn)}" ${canPick ? "" : "disabled"}>
            ${icons.grid(15)} ${escapeHtml(t.home.pickFilesBtn)}
          </button>
          <button type="button" class="btn-fluent-primary" id="btn-grab-now" data-tip="${escapeHtml(t.tips.grabNowBtn)}" ${urls.length > 0 ? "" : "disabled"}>
            ${icons.download(15)} <span id="btn-grab-label">${escapeHtml(grabLabel)}</span>
          </button>
        </div>
      </div>
    </section>

    <div id="home-live-region">
      ${renderHomeLiveRegion(state, t)}
    </div>
  `;
}
