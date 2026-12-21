import type { Messages } from "../i18n";
import type { QueueJob } from "../types";
import { icons } from "../ui/icons";
import { escapeHtml } from "../ui/utils";
import { renderJobCard } from "./jobCard";

export type QueueFilter = "all" | "active" | "done" | "error";

export interface QueueViewState {
  jobs: QueueJob[];
  filter: QueueFilter;
  expandedLogIds: Set<number>;
}

export function renderQueueView(state: QueueViewState, t: Messages): string {
  const counts = {
    all: state.jobs.length,
    active: state.jobs.filter((j) => j.state === "running" || j.state === "queued").length,
    done: state.jobs.filter((j) => j.state === "done").length,
    error: state.jobs.filter((j) => j.state === "error" || j.state === "cancelled").length,
  };

  const filtered = state.jobs.filter((j) => {
    if (state.filter === "active") return j.state === "running" || j.state === "queued";
    if (state.filter === "done") return j.state === "done";
    if (state.filter === "error") return j.state === "error" || j.state === "cancelled";
    return true;
  });

  const hasFinished = state.jobs.some(
    (j) => j.state === "done" || j.state === "error" || j.state === "cancelled",
  );

  const filterBtn = (id: QueueFilter, label: string, count: number) => `
    <button type="button" class="btn-subtle ${state.filter === id ? "active" : ""}" data-queue-filter="${id}">
      <span>${escapeHtml(label)}</span>
      <span class="mono tabular" style="opacity:0.75;">${count}</span>
    </button>
  `;

  let listHtml = "";
  if (state.jobs.length === 0) {
    listHtml = `
      <div class="empty-state">
        <div class="empty-icon-badge">${icons.queue(22)}</div>
        <h3 class="empty-title">${escapeHtml(t.queue.emptyTitle)}</h3>
        <p class="empty-desc">${escapeHtml(t.queue.emptyBody)}</p>
      </div>
    `;
  } else if (filtered.length === 0) {
    listHtml = `
      <div class="empty-state">
        <p class="empty-desc">${escapeHtml(t.queue.emptyFiltered)}</p>
      </div>
    `;
  } else {
    listHtml = `<div class="job-list">
      ${filtered
        .map((j) =>
          renderJobCard(j, t, {
            expandedLogs: state.expandedLogIds.has(j.id),
          }),
        )
        .join("")}
    </div>`;
  }

  return `
    <div class="filter-bar">
      <div class="filter-pills" role="group" aria-label="Queue filters">
        ${filterBtn("all", t.queue.filterAll, counts.all)}
        ${filterBtn("active", t.queue.filterActive, counts.active)}
        ${filterBtn("done", t.queue.filterDone, counts.done)}
        ${filterBtn("error", t.queue.filterError, counts.error)}
      </div>
      <div style="display:flex;gap:8px;">
        <button type="button" class="btn-subtle danger" id="btn-stop-all" ${counts.active > 0 ? "" : "disabled"}>
          ${icons.stop(13)} ${escapeHtml(t.queue.stopAll)}
        </button>
        <button type="button" class="btn-subtle" id="btn-clear-finished" ${hasFinished ? "" : "disabled"}>
          ${icons.trash(13)} ${escapeHtml(t.queue.clearFinished)}
        </button>
      </div>
    </div>

    ${listHtml}
  `;
}
