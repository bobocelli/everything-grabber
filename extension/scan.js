/* Runs inside the page (every frame the extension may enter) when the popup
   opens, via chrome.scripting.executeScript. Must be self-contained: it is
   serialised and injected, so it can't use anything from the popup. */

function scanPage() {
  const out = {
    frame: location.href, top: window === window.top,
    title: document.title || "", ogTitle: "", ogImage: "", ogVideo: "",
    manifests: [], media: [], files: [], embeds: [],
    drm: false, blob: false, playing: null,
  };
  const abs = (u) => { try { return new URL(u, location.href).href; } catch (e) { return ""; } };
  const meta = (k) => {
    const el = document.querySelector(`meta[property="${k}"],meta[name="${k}"]`);
    return el ? (el.getAttribute("content") || "") : "";
  };
  out.ogTitle = meta("og:title") || meta("twitter:title");
  out.ogImage = abs(meta("og:image") || meta("og:image:secure_url") || meta("twitter:image") || "");
  const ogv = meta("og:video:secure_url") || meta("og:video:url") || meta("og:video")
    || meta("twitter:player:stream");
  out.ogVideo = ogv ? abs(ogv) : "";

  const MEDIA = /\.(m3u8|mpd|mp4|m4v|webm|mov|mkv|flv|mp3|m4a|ogg|opus)$/i;
  // pieces of a stream, not the stream itself
  const SEGMENT = /\.(ts|m4s|aac)$|(?:^|[/_.-])(seg(ment)?|chunk|frag(ment)?|part)[-_]?\d+/i;

  // 1. the players on the page
  for (const v of document.querySelectorAll("video, audio")) {
    const info = {
      tag: v.tagName.toLowerCase(),
      w: v.videoWidth || 0, h: v.videoHeight || 0,
      dur: isFinite(v.duration) ? Math.round(v.duration) : 0,
      playing: !v.paused && !v.ended,
      drm: !!v.mediaKeys,                     // encrypted (Widevine & co.)
    };
    if (info.drm) out.drm = true;
    if (info.w && (info.playing || !out.playing)) out.playing = { w: info.w, h: info.h, dur: info.dur };
    if (!out.ogImage && v.poster) out.ogImage = abs(v.poster);
    const srcs = new Set([v.currentSrc, v.getAttribute("src") && v.src,
      ...[...v.querySelectorAll("source[src]")].map((s) => s.src)].filter(Boolean));
    for (const s of srcs) {
      if (/^(blob|mediasource):/i.test(s)) { out.blob = true; continue; }
      if (/^https?:/i.test(s)) out.media.push({ url: s, ...info });
    }
  }

  // 2. what the page has loaded — a player that streams "in pieces" (blob:)
  //    still fetched its playlist (.m3u8 / .mpd) the normal way
  try {
    for (const e of performance.getEntriesByType("resource")) {
      const u = e.name;
      if (!/^https?:/i.test(u)) continue;
      const path = u.split(/[?#]/)[0];
      const m = path.match(MEDIA);
      if (!m) continue;
      const ext = m[1].toLowerCase();
      if (ext === "m3u8" || ext === "mpd") out.manifests.push({ url: u, ext });
      else if (!SEGMENT.test(path)) out.files.push({ url: u, ext });
    }
  } catch (e) { /* no resource timing — fine */ }

  // 3. players embedded from elsewhere (only big frames — ads are small)
  const NOT_PLAYERS = /doubleclick|googlesyndication|googletagmanager|recaptcha|hcaptcha|challenges\.cloudflare|facebook\.com\/plugins|disqus|adsystem|adservice|\/ads?\//i;
  for (const f of document.querySelectorAll("iframe[src]")) {
    const u = abs(f.getAttribute("src"));
    const area = (f.offsetWidth || 0) * (f.offsetHeight || 0);
    if (/^https?:/i.test(u) && area >= 200 * 120 && !NOT_PLAYERS.test(u)) out.embeds.push({ url: u });
  }

  // 4. a forum thread (SimpCity & other XenForo forums): the media in each
  //    post, read from the page as you see it — pictures posted into it,
  //    GIFs, videos, attachments, and links to file hosts. Quotes of other
  //    posts are left out.
  out.forum = null;
  const articles = window === window.top
    ? document.querySelectorAll("article.message[data-content^='post-']") : [];
  if (articles.length) {
    const here = location.hostname.replace(/^www\./, "");
    const sameSite = (u) => { try { return new URL(u).hostname.replace(/^www\./, "") === here; } catch (e) { return true; } };
    const b64 = (s) => { try { return atob(s.replace(/-/g, "+").replace(/_/g, "/")); } catch (e) { return ""; } };
    // the forum's own redirects to outside links, and anonymisers
    const unwrap = (u) => {
      try {
        const x = new URL(u);
        if (/\/redirect\//.test(x.pathname) && x.searchParams.get("to")) return b64(x.searchParams.get("to")) || u;
        if (/link-confirmation/.test(x.pathname) && x.searchParams.get("url")) return b64(x.searchParams.get("url")) || u;
        if (/^anonym\.(es|to)$/.test(x.hostname) && x.search.length > 1) return decodeURIComponent(x.search.slice(1));
      } catch (e) { /* not a link */ }
      return u;
    };
    // picture hosts show a medium copy (".md.jpg"): the full one is the same name without it
    const full = (u) => u.replace(/\.(md|th)\.(jpe?g|png|gif|webp)(?=$|[?#])/i, ".$2");
    const inQuote = (el) => !!el.closest("blockquote, .bbCodeBlock--quote");
    const posts = [];
    for (const art of articles) {
      const id = (art.getAttribute("data-content") || "").replace("post-", "");
      const items = [];
      const add = (u, hint) => {
        u = abs(unwrap(abs(u || "")));
        if (/^https?:/i.test(u) && !items.some((i) => i.url === u)) items.push({ url: u, hint });
      };
      const body = art.querySelector(".message-body .bbWrapper") || art.querySelector(".message-body");
      if (body) {
        for (const w of body.querySelectorAll(".bbImageWrapper[data-src]")) {
          if (!inQuote(w)) add(full(w.getAttribute("data-src")), "image");
        }
        for (const img of body.querySelectorAll("img")) {
          if (inQuote(img) || img.closest(".bbImageWrapper[data-src]") || img.classList.contains("smilie")
              || img.closest(".smilie, .avatar, .bbCodeBlock--unfurl")) continue;
          const a = img.closest("a[href]");
          const href = a ? abs(unwrap(abs(a.getAttribute("href")))) : "";
          // a picture linking to its own page on a host: the page has the full size
          if (href && !sameSite(href) && !/\.(jpe?g|png|gif|webp)(?:$|[?#])/i.test(href)) { add(href, "page"); continue; }
          const src = img.getAttribute("data-src") || img.getAttribute("data-url") || img.getAttribute("src") || "";
          if (!/^data:/i.test(src)) add(full(src), "image");
        }
        for (const v of body.querySelectorAll("video[src], video source[src]")) {
          if (!inQuote(v)) add(v.getAttribute("src"), "video");
        }
        for (const f of body.querySelectorAll("iframe")) {
          if (inQuote(f)) continue;
          const s = f.getAttribute("data-s9e-mediaembed-src") || f.getAttribute("src") || "";
          if (/^https?:|^\/\//i.test(s)) add(s, "embed");
        }
        for (const el of body.querySelectorAll("[data-s9e-mediaembed-iframe]")) {
          if (inQuote(el)) continue;
          try {
            const a = JSON.parse(el.getAttribute("data-s9e-mediaembed-iframe"));
            const i = a.indexOf("src");
            if (i >= 0 && a[i + 1]) add(a[i + 1], "embed");
          } catch (e) { /* not the usual shape */ }
        }
        for (const a of body.querySelectorAll("a[href]")) {
          if (inQuote(a) || a.querySelector("img")) continue;
          const h = abs(unwrap(abs(a.getAttribute("href"))));
          if (!sameSite(h) || /\/attachments\//.test(h)) add(h, "link");
        }
      }
      for (const a of art.querySelectorAll(".message-attachments a[href*='/attachments/']")) {
        add(a.getAttribute("href"), "attachment");
      }
      if (items.length) posts.push({ id, items });
    }
    const h1 = document.querySelector("h1.p-title-value");
    out.forum = { title: (h1 ? h1.textContent : document.title || "").trim(), posts };
  }
  return out;
}
