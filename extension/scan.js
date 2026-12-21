/* Runs inside the page (every frame the extension may enter) when the popup
   opens, via chrome.scripting.executeScript. Must be self-contained: it is
   serialised and injected, so it cannot import anything from the popup. */

function scanPage() {
  const out = {
    frame: location.href,
    top: window === window.top,
    title: document.title || "",
    ogTitle: "",
    ogImage: "",
    ogVideo: "",
    manifests: [],
    media: [],
    files: [],
    embeds: [],
    images: [],
    forum: null,
    drm: false,
    blob: false,
    playing: null,
  };

  const abs = (u) => {
    try { return new URL(u, location.href).href; }
    catch (e) { return ""; }
  };
  const meta = (k) => {
    const el = document.querySelector(`meta[property="${k}"],meta[name="${k}"]`);
    return el ? (el.getAttribute("content") || "") : "";
  };

  out.ogTitle = meta("og:title") || meta("twitter:title");
  out.ogImage = abs(meta("og:image") || meta("og:image:secure_url") || meta("twitter:image") || "");
  const ogv = meta("og:video:secure_url") || meta("og:video:url") || meta("og:video")
    || meta("twitter:player:stream");
  out.ogVideo = ogv ? abs(ogv) : "";

  const MEDIA_EXT = /\.(m3u8|mpd|mp4|m4v|webm|mov|mkv|flv|mp3|m4a|ogg|opus)$/i;
  const STREAM_QUERY = /[?&](?:format|type|mime)=(?:m3u8|mpd|hls|dash|application%2Fvnd\.apple\.mpegurl)/i;
  const SEGMENT = /\.(ts|m4s|aac|vtt|srt)$|(?:^|[/_.-])(seg(ment)?|chunk|frag(ment)?|part|init)[-_]?\d*/i;
  const IMG_EXT = /\.(jpe?g|png|webp|avif|gif)(?:$|[?#])/i;

  // 1. HTML5 video / audio players on the page
  for (const v of document.querySelectorAll("video, audio")) {
    const info = {
      tag: v.tagName.toLowerCase(),
      w: v.videoWidth || 0,
      h: v.videoHeight || 0,
      dur: isFinite(v.duration) ? Math.round(v.duration) : 0,
      playing: !v.paused && !v.ended,
      drm: !!v.mediaKeys,
    };
    if (info.drm) out.drm = true;
    if (info.w && (info.playing || !out.playing)) {
      out.playing = { w: info.w, h: info.h, dur: info.dur };
    }
    if (!out.ogImage && v.poster) out.ogImage = abs(v.poster);
    const srcs = new Set([
      v.currentSrc,
      v.getAttribute("src") && v.src,
      ...[...v.querySelectorAll("source[src]")].map((s) => s.src),
    ].filter(Boolean));
    for (const s of srcs) {
      if (/^(blob|mediasource):/i.test(s)) { out.blob = true; continue; }
      if (/^https?:/i.test(s)) out.media.push({ url: s, ...info });
    }
  }

  // 2. Resource Timing entries (catches HLS/DASH manifests & direct files fetched by JS players)
  try {
    for (const e of performance.getEntriesByType("resource")) {
      const u = e.name;
      if (!/^https?:/i.test(u)) continue;
      const path = u.split(/[?#]/)[0];
      const m = path.match(MEDIA_EXT);
      if (m) {
        const ext = m[1].toLowerCase();
        if (ext === "m3u8" || ext === "mpd") out.manifests.push({ url: u, ext });
        else if (!SEGMENT.test(path)) out.files.push({ url: u, ext });
      } else if (STREAM_QUERY.test(u) && !SEGMENT.test(path)) {
        out.manifests.push({ url: u, ext: /mpd|dash/i.test(u) ? "mpd" : "m3u8" });
      }
    }
  } catch (e) { /* resource timing unavailable */ }

  // 2b. JSON-LD VideoObject / AudioObject hints
  for (const sc of document.querySelectorAll('script[type="application/ld+json"]')) {
    try {
      const raw = JSON.parse(sc.textContent || "");
      const stack = Array.isArray(raw) ? [...raw] : [raw];
      while (stack.length) {
        const node = stack.pop();
        if (!node || typeof node !== "object") continue;
        if (Array.isArray(node["@graph"])) stack.push(...node["@graph"]);
        const contentUrl = typeof node.contentUrl === "string" ? abs(node.contentUrl) : "";
        if (contentUrl && /^https?:/i.test(contentUrl)) {
          const path = contentUrl.split(/[?#]/)[0];
          const m = path.match(MEDIA_EXT);
          if (m) {
            const ext = m[1].toLowerCase();
            if (ext === "m3u8" || ext === "mpd") out.manifests.push({ url: contentUrl, ext });
            else if (!SEGMENT.test(path)) out.files.push({ url: contentUrl, ext });
          }
        }
      }
    } catch (e) { /* ignore malformed JSON-LD */ }
  }

  // 3. Embedded players (large iframes only — skip ads / captchas)
  const NOT_PLAYERS = /doubleclick|googlesyndication|googletagmanager|recaptcha|hcaptcha|challenges\.cloudflare|facebook\.com\/plugins|disqus|adsystem|adservice|\/ads?\//i;
  for (const f of document.querySelectorAll("iframe[src]")) {
    const u = abs(f.getAttribute("src"));
    const area = (f.offsetWidth || 0) * (f.offsetHeight || 0);
    if (/^https?:/i.test(u) && area >= 200 * 120 && !NOT_PLAYERS.test(u)) {
      out.embeds.push({ url: u });
    }
  }

  // 4. High-res image & gallery extraction on any page
  const BAD_IMG = /(?:^|[/_.-])(sprite|spacer|pixel|blank|favicon|emoji|smilie|avatar|badge|logo|icon)(?:[/_.-]|$)|1x1\.gif/i;
  const pickBestSrcset = (srcset) => {
    if (!srcset) return "";
    let bestUrl = "";
    let bestScore = -1;
    for (const part of srcset.split(",")) {
      const tokens = part.trim().split(/\s+/);
      if (!tokens[0]) continue;
      const u = abs(tokens[0]);
      if (!/^https?:/i.test(u)) continue;
      const desc = tokens[1] || "1x";
      let score = 1;
      if (desc.endsWith("w")) score = parseInt(desc, 10) || 1;
      else if (desc.endsWith("x")) score = Math.round((parseFloat(desc) || 1) * 1000);
      if (score > bestScore) {
        bestScore = score;
        bestUrl = u;
      }
    }
    return bestUrl;
  };

  const upgradeImageUrl = (u) => {
    if (!u || !/^https?:/i.test(u)) return "";
    try {
      const parsed = new URL(u);
      // Google / YouTube user content -> full uncropped original
      if (/(?:googleusercontent|ggpht)\.com$/i.test(parsed.hostname)) {
        return u.replace(/=[sw]\d+[^?#]*/i, "=s0");
      }
      // X / Twitter media -> original quality
      if (parsed.hostname === "pbs.twimg.com" && parsed.pathname.startsWith("/media/")) {
        parsed.searchParams.set("name", "orig");
        if (!parsed.searchParams.get("format")) {
          const extM = parsed.pathname.match(/\.(jpe?g|png|webp)$/i);
          if (extM) parsed.searchParams.set("format", extM[1].toLowerCase());
        }
        return parsed.href;
      }
      // Common image host thumbnail suffixes (.md.jpg, .th.jpg)
      return u.replace(/\.(md|th)\.(jpe?g|png|gif|webp)(?=$|[?#])/i, ".$2");
    } catch (e) {
      return u;
    }
  };

  const imgSeen = new Set();
  const pushImage = (rawUrl, w, h, thumb) => {
    const url = upgradeImageUrl(abs(rawUrl));
    if (!url || !/^https?:/i.test(url) || imgSeen.has(url)) return;
    if (BAD_IMG.test(url.split(/[?#]/)[0])) return;
    if (/\.svg(?:$|[?#])/i.test(url)) return;
    imgSeen.add(url);
    const extM = url.split(/[?#]/)[0].match(/\.(jpe?g|png|webp|avif|gif)$/i);
    const ext = extM ? extM[1].toLowerCase() : "jpg";
    out.images.push({
      url,
      thumb: thumb && /^https?:/i.test(thumb) ? thumb : url,
      w: w || 0,
      h: h || 0,
      ext,
      isGif: ext === "gif",
    });
  };

  for (const img of document.querySelectorAll("img")) {
    if (out.images.length >= 500) break;
    if (img.closest("header, nav, footer, .smilie, .avatar, .emoji")) continue;
    const nw = img.naturalWidth || 0;
    const nh = img.naturalHeight || 0;
    const rw = Math.round(img.getBoundingClientRect().width || 0);
    const rh = Math.round(img.getBoundingClientRect().height || 0);
    const maxDim = Math.max(nw, nh, rw, rh);
    const parentLink = img.closest("a[href]");
    const linkedHref = parentLink ? abs(parentLink.getAttribute("href")) : "";
    const linksDirectImage = linkedHref && IMG_EXT.test(linkedHref);

    // Require meaningful size (>= 220px) unless explicitly linking to a direct image file
    if (maxDim < 220 && !linksDirectImage) continue;

    let best = "";
    if (linksDirectImage) {
      best = linkedHref;
    } else {
      const pic = img.closest("picture");
      if (pic) {
        for (const s of pic.querySelectorAll("source[srcset]")) {
          const cand = pickBestSrcset(s.getAttribute("srcset"));
          if (cand) { best = cand; break; }
        }
      }
      if (!best) best = pickBestSrcset(img.getAttribute("srcset"));
      if (!best) {
        best = img.getAttribute("data-original")
          || img.getAttribute("data-full")
          || img.getAttribute("data-zoom-image")
          || img.getAttribute("data-src")
          || img.getAttribute("data-lazy-src")
          || img.currentSrc
          || img.getAttribute("src")
          || "";
      }
    }
    if (best && !/^data:/i.test(best)) {
      pushImage(best, nw || rw, nh || rh, img.currentSrc || img.src || "");
    }
  }

  // Also capture direct image links (e.g. gallery grids of <a href="...full.jpg">)
  for (const a of document.querySelectorAll("a[href]")) {
    if (out.images.length >= 500) break;
    const href = abs(a.getAttribute("href"));
    if (href && IMG_EXT.test(href) && !imgSeen.has(upgradeImageUrl(href))) {
      pushImage(href, 0, 0, "");
    }
  }

  out.images.sort((a, b) => (b.w * b.h) - (a.w * a.h));

  // 5. XenForo / SimpCity forum thread scanning
  const articles = window === window.top
    ? document.querySelectorAll("article.message[data-content^='post-'], .message--post[data-content^='post-']")
    : [];
  if (articles.length) {
    const here = location.hostname.replace(/^www\./, "");
    const sameSite = (u) => {
      try { return new URL(u).hostname.replace(/^www\./, "") === here; }
      catch (e) { return true; }
    };
    const b64 = (s) => {
      try { return atob(s.replace(/-/g, "+").replace(/_/g, "/")); }
      catch (e) { return ""; }
    };
    const unwrap = (u) => {
      try {
        const x = new URL(u);
        if (/\/redirect\//.test(x.pathname) && x.searchParams.get("to")) {
          return b64(x.searchParams.get("to")) || u;
        }
        if (/link-confirmation/.test(x.pathname) && x.searchParams.get("url")) {
          return b64(x.searchParams.get("url")) || u;
        }
        if (/^anonym\.(es|to)$/.test(x.hostname) && x.search.length > 1) {
          return decodeURIComponent(x.search.slice(1));
        }
      } catch (e) { /* not a link */ }
      return u;
    };
    const full = (u) => u.replace(/\.(md|th)\.(jpe?g|png|gif|webp)(?=$|[?#])/i, ".$2");
    const inQuote = (el) => !!el.closest("blockquote, .bbCodeBlock--quote");
    const posts = [];

    for (const art of articles) {
      const id = (art.getAttribute("data-content") || "").replace("post-", "");
      const items = [];
      const add = (u, hint) => {
        u = abs(unwrap(abs(u || "")));
        if (/^https?:/i.test(u) && !items.some((i) => i.url === u)) {
          items.push({ url: u, hint });
        }
      };

      const body = art.querySelector(".message-body .bbWrapper") || art.querySelector(".message-body");
      if (body) {
        for (const w of body.querySelectorAll(".bbImageWrapper[data-src]")) {
          if (!inQuote(w)) add(full(w.getAttribute("data-src")), "image");
        }
        for (const img of body.querySelectorAll("img")) {
          if (inQuote(img) || img.closest(".bbImageWrapper[data-src]")
              || img.classList.contains("smilie")
              || img.closest(".smilie, .avatar, .bbCodeBlock--unfurl")) continue;
          const a = img.closest("a[href]");
          const href = a ? abs(unwrap(abs(a.getAttribute("href")))) : "";
          if (href && !sameSite(href) && !IMG_EXT.test(href)) {
            add(href, "page");
            continue;
          }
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
          } catch (e) { /* ignore */ }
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
    out.forum = {
      host: here,
      title: (h1 ? h1.textContent : document.title || "").trim(),
      posts,
    };
  }

  return out;
}
