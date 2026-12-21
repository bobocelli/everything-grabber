import type { Messages } from "../i18n";
import type { QueueJob } from "../types";
import { icons } from "../ui/icons";
import { escapeHtml } from "../ui/utils";
import { renderJobCard } from "./jobCard";

export type QueueFilter = "all" | "active" | "done" | "error";

export interface QueueViewState {
  jobs: QueueJob[];
  filter: QueueFilter;
  search: string;
  hostFilter: string;
  expandedLogIds: Set<number>;
}

function filterQueueJobs(state: QueueViewState): QueueJob[] {
  const q = state.search.trim().toLowerCase();
  const host = state.hostFilter.trim().toLowerCase();

  return state.jobs.filter((j) => {
    if (state.filter === "active" && j.state !== "running" && j.state !== "queued") {
      return false;
    }
    if (state.filter === "done" && j.state !== "done") {
      return false;
    }
    if (state.filter === "error" && j.state !== "error" && j.state !== "cancelled") {
      return false;
    }
    if (host && j.host.toLowerCase() !== host) {
      return false;
    }
    if (q) {
      const hay = `${j.title} ${j.url} ${j.host} ${j.format}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

export function renderQueueList(state: QueueViewState, t: Messages): string {
  const filtered = filterQueueJobs(state);

  if (state.jobs.length === 0) {
    return `
      <div class="empty-state">
        <div class="empty-icon-badge">${icons.queue(22)}</div>
        <h3 class="empty-title">${escapeHtml(t.queue.emptyTitle)}</h3>
        <p class="empty-desc">${escapeHtml(t.queue.emptyBody)}</p>
      </div>
    `;
  }
  if (filtered.length === 0) {
    return `
      <div class="empty-state">
        <p class="empty-desc">${escapeHtml(t.queue.emptyFiltered)}</p>
      </div>
    `;
  }
  return `<div class="job-list">
    ${filtered
      .map((j) =>
        renderJobCard(j, t, {
          expandedLogs: state.expandedLogIds.has(j.id),
        }),
      )
      .join("")}
  </div>`;
}

export function renderQueueView(state: QueueViewState, t: Messages): string {
  const counts = {
    all: state.jobs.length,
    active: state.jobs.filter((j) => j.state === "running" || j.state === "queued").length,
    done: state.jobs.filter((j) => j.state === "done").length,
    error: state.jobs.filter((j) => j.state === "error" || j.state === "cancelled").length,
  };

  const hosts = Array.from(
    new Set(state.jobs.map((j) => j.host.trim()).filter((h) => h.length > 0)),
  ).sort((a, b) => a.localeCompare(b));

  const hasFinished = state.jobs.some(
    (j) => j.state === "done" || j.state === "error" || j.state === "cancelled",
  );

  const filterBtn = (id: QueueFilter, label: string, count: number, tip: string) => `
    <button type="button" class="btn-subtle ${state.filter === id ? "active" : ""}" data-queue-filter="${id}" data-tip="${escapeHtml(tip)}">
      <span>${escapeHtml(label)}</span>
      <span class="mono tabular" style="opacity:0.75;">${count}</span>
    </button>
  `;

  const searchBarHtml =
    state.jobs.length > 0
      ? `<div class="queue-search-row">
           <div class="queue-search-wrap">
             <span class="queue-search-icon">${icons.search(14)}</span>
             <input
               type="search"
               id="queue-search-input"
               class="queue-search-input"
               value="${escapeHtml(state.search)}"
               placeholder="${escapeHtml(t.queue.searchPlaceholder)}"
               aria-label="${escapeHtml(t.queue.searchPlaceholder)}"
             />
             <button
               type="button"
               id="queue-search-clear"
               class="queue-search-clear"
               aria-label="${escapeHtml(t.queue.clearSearch)}"
               ${state.search ? "" : 'style="display:none;"'}
             >${icons.x(13)}</button>
           </div>
           ${
             hosts.length >= 2
               ? `<select id="queue-host-filter" class="select-input" aria-label="${escapeHtml(t.queue.allHosts)}">
                    <option value="" ${state.hostFilter === "" ? "selected" : ""}>${escapeHtml(t.queue.allHosts)}</option>
                    ${hosts
                      .map(
                        (h) =>
                          `<option value="${escapeHtml(h)}" ${state.hostFilter === h ? "selected" : ""}>${escapeHtml(h)}</option>`,
                      )
                      .join("")}
                  </select>`
               : ""
           }
         </div>`
      : "";

  return `
    <div class="filter-bar">
      <div class="filter-pills" role="group" aria-label="Queue filters">
        ${filterBtn("all", t.queue.filterAll, counts.all, t.tips.queueFilterAll)}
        ${filterBtn("active", t.queue.filterActive, counts.active, t.tips.queueFilterActive)}
        ${filterBtn("done", t.queue.filterDone, counts.done, t.tips.queueFilterDone)}
        ${filterBtn("error", t.queue.filterError, counts.error, t.tips.queueFilterError)}
      </div>
      <div style="display:flex;gap:8px;">
        <button type="button" class="btn-subtle danger" id="btn-stop-all" data-tip="${escapeHtml(t.tips.queueStopAll)}" ${counts.active > 0 ? "" : "disabled"}>
          ${icons.stop(13)} ${escapeHtml(t.queue.stopAll)}
        </button>
        <button type="button" class="btn-subtle" id="btn-clear-finished" data-tip="${escapeHtml(t.tips.queueClearFinished)}" ${hasFinished ? "" : "disabled"}>
          ${icons.trash(13)} ${escapeHtml(t.queue.clearFinished)}
        </button>
      </div>
    </div>

    ${searchBarHtml}

    <div id="queue-list-region">
      ${renderQueueList(state, t)}
    </div>
  `;
}
