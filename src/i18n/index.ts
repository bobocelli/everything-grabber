import type { LanguagePref, ResolvedLang } from "../types";
import { EN } from "./en";
import { IT } from "./it";
import type { Messages } from "./types";

export type { Messages };

export function resolveLanguage(pref: LanguagePref | string | undefined): ResolvedLang {
  if (pref === "it") return "it";
  if (pref === "en") return "en";
  const nav = (navigator.language || "en").toLowerCase();
  return nav.startsWith("it") ? "it" : "en";
}

export function getMessages(lang: ResolvedLang): Messages {
  return lang === "it" ? IT : EN;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes) || bytes <= 0) {
    return "0 B";
  }
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  return `${value >= 100 ? value.toFixed(0) : value.toFixed(1)} ${units[idx]}`;
}

export function formatSpeed(bps: number | null | undefined): string {
  if (!bps || !Number.isFinite(bps) || bps <= 0) return "";
  return `${formatBytes(bps)}/s`;
}

export function formatDuration(secs: number | null | undefined): string {
  if (secs === null || secs === undefined || !Number.isFinite(secs) || secs <= 0) {
    return "";
  }
  const total = Math.round(secs);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}

export function formatEta(secs: number | null | undefined): string {
  if (secs === null || secs === undefined || !Number.isFinite(secs) || secs <= 0) {
    return "";
  }
  const total = Math.round(secs);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${String(s).padStart(2, "0")}s`;
  return `${s}s`;
}

export function formatNumber(n: number, lang: ResolvedLang): string {
  return new Intl.NumberFormat(lang === "it" ? "it-IT" : "en-US").format(n);
}

export function formatWeekdayShort(dateStr: string, fallback: string, lang: ResolvedLang): string {
  const parts = dateStr.split("-").map(Number);
  if (parts.length !== 3 || parts.some(Number.isNaN)) return fallback;
  const d = new Date(parts[0], parts[1] - 1, parts[2]);
  return new Intl.DateTimeFormat(lang === "it" ? "it-IT" : "en-US", {
    weekday: "short",
  }).format(d);
}
