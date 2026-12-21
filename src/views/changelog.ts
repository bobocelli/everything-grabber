import {
  RELEASES,
  compareReleases,
  getPreviousVersion,
  pickText,
  type HighlightCategory,
  type ReleaseEntry,
} from "../data/changelog";
import type { Messages } from "../i18n";
import { icons } from "../ui/icons";
import { escapeHtml } from "../ui/utils";

export type ChangelogTab = "history" | "diff";

export interface ChangelogModalState {
  open: boolean;
  tab: ChangelogTab;
  fromVersion: string;
  toVersion: string;
}

export function createInitialChangelogState(currentVersion: string): ChangelogModalState {
  const latest = RELEASES[0]?.version ?? currentVersion;
  const knownCurrent = RELEASES.some((r) => r.version === currentVersion)
    ? currentVersion
    : latest;
  return {
    open: false,
    tab: "history",
    fromVersion: getPreviousVersion(knownCurrent),
    toVersion: knownCurrent,
  };
}

function categoryLabel(cat: HighlightCategory, t: Messages): string {
  switch (cat) {
    case "feature":
      return t.changelog.catFeature;
    case "ux":
      return t.changelog.catUx;
    case "engine":
      return t.changelog.catEngine;
    case "security":
      return t.changelog.catSecurity;
  }
}

function categoryIcon(cat: HighlightCategory): string {
  switch (cat) {
    case "feature":
      return icons.sparkles(14);
    case "ux":
      return icons.sliders(14);
    case "engine":
      return icons.download(14);
    case "security":
      return icons.check(14);
  }
}

function renderReleaseCard(
  rel: ReleaseEntry,
  idx: number,
  currentVersion: string,
  t: Messages,
): string {
  const lang = t.lang;
  const isCurrent = rel.version === currentVersion;
  const prev = RELEASES[idx + 1];

  const addedHtml = rel.added.length
    ? `
      <div class="cl-section">
        <h3 class="cl-section-title">${escapeHtml(t.changelog.added)}</h3>
        <ul class="cl-list">
          ${rel.added.map((item) => `<li>${escapeHtml(pickText(item, lang))}</li>`).join("")}
        </ul>
      </div>
    `
    : "";

  const changedHtml = rel.changed?.length
    ? `
      <div class="cl-section">
        <h3 class="cl-section-title">${escapeHtml(t.changelog.changed)}</h3>
        <ul class="cl-list">
          ${rel.changed.map((item) => `<li>${escapeHtml(pickText(item, lang))}</li>`).join("")}
        </ul>
      </div>
    `
    : "";

  const fixedHtml = rel.fixed?.length
    ? `
      <div class="cl-section">
        <h3 class="cl-section-title">${escapeHtml(t.changelog.fixed)}</h3>
        <ul class="cl-list">
          ${rel.fixed.map((item) => `<li>${escapeHtml(pickText(item, lang))}</li>`).join("")}
        </ul>
      </div>
    `
    : "";

  return `
    <article class="cl-release-card ${isCurrent ? "is-current" : ""}">
      <div class="cl-release-head">
        <div class="cl-release-meta">
          <span class="cl-version-tag mono tabular">v${escapeHtml(rel.version)}</span>
          ${isCurrent ? `<span class="badge done">${escapeHtml(t.changelog.currentBadge)}</span>` : ""}
          <span class="cl-date tabular">${escapeHtml(rel.date)}</span>
        </div>
        ${
          prev
            ? `<button type="button" class="btn-subtle cl-compare-quick" data-cl-compare-from="${escapeHtml(prev.version)}" data-cl-compare-to="${escapeHtml(rel.version)}">
                 ${icons.sparkles(13)} ${escapeHtml(t.changelog.compareWithPrev(prev.version))}
               </button>`
            : ""
        }
      </div>
      <p class="cl-tagline">${escapeHtml(pickText(rel.tagline, lang))}</p>
      ${addedHtml}
      ${changedHtml}
      ${fixedHtml}
    </article>
  `;
}

function renderDiffBody(state: ChangelogModalState, t: Messages): string {
  const lang = t.lang;
  const cmp = compareReleases(state.fromVersion, state.toVersion);

  const fromOptions = RELEASES.map(
    (r) =>
      `<option value="${escapeHtml(r.version)}" ${r.version === state.fromVersion ? "selected" : ""}>v${escapeHtml(r.version)} (${escapeHtml(r.date)})</option>`,
  ).join("");

  const toOptions = RELEASES.map(
    (r) =>
      `<option value="${escapeHtml(r.version)}" ${r.version === state.toVersion ? "selected" : ""}>v${escapeHtml(r.version)} (${escapeHtml(r.date)})</option>`,
  ).join("");

  const controlsHtml = `
    <div class="cl-diff-controls">
      <label class="cl-select-field">
        <span class="cl-select-label">${escapeHtml(t.changelog.fromLabel)}</span>
        <select id="cl-from-select" class="select-input mono tabular">${fromOptions}</select>
      </label>
      <span class="cl-diff-arrow" aria-hidden="true">→</span>
      <label class="cl-select-field">
        <span class="cl-select-label">${escapeHtml(t.changelog.toLabel)}</span>
        <select id="cl-to-select" class="select-input mono tabular">${toOptions}</select>
      </label>
    </div>
  `;

  if (cmp.sameVersion) {
    return `
      ${controlsHtml}
      <div class="empty-state" style="padding:36px 16px;">
        <div class="empty-icon">${icons.sparkles(24)}</div>
        <h2 class="empty-title">${escapeHtml(t.changelog.sameVersionTitle)}</h2>
        <p class="empty-desc">${escapeHtml(t.changelog.sameVersionBody)}</p>
      </div>
    `;
  }

  const highlightsHtml = cmp.highlights
    .map(
      (h) => `
        <div class="cl-highlight-card">
          <div class="cl-highlight-top">
            <span class="cl-cat-pill cat-${h.category}">
              ${categoryIcon(h.category)} ${escapeHtml(categoryLabel(h.category, t))}
            </span>
            <span class="cl-ver-chip mono tabular">v${escapeHtml(h.version)}</span>
          </div>
          <h3 class="cl-highlight-title">${escapeHtml(pickText(h.title, lang))}</h3>
          <p class="cl-highlight-detail">${escapeHtml(pickText(h.detail, lang))}</p>
        </div>
      `,
    )
    .join("");

  const allItemsHtml = cmp.releases
    .map(
      (rel) => `
        <div class="cl-diff-rel-group">
          <div class="cl-diff-rel-title mono tabular">v${escapeHtml(rel.version)} · ${escapeHtml(rel.date)}</div>
          <ul class="cl-list">
            ${rel.added.map((i) => `<li>${escapeHtml(pickText(i, lang))}</li>`).join("")}
            ${(rel.changed ?? []).map((i) => `<li>${escapeHtml(pickText(i, lang))}</li>`).join("")}
            ${(rel.fixed ?? []).map((i) => `<li>${escapeHtml(pickText(i, lang))}</li>`).join("")}
          </ul>
        </div>
      `,
    )
    .join("");

  return `
    ${controlsHtml}
    <div class="cl-diff-summary">
      <div class="cl-diff-summary-main">
        <strong class="mono tabular">v${escapeHtml(cmp.fromVersion)} → v${escapeHtml(cmp.toVersion)}</strong>
        <span>${escapeHtml(t.changelog.diffSummary(cmp.highlights.length, cmp.releases.length))}</span>
      </div>
      ${cmp.swapped ? `<span class="badge">${escapeHtml(t.changelog.autoOrdered)}</span>` : ""}
    </div>

    <div class="cl-highlights-grid">
      ${highlightsHtml}
    </div>

    <details class="settings-advanced" style="margin-top:14px;">
      <summary class="settings-advanced-summary">${icons.list(13)} ${escapeHtml(t.changelog.allChangesInRange(cmp.totalAdded + cmp.totalChanged + cmp.totalFixed))}</summary>
      <div class="settings-advanced-body" style="padding:12px 16px;">
        ${allItemsHtml}
      </div>
    </details>
  `;
}

export function renderChangelogDialogContent(
  state: ChangelogModalState,
  currentVersion: string,
  availableUpdateVersion: string | null,
  installingUpdate: boolean,
  t: Messages,
): string {
  const subtitle = availableUpdateVersion
    ? t.changelog.subtitleWithUpdate(currentVersion, availableUpdateVersion)
    : t.changelog.subtitle(currentVersion);

  const bodyHtml =
    state.tab === "diff"
      ? renderDiffBody(state, t)
      : `<div class="cl-timeline">
           ${RELEASES.map((rel, idx) => renderReleaseCard(rel, idx, currentVersion, t)).join("")}
         </div>`;

  return `
    <div class="picker-header">
      <div style="min-width:0;">
        <h1 id="changelog-dialog-title" class="picker-title">${escapeHtml(t.changelog.title)}</h1>
        <p class="picker-sub">${escapeHtml(subtitle)}</p>
      </div>
      <button type="button" class="btn-icon" id="cl-close-btn" aria-label="${escapeHtml(t.changelog.close)}">
        ${icons.x(16)}
      </button>
    </div>

    <div class="picker-toolbar">
      <div class="picker-toolbar-row">
        <div class="segmented" role="tablist" aria-label="${escapeHtml(t.changelog.title)}">
          <button type="button" role="tab" aria-selected="${state.tab === "history"}" class="seg-btn ${state.tab === "history" ? "active" : ""}" data-cl-tab="history">
            ${icons.clock(13)} ${escapeHtml(t.changelog.tabHistory)}
          </button>
          <button type="button" role="tab" aria-selected="${state.tab === "diff"}" class="seg-btn ${state.tab === "diff" ? "active" : ""}" data-cl-tab="diff">
            ${icons.sparkles(13)} ${escapeHtml(t.changelog.tabDiff)}
          </button>
        </div>
        ${
          state.tab === "history" && RELEASES.length >= 2
            ? `<button type="button" class="btn-subtle" id="cl-jump-latest-diff">
                 ${icons.sparkles(13)} ${escapeHtml(t.changelog.latestDiffCta(RELEASES[1].version, RELEASES[0].version))}
               </button>`
            : ""
        }
      </div>
    </div>

    <div class="picker-body cl-body">
      ${bodyHtml}
    </div>

    <div class="picker-footer">
      <span class="cl-footer-note tabular">${escapeHtml(t.changelog.releaseCount(RELEASES.length))}</span>
      <div style="display:flex;gap:8px;align-items:center;">
        ${
          availableUpdateVersion
            ? `<button type="button" class="btn-fluent-primary" id="cl-install-update-btn" ${installingUpdate ? "disabled" : ""}>
                 ${icons.download(14)} ${escapeHtml(installingUpdate ? t.settings.installingAppUpdate : t.settings.installAppUpdate(availableUpdateVersion))}
               </button>`
            : ""
        }
        <button type="button" class="btn-fluent-secondary" id="cl-done-btn">${escapeHtml(t.changelog.close)}</button>
      </div>
    </div>
  `;
}
