/* Right-click menu: send a link or the current page straight to YTGrab. */

const PORTS = [8787, 8788, 8789, 8790, 8791];

const MENUS = [
  { id: "ytgrab-video", title: "Send to YTGrab (video)", format: "" },
  { id: "ytgrab-audio", title: "Send to YTGrab (MP3)", format: "Audio · MP3 320 kbps" },
];

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    MENUS.forEach((m) =>
      chrome.contextMenus.create({
        id: m.id,
        title: m.title,
        contexts: ["link", "page", "video", "audio"],
      })
    );
  });
});

async function post(path, body) {
  const { port, token } = await chrome.storage.local.get(["port", "token"]);
  const list = port ? [port, ...PORTS.filter((p) => p !== port)] : PORTS;
  for (const p of list) {
    try {
      const r = await fetch(`http://127.0.0.1:${p}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-YTGrab-Token": token || "" },
        body: JSON.stringify(body),
      });
      if (r.ok) {
        if (p !== port) await chrome.storage.local.set({ port: p });
        return { ok: true };
      }
      if (r.status === 401) return { ok: false, why: "Open the YTGrab popup and connect first." };
    } catch (e) { /* try next port */ }
  }
  return { ok: false, why: "YTGrab isn't running on your PC." };
}

function siteOf(url) {
  try {
    const u = new URL(url);
    if (!/^https?:$/.test(u.protocol)) return null;
    const base = u.hostname.replace(/^www\./, "");
    return { base, pattern: `*://*.${base}/*` };
  } catch (e) { return null; }
}

// Only for sites already allowed from the popup — no prompts from here.
async function siteCookies(url) {
  const s = siteOf(url);
  if (!s) return null;
  try {
    if (!(await chrome.permissions.contains({ origins: [s.pattern] }))) return null;
  } catch (e) { return null; }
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

function notify(title, message) {
  chrome.notifications.create({
    type: "basic",
    iconUrl: "icons/128.png",
    title,
    message,
  });
}

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  const menu = MENUS.find((m) => m.id === info.menuItemId);
  if (!menu) return;
  // a player that streams in pieces reports a blob: address that only exists
  // inside the tab — fall back to the page, which YTGrab can work from
  let src = info.srcUrl && !/^(blob|mediasource):/i.test(info.srcUrl) ? info.srcUrl : "";
  const url = info.linkUrl || src || (tab && tab.url) || "";
  if (!/^https?:\/\//.test(url)) return notify("YTGrab", "No usable link here.");
  const direct = /\.(m3u8|mpd|mp4|m4v|webm|mov|mkv|mp3|m4a)(?:[?#]|$)/i.test(url);
  const body = {
    url, playlist: false, user_agent: navigator.userAgent,
    kind: direct && url !== (tab && tab.url) ? "stream" : "page",
    title: (tab && tab.title) || "",
  };
  if (menu.format) body.format = menu.format;
  if (tab && tab.url) body.referer = tab.url;
  const { useLogin = true } = await chrome.storage.local.get("useLogin");
  if (useLogin) {
    const ck = [...(await siteCookies(url) || [])];
    if (tab && tab.url && siteOf(tab.url) && siteOf(url) && siteOf(tab.url).base !== siteOf(url).base) {
      ck.push(...(await siteCookies(tab.url) || []));
    }
    if (ck.length) body.cookies = ck;
  }
  const r = await post("/add", body);
  notify("YTGrab", r.ok ? (body.cookies ? "Added, with your login." : "Added to the queue.")
                        : r.why);
});

/* After YTGrab updates itself from GitHub, the extension's files on disk are
   newer than the copy the browser is running: reload to pick them up. */
async function checkForNewerExtension() {
  for (const p of PORTS) {
    try {
      const r = await fetch(`http://127.0.0.1:${p}/ping`);
      if (!r.ok) continue;
      const d = await r.json();
      if (d.app !== "ytgrab") continue;
      if (d.ext_version && d.ext_version !== chrome.runtime.getManifest().version) {
        chrome.runtime.reload();
      }
      return;
    } catch (e) { /* try the next port */ }
  }
}
chrome.alarms.create("ytgrab-ext-update", { periodInMinutes: 30 });
chrome.alarms.onAlarm.addListener((a) => { if (a.name === "ytgrab-ext-update") checkForNewerExtension(); });
chrome.runtime.onStartup.addListener(checkForNewerExtension);
