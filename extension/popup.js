/* YTGrab popup — remote control for the app on 127.0.0.1, plus a scanner
   that finds every video the current page is showing (scan.js). */

const PORTS = [8787, 8788, 8789, 8790, 8791];

let port = null;
let token = null;
let poller = null;
let tabUrl = "";
let tabTitle = "";
let tabId = null;
let scanResult = null;
let sources = [];      // [{kind, url, label, sub, tag}]
let chosen = 0;        // index into sources; -1 = a link typed by hand

const $ = (id) => document.getElementById(id);
const show = (id) => {
  ["offline", "pair", "main"].forEach((p) => $(p).classList.toggle("hidden", p !== id));
  // the header's app / folder buttons need a paired, running app
  ["openApp", "openFolder"].forEach((b) => $(b).classList.toggle("hidden", id !== "main"));
  requestAnimationFrame(drawPrism);
};

/* ---------------------------------------------------------------- transport */

async function req(path, { method = "GET", body = null, ms = 1500, auth = true } = {}) {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), ms);
  try {
    const headers = {};
    if (auth && token) headers["X-YTGrab-Token"] = token;
    if (body) headers["Content-Type"] = "application/json";
    const r = await fetch(`http://127.0.0.1:${port}${path}`, {
      method, headers,
      body: body ? JSON.stringify(body) : undefined,
      signal: ctrl.signal,
    });
    const data = await r.json().catch(() => ({}));
    return { ok: r.ok, status: r.status, data };
  } finally {
    clearTimeout(t);
  }
}

async function findApp() {
  const stored = await chrome.storage.local.get(["port", "token"]);
  token = stored.token || null;
  const list = stored.port ? [stored.port, ...PORTS.filter((p) => p !== stored.port)] : PORTS;
  for (const p of list) {
    port = p;
    try {
      const r = await req("/ping", { ms: 700, auth: false });
      if (r.ok && r.data.app === "ytgrab") {
        await chrome.storage.local.set({ port: p });
        return true;
      }
    } catch (e) { /* try the next port */ }
  }
  port = null;
  return false;
}

/* --------------------------------------------------------------------- look */
// YTGrab sends its light/dark mode with every state; the popup follows, and
// remembers it so it opens in the right colours before the app answers.
let lookKey = "";
function applyLook(look) {
  // one look now — dark — so there's nothing to follow; kept for old apps
  if (look && look.mode) lookKey = look.mode;
}

// The design's signature artwork, as in the app: black glass cubes whose
// edges split light into red, blue and green that bleeds out as a glow.
function drawPrism() {
  const c = $("prism");
  if (!c) return;
  const w = c.clientWidth, h = c.clientHeight;
  if (!w || !h) return;
  const dpr = window.devicePixelRatio || 1;
  c.width = Math.round(w * dpr);
  c.height = Math.round(h * dpr);
  const g = c.getContext("2d");
  g.scale(dpr, dpr);
  const s = Math.min(w / 5.3, h / 4.7), cx = w * 0.49, cy = h * 0.53;
  const dx = s * 0.866, dy = s * 0.5;
  const cube = (x, y) => ({
    top: [[x, y - s], [x + dx, y - s + dy], [x, y - s + 2 * dy], [x - dx, y - s + dy]],
    left: [[x - dx, y - s + dy], [x, y - s + 2 * dy], [x, y + s], [x - dx, y + s - dy]],
    right: [[x, y - s + 2 * dy], [x + dx, y - s + dy], [x + dx, y + s - dy], [x, y + s]],
  });
  const spots = [[-1.15, -0.55], [0.55, -0.85], [-0.35, 0.1], [1.25, 0.15], [0.35, 0.95]]
    .sort((a, b) => a[1] - b[1]);
  const cubes = spots.map(([a, b]) => cube(cx + a * s, cy + b * s));
  const poly = (pts) => { g.beginPath(); pts.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y))); g.closePath(); };
  const edges = (cb, ox, oy) => ["top", "left", "right"].forEach((f) => {
    poly(cb[f].map(([x, y]) => [x + ox, y + oy])); g.stroke(); });
  const RGB = ["#ff2a2a", "#2a7fff", "#2aff2a"];
  // 1. the light, blurred
  g.globalCompositeOperation = "lighter";
  g.filter = `blur(${Math.max(4, s * 0.16)}px)`;
  g.lineWidth = s * 0.08;
  [[-s * .2, s * .04], [s * .2, -s * .02], [s * .02, -s * .17]].forEach(([ox, oy], i) => {
    g.strokeStyle = RGB[i];
    cubes.forEach((cb) => edges(cb, ox, oy));
  });
  g.filter = "none";
  // 2. the glass, then 3. split crisp edges and a bone highlight
  cubes.forEach((cb) => {
    g.globalCompositeOperation = "source-over";
    [["left", "#050505"], ["right", "#0b0b0c"], ["top", "#18191b"]].forEach(([f, shade]) => {
      poly(cb[f]); g.fillStyle = shade; g.fill(); });
    g.globalCompositeOperation = "lighter";
    g.lineWidth = 1;
    [[-1.6, .2], [1.6, -.2], [.2, -1.4]].forEach(([ox, oy], i) => { g.strokeStyle = RGB[i]; edges(cb, ox, oy); });
    g.globalCompositeOperation = "source-over";
    g.strokeStyle = "rgba(255,253,249,.6)";
    g.lineWidth = 0.8;
    poly(cb.top); g.stroke();
  });
}

/* ------------------------------------------------------------------ helpers */

function ytId(url) {
  try {
    const u = new URL(url);
    if (u.hostname === "youtu.be") return u.pathname.slice(1, 12);
    if (u.hostname.endsWith("youtube.com")) {
      if (u.searchParams.get("v")) return u.searchParams.get("v");
      const m = u.pathname.match(/\/(shorts|embed|live)\/([\w-]{6,})/);
      if (m) return m[2];
    }
  } catch (e) { /* not a url */ }
  return null;
}

// Albums and files on file / picture hosts: YTGrab fetches every file as
// uploaded (Bunkr itself, the rest through gallery-dl). Any host gallery-dl
// knows works — these are just the ones the popup labels as such.
const ALBUM_PAGE = new RegExp("^https?://(?:www\\.)?(?:" + [
  "(?:app\\.)?bunkr+\\.[a-z]{2,10}/a/",
  "cyberdrop\\.[a-z]{2,4}/a/", "gofile\\.io/d/", "pixeldrain\\.[a-z]{2,4}/l/",
  "(?:saint\\d*|turbo(?:vid)?)\\.[a-z]{2,4}/a/", "filester\\.[a-z]{2,4}/f/",
  "erome\\.com/a/", "imgbox\\.com/g/", "catbox\\.moe/c/", "jpe?g\\d*\\.[a-z]{2,6}/album/",
  "ibb\\.co/album/", "pixhost\\.to/gallery/", "postimg\\.cc/gallery/", "cyberfile\\.[a-z]{2,4}/folder/",
  "mega(?:\\.co)?\\.nz/(?:folder/|#F!)",
].join("|") + ")", "i");
const FILE_PAGE = new RegExp("^https?://(?:www\\.)?(?:" + [
  "(?:app\\.)?bunkr+\\.[a-z]{2,10}/[fvid]/", "(?:dl|get)\\.bunkr+\\.[a-z]{2,10}/file/\\d",
  "pixeldrain\\.[a-z]{2,4}/u/", "filester\\.[a-z]{2,4}/d/", "mega(?:\\.co)?\\.nz/(?:file/|#!)", "(?:saint\\d*|turbo(?:vid)?)\\.[a-z]{2,4}/[vd]/",
].join("|") + ")", "i");

// X (Twitter): a profile (or its Media tab) and a single post. YTGrab reads
// both with gallery-dl — every video and picture, as posted.
const X_HOST = "^https?://(?:www\\.|mobile\\.)?(?:twitter|x)\\.com/";
const X_POST = new RegExp(X_HOST + "(?:[^/?#]+|i/web)/status/\\d+", "i");
const X_PROFILE = new RegExp(X_HOST + "(?!(?:i|home|explore|search|settings|messages|"
  + "notifications|compose|hashtag|intent|share|login|logout|signup|tos|privacy|jobs|about)"
  + "(?:[/?#]|$))[^/?#]+/?(?:media|tweets|with_replies|highlights|likes)?/?(?:[?#]|$)", "i");

// SimpCity (a XenForo forum): a thread page, the whole thread, or one post
// (the "Share this post" link). YTGrab reads the pictures and videos posted
// there, and the albums the posts link to — with your login.
const FORUM_HOST = "^(https?://(?:www\\.)?simpcity\\.(?:cr|su))/";
const FORUM_POST = new RegExp(FORUM_HOST
  + "(?:threads/[^/?#]+/(?:page-\\d+)?#?post-|posts/)(\\d+)", "i");
const FORUM_THREAD = new RegExp(FORUM_HOST + "threads/([^/?#]+)(?:/page-(\\d+))?", "i");

// With the page's own posts in hand (read in the tab — `forum` from the scan),
// "this post" and "this page" send their media links straight to YTGrab, so
// it never has to load the forum itself (SimpCity's bot check would stop it).
function forumSources(url, forum) {
  const list = [];
  const post = url.match(FORUM_POST), thread = url.match(FORUM_THREAD);
  if (!post && !thread) return list;
  const posts = (forum && forum.posts) || [];
  const links = (ps) => [...new Set(ps.flatMap((p) => p.items.map((i) => i.url)))];
  if (post) {
    const mine = posts.filter((p) => p.id === post[2]);
    const bundle = forum && mine.length ? links(mine) : null;
    list.push({
      kind: bundle ? "bundle" : "page", url: `${post[1]}/posts/${post[2]}/`, tag: "POST",
      preferred: true, bundle, title: forum && forum.title,
      label: "Everything in this post" + (bundle ? ` · ${bundle.length} found` : ""),
      sub: "The pictures, GIFs and videos posted in it, and the albums it links to",
    });
  }
  if (thread) {
    const base = `${thread[1]}/threads/${thread[2]}/`;
    const page = thread[3] || "1";
    const bundle = forum ? links(posts) : null;
    list.push({
      kind: bundle ? "bundle" : "page", url: `${base}page-${page}`, tag: "PAGE",
      preferred: !post, bundle, title: forum && forum.title,
      label: `Media on this page (page ${page})` + (bundle ? ` · ${bundle.length} found` : ""),
      sub: "Every post on it — you pick videos, GIFs or pictures next",
    });
    list.push({
      kind: "page", url: base, tag: "THREAD",
      label: "The whole thread",
      sub: "YTGrab reads every page itself — if SimpCity's bot check stops it, "
        + "take it page by page with the option above",
    });
  }
  return list;
}

const cleanTitle = (t) => (t || "").replace(/\s*[-|–]\s*YouTube$/, "").replace(/\s*\|\s*Bunkr$/, "").trim();
const hostOf = (u) => { try { return new URL(u).hostname.replace(/^www\./, ""); } catch (e) { return ""; } };
const fname = (u) => {
  try {
    const seg = decodeURIComponent(new URL(u).pathname.split("/").filter(Boolean).pop() || "");
    return seg.length > 34 ? seg.slice(0, 31) + "…" : seg;
  } catch (e) { return ""; }
};
const fmtDur = (s) => {
  if (!s) return "";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}`
           : `${m}:${String(x).padStart(2, "0")}`;
};
const LOW_VALUE = /preview|thumb|sprite|trailer|teaser|sample|\/ads?\/|advert/i;

/* --------------------------------------------------------------- site login */
// Chrome, Edge and Brave encrypt their cookies on Windows, so yt-dlp can't read
// them from disk. This extension can — but only for sites you allow, one at a
// time. They go to YTGrab on 127.0.0.1 with the download and nowhere else.

function siteOf(url) {
  try {
    const u = new URL(url);
    if (!/^https?:$/.test(u.protocol)) return null;
    const base = u.hostname.replace(/^www\./, "");
    // one pattern per scheme: the manifest offers http://*/* and https://*/*
    // as optional, and Chrome refuses "*://" as not covered by either
    return { base, pattern: `${u.protocol}//*.${base}/*`,
             patterns: [`https://*.${base}/*`, `http://*.${base}/*`] };
  } catch (e) { return null; }
}

async function hasSiteAccess(url) {
  const s = siteOf(url);
  if (!s) return false;
  try { return await chrome.permissions.contains({ origins: [s.pattern] }); }
  catch (e) { return false; }
}

async function siteCookies(url) {
  const s = siteOf(url);
  if (!s || !(await hasSiteAccess(url))) return [];
  const seen = new Map();
  const add = (list) => (list || []).forEach((c) => seen.set(`${c.domain}|${c.path}|${c.name}`, c));
  try { add(await chrome.cookies.getAll({ url })); } catch (e) { /* ignore */ }
  try { add(await chrome.cookies.getAll({ domain: s.base })); } catch (e) { /* ignore */ }
  return [...seen.values()].map((c) => ({
    name: c.name, value: c.value, domain: c.domain, path: c.path,
    secure: c.secure, httpOnly: c.httpOnly, hostOnly: c.hostOnly,
    expirationDate: c.expirationDate,
  }));
}

// the login that matters is the page's, even when grabbing a stream off a CDN
function loginSite() {
  const src = currentSource();
  return src && src.kind !== "page" ? tabUrl : $("url").value.trim();
}

async function refreshLogin() {
  const target = loginSite();
  const s = siteOf(target);
  const row = $("loginRow");
  row.classList.toggle("hidden", !s);
  if (!s) return;
  const { useLogin = true } = await chrome.storage.local.get("useLogin");
  const access = await hasSiteAccess(target);
  $("useLogin").checked = access && useLogin;
  $("loginSwitch").classList.toggle("hidden", !access);
  $("allow").classList.toggle("hidden", access);
  $("loginText").textContent = access
    ? `Bring my login for ${s.base}`
    : `Use your login on ${s.base}? Needed for sites that ask you to log in or check you're human.`;
  row.classList.toggle("on", access && useLogin);
}

/* ------------------------------------------------------------ page scanning */

async function scanTab() {
  if (tabId == null || !/^https?:/.test(tabUrl)) return null;
  let results = null;
  try {
    results = await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, func: scanPage });
  } catch (e) {
    // some frames refuse us — the page itself is what matters most
    try { results = await chrome.scripting.executeScript({ target: { tabId }, func: scanPage }); }
    catch (e2) { return null; }
  }
  const merged = {
    title: "", ogTitle: "", ogImage: "", ogVideo: "",
    manifests: [], media: [], files: [], embeds: [],
    drm: false, blob: false, playing: null,
  };
  const seen = new Set();
  for (const r of results || []) {
    const d = r && r.result;
    if (!d) continue;
    if (d.top) {
      merged.forum = d.forum || null;
      merged.title = d.title;
      merged.ogTitle = d.ogTitle;
      merged.ogImage = d.ogImage || merged.ogImage;
      merged.ogVideo = d.ogVideo;
    } else if (!merged.ogImage) {
      merged.ogImage = d.ogImage;
    }
    merged.drm = merged.drm || d.drm;
    merged.blob = merged.blob || d.blob;
    if (d.playing && (!merged.playing || d.playing.w > merged.playing.w)) merged.playing = d.playing;
    // manifests first, so a player's own .m3u8 wins over the same URL as a "file"
    for (const k of ["manifests", "media", "files", "embeds"]) {
      for (const it of d[k] || []) {
        if (seen.has(it.url)) continue;
        seen.add(it.url);
        merged[k].push(it);
      }
    }
  }
  return merged;
}

function buildSources(sc) {
  const list = [];
  if (ALBUM_PAGE.test(tabUrl)) {
    list.push({
      kind: "page", url: tabUrl, tag: "ALBUM",
      label: "The whole album",
      sub: "Every file, exactly as uploaded, into a folder named after the album",
    });
    return list;            // the page's own players are just previews of these
  }
  const forum = forumSources(tabUrl, sc && sc.forum);
  if (forum.length) return forum;
  if (X_POST.test(tabUrl)) {
    list.push({
      kind: "page", url: tabUrl.replace(/\/(?:photo|video)\/\d+\/?$/, ""), tag: "POST",
      label: "Everything in this post",
      sub: "Every video and picture, as posted",
    });
    return list;
  }
  if (X_PROFILE.test(tabUrl)) {
    list.push({
      kind: "page", url: tabUrl, tag: "PROFILE",
      label: "Videos and pictures on this profile",
      sub: "YTGrab lists them all — pick which ones, or take everything",
    });
    return list;
  }
  if (FILE_PAGE.test(tabUrl)) {
    list.push({
      kind: "page", url: tabUrl, tag: "FILE",
      label: "This file",
      sub: "The original upload, not the preview the player streams",
    });
    return list;
  }
  if (/^https?:/.test(tabUrl)) {
    list.push({
      kind: "page", url: tabUrl, tag: "AUTO",
      label: "Let YTGrab find it",
      sub: "Best choice — YouTube and 1,800+ sites, or any page it can read",
    });
  }
  if (!sc) return list;

  const res = sc.playing && sc.playing.w ? `playing at ${sc.playing.w}×${sc.playing.h}` : "";
  const masterFirst = (u) => (/master|playlist|index|manifest/i.test(u) ? 0 : 1);
  [...sc.manifests]
    .sort((a, b) => masterFirst(a.url) - masterFirst(b.url))
    .slice(0, 3)
    .forEach((m) => list.push({
      kind: "stream", url: m.url, tag: m.ext.toUpperCase(),
      label: m.ext === "mpd" ? "DASH stream" : "HLS stream",
      sub: [res, fname(m.url)].filter(Boolean).join(" · "),
    }));

  const files = [];
  const seen = new Set(list.map((x) => x.url));
  for (const f of [...sc.media, ...sc.files]) {
    if (seen.has(f.url)) continue;
    seen.add(f.url);
    files.push(f);
  }
  files.sort((a, b) => (LOW_VALUE.test(a.url) ? 1 : 0) - (LOW_VALUE.test(b.url) ? 1 : 0)
                       || (b.w || 0) - (a.w || 0));
  files.slice(0, 3).forEach((f) => {
    const ext = ((f.url.split(/[?#]/)[0].match(/\.(\w{2,5})$/) || [])[1] || "").toLowerCase();
    const isStream = ext === "m3u8" || ext === "mpd";
    const audio = f.tag === "audio" || /^(mp3|m4a|ogg|opus|aac)$/.test(ext);
    list.push({
      kind: "stream", url: f.url, tag: (ext || "file").toUpperCase(),
      label: isStream ? "Stream" : audio ? "Audio file" : "Video file",
      sub: [f.w ? `${f.w}×${f.h}` : "", fmtDur(f.dur), fname(f.url)].filter(Boolean).join(" · "),
    });
  });

  if (sc.ogVideo && !seen.has(sc.ogVideo) && /^https?:/.test(sc.ogVideo)) {
    seen.add(sc.ogVideo);
    const direct = /\.(m3u8|mpd|mp4|webm|mov|m4v)(?:[?#]|$)/i.test(sc.ogVideo);
    list.push({
      kind: direct ? "stream" : "embed", url: sc.ogVideo, tag: "LINK",
      label: "The page's video link",
      sub: [hostOf(sc.ogVideo), fname(sc.ogVideo)].filter(Boolean).join(" · "),
    });
  }
  sc.embeds.filter((e) => !seen.has(e.url)).slice(0, 2).forEach((e) => list.push({
    kind: "embed", url: e.url, tag: "EMBED", label: "Embedded player", sub: hostOf(e.url),
  }));
  return list;
}

function currentSource() {
  const typed = $("url").value.trim();
  return chosen >= 0 && sources[chosen] && sources[chosen].url === typed ? sources[chosen] : null;
}

function renderSources() {
  showSaveChrome();
  const box = $("srcList");
  box.textContent = "";
  sources.forEach((s, i) => {
    const el = document.createElement("div");
    el.className = "src" + (i === chosen ? " on" : "");
    el.innerHTML = '<span class="radio"></span><span class="st"><b></b><small></small></span><span class="tag"></span>';
    el.querySelector("b").textContent = s.label;
    el.querySelector("small").textContent = s.sub;
    const tag = el.querySelector(".tag");
    tag.textContent = s.tag;
    if (s.kind === "page") tag.classList.add("auto");
    el.title = s.url;
    el.addEventListener("click", () => pick(i));
    box.appendChild(el);
  });

  const extra = sources.filter((s) => s.kind !== "page").length;
  const host = ALBUM_PAGE.test(tabUrl) || FILE_PAGE.test(tabUrl);
  const onX = X_POST.test(tabUrl) || X_PROFILE.test(tabUrl);
  const onForum = forumSources(tabUrl).length > 0;
  $("scanNote").textContent = onX ? "X — YTGrab reads it directly (with your login)"
    : onForum ? "SimpCity — YTGrab reads the posts (with your login)"
    : host ? "file host — YTGrab reads it directly"
    : scanResult === null ? "couldn't look inside this page"
    : scanResult === undefined ? ""
    : extra ? `${extra} found on the page` : "nothing extra on the page";

  const note = $("srcNote");
  note.classList.remove("lock");
  if (host || onX || onForum) {
    note.classList.add("hidden");
  } else if (scanResult && scanResult.drm) {
    note.textContent = "🔒 This player's video is DRM-protected (encrypted). Nothing — "
      + "YTGrab, IDM or anything else — can save it.";
    note.classList.add("lock");
    note.classList.remove("hidden");
  } else if (scanResult && scanResult.blob && !extra && !ytId(tabUrl)) {
    note.textContent = "This player streams in pieces, so there's no single file to list. "
      + "“Let YTGrab find it” is the way — or press play, then reopen this popup "
      + "to catch the stream.";
    note.classList.remove("hidden");
  } else {
    note.classList.add("hidden");
  }
}

function pick(i) {
  chosen = i;
  $("url").value = sources[i].url;
  $("playlist").disabled = sources[i].kind === "stream";   // "All files" is a page thing
  renderSources();
  refreshLogin();
  showSaveChrome();
}

// A plain video file the page played (an .mp4, not a stream in pieces) can be
// saved by Chrome itself: an ordinary browser download, with the browser's own
// pass for the site — for sites that refuse anything but a real browser.
const PLAIN_FILE = /\.(mp4|m4v|webm|mov|mkv|mp3|m4a|ogg|opus)(?:$|[?#])/i;
function chromeSavable() {
  const src = currentSource();
  return src && src.kind === "stream" && PLAIN_FILE.test(src.url.split(/[?#]/)[0] + "") ? src : null;
}
function showSaveChrome() {
  $("saveChrome").classList.toggle("hidden", !chromeSavable());
}

$("saveChrome").addEventListener("click", async () => {
  const src = chromeSavable();
  if (!src) return;
  const ext = (src.url.split(/[?#]/)[0].match(PLAIN_FILE) || [, "mp4"])[1].toLowerCase();
  const name = ((scanResult && scanResult.ogTitle) || tabTitle || "video")
    .replace(/[\\/:*?"<>|\u0000-\u001f]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 150) || "video";
  try {
    await chrome.downloads.download({ url: src.url, filename: `YTGrab/${name}.${ext}`,
                                      conflictAction: "uniquify" });
    flash("Chrome is saving it — see Chrome's downloads (Ctrl+J) ✓");
  } catch (e) {
    flash("Chrome couldn't save it: " + (e && e.message ? e.message : e), true);
  }
});

/* --------------------------------------------------------------------- view */

let thumbUrl = "";
function setThumb(candidates) {
  // try each in turn (YouTube's biggest one doesn't always exist)
  const list = (Array.isArray(candidates) ? candidates : [candidates]).filter(Boolean);
  const bb = $("billboard"), img = $("bbImg");
  if (!list.length) { bb.classList.remove("on"); thumbUrl = ""; return; }
  let i = 0;
  img.onerror = () => {
    i += 1;
    if (i < list.length) img.src = list[i];
    else { bb.classList.remove("on"); thumbUrl = ""; }
  };
  img.onload = () => {
    // YouTube answers a missing size with a tiny grey placeholder
    if (img.naturalWidth < 200 && i + 1 < list.length) { i += 1; img.src = list[i]; return; }
    thumbUrl = img.src;
    bb.classList.add("on");
  };
  img.src = list[0];
}

async function fillFromTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || !tab.url || !/^https?:/.test(tab.url)) {
    $("ptitle").textContent = "No video page here — paste a link below";
    setThumb(null);
    $("phost").textContent = "";
    sources = [];
    scanResult = undefined;
    renderSources();
    return;
  }
  tabId = tab.id;
  tabUrl = tab.url;
  tabTitle = cleanTitle(tab.title);
  $("url").value = tab.url;
  $("ptitle").textContent = tabTitle || tab.url;
  $("phost").textContent = hostOf(tab.url);
  const id = ytId(tab.url);
  if (id) setThumb([`https://i.ytimg.com/vi/${id}/maxresdefault.jpg`,
                    `https://i.ytimg.com/vi/${id}/mqdefault.jpg`]);
  sources = buildSources(null);
  chosen = 0;
  const pre = sources.findIndex((s) => s.preferred);
  if (pre >= 0) { chosen = pre; $("url").value = sources[pre].url; }
  renderSources();
  $("scanNote").textContent = "looking…";

  scanResult = await scanTab();
  if (scanResult && scanResult.ogTitle) $("ptitle").textContent = scanResult.ogTitle;
  if (!id) setThumb((scanResult && scanResult.ogImage) || "");
  const typed = $("url").value.trim();
  sources = buildSources(scanResult);
  chosen = sources.findIndex((s) => s.url === typed);
  renderSources();
  if (ALBUM_PAGE.test(tabUrl)) {
    // an album link always means the whole album
    $("playlist").checked = true;
    $("playlist").disabled = true;
  }
}

function renderJobs(jobs) {
  const box = $("jobs");
  if (!jobs || !jobs.length) {
    box.innerHTML = '<div class="empty">Nothing downloading right now.</div>';
    return;
  }
  box.textContent = "";
  jobs.slice().reverse().forEach((j) => {
    const d = document.createElement("div");
    d.className = "job " + (j.state || "");
    const jt = document.createElement("div");
    jt.className = "jt";
    if (j.thumb) {
      const im = document.createElement("img");
      im.src = j.thumb;
      im.onerror = () => im.remove();
      jt.appendChild(im);
    }
    const jb = document.createElement("div");
    jb.className = "jb";
    const top = document.createElement("div");
    top.className = "top";
    const title = document.createElement("div");
    title.className = "t";
    title.textContent = j.title || "…";
    title.title = j.title || "";
    top.appendChild(title);
    if (j.state === "running") {
      const pct = document.createElement("span");
      pct.className = "pct";
      pct.textContent = `${j.pct || 0}%`;
      top.appendChild(pct);
    }
    const bar = document.createElement("div");
    bar.className = "bar2";
    const fill = document.createElement("i");
    fill.style.width = (j.state === "done" ? 100 : Math.max(2, j.pct || 0)) + "%";
    bar.appendChild(fill);
    const s = document.createElement("div");
    s.className = "s";
    s.textContent = j.status || "";
    s.title = j.status || "";
    jb.append(top, bar, s);
    d.append(jt, jb);
    if (j.state === "running" || j.state === "queued") {
      // stop just this one, from the browser
      const x = document.createElement("button");
      x.className = "x";
      x.textContent = "×";
      x.title = j.state === "running" ? "Stop this download" : "Take it out of the queue";
      x.addEventListener("click", async () => {
        try { await req("/cancel", { method: "POST", body: { id: j.id } }); refresh(); }
        catch (e) { offline(); }
      });
      d.appendChild(x);
    }
    box.appendChild(d);
  });
}

async function refresh() {
  if (!port) return;
  let r;
  try { r = await req("/state"); } catch (e) { return offline(); }
  if (r.status === 401) {
    $("dot").className = "dot warn";
    $("folder").textContent = "not paired yet";
    show("pair"); stopPolling(); return;
  }
  if (!r.ok) return;
  const st = r.data;
  applyLook(st.look);
  $("dot").className = "dot on";
  $("folder").textContent = st.folder || "";
  $("folder").title = st.folder || "";

  const sel = $("format");
  if (sel.options.length !== (st.formats || []).length) {
    sel.textContent = "";
    (st.formats || []).forEach((f) => {
      const o = document.createElement("option");
      o.value = f;
      o.textContent = f;
      sel.appendChild(o);
    });
    const saved = (await chrome.storage.local.get("format")).format;
    sel.value = saved && st.formats.includes(saved) ? saved : (st.default_format || st.formats[0]);
  }
  renderJobs(st.jobs);
  show("main");
}

function startPolling() { stopPolling(); poller = setInterval(refresh, 900); }
function stopPolling() { if (poller) clearInterval(poller); poller = null; }

function offline() {
  $("dot").className = "dot off";
  $("folder").textContent = "not running";
  stopPolling();
  show("offline");
}

function flash(text, bad) {
  const m = $("msg");
  m.textContent = text;
  m.classList.toggle("bad", !!bad);
  m.classList.remove("hidden");
  clearTimeout(flash.t);
  flash.t = setTimeout(() => m.classList.add("hidden"), 3200);
}

/* ------------------------------------------------------------------ actions */

$("go").addEventListener("click", async () => {
  const url = $("url").value.trim();
  if (/^blob:/i.test(url)) return flash("blob: links only exist inside the tab — pick another source.", true);
  if (!/^https?:\/\//i.test(url)) return flash("That doesn't look like a link.", true);
  const src = currentSource();
  const kind = src ? src.kind : "page";
  const format = $("format").value;
  await chrome.storage.local.set({ format });
  $("go").disabled = true;
  try {
    const body = {
      url, format, kind,
      playlist: kind !== "stream" && $("playlist").checked,
      user_agent: navigator.userAgent,
      title: (scanResult && scanResult.ogTitle) || tabTitle || "",
    };
    if (src && src.bundle) {
      // the post / page as read in the tab: its media links go along
      body.items = src.bundle.slice(0, 3000);
      if (src.title) body.title = src.title;
    }
    if (thumbUrl && /^https?:/.test(thumbUrl)) body.thumb = thumbUrl;
    // which page it came from — many video servers refuse requests without it
    const here = siteOf(tabUrl), there = siteOf(url);
    if (kind !== "page" || (here && there && here.base === there.base)) body.referer = tabUrl;
    if ($("useLogin").checked) {
      const ck = [...await siteCookies(url)];
      if (kind !== "page" && here && (!there || here.base !== there.base)) {
        ck.push(...await siteCookies(tabUrl));
      }
      if (ck.length) body.cookies = ck;
    }
    const r = await req("/add", { method: "POST", body, ms: 4000 });
    flash(r.ok ? (r.data.pick ? "Sent — pick the files in YTGrab ✓"
                              : r.data.login ? "Sent with your login ✓" : "Sent to YTGrab ✓")
               : (r.data.error || "YTGrab said no."), !r.ok);
    refresh();
  } catch (e) {
    offline();
  } finally {
    $("go").disabled = false;
  }
});

$("stop").addEventListener("click", async () => {
  try { await req("/stop", { method: "POST" }); refresh(); } catch (e) { offline(); }
});

// bring the app forward / open the download folder, from the browser
$("openApp").addEventListener("click", async () => {
  try { await req("/show", { method: "POST" }); } catch (e) { offline(); }
});
$("openFolder").addEventListener("click", async () => {
  try { await req("/folder", { method: "POST" }); } catch (e) { offline(); }
});

$("connect").addEventListener("click", async () => {
  $("connect").disabled = true;
  $("pairErr").classList.add("hidden");
  try {
    const r = await req("/pair", { method: "POST", auth: false, ms: 3000 });
    if (r.ok && r.data.token) {
      token = r.data.token;
      await chrome.storage.local.set({ token });
      show("main");
      await Promise.all([refresh(), fillFromTab()]);
      refreshLogin();
      startPolling();
    } else {
      $("pairErr").textContent = r.data.error || "Pairing failed.";
      $("pairErr").classList.remove("hidden");
    }
  } catch (e) {
    offline();
  } finally {
    $("connect").disabled = false;
  }
});

$("allow").addEventListener("click", async () => {
  const s = siteOf(loginSite());
  if (!s) return;
  let granted = false;
  // Chrome asks once per site and remembers the answer. (The popup may close
  // while Chrome asks — the answer still counts; open it again.)
  try { granted = await chrome.permissions.request({ origins: s.patterns }); }
  catch (e) {
    granted = false;
    flash("Chrome said no: " + (e && e.message ? e.message : e), true);
  }
  if (granted) {
    await chrome.storage.local.set({ useLogin: true });
    flash(`Your login on ${s.base} will go along ✓`);
  }
  refreshLogin();
});

$("useLogin").addEventListener("change", async () => {
  await chrome.storage.local.set({ useLogin: $("useLogin").checked });
  refreshLogin();
});

let urlTimer = null;
$("url").addEventListener("input", () => {
  // typing your own link steps away from the list
  chosen = sources.findIndex((s) => s.url === $("url").value.trim());
  $("playlist").disabled = chosen >= 0 && sources[chosen].kind === "stream";
  renderSources();
  clearTimeout(urlTimer);
  urlTimer = setTimeout(refreshLogin, 250);
});
$("url").addEventListener("keydown", (e) => { if (e.key === "Enter") $("go").click(); });
$("retry").addEventListener("click", init);

/* --------------------------------------------------------------------- boot */

async function init() {
  const saved = await chrome.storage.local.get("look");
  if (saved.look) applyLook(saved.look);
  $("dot").className = "dot";
  const found = await findApp();
  if (!found) return offline();
  $("dot").className = "dot on";
  if (!token) {
    $("dot").className = "dot warn";
    $("folder").textContent = "not paired yet";
    show("pair");
    return;
  }
  show("main");
  await Promise.all([refresh(), fillFromTab()]);
  refreshLogin();
  startPolling();
}

init();
window.addEventListener("unload", stopPolling);
