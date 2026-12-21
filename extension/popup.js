/* OmniGrab 5.1 Popup — Liquid Glass / Sculpted Dark remote control for 127.0.0.1,
   bilingual (IT/EN), HLS/DASH + high-res image/gallery scanner, site-scoped login,
   and Save with Chrome fallback. */

const PORTS = [8787, 8788, 8789, 8790, 8791];
const { DICT, resolveLang } = globalThis.YTGRAB_I18N;

let port = null;
let token = null;
let poller = null;
let tabUrl = "";
let tabTitle = "";
let tabId = null;
let scanResult = undefined;
let sources = [];
let chosen = 0;
let lang = "en";
let langPref = "auto";
let themePref = "auto";
let lastJobs = [];
let currentView = "";
let defaultAppFormat = "Video · Best quality (MP4)";
let userPickedFormat = false;
const AUTO_FORMAT = "__auto__";
const IMAGE_PAGE = /^https?:\/\/(?:www\.)?(?:youtube\.com\/(?:post\/|channel\/[^/]+\/community)|imgbox\.com\/|ibb\.co\/|pixhost\.to\/|postimg\.cc\/|jpe?g\d*\.[a-z]{2,6}\/)|\.(?:jpe?g|png|webp|avif|gif)(?:[?#]|$)/i;

const $ = (id) => document.getElementById(id);
const t = () => DICT[lang] || DICT.en;

/* -------------------------------------------------------------------- theme */

const darkMql = window.matchMedia("(prefers-color-scheme: dark)");

function applyTheme(mode) {
  const normalized = (typeof mode === "string" ? mode : (mode && mode.mode) || "auto").toLowerCase();
  themePref = ["light", "dark", "auto"].includes(normalized) ? normalized : "auto";
  const effective = themePref === "auto" ? (darkMql.matches ? "dark" : "light") : themePref;
  document.documentElement.setAttribute("data-theme", effective);
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) meta.setAttribute("content", themePref === "auto" ? "light dark" : effective);
}

darkMql.addEventListener("change", () => {
  if (themePref === "auto") applyTheme("auto");
});

/* --------------------------------------------------------------------- i18n */

function applyLanguage(pref) {
  langPref = (pref === "it" || pref === "en" || pref === "auto") ? pref : "auto";
  lang = resolveLang(langPref);
  document.documentElement.lang = lang;
  const s = t();

  $("langToggle").textContent = lang.toUpperCase();
  $("langToggle").title = s.langToggleTitle;
  $("openFolder").title = s.openFolder;
  $("openFolder").setAttribute("aria-label", s.openFolder);
  $("openApp").title = s.openApp;
  $("openApp").setAttribute("aria-label", s.openApp);
  $("dot").title = s.connTitle;

  $("offlineTitle").textContent = s.offlineTitle;
  $("offlineBody").textContent = s.offlineBody;
  $("retry").textContent = s.retry;

  $("pairTitle").textContent = s.pairTitle;
  $("pairBody").innerHTML = s.pairBody;
  $("connect").textContent = s.connect;

  $("whatToGrab").textContent = s.whatToGrab;
  $("url").placeholder = s.urlPlaceholder;
  $("format").setAttribute("aria-label", s.formatLabel);
  updateAutoFormatLabel();
  $("allFilesLabel").textContent = s.allFiles;
  $("playlistWrap").title = s.allFilesTitle;
  $("goLabel").textContent = s.download;
  $("saveChromeLabel").textContent = s.saveChrome;
  $("saveChrome").title = s.saveChromeTitle;
  $("activityTitle").textContent = s.activity;
  $("stop").textContent = s.stopAll;

  if (currentView === "offline") $("folder").textContent = s.notRunning;
  else if (currentView === "pair") $("folder").textContent = s.notPaired;

  if (tabUrl && /^https?:/.test(tabUrl)) {
    const typed = $("url").value.trim();
    sources = buildSources(scanResult);
    const idx = sources.findIndex((x) => x.url === typed && (!x.bundle || x.kind === (currentSource() && currentSource().kind)));
    chosen = idx >= 0 ? idx : (sources.length ? 0 : -1);
    renderSources();
  } else if (currentView === "main") {
    $("ptitle").textContent = s.noPageTitle;
  }
  renderJobs(lastJobs);
  refreshLogin();
}

/* -------------------------------------------------------------------- views */

function show(id) {
  currentView = id;
  ["offline", "pair", "main"].forEach((p) => $(p).classList.toggle("hidden", p !== id));
  ["openApp", "openFolder"].forEach((b) => $(b).classList.toggle("hidden", id !== "main"));
}

/* ---------------------------------------------------------------- transport */

async function req(path, { method = "GET", body = null, ms = 1500, auth = true } = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms);
  try {
    const headers = {};
    if (auth && token) headers["X-YTGrab-Token"] = token;
    if (body) headers["Content-Type"] = "application/json";
    const r = await fetch(`http://127.0.0.1:${port}${path}`, {
      method,
      headers,
      body: body ? JSON.stringify(body) : undefined,
      signal: ctrl.signal,
    });
    const data = await r.json().catch(() => ({}));
    return { ok: r.ok, status: r.status, data };
  } finally {
    clearTimeout(timer);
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
      if (r.ok && (r.data.app === "ytgrab" || r.data.app === "omnigrab")) {
        await chrome.storage.local.set({ port: p });
        if (r.data.ext_version && chrome.runtime && chrome.runtime.getManifest) {
          const cur = chrome.runtime.getManifest().version;
          if (r.data.ext_version !== cur) {
            chrome.runtime.reload();
            return false;
          }
        }
        return true;
      }
    } catch (e) { /* try next port */ }
  }
  port = null;
  return false;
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
  } catch (e) { /* ignore */ }
  return null;
}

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
  "pixeldrain\\.[a-z]{2,4}/u/", "filester\\.[a-z]{2,4}/d/", "mega(?:\\.co)?\\.nz/(?:file/|#!)",
  "(?:saint\\d*|turbo(?:vid)?)\\.[a-z]{2,4}/[vd]/",
].join("|") + ")", "i");

const X_HOST = "^https?://(?:www\\.|mobile\\.)?(?:twitter|x)\\.com/";
const X_POST = new RegExp(X_HOST + "(?:[^/?#]+|i/web)/status/\\d+", "i");
const X_PROFILE = new RegExp(X_HOST + "(?!(?:i|home|explore|search|settings|messages|"
  + "notifications|compose|hashtag|intent|share|login|logout|signup|tos|privacy|jobs|about)"
  + "(?:[/?#]|$))[^/?#]+/?(?:media|tweets|with_replies|highlights|likes)?/?(?:[?#]|$)", "i");

const FORUM_POST = /^(https?:\/\/[^/?#]+)\/(?:threads\/[^/?#]+\/(?:page-\d+)?#?post-|posts\/)(\d+)/i;
const FORUM_THREAD = /^(https?:\/\/[^/?#]+)\/threads\/([^/?#]+)(?:\/page-(\d+))?/i;

function forumSources(url, forum) {
  const s = t();
  const list = [];
  const isSimpCity = /^https?:\/\/(?:www\.)?simpcity\.(?:cr|su|st)\//i.test(url);
  if (!isSimpCity && (!forum || !forum.posts || !forum.posts.length)) return list;

  const post = url.match(FORUM_POST);
  const thread = url.match(FORUM_THREAD);
  if (!post && !thread) return list;

  const posts = (forum && forum.posts) || [];
  const links = (ps) => [...new Set(ps.flatMap((p) => p.items.map((i) => i.url)))];

  if (post) {
    const mine = posts.filter((p) => p.id === post[2]);
    const bundle = forum && mine.length ? links(mine) : null;
    list.push({
      kind: bundle ? "bundle" : "page",
      url: `${post[1]}/posts/${post[2]}/`,
      tag: s.tagPost,
      preferred: true,
      bundle,
      title: forum && forum.title,
      label: s.srcForumPost(bundle ? bundle.length : 0),
      sub: s.srcForumPostSub,
    });
  }
  if (thread) {
    const base = `${thread[1]}/threads/${thread[2]}/`;
    const page = thread[3] || "1";
    const bundle = forum && posts.length ? links(posts) : null;
    list.push({
      kind: bundle ? "bundle" : "page",
      url: `${base}page-${page}`,
      tag: s.tagPage,
      preferred: !post,
      bundle,
      title: forum && forum.title,
      label: s.srcForumPage(page, bundle ? bundle.length : 0),
      sub: s.srcForumPageSub,
    });
    list.push({
      kind: "page",
      url: base,
      tag: s.tagThread,
      label: s.srcForumThread,
      sub: s.srcForumThreadSub,
    });
  }
  return list;
}

const cleanTitle = (str) => (str || "").replace(/\s*[-|–]\s*YouTube$/, "").replace(/\s*\|\s*Bunkr$/, "").trim();
const hostOf = (u) => { try { return new URL(u).hostname.replace(/^www\./, ""); } catch (e) { return ""; } };
const fname = (u) => {
  try {
    const seg = decodeURIComponent(new URL(u).pathname.split("/").filter(Boolean).pop() || "");
    return seg.length > 34 ? seg.slice(0, 31) + "…" : seg;
  } catch (e) { return ""; }
};
const fmtDur = (sec) => {
  if (!sec) return "";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const x = sec % 60;
  return h
    ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}`
    : `${m}:${String(x).padStart(2, "0")}`;
};
const LOW_VALUE = /preview|thumb|sprite|trailer|teaser|sample|\/ads?\/|advert/i;

/* --------------------------------------------------------------- site login */

function siteOf(url) {
  try {
    const u = new URL(url);
    if (!/^https?:$/.test(u.protocol)) return null;
    const base = u.hostname.replace(/^www\./, "");
    return {
      base,
      pattern: `${u.protocol}//*.${base}/*`,
      patterns: [`https://*.${base}/*`, `http://*.${base}/*`],
    };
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
    name: c.name,
    value: c.value,
    domain: c.domain,
    path: c.path,
    secure: c.secure,
    httpOnly: c.httpOnly,
    hostOnly: c.hostOnly,
    expirationDate: c.expirationDate,
  }));
}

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
  $("allow").textContent = t().allow;
  $("loginText").textContent = access ? t().loginUse(s.base) : t().loginAsk(s.base);
  row.classList.toggle("on", access && useLogin);
}

/* ------------------------------------------------------------ page scanning */

async function getBackgroundStreams(id) {
  if (id == null || !chrome.runtime || !chrome.runtime.sendMessage) return [];
  try {
    const resp = await chrome.runtime.sendMessage({ type: "getTabStreams", tabId: id });
    return (resp && Array.isArray(resp.streams)) ? resp.streams : [];
  } catch (e) {
    return [];
  }
}

async function scanTab() {
  if (tabId == null || !/^https?:/.test(tabUrl)) return null;
  let results = null;
  try {
    results = await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, func: scanPage });
  } catch (e) {
    try { results = await chrome.scripting.executeScript({ target: { tabId }, func: scanPage }); }
    catch (e2) { results = null; }
  }
  const bgStreams = await getBackgroundStreams(tabId);
  if (!results && !bgStreams.length) return null;

  const merged = {
    title: "",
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
    } else if (!merged.ogImage && d.ogImage) {
      merged.ogImage = d.ogImage;
    }
    merged.drm = merged.drm || d.drm;
    merged.blob = merged.blob || d.blob;
    if (d.playing && (!merged.playing || d.playing.w > merged.playing.w)) merged.playing = d.playing;
    for (const k of ["manifests", "media", "files", "embeds"]) {
      for (const it of d[k] || []) {
        if (seen.has(it.url)) continue;
        seen.add(it.url);
        merged[k].push(it);
      }
    }
    for (const im of d.images || []) {
      if (seen.has(im.url)) continue;
      seen.add(im.url);
      merged.images.push(im);
    }
  }

  // Merge passive webRequest streams from background.js
  for (const bs of bgStreams) {
    if (!bs || !bs.url || seen.has(bs.url)) continue;
    seen.add(bs.url);
    if (bs.isManifest) merged.manifests.push({ url: bs.url, ext: bs.ext || "m3u8" });
    else merged.files.push({ url: bs.url, ext: bs.ext || "mp4" });
  }

  merged.images.sort((a, b) => (b.w * b.h) - (a.w * a.h));
  return merged;
}

function buildSources(sc) {
  const s = t();
  const list = [];

  if (ALBUM_PAGE.test(tabUrl)) {
    list.push({
      kind: "page",
      url: tabUrl,
      tag: s.tagAlbum,
      label: s.srcAlbum,
      sub: s.srcAlbumSub,
    });
    return list;
  }

  const forum = forumSources(tabUrl, sc && sc.forum);
  if (forum.length) return forum;

  if (X_POST.test(tabUrl)) {
    list.push({
      kind: "page",
      url: tabUrl.replace(/\/(?:photo|video)\/\d+\/?$/, ""),
      tag: s.tagPost,
      label: s.srcXPost,
      sub: s.srcXPostSub,
    });
    return list;
  }
  if (X_PROFILE.test(tabUrl)) {
    list.push({
      kind: "page",
      url: tabUrl,
      tag: s.tagProfile,
      label: s.srcXProfile,
      sub: s.srcXProfileSub,
    });
    return list;
  }
  if (FILE_PAGE.test(tabUrl)) {
    list.push({
      kind: "page",
      url: tabUrl,
      tag: s.tagFile,
      label: s.srcFile,
      sub: s.srcFileSub,
    });
    return list;
  }

  if (/^https?:/.test(tabUrl)) {
    list.push({
      kind: "page",
      url: tabUrl,
      tag: s.tagAuto,
      label: s.srcAuto,
      sub: s.srcAutoSub,
    });
  }
  if (!sc) return list;

  const res = sc.playing && sc.playing.w ? s.playingAt(sc.playing.w, sc.playing.h) : "";
  const masterFirst = (u) => (/master|playlist|index|manifest/i.test(u) ? 0 : 1);
  [...sc.manifests]
    .sort((a, b) => masterFirst(a.url) - masterFirst(b.url))
    .slice(0, 3)
    .forEach((m) => list.push({
      kind: "stream",
      url: m.url,
      tag: m.ext.toUpperCase(),
      label: m.ext === "mpd" ? s.srcDash : s.srcHls,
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
      kind: "stream",
      url: f.url,
      tag: (ext || "FILE").toUpperCase(),
      label: isStream ? s.srcStream : audio ? s.srcAudio : s.srcVideo,
      sub: [f.w ? `${f.w}×${f.h}` : "", fmtDur(f.dur), fname(f.url)].filter(Boolean).join(" · "),
    });
  });

  // High-res Images & Gallery bundle extracted from any page
  if (sc.images && sc.images.length) {
    const imgUrls = sc.images.map((im) => im.url);
    const single = imgUrls.length === 1;
    list.push({
      kind: single ? "stream" : "bundle",
      url: single ? imgUrls[0] : tabUrl,
      bundle: single ? null : imgUrls,
      isImages: true,
      tag: single ? s.tagImage : s.tagImages,
      title: sc.ogTitle || tabTitle || hostOf(tabUrl),
      label: s.srcImages(imgUrls.length),
      sub: single
        ? [sc.images[0].w ? `${sc.images[0].w}×${sc.images[0].h}` : "", fname(imgUrls[0])].filter(Boolean).join(" · ") || s.srcImagesSub(1)
        : s.srcImagesSub(imgUrls.length),
    });
  }

  if (sc.ogVideo && !seen.has(sc.ogVideo) && /^https?:/.test(sc.ogVideo)) {
    seen.add(sc.ogVideo);
    const direct = /\.(m3u8|mpd|mp4|webm|mov|m4v)(?:[?#]|$)/i.test(sc.ogVideo);
    list.push({
      kind: direct ? "stream" : "embed",
      url: sc.ogVideo,
      tag: s.tagLink,
      label: s.srcOgVideo,
      sub: [hostOf(sc.ogVideo), fname(sc.ogVideo)].filter(Boolean).join(" · "),
    });
  }

  sc.embeds.filter((e) => !seen.has(e.url)).slice(0, 2).forEach((e) => list.push({
    kind: "embed",
    url: e.url,
    tag: s.tagEmbed,
    label: s.srcEmbed,
    sub: hostOf(e.url),
  }));

  return list;
}

function currentSource() {
  const typed = $("url").value.trim();
  return chosen >= 0 && sources[chosen] && sources[chosen].url === typed ? sources[chosen] : null;
}

function renderSources() {
  showSaveChrome();
  const s = t();
  const box = $("srcList");
  box.textContent = "";

  sources.forEach((item, i) => {
    const el = document.createElement("button");
    el.type = "button";
    el.className = "src" + (i === chosen ? " on" : "");
    el.setAttribute("role", "radio");
    el.setAttribute("aria-checked", i === chosen ? "true" : "false");
    el.title = item.url;

    const radio = document.createElement("span");
    radio.className = "radio";
    radio.setAttribute("aria-hidden", "true");

    const st = document.createElement("span");
    st.className = "st";
    const b = document.createElement("b");
    b.textContent = item.label;
    const sm = document.createElement("small");
    sm.textContent = item.sub;
    st.append(b, sm);

    const tag = document.createElement("span");
    tag.className = "tag" + (item.kind === "page" ? " auto" : item.isImages ? " images" : "");
    tag.textContent = item.tag;

    el.append(radio, st, tag);
    el.addEventListener("click", () => pick(i));
    box.appendChild(el);
  });

  const extra = sources.filter((x) => x.kind !== "page").length;
  const host = ALBUM_PAGE.test(tabUrl) || FILE_PAGE.test(tabUrl);
  const onX = X_POST.test(tabUrl) || X_PROFILE.test(tabUrl);
  const onForum = forumSources(tabUrl, scanResult && scanResult.forum).length > 0;

  $("scanNote").textContent = onX ? s.scanX
    : onForum ? s.scanForum((scanResult && scanResult.forum && scanResult.forum.host) || hostOf(tabUrl))
    : host ? s.scanHost
    : scanResult === null ? s.scanBlocked
    : scanResult === undefined ? s.scanning
    : extra ? s.scanFound(extra) : s.scanNone;

  const note = $("srcNote");
  note.classList.remove("lock");
  if (host || onX || onForum) {
    note.classList.add("hidden");
  } else if (scanResult && scanResult.drm) {
    note.textContent = s.noteDrm;
    note.classList.add("lock");
    note.classList.remove("hidden");
  } else if (scanResult && scanResult.blob && !extra && !ytId(tabUrl)) {
    note.textContent = s.noteBlob;
    note.classList.remove("hidden");
  } else {
    note.classList.add("hidden");
  }
}

function isImageContext(src, url) {
  return Boolean((src && src.isImages) || IMAGE_PAGE.test(url || ""));
}

function updateAutoFormatLabel() {
  const sel = $("format");
  if (!sel || !sel.options.length) return;
  const opt = [...sel.options].find((o) => o.value === AUTO_FORMAT);
  if (!opt) return;
  const src = currentSource();
  const url = ($("url") && $("url").value.trim()) || tabUrl;
  opt.textContent = isImageContext(src, url) ? t().formatAutoImages : t().formatAuto;
}

function syncSmartFormat() {
  const sel = $("format");
  if (!sel || !sel.options.length) return;
  updateAutoFormatLabel();
  if (userPickedFormat) return;
  const src = currentSource();
  const url = ($("url") && $("url").value.trim()) || tabUrl;
  if (isImageContext(src, url)) {
    const imgOpt = [...sel.options].find((o) => /images/i.test(o.value));
    sel.value = src && src.isImages && imgOpt ? imgOpt.value : AUTO_FORMAT;
  } else if (src && src.kind === "page") {
    sel.value = AUTO_FORMAT;
  }
}

function pick(i) {
  chosen = i;
  const item = sources[i];
  if (!item) return;
  $("url").value = item.url;
  $("playlist").disabled = item.kind === "stream";
  if (item.isImages) {
    const sel = $("format");
    const imgOpt = [...sel.options].find((o) => /images/i.test(o.value));
    if (imgOpt) sel.value = imgOpt.value;
  } else {
    syncSmartFormat();
  }
  renderSources();
  refreshLogin();
  showSaveChrome();
}

/* --------------------------------------------------------- Save with Chrome */

const PLAIN_FILE = /\.(mp4|m4v|webm|mov|mkv|mp3|m4a|ogg|opus|jpe?g|png|webp|avif|gif)(?:$|[?#])/i;

function chromeSavable() {
  const src = currentSource();
  if (!src || src.kind !== "stream") return null;
  return PLAIN_FILE.test(src.url.split(/[?#]/)[0]) ? src : null;
}

function showSaveChrome() {
  $("saveChrome").classList.toggle("hidden", !chromeSavable());
}

$("saveChrome").addEventListener("click", async () => {
  const src = chromeSavable();
  if (!src) return;
  const ext = (src.url.split(/[?#]/)[0].match(PLAIN_FILE) || [, "mp4"])[1].toLowerCase();
  const baseName = ((scanResult && scanResult.ogTitle) || tabTitle || "media")
    .replace(/[\\/:*?"<>|\u0000-\u001f]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 140) || "media";
  try {
    await chrome.downloads.download({
      url: src.url,
      filename: `OmniGrab/${baseName}.${ext}`,
      conflictAction: "uniquify",
    });
    flash(t().chromeSaved);
  } catch (e) {
    flash(t().chromeFailed(e && e.message ? e.message : String(e)), true);
  }
});

/* --------------------------------------------------------------------- view */

let thumbUrl = "";

function setThumb(candidates) {
  const list = (Array.isArray(candidates) ? candidates : [candidates]).filter(Boolean);
  const wrap = $("heroThumbWrap");
  const img = $("heroImg");
  if (!list.length) {
    wrap.classList.add("hidden");
    thumbUrl = "";
    return;
  }
  let i = 0;
  img.onerror = () => {
    i += 1;
    if (i < list.length) img.src = list[i];
    else { wrap.classList.add("hidden"); thumbUrl = ""; }
  };
  img.onload = () => {
    if (img.naturalWidth < 160 && i + 1 < list.length) {
      i += 1;
      img.src = list[i];
      return;
    }
    thumbUrl = img.src;
    wrap.classList.remove("hidden");
  };
  img.src = list[0];
}

async function fillFromTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || !tab.url || !/^https?:/.test(tab.url)) {
    $("ptitle").textContent = t().noPageTitle;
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
  if (id) {
    setThumb([
      `https://i.ytimg.com/vi/${id}/maxresdefault.jpg`,
      `https://i.ytimg.com/vi/${id}/mqdefault.jpg`,
    ]);
  }

  sources = buildSources(null);
  chosen = 0;
  const pre = sources.findIndex((x) => x.preferred);
  if (pre >= 0) {
    chosen = pre;
    $("url").value = sources[pre].url;
  }
  renderSources();
  $("scanNote").textContent = t().scanning;

  scanResult = await scanTab();
  if (scanResult && scanResult.ogTitle) $("ptitle").textContent = scanResult.ogTitle;
  if (!id) {
    const firstImg = scanResult && scanResult.images && scanResult.images[0] ? scanResult.images[0].thumb : "";
    setThumb([(scanResult && scanResult.ogImage) || "", firstImg]);
  }
  const typed = $("url").value.trim();
  sources = buildSources(scanResult);
  const matchIdx = sources.findIndex((x) => x.url === typed);
  chosen = matchIdx >= 0 ? matchIdx : (sources.length ? 0 : -1);
  syncSmartFormat();
  renderSources();

  if (ALBUM_PAGE.test(tabUrl)) {
    $("playlist").checked = true;
    $("playlist").disabled = true;
  }
}

function renderJobs(jobs) {
  lastJobs = Array.isArray(jobs) ? jobs : [];
  const box = $("jobs");
  if (!lastJobs.length) {
    box.textContent = "";
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = t().emptyJobs;
    box.appendChild(empty);
    return;
  }
  box.textContent = "";
  lastJobs.slice().reverse().forEach((j) => {
    const d = document.createElement("div");
    d.className = "job " + (j.state || "");

    const jt = document.createElement("div");
    jt.className = "jt";
    if (j.thumb) {
      const im = document.createElement("img");
      im.src = j.thumb;
      im.alt = "";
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
    fill.style.width = (j.state === "done" ? 100 : Math.max(3, j.pct || 0)) + "%";
    bar.appendChild(fill);

    const status = document.createElement("div");
    status.className = "s";
    status.textContent = j.status || "";
    status.title = j.status || "";

    jb.append(top, bar, status);
    d.append(jt, jb);

    if (j.state === "running" || j.state === "queued") {
      const x = document.createElement("button");
      x.type = "button";
      x.className = "x";
      x.textContent = "×";
      x.title = j.state === "running" ? t().cancelRunning : t().cancelQueued;
      x.setAttribute("aria-label", x.title);
      x.addEventListener("click", async () => {
        try {
          await req("/cancel", { method: "POST", body: { id: j.id } });
          refresh();
        } catch (e) {
          offline();
        }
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
    $("folder").textContent = t().notPaired;
    show("pair");
    stopPolling();
    return;
  }
  if (!r.ok) return;

  const st = r.data;
  if (st.look) {
    applyTheme(st.look);
    await chrome.storage.local.set({ look: st.look });
  }
  // Mirror app language unless user explicitly pinned one in the popup
  const { langManual } = await chrome.storage.local.get("langManual");
  if (!langManual && st.language && st.language !== langPref) {
    await chrome.storage.local.set({ langPref: st.language });
    applyLanguage(st.language);
  }

  $("dot").className = "dot on";
  $("folder").textContent = st.folder || "";
  $("folder").title = st.folder || "";

  const sel = $("format");
  const formats = Array.isArray(st.formats) ? st.formats : [];
  if (st.default_format) defaultAppFormat = st.default_format;
  const expectedLen = formats.length + 1;
  if (sel.options.length !== expectedLen) {
    sel.textContent = "";
    const autoOpt = document.createElement("option");
    autoOpt.value = AUTO_FORMAT;
    autoOpt.textContent = t().formatAuto;
    sel.appendChild(autoOpt);
    formats.forEach((f) => {
      const o = document.createElement("option");
      o.value = f;
      o.textContent = f;
      sel.appendChild(o);
    });
    const saved = (await chrome.storage.local.get("format")).format;
    if (saved && (saved === AUTO_FORMAT || formats.includes(saved))) {
      sel.value = saved;
    } else {
      sel.value = AUTO_FORMAT;
    }
    syncSmartFormat();
  } else {
    updateAutoFormatLabel();
  }

  renderJobs(st.jobs);
  show("main");
}

function startPolling() {
  stopPolling();
  poller = setInterval(refresh, 900);
}
function stopPolling() {
  if (poller) clearInterval(poller);
  poller = null;
}

function offline() {
  $("dot").className = "dot off";
  $("folder").textContent = t().notRunning;
  stopPolling();
  show("offline");
}

function flash(text, bad) {
  const m = $("msg");
  m.textContent = text;
  m.classList.toggle("bad", !!bad);
  m.classList.remove("hidden");
  clearTimeout(flash.t);
  flash.t = setTimeout(() => m.classList.add("hidden"), 3400);
}

/* ------------------------------------------------------------------ actions */

$("langToggle").addEventListener("click", async () => {
  const next = lang === "it" ? "en" : "it";
  await chrome.storage.local.set({ langPref: next, langManual: true });
  applyLanguage(next);
});

$("format").addEventListener("change", () => {
  userPickedFormat = true;
});

$("go").addEventListener("click", async () => {
  const url = $("url").value.trim();
  if (/^blob:/i.test(url)) return flash(t().errBlob, true);
  if (!/^https?:\/\//i.test(url)) return flash(t().errBadUrl, true);

  const src = currentSource();
  const kind = src ? src.kind : "page";
  const selectedFmt = $("format").value;
  const format =
    selectedFmt === AUTO_FORMAT
      ? (isImageContext(src, url) ? "Images · Original" : (defaultAppFormat || "Video · Best quality (MP4)"))
      : selectedFmt;
  if (userPickedFormat) {
    await chrome.storage.local.set({ format: selectedFmt });
  }
  $("go").disabled = true;

  try {
    const body = {
      url,
      format,
      kind,
      playlist: kind !== "stream" && $("playlist").checked,
      user_agent: navigator.userAgent,
      title: (scanResult && scanResult.ogTitle) || tabTitle || "",
    };
    if (src && src.bundle) {
      body.items = src.bundle.slice(0, 3000);
      if (src.title) body.title = src.title;
    }
    if (thumbUrl && /^https?:/.test(thumbUrl)) body.thumb = thumbUrl;

    const here = siteOf(tabUrl);
    const there = siteOf(url);
    if (kind !== "page" || (here && there && here.base === there.base)) {
      body.referer = tabUrl;
    }

    if ($("useLogin").checked) {
      const ck = [...(await siteCookies(url))];
      if (kind !== "page" && here && (!there || here.base !== there.base)) {
        ck.push(...(await siteCookies(tabUrl)));
      }
      if (ck.length) body.cookies = ck;
    }

    const r = await req("/add", { method: "POST", body, ms: 4000 });
    flash(
      r.ok
        ? (r.data.pick ? t().sentPick : r.data.login ? t().sentLogin : t().sentOk)
        : (r.data.error || t().sentFail),
      !r.ok
    );
    refresh();
  } catch (e) {
    offline();
  } finally {
    $("go").disabled = false;
  }
});

$("stop").addEventListener("click", async () => {
  try { await req("/stop", { method: "POST" }); refresh(); }
  catch (e) { offline(); }
});

$("openApp").addEventListener("click", async () => {
  try { await req("/show", { method: "POST" }); }
  catch (e) { offline(); }
});

$("openFolder").addEventListener("click", async () => {
  try { await req("/folder", { method: "POST" }); }
  catch (e) { offline(); }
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
      $("pairErr").textContent = (r.data && r.data.error) || t().pairFailed;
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
  try {
    granted = await chrome.permissions.request({ origins: s.patterns });
  } catch (e) {
    granted = false;
    flash(t().allowDenied(e && e.message ? e.message : String(e)), true);
  }
  if (granted) {
    await chrome.storage.local.set({ useLogin: true });
    flash(t().allowGranted(s.base));
  }
  refreshLogin();
});

$("useLogin").addEventListener("change", async () => {
  await chrome.storage.local.set({ useLogin: $("useLogin").checked });
  refreshLogin();
});

let urlTimer = null;
$("url").addEventListener("input", () => {
  chosen = sources.findIndex((s) => s.url === $("url").value.trim());
  $("playlist").disabled = chosen >= 0 && sources[chosen].kind === "stream";
  renderSources();
  clearTimeout(urlTimer);
  urlTimer = setTimeout(refreshLogin, 250);
});

$("url").addEventListener("keydown", (e) => {
  if (e.key === "Enter") $("go").click();
});

$("retry").addEventListener("click", init);

/* --------------------------------------------------------------------- boot */

async function init() {
  const saved = await chrome.storage.local.get(["look", "langPref"]);
  applyTheme(saved.look || "auto");
  applyLanguage(saved.langPref || "auto");

  $("dot").className = "dot";
  $("folder").textContent = t().connecting;

  const found = await findApp();
  if (!found) return offline();

  $("dot").className = "dot on";
  if (!token) {
    $("dot").className = "dot warn";
    $("folder").textContent = t().notPaired;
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
