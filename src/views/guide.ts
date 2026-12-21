import type { Messages } from "../i18n";
import { icons } from "../ui/icons";
import { escapeHtml } from "../ui/utils";

export type GuideTab = "start" | "extension" | "sites" | "tips";

export interface GuideModalState {
  open: boolean;
  tab: GuideTab;
}

export function createInitialGuideState(): GuideModalState {
  return {
    open: false,
    tab: "start",
  };
}

export const EXTENSION_RELEASES_URL =
  "https://github.com/bobocelli/omnigrab/releases/latest";

export function renderGuideDialogContent(
  state: GuideModalState,
  t: Messages,
  isMac: boolean,
): string {
  const g = t.guide;
  const mod = isMac ? "⌘" : "Ctrl";

  let bodyHtml = "";

  if (state.tab === "start") {
    bodyHtml = `
      <div class="guide-steps">
        <article class="guide-card">
          <div class="guide-card-head">
            <span class="guide-step-num mono tabular">1</span>
            <h3>${escapeHtml(g.startStep1Title)}</h3>
          </div>
          <p>${escapeHtml(g.startStep1Body)}</p>
          <div class="guide-card-actions">
            <button type="button" class="btn-subtle" data-guide-goto="settings">
              ${icons.settings(13)} ${escapeHtml(g.openSettingsBtn)}
            </button>
          </div>
        </article>

        <article class="guide-card">
          <div class="guide-card-head">
            <span class="guide-step-num mono tabular">2</span>
            <h3>${escapeHtml(g.startStep2Title)}</h3>
          </div>
          <p>${escapeHtml(g.startStep2Body)}</p>
        </article>

        <article class="guide-card">
          <div class="guide-card-head">
            <span class="guide-step-num mono tabular">3</span>
            <h3>${escapeHtml(g.startStep3Title)}</h3>
          </div>
          <p>${escapeHtml(g.startStep3Body)}</p>
        </article>
      </div>
    `;
  } else if (state.tab === "extension") {
    bodyHtml = `
      <div class="guide-banner">
        ${icons.plug(16)}
        <span>${escapeHtml(g.extIntro)}</span>
      </div>

      <div class="guide-steps">
        <article class="guide-card">
          <div class="guide-card-head">
            <span class="guide-step-num mono tabular">1</span>
            <h3>${escapeHtml(g.extStep1Title)}</h3>
          </div>
          <p>${escapeHtml(g.extStep1Body)}</p>
          <div class="guide-card-actions">
            <button type="button" class="btn-subtle active" data-guide-open-url="${escapeHtml(EXTENSION_RELEASES_URL)}">
              ${icons.external(13)} ${escapeHtml(g.openReleasesBtn)}
            </button>
            <button type="button" class="btn-subtle" data-guide-copy="${escapeHtml(EXTENSION_RELEASES_URL)}">
              ${icons.copy(13)} ${escapeHtml(g.copyLinkBtn)}
            </button>
          </div>
        </article>

        <article class="guide-card">
          <div class="guide-card-head">
            <span class="guide-step-num mono tabular">2</span>
            <h3>${escapeHtml(g.extStep2Title)}</h3>
          </div>
          <ol class="guide-ol">
            <li>${escapeHtml(g.extStep2Li1)}</li>
            <li>${escapeHtml(g.extStep2Li2)}</li>
            <li>${escapeHtml(g.extStep2Li3)}</li>
          </ol>
          <div class="guide-card-actions">
            <button type="button" class="btn-subtle" data-guide-copy="chrome://extensions">
              ${icons.copy(13)} ${escapeHtml(g.copyChromeExtBtn)}
            </button>
            <button type="button" class="btn-subtle" data-guide-copy="edge://extensions">
              ${icons.copy(13)} ${escapeHtml(g.copyEdgeExtBtn)}
            </button>
          </div>
        </article>

        <article class="guide-card">
          <div class="guide-card-head">
            <span class="guide-step-num mono tabular">3</span>
            <h3>${escapeHtml(g.extStep3Title)}</h3>
          </div>
          <p>${escapeHtml(g.extStep3Body)}</p>
          <div class="guide-card-actions">
            <button type="button" class="btn-subtle active" data-guide-goto="settings-ext">
              ${icons.plug(13)} ${escapeHtml(g.goToPairingBtn)}
            </button>
          </div>
        </article>
      </div>
    `;
  } else if (state.tab === "sites") {
    bodyHtml = `
      <div class="guide-steps">
        <article class="guide-card">
          <div class="guide-card-head">
            <span class="guide-icon-badge">${icons.plug(15)}</span>
            <h3>${escapeHtml(g.sitesLoginTitle)}</h3>
          </div>
          <p>${escapeHtml(g.sitesLoginBody)}</p>
        </article>

        <article class="guide-card">
          <div class="guide-card-head">
            <span class="guide-icon-badge">${icons.alert(15)}</span>
            <h3>${escapeHtml(g.sitesBotTitle)}</h3>
          </div>
          <p>${escapeHtml(g.sitesBotBody)}</p>
        </article>

        <article class="guide-card">
          <div class="guide-card-head">
            <span class="guide-icon-badge">${icons.clock(15)}</span>
            <h3>${escapeHtml(g.sitesLimitsTitle)}</h3>
          </div>
          <p>${escapeHtml(g.sitesLimitsBody)}</p>
        </article>
      </div>
    `;
  } else {
    const shortcuts = [
      { keys: `${mod}+1 … 4`, desc: g.scSwitchViews },
      { keys: `${mod}+L`, desc: g.scFocusUrl },
      { keys: `${mod}+Shift+V`, desc: g.scPasteGrab },
      { keys: "Esc", desc: g.scEsc },
    ];
    bodyHtml = `
      <div class="guide-steps">
        <article class="guide-card">
          <div class="guide-card-head">
            <span class="guide-icon-badge">${icons.terminal(15)}</span>
            <h3>${escapeHtml(g.tipsShortcutsTitle)}</h3>
          </div>
          <div class="guide-kbd-grid">
            ${shortcuts
              .map(
                (s) => `
                  <div class="guide-kbd-row">
                    <kbd class="guide-kbd mono">${escapeHtml(s.keys)}</kbd>
                    <span>${escapeHtml(s.desc)}</span>
                  </div>
                `,
              )
              .join("")}
          </div>
        </article>

        <article class="guide-card">
          <div class="guide-card-head">
            <span class="guide-icon-badge">${icons.retry(15)}</span>
            <h3>${escapeHtml(g.tipsTroubleshootTitle)}</h3>
          </div>
          <ul class="cl-list">
            <li>${escapeHtml(g.tipsTroubleshoot1)}</li>
            <li>${escapeHtml(g.tipsTroubleshoot2)}</li>
            <li>${escapeHtml(g.tipsTroubleshoot3)}</li>
          </ul>
        </article>
      </div>
    `;
  }

  return `
    <div class="picker-header">
      <div style="min-width:0;">
        <h1 id="guide-dialog-title" class="picker-title">${escapeHtml(g.title)}</h1>
        <p class="picker-sub">${escapeHtml(g.subtitle)}</p>
      </div>
      <button type="button" class="btn-icon" id="guide-close-btn" aria-label="${escapeHtml(g.close)}" data-tip="${escapeHtml(g.close)}">
        ${icons.x(16)}
      </button>
    </div>

    <div class="picker-toolbar">
      <div class="picker-toolbar-row" style="justify-content:space-between;">
        <div class="segmented" role="tablist" aria-label="${escapeHtml(g.title)}">
          <button type="button" role="tab" aria-selected="${state.tab === "start"}" class="segmented-btn ${state.tab === "start" ? "active" : ""}" data-guide-tab="start">
            ${icons.sparkles(13)} ${escapeHtml(g.tabStart)}
          </button>
          <button type="button" role="tab" aria-selected="${state.tab === "extension"}" class="segmented-btn ${state.tab === "extension" ? "active" : ""}" data-guide-tab="extension">
            ${icons.plug(13)} ${escapeHtml(g.tabExtension)}
          </button>
          <button type="button" role="tab" aria-selected="${state.tab === "sites"}" class="segmented-btn ${state.tab === "sites" ? "active" : ""}" data-guide-tab="sites">
            ${icons.link(13)} ${escapeHtml(g.tabSites)}
          </button>
          <button type="button" role="tab" aria-selected="${state.tab === "tips"}" class="segmented-btn ${state.tab === "tips" ? "active" : ""}" data-guide-tab="tips">
            ${icons.help(13)} ${escapeHtml(g.tabTips)}
          </button>
        </div>
      </div>
    </div>

    <div class="picker-body guide-body">${bodyHtml}</div>

    <div class="picker-footer">
      <span class="cl-footer-note">${escapeHtml(g.footerNote)}</span>
      <button type="button" class="btn-fluent-secondary" id="guide-done-btn">${escapeHtml(g.close)}</button>
    </div>
  `;
}
