import {
  formatBytes,
  formatNumber,
  formatWeekdayShort,
  type Messages,
} from "../i18n";
import type { StatsSnapshot } from "../types";
import { gemSvg, icons } from "../ui/icons";
import { escapeHtml } from "../ui/utils";

export function renderProfileView(
  stats: StatsSnapshot,
  t: Messages,
  isPreview: boolean,
): string {
  const sampleBanner = isPreview
    ? `<div class="preview-notice" data-sample="true">${escapeHtml(t.common.previewSampleNotice)}</div>`
    : "";

  if (stats.totals.files === 0) {
    return `
      ${sampleBanner}
      <div class="empty-state" style="padding:48px 24px;">
        <div class="empty-icon-badge">${icons.profile(24)}</div>
        <h2 class="empty-title">${escapeHtml(t.profile.emptyStateTitle)}</h2>
        <p class="empty-desc">${escapeHtml(t.profile.emptyStateBody)}</p>
      </div>
    `;
  }

  const todayTotal =
    stats.today.video +
    stats.today.gif +
    stats.today.picture +
    stats.today.audio +
    stats.today.other;

  const totalFiles = Math.max(1, stats.totals.files);
  const segs = [
    { key: "video", label: t.profile.video, count: stats.totals.video, color: "var(--cat-blue-fg)" },
    { key: "picture", label: t.profile.picture, count: stats.totals.picture, color: "var(--cat-teal-fg)" },
    { key: "gif", label: t.profile.gif, count: stats.totals.gif, color: "var(--cat-green-fg)" },
    { key: "audio", label: t.profile.audio, count: stats.totals.audio, color: "var(--cat-orange-fg)" },
    { key: "other", label: t.profile.other, count: stats.totals.other, color: "var(--cat-amber-fg)" },
  ].filter((s) => s.count > 0);

  const maxWeek = Math.max(1, ...stats.week.map((d) => d.files));
  const maxHost = Math.max(1, ...stats.topHosts.map((h) => h.files));
  const ownedGems = stats.gems.filter((g) => g.owned).length;

  return `
    ${sampleBanner}

    <div class="profile-hero-grid">
      <section class="card hero-stat-card">
        <div>
          <p class="eyebrow">${escapeHtml(t.profile.totalFiles)}</p>
          <div class="hero-stat-main" style="margin-top:6px;">
            <span class="kpi-big tabular">${formatNumber(stats.totals.files, t.lang)}</span>
            <span class="kpi-unit tabular">· ${formatBytes(stats.totals.bytes)}</span>
            ${
              stats.first
                ? `<span class="badge mono" style="margin-left:auto;">${escapeHtml(t.profile.since(stats.first))}</span>`
                : ""
            }
          </div>
        </div>

        <div class="hero-sub-metrics">
          <div class="mini-metric">
            <span class="mini-metric-val tabular">${formatNumber(todayTotal, t.lang)}</span>
            <span class="mini-metric-lbl">${escapeHtml(t.profile.today)}</span>
          </div>
          <div class="mini-metric">
            <span class="mini-metric-val tabular">${formatNumber(stats.bestDayFiles, t.lang)}</span>
            <span class="mini-metric-lbl">${escapeHtml(t.profile.bestDay)}</span>
          </div>
          <div class="mini-metric">
            <span class="mini-metric-val tabular">${formatNumber(stats.albums, t.lang)}</span>
            <span class="mini-metric-lbl">${escapeHtml(t.profile.albums)}</span>
          </div>
        </div>
      </section>

      <section class="card hero-stat-card">
        <div>
          <p class="eyebrow">${escapeHtml(t.profile.streak)}</p>
          <div class="hero-stat-main" style="margin-top:6px;">
            <span class="kpi-big tabular">${formatNumber(stats.streak, t.lang)}</span>
            <span class="kpi-unit">${escapeHtml(t.profile.streakDays(stats.streak).replace(/^\d+\s*/, ""))}</span>
          </div>
        </div>

        <div style="display:flex;flex-direction:column;gap:8px;">
          <p class="eyebrow">${escapeHtml(t.profile.breakdownTitle)}</p>
          <div class="breakdown-bar" aria-label="${escapeHtml(t.profile.breakdownTitle)}">
            ${segs
              .map(
                (s) =>
                  `<div class="breakdown-seg ${s.key}" style="width:${((s.count / totalFiles) * 100).toFixed(2)}%" title="${escapeHtml(s.label)}: ${s.count}"></div>`,
              )
              .join("")}
          </div>
          <div class="breakdown-legend">
            ${segs
              .map(
                (s) =>
                  `<span class="legend-item">
                     <span class="legend-dot" style="background:${s.color}"></span>
                     <span>${escapeHtml(s.label)}</span>
                     <strong class="mono tabular">${formatNumber(s.count, t.lang)}</strong>
                   </span>`,
              )
              .join("")}
          </div>
        </div>
      </section>
    </div>

    <div class="profile-mid-grid">
      <section class="card">
        <div class="section-header" style="margin-top:0;">
          <h2 class="section-title">${escapeHtml(t.profile.weeklyTitle)}</h2>
          <span style="font-size:11.5px;color:var(--text-muted);">${escapeHtml(t.profile.weeklySubtitle)}</span>
        </div>
        <div class="week-chart" role="img" aria-label="${escapeHtml(t.profile.weeklyTitle)}">
          ${stats.week
            .map((day) => {
              const pct = day.files > 0 ? Math.max(8, Math.round((day.files / maxWeek) * 100)) : 4;
              const lbl = formatWeekdayShort(day.date, day.label, t.lang);
              return `
                <div class="week-col" title="${escapeHtml(day.date)}: ${day.files}">
                  <span class="week-val tabular">${day.files}</span>
                  <div class="week-bar-wrap">
                    <div class="week-bar" style="height:${pct}%;opacity:${day.files > 0 ? 1 : 0.22};"></div>
                  </div>
                  <span class="week-lbl">${escapeHtml(lbl)}</span>
                </div>
              `;
            })
            .join("")}
        </div>
      </section>

      <section class="card">
        <div class="section-header" style="margin-top:0;margin-bottom:10px;">
          <h2 class="section-title">${escapeHtml(t.profile.topSitesTitle)}</h2>
        </div>
        ${
          stats.topHosts.length === 0
            ? `<p style="font-size:12.5px;color:var(--text-muted);margin:0;">${escapeHtml(t.profile.topSitesEmpty)}</p>`
            : `<div class="host-list">
                ${stats.topHosts
                  .slice(0, 6)
                  .map((h) => {
                    const pct = Math.max(6, Math.round((h.files / maxHost) * 100));
                    return `
                      <div class="host-row">
                        <div class="host-row-top">
                          <span class="host-name">${escapeHtml(h.host)}</span>
                          <span class="mono tabular" style="font-size:11.5px;color:var(--text-secondary);">${formatNumber(h.files, t.lang)}</span>
                        </div>
                        <div class="host-bar-track">
                          <div class="host-bar-fill" style="width:${pct}%"></div>
                        </div>
                      </div>
                    `;
                  })
                  .join("")}
              </div>`
        }
      </section>
    </div>

    <section class="card">
      <div class="section-header" style="margin-top:0;margin-bottom:12px;">
        <h2 class="section-title">${icons.sparkles(15)} ${escapeHtml(t.profile.gemsTitle)}</h2>
        <span class="badge mono tabular">${escapeHtml(t.profile.gemsUnlocked(ownedGems, stats.gems.length))}</span>
      </div>
      <div class="gems-grid">
        ${stats.gems
          .map((gem) => {
            const loc = t.profile.gems[gem.id];
            const name = loc?.name ?? gem.name;
            const how = loc?.how ?? gem.how;
            return `
              <article class="gem-card ${gem.owned ? "owned" : ""}">
                ${gemSvg(gem.palette, gem.owned)}
                <div class="gem-info">
                  <span class="gem-name">${escapeHtml(name)}</span>
                  <span class="gem-how">${escapeHtml(how)}</span>
                </div>
              </article>
            `;
          })
          .join("")}
      </div>
    </section>
  `;
}
