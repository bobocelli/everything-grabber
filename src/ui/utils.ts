import type { ResolvedTheme, RouteKind, ThemePref } from "../types";

export function escapeHtml(raw: string | null | undefined): string {
  if (!raw) return "";
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** Extract unique valid http(s) URLs from single-line or multi-line text. */
export function extractUrls(raw: string): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  const matches = raw.match(/https?:\/\/[^\s<>"']+/gi) ?? [];
  for (const m of matches) {
    const cleaned = m.replace(/[),.;]+$/, "");
    try {
      const parsed = new URL(cleaned);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        if (!seen.has(cleaned)) {
          seen.add(cleaned);
          out.push(cleaned);
        }
      }
    } catch {
      // ignore invalid URL
    }
  }
  return out;
}

/** Lightweight client-side route hint mirroring backend router.rs for instant UI feedback. */
export function guessRouteHint(urlStr: string): { route: RouteKind; host: string } {
  try {
    const u = new URL(urlStr);
    const host = u.hostname.toLowerCase().replace(/^www\./, "");
    const path = u.pathname.toLowerCase();

    if (host.includes("bunkr")) {
      return { route: path.includes("/a/") ? "bunkr_album" : "bunkr_file", host };
    }
    if (host === "mega.nz" || host === "mega.co.nz") {
      return { route: path.startsWith("/folder") ? "mega_folder" : "mega_file", host };
    }
    if ((host === "youtube.com" || host === "m.youtube.com") && path.includes("/post/")) {
      return { route: "youtube_post", host };
    }
    if (/\.(jpg|jpeg|png|webp|gif|avif|bmp|svg)(\?|$)/i.test(path)) {
      return { route: "direct_image", host };
    }
    if (/\.(zip|rar|7z|pdf|epub|cbz|exe|dmg|iso|mp4|mkv|webm|mp3|flac)(\?|$)/i.test(path)) {
      return { route: "direct_file", host };
    }
    if (
      [
        "x.com",
        "twitter.com",
        "instagram.com",
        "erome.com",
        "kemono.su",
        "kemono.cr",
        "coomer.su",
        "gofile.io",
        "pixeldrain.com",
        "imgur.com",
        "imgbox.com",
        "pixiv.net",
        "pinterest.com",
        "deviantart.com",
        "flickr.com",
        "artstation.com",
      ].some((h) => host === h || host.endsWith("." + h))
    ) {
      return { route: "gallery", host };
    }
    return { route: "video", host };
  } catch {
    return { route: "fallback", host: "" };
  }
}

export function getSystemTheme(): ResolvedTheme {
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function applyTheme(pref: ThemePref): ResolvedTheme {
  const resolved: ResolvedTheme = pref === "auto" ? getSystemTheme() : pref;
  document.documentElement.dataset.theme = resolved;
  const meta = document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]');
  if (meta) {
    meta.content = pref === "auto" ? "light dark" : pref;
  }
  try {
    if (pref === "auto") {
      localStorage.removeItem("ytgrab-theme");
    } else {
      localStorage.setItem("ytgrab-theme", pref);
    }
  } catch {
    // ignore storage errors
  }
  return resolved;
}

export type FormatMode = "video" | "audio" | "images";

export function modeForFormat(fmt: string): FormatMode {
  const low = fmt.toLowerCase();
  if (low.startsWith("audio")) return "audio";
  if (low.startsWith("image")) return "images";
  return "video";
}

export function defaultFormatForMode(mode: FormatMode, formats: string[]): string {
  if (mode === "audio") {
    return formats.find((f) => f.toLowerCase().startsWith("audio")) ?? "Audio · MP3 320 kbps";
  }
  if (mode === "images") {
    return formats.find((f) => f.toLowerCase().startsWith("image")) ?? "Images · Original";
  }
  return formats.find((f) => f.toLowerCase().startsWith("video")) ?? "Video · Best quality (MP4)";
}
