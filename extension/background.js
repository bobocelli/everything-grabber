/* OmniGrab 5.1 Service Worker (Manifest V3)
   - Bilingual context menus (Video / MP3 / Image) with notification feedback
   - Ephemeral-safe passive HLS/DASH & media stream observer via chrome.webRequest
   - Site-scoped cookie forwarding for already-permitted domains
   - Auto-reload sync when the desktop app bundles a newer extension version */

importScripts("i18n.js");

const PORTS = [8787, 8788, 8789, 8790, 8791];
const STREAM_KEY_PREFIX = "tabStreams:";
const MAX_TAB_STREAMS = 12;

const STREAM_EXT_RE = /\.(m3u8|mpd|mp4|m4v|webm|mov|mkv|mp3|m4a|ogg|opus)(?:[?#]|$)/i;
const STREAM_QUERY_RE = /[?&](?:format|type|mime)=(?:m3u8|mpd|hls|dash|application%2Fvnd\.apple\.mpegurl)/i;
const SEGMENT_RE = /\.(ts|m4s|aac|vtt|srt)(?:[?#]|$)|(?:^|[/_.-])(seg(ment)?|chunk|frag(ment)?|part|init)[-_]?\d*/i;

async function getDict() {
  const { langPref = "auto" } = await chrome.storage.local.get("langPref");
  const lang = globalThis.YTGRAB_I18N.resolveLang(langPref);
  return { lang, t: globalThis.YTGRAB_I18N.DICT[lang] || globalThis.YTGRAB_I18N.DICT.en };
}

async function rebuildContextMenus() {
  const { t } = await getDict();
  const menus = [
    { id: "ytgrab-video", title: t.menuVideo, contexts: ["link", "page", "video", "audio"] },
    { id: "ytgrab-audio", title: t.menuAudio, contexts: ["link", "page", "video", "audio"] },
    { id: "ytgrab-image", title: t.menuImage, contexts: ["image", "link"] },
  ];
  await new Promise((resolve) => chrome.contextMenus.removeAll(resolve));
  for (const m of menus) {
    chrome.contextMenus.create(m);
  }
}

chrome.runtime.onInstalled.addListener(() => {
  rebuildContextMenus().catch(() => {});
  chrome.alarms.create("ytgrab-ext-update", { periodInMinutes: 30 });
});

chrome.runtime.onStartup.addListener(() => {
  rebuildContextMenus().catch(() => {});
  checkForNewerExtension().catch(() => {});
});

chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.langPref) {
    rebuildContextMenus().catch(() => {});
  }
});

/* ---------------------------------------------------------------- transport */

async function post(path, body) {
  const { t } = await getDict();
  const { port, token } = await chrome.storage.local.get(["port", "token"]);
  const list = port ? [port, ...PORTS.filter((p) => p !== port)] : PORTS;
  for (const p of list) {
    try {
      const r = await fetch(`http://127.0.0.1:${p}${path}`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-YTGrab-Token": token || "",
        },
        body: JSON.stringify(body),
      });
      if (r.ok) {
        if (p !== port) await chrome.storage.local.set({ port: p });
        const data = await r.json().catch(() => ({}));
        return { ok: true, data };
      }
      if (r.status === 401) return { ok: false, why: t.notifNotPaired };
    } catch (e) { /* try next port */ }
  }
  return { ok: false, why: t.notifOffline };
}

function siteOf(url) {
  try {
    const u = new URL(url);
    if (!/^https?:$/.test(u.protocol)) return null;
    const base = u.hostname.replace(/^www\./, "");
    return { base, pattern: `${u.protocol}//*.${base}/*` };
  } catch (e) {
    return null;
  }
}

// Only for sites already allowed from the popup — never prompt from background.
async function siteCookies(url) {
  const s = siteOf(url);
  if (!s) return null;
  try {
    if (!(await chrome.permissions.contains({ origins: [s.pattern] }))) return null;
  } catch (e) {
    return null;
  }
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

function notify(title, message) {
  try {
    chrome.notifications.create({
      type: "basic",
      iconUrl: "icons/128.png",
      title,
      message,
    });
  } catch (e) { /* ignore */ }
}

/* ------------------------------------------------------------ context menus */

const MENU_FORMATS = {
  "ytgrab-video": "",
  "ytgrab-audio": "Audio · MP3 320 kbps",
  "ytgrab-image": "Images · Original",
};

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (!(info.menuItemId in MENU_FORMATS)) return;
  const { t } = await getDict();

  const rawSrc = info.srcUrl && !/^(blob|mediasource|data):/i.test(info.srcUrl) ? info.srcUrl : "";
  const isImageMenu = info.menuItemId === "ytgrab-image";
  const url = isImageMenu
    ? (rawSrc || info.linkUrl || "")
    : (info.linkUrl || rawSrc || (tab && tab.url) || "");

  if (!/^https?:\/\//i.test(url)) {
    notify("OmniGrab", t.notifNoLink);
    return;
  }

  const direct = STREAM_EXT_RE.test(url);
  const body = {
    url,
    playlist: false,
    user_agent: navigator.userAgent,
    kind: direct && url !== (tab && tab.url) ? "stream" : "page",
    title: (tab && tab.title) || "",
  };
  const fmt = MENU_FORMATS[info.menuItemId];
  if (fmt) body.format = fmt;
  if (tab && tab.url && /^https?:\/\//i.test(tab.url)) body.referer = tab.url;

  const { useLogin = true } = await chrome.storage.local.get("useLogin");
  if (useLogin) {
    const ck = [...(await siteCookies(url) || [])];
    const tabSite = tab && tab.url ? siteOf(tab.url) : null;
    const urlSite = siteOf(url);
    if (tabSite && urlSite && tabSite.base !== urlSite.base) {
      ck.push(...(await siteCookies(tab.url) || []));
    }
    if (ck.length) body.cookies = ck;
  }

  const r = await post("/add", body);
  notify(
    "OmniGrab",
    r.ok ? (body.cookies ? t.notifAddedLogin : t.notifAdded) : r.why
  );
});

/* ------------------------------------------- passive stream sniffer (MV3) */

function classifyStreamUrl(url) {
  if (!/^https?:\/\//i.test(url)) return null;
  if (url.startsWith("http://127.0.0.1:")) return null;
  const path = url.split(/[?#]/)[0];
  if (SEGMENT_RE.test(path)) return null;
  const extMatch = path.match(STREAM_EXT_RE);
  if (extMatch) {
    const ext = extMatch[1].toLowerCase();
    return { url, ext, isManifest: ext === "m3u8" || ext === "mpd" };
  }
  if (STREAM_QUERY_RE.test(url)) {
    const isDash = /mpd|dash/i.test(url);
    return { url, ext: isDash ? "mpd" : "m3u8", isManifest: true };
  }
  return null;
}

async function recordTabStream(tabId, entry) {
  if (tabId == null || tabId < 0 || !chrome.storage.session) return;
  const key = `${STREAM_KEY_PREFIX}${tabId}`;
  try {
    const data = await chrome.storage.session.get(key);
    const list = Array.isArray(data[key]) ? data[key] : [];
    if (list.some((x) => x.url === entry.url)) return;
    const updated = [{ ...entry, ts: Date.now() }, ...list].slice(0, MAX_TAB_STREAMS);
    await chrome.storage.session.set({ [key]: updated });
  } catch (e) { /* ignore session storage errors */ }
}

async function clearTabStreams(tabId) {
  if (tabId == null || tabId < 0 || !chrome.storage.session) return;
  try {
    await chrome.storage.session.remove(`${STREAM_KEY_PREFIX}${tabId}`);
  } catch (e) { /* ignore */ }
}

if (chrome.webRequest && chrome.webRequest.onCompleted) {
  chrome.webRequest.onCompleted.addListener(
    (details) => {
      if (details.tabId < 0) return;
      const entry = classifyStreamUrl(details.url);
      if (entry) {
        recordTabStream(details.tabId, entry);
      }
    },
    { urls: ["http://*/*", "https://*/*"] }
  );
}

chrome.tabs.onRemoved.addListener((tabId) => {
  clearTabStreams(tabId);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (changeInfo.url) {
    clearTabStreams(tabId);
  }
});

/* ----------------------------------------------------------- popup messages */

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || typeof message !== "object") return false;
  if (message.type === "getTabStreams") {
    (async () => {
      try {
        if (!chrome.storage.session || message.tabId == null) {
          sendResponse({ streams: [] });
          return;
        }
        const key = `${STREAM_KEY_PREFIX}${message.tabId}`;
        const data = await chrome.storage.session.get(key);
        sendResponse({ streams: Array.isArray(data[key]) ? data[key] : [] });
      } catch (e) {
        sendResponse({ streams: [] });
      }
    })();
    return true;
  }
  return false;
});

/* ---------------------------------------------------------- auto-reload sync */

async function checkForNewerExtension() {
  for (const p of PORTS) {
    try {
      const r = await fetch(`http://127.0.0.1:${p}/ping`);
      if (!r.ok) continue;
      const d = await r.json();
      if (d.app !== "ytgrab" && d.app !== "omnigrab") continue;
      if (d.ext_version && d.ext_version !== chrome.runtime.getManifest().version) {
        chrome.runtime.reload();
      }
      return;
    } catch (e) { /* try the next port */ }
  }
}

chrome.alarms.create("ytgrab-ext-update", { periodInMinutes: 30 });
chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === "ytgrab-ext-update") {
    checkForNewerExtension().catch(() => {});
  }
});
