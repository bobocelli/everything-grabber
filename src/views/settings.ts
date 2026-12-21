import type { Messages } from "../i18n";
import type {
  ApiStatus,
  AppConfig,
  AppInfo,
  EngineInstallProgress,
  EngineStatus,
} from "../types";
import { icons } from "../ui/icons";
import { escapeHtml, getSystemTheme } from "../ui/utils";

export interface SettingsViewState {
  info: AppInfo;
  config: AppConfig;
  formats: string[];
  engines: EngineStatus[];
  engineProgress: Map<string, EngineInstallProgress>;
  enginesUpToDate: Set<string>;
  apiStatus: ApiStatus;
  cleaningLeftovers: boolean;
  updaterConfigured: boolean;
  checkingUpdate: boolean;
  availableUpdateVersion: string | null;
  installingUpdate: boolean;
}

const YT_CLIENTS = ["Auto", "Web", "Android", "iOS", "TV"];
const COOKIE_BROWSERS = ["None", "Chrome", "Edge", "Brave", "Firefox"];

export function renderSettingsView(state: SettingsViewState, t: Messages): string {
  const sysThemeLabel =
    getSystemTheme() === "dark" ? t.settings.themeDark : t.settings.themeLight;

  const formatOptions = state.formats
    .map((f) => {
      const label = t.formats[f] ?? f;
      return `<option value="${escapeHtml(f)}" ${f === state.config.format ? "selected" : ""}>${escapeHtml(label)}</option>`;
    })
    .join("");

  const ytClientOptions = YT_CLIENTS.map(
    (c) =>
      `<option value="${c}" ${c === state.config.yt_client ? "selected" : ""}>${c}</option>`,
  ).join("");

  const cookieOptions = COOKIE_BROWSERS.map((b) => {
    const label = b === "None" ? t.settings.cookiesNone : b;
    return `<option value="${b}" ${b === state.config.cookies ? "selected" : ""}>${escapeHtml(label)}</option>`;
  }).join("");

  const enginesHtml = state.engines
    .map((e) => {
      const prog = state.engineProgress.get(e.id);
      const isInstalling =
        e.installing ||
        (prog !== undefined &&
          ["starting", "downloading", "extracting", "verifying"].includes(prog.stage));

      const sourceLabel =
        e.source === "managed"
          ? t.settings.engineManaged
          : e.source === "system"
            ? t.settings.engineSystem
            : e.source === "custom"
              ? t.settings.engineCustom
              : t.settings.engineMissing;

      const statusBadge = e.available
        ? `<span class="badge done">${icons.check(11)} ${escapeHtml(sourceLabel)}${e.version ? ` · ${escapeHtml(e.version)}` : ""}</span>`
        : `<span class="badge ${e.required ? "error" : ""}">${escapeHtml(t.settings.engineMissing)}</span>`;

      const progHtml =
        prog && isInstalling
          ? `<div class="engine-progress-line">
               <span>${escapeHtml(prog.message)}${prog.percent !== null ? ` (${prog.percent}%)` : ""}</span>
               <div class="progress-track">
                 <div class="progress-fill ${prog.percent === null ? "indeterminate" : ""}" style="${prog.percent !== null ? `width:${prog.percent}%` : ""}"></div>
               </div>
             </div>`
          : prog && prog.stage === "error"
            ? `<div style="margin-top:5px;font-size:11.5px;color:var(--danger);">${escapeHtml(prog.message)}</div>`
            : "";

      return `
        <div class="engine-row">
          <div class="setting-info">
            <div class="engine-title-line">
              <strong style="font-size:13px;">${escapeHtml(e.name)}</strong>
              <span class="badge">${escapeHtml(e.required ? t.settings.engineRequired : t.settings.engineOptional)}</span>
              ${statusBadge}
            </div>
            <span class="setting-hint">${escapeHtml(e.description)}</span>
            ${progHtml}
          </div>
          <div class="setting-control">
            ${
              isInstalling
                ? `<button type="button" class="btn-subtle danger" data-engine-cancel="${escapeHtml(e.id)}">${escapeHtml(t.settings.cancel)}</button>`
                : e.available && state.enginesUpToDate.has(e.id)
                  ? `<span class="badge done engine-uptodate-pill" data-tip="${escapeHtml(t.tips.settingsEngineUpToDate(e.name))}">${icons.check(12)} ${escapeHtml(t.settings.engineUpToDate)}</span>`
                  : e.canAutoInstall
                    ? `<button type="button" class="btn-subtle ${e.available ? "" : "active"}" data-engine-install="${escapeHtml(e.id)}" data-tip="${escapeHtml(e.available ? t.tips.settingsEngineUpdate(e.name) : t.tips.settingsEngineInstall(e.name))}">
                         ${icons.download(13)} ${escapeHtml(e.available ? t.settings.update : t.settings.install)}
                       </button>`
                    : ""
            }
            ${
              !isInstalling && e.canUninstall
                ? `<button type="button" class="btn-icon danger" data-engine-uninstall="${escapeHtml(e.id)}" aria-label="${escapeHtml(t.settings.remove)}" data-tip="${escapeHtml(t.tips.settingsEngineRemove(e.name))}">${icons.trash(14)}</button>`
                : ""
            }
          </div>
        </div>
      `;
    })
    .join("");

  const pairingActive = state.apiStatus.pairingLeft > 0;

  return `
    <div class="settings-group">
      <h2 class="eyebrow">${escapeHtml(t.settings.groupGeneral)}</h2>
      <div class="card settings-card">
        <div class="setting-row">
          <div class="setting-info">
            <label for="set-download-dir" class="setting-label">${escapeHtml(t.settings.downloadDir)}</label>
            <span class="setting-hint">${escapeHtml(t.settings.downloadDirHint)}</span>
          </div>
          <div class="setting-control">
            <input type="text" id="set-download-dir" class="path-input" value="${escapeHtml(state.config.download_dir)}" readonly />
            <button type="button" class="btn-subtle" id="set-browse-dir" data-tip="${escapeHtml(t.tips.settingsBrowseDir)}">${escapeHtml(t.settings.browse)}</button>
            <button type="button" class="btn-icon" id="set-open-dir" aria-label="${escapeHtml(t.settings.open)}" data-tip="${escapeHtml(t.tips.settingsOpenDir)}">${icons.folder(14)}</button>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-info">
            <label for="set-language" class="setting-label">${escapeHtml(t.settings.language)}</label>
            <span class="setting-hint">${escapeHtml(t.settings.languageHint)}</span>
          </div>
          <div class="setting-control">
            <select id="set-language" class="select-input">
              <option value="auto" ${state.config.language === "auto" ? "selected" : ""}>${escapeHtml(t.settings.langAuto)}</option>
              <option value="it" ${state.config.language === "it" ? "selected" : ""}>${escapeHtml(t.settings.langIt)}</option>
              <option value="en" ${state.config.language === "en" ? "selected" : ""}>${escapeHtml(t.settings.langEn)}</option>
            </select>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-info">
            <span class="setting-label">${escapeHtml(t.settings.theme)}</span>
            <span class="setting-hint">${escapeHtml(t.settings.themeHint)}</span>
          </div>
          <div class="setting-control">
            <div class="segmented" role="group" aria-label="${escapeHtml(t.settings.theme)}">
              <button type="button" class="segmented-btn ${state.config.theme === "auto" ? "active" : ""}" data-theme-pref="auto">
                ${escapeHtml(t.settings.themeAuto(sysThemeLabel))}
              </button>
              <button type="button" class="segmented-btn ${state.config.theme === "light" ? "active" : ""}" data-theme-pref="light">
                ${escapeHtml(t.settings.themeLight)}
              </button>
              <button type="button" class="segmented-btn ${state.config.theme === "dark" ? "active" : ""}" data-theme-pref="dark">
                ${escapeHtml(t.settings.themeDark)}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="settings-group">
      <h2 class="eyebrow">${escapeHtml(t.settings.groupDownloads)}</h2>
      <div class="card settings-card">
        <div class="setting-row">
          <div class="setting-info">
            <label for="set-default-format" class="setting-label">${escapeHtml(t.settings.defaultFormat)}</label>
          </div>
          <div class="setting-control">
            <select id="set-default-format" class="select-input">${formatOptions}</select>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-info">
            <label for="set-turbo" class="setting-label">${escapeHtml(t.settings.turbo)}</label>
            <span class="setting-hint">${escapeHtml(t.settings.turboHint)}</span>
          </div>
          <div class="setting-control">
            <label class="switch">
              <input type="checkbox" id="set-turbo" ${state.config.turbo ? "checked" : ""} />
              <span class="switch-track"></span>
            </label>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-info">
            <label for="set-parallel" class="setting-label">${escapeHtml(t.settings.parallel)}</label>
            <span class="setting-hint">${escapeHtml(t.settings.parallelHint)}</span>
          </div>
          <div class="setting-control">
            <div class="segmented" role="group" aria-label="${escapeHtml(t.settings.parallel)}">
              ${[1, 2, 3, 4, 6]
                .map(
                  (n) =>
                    `<button type="button" class="segmented-btn mono tabular ${state.config.parallel === n ? "active" : ""}" data-parallel="${n}">${n}</button>`,
                )
                .join("")}
            </div>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-info">
            <label for="set-pick-files" class="setting-label">${escapeHtml(t.settings.pickFiles)}</label>
            <span class="setting-hint">${escapeHtml(t.settings.pickFilesHint)}</span>
          </div>
          <div class="setting-control">
            <label class="switch">
              <input type="checkbox" id="set-pick-files" ${state.config.pick_files ? "checked" : ""} />
              <span class="switch-track"></span>
            </label>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-info">
            <label for="set-playlist" class="setting-label">${escapeHtml(t.settings.playlistDefault)}</label>
            <span class="setting-hint">${escapeHtml(t.settings.playlistDefaultHint)}</span>
          </div>
          <div class="setting-control">
            <label class="switch">
              <input type="checkbox" id="set-playlist" ${state.config.playlist ? "checked" : ""} />
              <span class="switch-track"></span>
            </label>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-info">
            <label for="set-type-subfolders" class="setting-label">${escapeHtml(t.settings.typeSubfolders)}</label>
            <span class="setting-hint">${escapeHtml(t.settings.typeSubfoldersHint)}</span>
          </div>
          <div class="setting-control">
            <label class="switch">
              <input type="checkbox" id="set-type-subfolders" ${state.config.type_subfolders ? "checked" : ""} />
              <span class="switch-track"></span>
            </label>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-info">
            <label for="set-clean-stop" class="setting-label">${escapeHtml(t.settings.cleanOnStop)}</label>
            <span class="setting-hint">${escapeHtml(t.settings.cleanOnStopHint)}</span>
          </div>
          <div class="setting-control">
            <button type="button" class="btn-subtle" id="set-cleanup-now" data-tip="${escapeHtml(t.tips.settingsCleanupNow)}" ${state.cleaningLeftovers ? "disabled" : ""}>
              ${icons.trash(13)} ${escapeHtml(t.settings.cleanupNow)}
            </button>
            <label class="switch">
              <input type="checkbox" id="set-clean-stop" ${state.config.clean_on_stop ? "checked" : ""} />
              <span class="switch-track"></span>
            </label>
          </div>
        </div>

        <details class="settings-advanced">
          <summary class="settings-advanced-summary">${icons.sliders(13)} ${escapeHtml(t.settings.advancedGroup)}</summary>
          <div class="settings-advanced-body">
            <div class="setting-row">
              <div class="setting-info">
                <label for="set-yt-client" class="setting-label">${escapeHtml(t.settings.ytClient)}</label>
                <span class="setting-hint">${escapeHtml(t.settings.ytClientHint)}</span>
              </div>
              <div class="setting-control">
                <select id="set-yt-client" class="select-input">${ytClientOptions}</select>
              </div>
            </div>

            <div class="setting-row">
              <div class="setting-info">
                <label for="set-cookies" class="setting-label">${escapeHtml(t.settings.cookies)}</label>
                <span class="setting-hint">${escapeHtml(t.settings.cookiesHint)}</span>
              </div>
              <div class="setting-control">
                <select id="set-cookies" class="select-input">${cookieOptions}</select>
              </div>
            </div>
          </div>
        </details>
      </div>
    </div>

    <div class="settings-group">
      <div class="section-header" style="margin-top:0;">
        <div>
          <h2 class="eyebrow">${escapeHtml(t.settings.groupEngines)}</h2>
          <p class="setting-hint" style="margin:3px 0 0;">${escapeHtml(t.settings.enginesHint)}</p>
        </div>
        <div style="display:flex;gap:6px;">
          <button type="button" class="btn-subtle" id="set-update-all-engines" data-tip="${escapeHtml(t.tips.settingsUpdateAllEngines)}">${icons.download(13)} ${escapeHtml(t.settings.updateAllEngines)}</button>
          <button type="button" class="btn-subtle" id="set-refresh-engines" data-tip="${escapeHtml(t.tips.settingsRefreshEngines)}">${icons.retry(13)} ${escapeHtml(t.settings.refreshEngines)}</button>
        </div>
      </div>
      <div class="card settings-card">
        <div class="setting-row">
          <div class="setting-info">
            <label for="set-auto-update-engines" class="setting-label">${escapeHtml(t.settings.autoUpdateEngines)}</label>
            <span class="setting-hint">${escapeHtml(t.settings.autoUpdateEnginesHint)}</span>
          </div>
          <div class="setting-control">
            <label class="switch">
              <input type="checkbox" id="set-auto-update-engines" ${state.config.auto_update ? "checked" : ""} />
              <span class="switch-track"></span>
            </label>
          </div>
        </div>
        ${enginesHtml}
      </div>
    </div>

    <div class="settings-group">
      <h2 class="eyebrow">${escapeHtml(t.settings.groupExtension)}</h2>
      <div class="card settings-card">
        <div class="setting-row">
          <div class="setting-info">
            <div class="engine-title-line">
              <span class="setting-label">${escapeHtml(t.settings.extensionServer)}</span>
              <span class="badge mono tabular">127.0.0.1:${state.apiStatus.port || 8787}</span>
              <span class="badge ${state.apiStatus.tokenConfigured ? "done" : "warn"}">
                ${escapeHtml(state.apiStatus.tokenConfigured ? t.settings.extensionPaired : t.settings.extensionNotPaired)}
              </span>
            </div>
            <span class="setting-hint">${escapeHtml(t.settings.extensionHint)}</span>
          </div>
          <div class="setting-control">
            <button type="button" class="btn-subtle" id="set-ext-guide" data-tip="${escapeHtml(t.tips.settingsExtGuide)}">
              ${icons.help(13)} ${escapeHtml(t.settings.extensionSetupGuide)}
            </button>
            <button type="button" class="btn-subtle ${pairingActive ? "active" : ""}" id="set-pair-ext" data-tip="${escapeHtml(t.tips.settingsPairExt)}">
              ${icons.plug(13)} ${escapeHtml(pairingActive ? t.settings.pairingCountdown(state.apiStatus.pairingLeft) : t.settings.startPairing)}
            </button>
            <button type="button" class="btn-subtle danger" id="set-reset-token" data-tip="${escapeHtml(t.tips.settingsResetToken)}">
              ${escapeHtml(t.settings.resetToken)}
            </button>
          </div>
        </div>
      </div>
    </div>

    <div class="settings-group">
      <h2 class="eyebrow">${escapeHtml(t.settings.groupSystem)}</h2>
      <div class="card settings-card">
        <div class="setting-row">
          <div class="setting-info">
            <label for="set-tray" class="setting-label">${escapeHtml(t.settings.tray)}</label>
            <span class="setting-hint">${escapeHtml(t.settings.trayHint)}</span>
          </div>
          <div class="setting-control">
            <label class="switch">
              <input type="checkbox" id="set-tray" ${state.config.tray ? "checked" : ""} />
              <span class="switch-track"></span>
            </label>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-info">
            <label for="set-autostart" class="setting-label">${escapeHtml(t.settings.autostart)}</label>
            <span class="setting-hint">${escapeHtml(t.settings.autostartHint)}</span>
          </div>
          <div class="setting-control">
            <label class="switch">
              <input type="checkbox" id="set-autostart" ${state.config.autostart ? "checked" : ""} />
              <span class="switch-track"></span>
            </label>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-info">
            <span class="setting-label">${escapeHtml(t.settings.appUpdates)}</span>
            <span class="setting-hint">${escapeHtml(
              state.availableUpdateVersion
                ? t.settings.appUpdateAvailable(state.availableUpdateVersion)
                : state.updaterConfigured
                  ? t.settings.appUpdatesHint
                  : t.settings.appUpdatesNotConfigured,
            )}</span>
          </div>
          <div class="setting-control">
            <button type="button" class="btn-subtle" id="set-open-changelog" data-tip="${escapeHtml(t.tips.settingsOpenChangelog)}">
              ${icons.clock(13)} ${escapeHtml(t.settings.viewChangelog)}
            </button>
            ${
              state.availableUpdateVersion
                ? `<button type="button" class="btn-fluent-primary" id="set-install-app-update" ${state.installingUpdate ? "disabled" : ""}>
                     ${icons.download(14)} ${escapeHtml(state.installingUpdate ? t.settings.installingAppUpdate : t.settings.installAppUpdate(state.availableUpdateVersion))}
                   </button>`
                : `<button type="button" class="btn-subtle" id="set-check-app-update" data-tip="${escapeHtml(t.tips.settingsCheckAppUpdate)}" ${!state.updaterConfigured || state.checkingUpdate ? "disabled" : ""}>
                     ${icons.retry(13)} ${escapeHtml(state.checkingUpdate ? t.settings.checkingAppUpdate : t.settings.checkAppUpdate)}
                   </button>`
            }
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-info">
            <span class="setting-label">${escapeHtml(t.settings.appDataFolder)}</span>
            <span class="setting-hint mono" style="font-size:11px;">${escapeHtml(state.info.appDataDir)} · v${escapeHtml(state.info.version)} (${escapeHtml(state.info.os)}/${escapeHtml(state.info.arch)})</span>
          </div>
          <div class="setting-control">
            <button type="button" class="btn-subtle" id="set-open-appdata" data-tip="${escapeHtml(t.tips.settingsOpenAppData)}">${icons.folder(13)} ${escapeHtml(t.settings.openAppData)}</button>
          </div>
        </div>
      </div>
    </div>
  `;
}
