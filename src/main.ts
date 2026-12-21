import "./styles.css";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

interface AppInfo {
  version: string;
  os: string;
  arch: string;
  appDataDir: string;
  binDir: string;
}

interface EngineStatus {
  id: string;
  name: string;
  description: string;
  required: boolean;
  available: boolean;
  source: string;
  path: string | null;
  version: string | null;
  installing: boolean;
  canAutoInstall: boolean;
  canUninstall: boolean;
}

interface EngineInstallProgress {
  engineId: string;
  stage: string;
  percent: number | null;
  message: string;
}

interface StatsSnapshot {
  totals: { files: number; bytes: number };
  streak: number;
}

const progressByEngine = new Map<string, EngineInstallProgress>();

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  return `${value.toFixed(1)} ${units[idx]}`;
}

async function render(): Promise<void> {
  const root = document.getElementById("app");
  if (!root) return;

  const isTauri = "__TAURI_INTERNALS__" in window;
  if (!isTauri) {
    root.innerHTML = `
      <main class="shell">
        <header class="hero">
          <h1>YTGrab 5.0</h1>
          <p class="muted">Skeleton UI running in browser preview (Tauri IPC active in desktop app).</p>
        </header>
      </main>
    `;
    return;
  }

  const [info, engines, stats] = await Promise.all([
    invoke<AppInfo>("get_app_info"),
    invoke<EngineStatus[]>("list_engines"),
    invoke<StatsSnapshot>("get_stats"),
  ]);

  root.innerHTML = `
    <main class="shell">
      <header class="hero">
        <div>
          <h1>YTGrab <span class="badge">v${info.version}</span></h1>
          <p class="muted">${info.os} (${info.arch}) · ${stats.totals.files} files saved (${formatBytes(stats.totals.bytes)}) · ${stats.streak}d streak</p>
        </div>
        <button id="refresh-btn" class="btn">Refresh</button>
      </header>

      <section class="panel">
        <h2>Standalone Engines</h2>
        <p class="muted small">Managed folder: <code>${info.binDir}</code></p>
        <div class="engine-list">
          ${engines
            .map((e) => {
              const prog = progressByEngine.get(e.id);
              const statusText = prog
                ? `${prog.message}${prog.percent !== null ? ` (${prog.percent}%)` : ""}`
                : e.available
                  ? `${e.source} · ${e.version ?? "ready"}`
                  : "not installed";
              return `
                <article class="engine-row">
                  <div>
                    <div class="engine-title">
                      <strong>${e.name}</strong>
                      ${e.required ? '<span class="pill">required</span>' : '<span class="pill optional">optional</span>'}
                      <span class="dot ${e.available ? "ok" : "miss"}"></span>
                    </div>
                    <div class="muted small">${e.description}</div>
                    <div class="status-line">${statusText}</div>
                  </div>
                  <div class="actions">
                    ${
                      e.canAutoInstall
                        ? `<button class="btn primary" data-install="${e.id}" ${e.installing ? "disabled" : ""}>${e.available ? "Update" : "Install"}</button>`
                        : ""
                    }
                    ${
                      e.canUninstall
                        ? `<button class="btn" data-uninstall="${e.id}">Remove</button>`
                        : ""
                    }
                  </div>
                </article>
              `;
            })
            .join("")}
        </div>
      </section>
    </main>
  `;

  root.querySelector<HTMLButtonElement>("#refresh-btn")?.addEventListener("click", () => {
    void render();
  });

  root.querySelectorAll<HTMLButtonElement>("[data-install]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.install;
      if (!id) return;
      btn.disabled = true;
      try {
        await invoke("install_engine", { engineId: id });
      } catch (err) {
        progressByEngine.set(id, {
          engineId: id,
          stage: "error",
          percent: null,
          message: String(err),
        });
      }
      await render();
    });
  });

  root.querySelectorAll<HTMLButtonElement>("[data-uninstall]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.uninstall;
      if (!id) return;
      await invoke("uninstall_engine", { engineId: id });
      progressByEngine.delete(id);
      await render();
    });
  });
}

async function bootstrap(): Promise<void> {
  if ("__TAURI_INTERNALS__" in window) {
    await listen<EngineInstallProgress>("engine-install-progress", (event) => {
      progressByEngine.set(event.payload.engineId, event.payload);
      void render();
    });
  }
  await render();
}

void bootstrap();
