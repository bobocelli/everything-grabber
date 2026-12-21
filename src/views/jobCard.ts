import { formatBytes, formatEta, formatSpeed, type Messages } from "../i18n";
import type { QueueJob } from "../types";
import { icons } from "../ui/icons";
import { escapeHtml } from "../ui/utils";

function tileCategory(job: QueueJob): { cls: string; icon: string; tag: string } {
  const fmt = job.format.toLowerCase();
  if (fmt.startsWith("audio")) {
    return { cls: "cat-audio", icon: icons.audio(20), tag: "AUD" };
  }
  if (
    job.route === "direct_image" ||
    job.route === "gallery" ||
    job.route === "youtube_post" ||
    fmt.startsWith("image")
  ) {
    return { cls: "cat-image", icon: icons.image(20), tag: "IMG" };
  }
  if (
    job.route === "direct_file" ||
    job.route === "mega_file" ||
    job.route === "mega_folder"
  ) {
    return { cls: "cat-file", icon: icons.file(20), tag: "FILE" };
  }
  return { cls: "cat-video", icon: icons.video(20), tag: "VID" };
}

function stateBadge(job: QueueJob, t: Messages): string {
  switch (job.state) {
    case "running":
      return `<span class="badge running">${icons.download(11)} ${escapeHtml(t.queue.stateRunning)}</span>`;
    case "queued":
      return `<span class="badge">${icons.clock(11)} ${escapeHtml(t.queue.stateQueued)}</span>`;
    case "done":
      return `<span class="badge done">${icons.check(11)} ${escapeHtml(t.queue.stateDone)}</span>`;
    case "error":
      return `<span class="badge error">${icons.alert(11)} ${escapeHtml(t.queue.stateError)}</span>`;
    case "cancelled":
      return `<span class="badge warn">${icons.stop(11)} ${escapeHtml(t.queue.stateCancelled)}</span>`;
  }
}

export function renderJobCard(
  job: QueueJob,
  t: Messages,
  opts: { expandedLogs: boolean; compact?: boolean },
): string {
  const cat = tileCategory(job);
  const isActive = job.state === "running" || job.state === "queued";
  const pct = Math.max(0, Math.min(100, Math.round(job.percent)));
  const indeterminate = job.state === "running" && pct <= 0;
  const speed = formatSpeed(job.speedBps);
  const eta = formatEta(job.etaSecs);
  const routeLabel = t.routes[job.route] ?? job.route;
  const formatLabel = t.formats[job.format] ?? job.format;

  const metaParts: string[] = [];
  if (job.host) metaParts.push(escapeHtml(job.host));
  metaParts.push(escapeHtml(routeLabel));
  if (!opts.compact) metaParts.push(escapeHtml(formatLabel));

  if (job.state === "running") {
    if (job.totalFiles > 1) {
      metaParts.push(
        `<span class="mono tabular">${escapeHtml(t.queue.filesProgress(job.completedFiles, job.totalFiles))}</span>`,
      );
    }
    if (job.totalBytes && job.totalBytes > 0) {
      metaParts.push(
        `<span class="mono tabular">${formatBytes(job.downloadedBytes)} / ${formatBytes(job.totalBytes)}</span>`,
      );
    } else if (job.downloadedBytes > 0) {
      metaParts.push(`<span class="mono tabular">${formatBytes(job.downloadedBytes)}</span>`);
    }
    if (speed) metaParts.push(`<span class="mono tabular">${speed}</span>`);
    if (eta) metaParts.push(`<span class="mono tabular">ETA ${eta}</span>`);
    if (pct > 0) metaParts.push(`<span class="mono tabular">${pct}%</span>`);
  } else if (job.state === "done") {
    const count = job.filesSaved.length || job.completedFiles || 1;
    metaParts.push(`<span class="tabular">${escapeHtml(t.queue.filesSaved(count))}</span>`);
    if (job.downloadedBytes > 0) {
      metaParts.push(`<span class="mono tabular">${formatBytes(job.downloadedBytes)}</span>`);
    }
  } else if (job.status) {
    metaParts.push(escapeHtml(job.status));
  }

  const tileHtml = job.thumb
    ? `<img src="${escapeHtml(job.thumb)}" alt="${escapeHtml(job.title)}" loading="lazy" /><span class="job-tile-tag">${cat.tag}</span>`
    : `${cat.icon}<span class="job-tile-tag">${cat.tag}</span>`;

  const progressHtml = isActive
    ? `<div class="progress-track" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100">
         <div class="progress-fill ${indeterminate ? "indeterminate" : ""}" style="${indeterminate ? "" : `width:${pct}%`}"></div>
       </div>`
    : "";

  const errorHtml =
    job.state === "error" && job.error
      ? `<div class="job-error-box">
           ${icons.alert(15)}
           <span style="flex:1;">${escapeHtml(job.error)}</span>
           <button type="button" class="btn-subtle" data-action="copy-error" data-job-id="${job.id}" data-tip="${escapeHtml(t.tips.jobCopyError)}" style="height:24px;padding:0 8px;font-size:11px;flex-shrink:0;">${icons.copy(12)} ${escapeHtml(t.queue.copyError)}</button>
         </div>`
      : "";

  const logsHtml = opts.expandedLogs
    ? `<div class="job-log-drawer">
         <div class="job-log-header">
           <span>${escapeHtml(t.queue.logs)} (${job.logs.length})</span>
           ${
             job.logs.length > 0
               ? `<button type="button" class="btn-subtle" data-action="copy-logs" data-job-id="${job.id}" data-tip="${escapeHtml(t.tips.jobCopyLogs)}" style="height:24px;padding:0 8px;font-size:11px;">${icons.copy(12)} ${escapeHtml(t.queue.copyLogs)}</button>`
               : ""
           }
         </div>
         <pre class="job-log-pre">${job.logs.length > 0 ? escapeHtml(job.logs.join("\n")) : escapeHtml(t.queue.noLogs)}</pre>
       </div>`
    : "";

  const actions: string[] = [];
  if (isActive) {
    actions.push(
      `<button type="button" class="btn-icon danger" data-action="cancel-job" data-job-id="${job.id}" aria-label="${escapeHtml(t.queue.stop)}" data-tip="${escapeHtml(t.tips.jobStop)}">${icons.stop(14)}</button>`,
    );
  }
  if (job.state === "error" || job.state === "cancelled") {
    actions.push(
      `<button type="button" class="btn-icon" data-action="retry-job" data-job-id="${job.id}" aria-label="${escapeHtml(t.queue.retry)}" data-tip="${escapeHtml(t.tips.jobRetry)}">${icons.retry(14)}</button>`,
    );
  }
  if (job.state === "done" && job.destination) {
    actions.push(
      `<button type="button" class="btn-icon" data-action="open-job-folder" data-path="${escapeHtml(job.destination)}" aria-label="${escapeHtml(t.queue.openFolder)}" data-tip="${escapeHtml(t.tips.jobOpenFolder)}">${icons.folder(14)}</button>`,
    );
  }
  if (!opts.compact) {
    actions.push(
      `<button type="button" class="btn-icon" data-action="copy-link" data-job-id="${job.id}" aria-label="${escapeHtml(t.queue.copyLink)}" data-tip="${escapeHtml(t.tips.jobCopyLink)}">${icons.link(14)}</button>`,
    );
    actions.push(
      `<button type="button" class="btn-icon ${opts.expandedLogs ? "active" : ""}" data-action="toggle-logs" data-job-id="${job.id}" aria-label="${escapeHtml(t.queue.logs)}" data-tip="${escapeHtml(t.tips.jobLogs)}" aria-expanded="${opts.expandedLogs}">${icons.terminal(14)}</button>`,
    );
    if (!isActive) {
      actions.push(
        `<button type="button" class="btn-icon danger" data-action="remove-job" data-job-id="${job.id}" aria-label="${escapeHtml(t.queue.remove)}" data-tip="${escapeHtml(t.tips.jobRemove)}">${icons.trash(14)}</button>`,
      );
    }
  }

  const dblAttr =
    job.state === "done" && job.destination
      ? ` data-dbl-open="${escapeHtml(job.destination)}" title="${escapeHtml(t.queue.openFolder)}"`
      : "";

  return `
    <article class="job-card ${job.state === "running" ? "running" : ""}" data-job-card="${job.id}"${dblAttr}>
      <div class="job-main">
        <div class="job-tile ${cat.cls}">${tileHtml}</div>
        <div class="job-body">
          <div class="job-top">
            <h3 class="job-title" title="${escapeHtml(job.title || job.url)}">${escapeHtml(job.title || job.url)}</h3>
            ${stateBadge(job, t)}
          </div>
          <div class="job-meta">${metaParts.join('<span class="job-meta-sep">·</span>')}</div>
        </div>
        <div class="job-actions">${actions.join("")}</div>
      </div>
      ${progressHtml}
      ${errorHtml}
      ${logsHtml}
    </article>
  `;
}
