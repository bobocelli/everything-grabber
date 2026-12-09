#!/usr/bin/env python3
"""
YTGrab — a small, modern downloader for video/audio links.

Paste a link, pick a format, hit Download. The output folder is set once and
remembered; change it any time from the folder button in the header.

Powered by yt-dlp (YouTube + ~1800 other sites) and ffmpeg. Bunkr albums go
through YTGrab's own resolver; other file and picture hosts through gallery-dl.
"""

from __future__ import annotations

import copy
import itertools
import json
import logging
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import weakref
import zipfile
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template

APP_NAME = "YTGrab"
APP_VERSION = "4.0.1"
API_PORTS = range(8787, 8792)
FFMPEG_URL = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/"
    "ffmpeg-master-latest-win64-gpl.zip"
)

# --------------------------------------------------------------------------
# paths / config
# --------------------------------------------------------------------------

if sys.platform == "darwin":
    for _brew in ("/opt/homebrew/bin", "/usr/local/bin"):
        if os.path.isdir(_brew) and _brew not in os.environ.get("PATH", "").split(":"):
            os.environ["PATH"] = _brew + ":" + os.environ.get("PATH", "")


def app_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    d = base / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


CONFIG_PATH = app_dir() / "config.json"
BIN_DIR = app_dir() / "bin"


def default_download_dir() -> str:
    for name in ("Downloads", "Download"):
        p = Path.home() / name
        if p.is_dir():
            return str(p)
    return str(Path.home())


DEFAULTS = {
    "download_dir": default_download_dir(),
    "format": "Video · Best quality (MP4)",
    "playlist": False,
    "cookies": "None",
    "geometry": "",
    "token": "",
    "tray": True,
    "autostart": False,
    "turbo": True,
    "parallel": 2,
    "clean_on_stop": True,
    "pick_files": True,
    "yt_client": "Auto",
    "impersonate_hosts": [],
    "see_through": True,
    "auto_update": True,
    "last_update_check": 0.0,
    "update_pending": False,
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except Exception:
        pass
    if not Path(cfg["download_dir"]).is_dir():
        cfg["download_dir"] = default_download_dir()
    return cfg


def save_config(cfg: dict) -> None:
    # write-then-rename: a crash mid-write must not wipe the settings (and
    # with them the extension's pairing token)
    try:
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        os.replace(tmp, CONFIG_PATH)
    except Exception:
        pass


# --------------------------------------------------------------------------
# formats
# --------------------------------------------------------------------------
# key -> (kind, detail)
FORMATS: dict[str, tuple[str, object]] = {
    "Video · Best quality (MP4)": ("video", None),
    "Video · 2160p 4K": ("video", 2160),
    "Video · 1440p": ("video", 1440),
    "Video · 1080p": ("video", 1080),
    "Video · 720p": ("video", 720),
    "Video · 480p": ("video", 480),
    "Audio · MP3 320 kbps": ("audio", ("mp3", "320")),
    "Audio · MP3 192 kbps": ("audio", ("mp3", "192")),
    "Audio · M4A (best, no re-encode)": ("audio", ("m4a", "0")),
    "Audio · Opus (smallest)": ("audio", ("opus", "0")),
    "Audio · WAV (lossless)": ("audio", ("wav", "0")),
    "Audio · FLAC (lossless)": ("audio", ("flac", "0")),
}

COOKIE_CHOICES = ["None", "Chrome", "Edge", "Firefox", "Brave", "Opera", "Vivaldi"]

# Which YouTube app yt-dlp pretends to be. YouTube rate-limits the media URLs
# it hands out, and how hard depends on the client — hence the speed test.
YT_CLIENTS = ["Auto", "tv", "tv_simply", "ios", "web_safari", "android_vr",
              "mweb", "web"]


COOKIE_DIR = app_dir() / "cookies"


def write_cookie_file(job_id: int, cookies: list) -> str | None:
    """Write the browser's cookies for one site as a Netscape cookies.txt.

    They come from the YTGrab extension (chrome.cookies), which sidesteps
    Chrome's cookie encryption on Windows. One file per job, deleted as soon
    as the job ends.
    """
    try:
        COOKIE_DIR.mkdir(parents=True, exist_ok=True)
        lines = ["# Netscape HTTP Cookie File", ""]
        for c in cookies or []:
            name, value = str(c.get("name", "")), str(c.get("value", ""))
            domain = str(c.get("domain", "")).strip()
            if not name or not domain or "\t" in name + value or "\n" in name + value:
                continue
            host_only = bool(c.get("hostOnly"))
            if host_only:
                domain = domain.lstrip(".")
            elif not domain.startswith("."):
                domain = "." + domain
            if c.get("httpOnly"):
                domain = "#HttpOnly_" + domain
            lines.append("\t".join([
                domain,
                "FALSE" if host_only else "TRUE",
                str(c.get("path") or "/"),
                "TRUE" if c.get("secure") else "FALSE",
                str(int(float(c.get("expirationDate") or 0))),
                name,
                value,
            ]))
        path = COOKIE_DIR / f"job-{job_id}-{secrets.token_hex(4)}.txt"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(path)
    except Exception:
        return None


def purge_cookie_files() -> None:
    try:
        for f in COOKIE_DIR.glob("job-*.txt"):
            f.unlink(missing_ok=True)
    except Exception:
        pass


def impersonation_available() -> bool:
    """curl_cffi lets yt-dlp look like a real Chrome to Cloudflare."""
    import importlib.util
    try:
        return importlib.util.find_spec("curl_cffi") is not None
    except Exception:
        return False


def urlsplit_safe(url: str) -> str:
    """scheme://host of a link, or "" — used as the Referer on retries."""
    from urllib.parse import urlsplit
    try:
        p = urlsplit(url)
        return f"{p.scheme}://{p.netloc}" if p.scheme and p.netloc else ""
    except Exception:
        return ""


def host_of(url: str) -> str:
    from urllib.parse import urlsplit
    try:
        h = (urlsplit(url).hostname or "").lower()
    except Exception:
        return ""
    return h[4:] if h.startswith("www.") else h


# (pattern, plain message) — first match wins, checked case-insensitively
_HUMAN_ERRORS: list[tuple[str, str]] = [
    (r"cloudflare|anti-bot|ddos-guard",
     "The site's bot protection stopped the download."),
    (r"failed to decrypt with dpapi|could not copy .*cookie|cookie.*database|"
     r"app.bound|failed to decrypt",
     "Couldn't read that browser's cookies — Chrome, Edge and Brave lock them "
     "on Windows. Send the link from the YTGrab extension instead."),
    (r"sign in to confirm (you.?re|you are) not a bot",
     "YouTube wants proof you're human — send it from the YTGrab extension "
     "(it brings your login along)."),
    (r"sign in to confirm your age|age.restricted|inappropriate for some users",
     "Age-restricted — send it from the YTGrab extension while logged in."),
    (r"members.only|join this channel",
     "Members-only — send it from the extension, logged in as a member."),
    (r"private video|video is private",
     "This video is private."),
    (r"video unavailable|has been removed|no longer available|"
     r"account .* terminated|removed for violating",
     "This video isn't available any more — it was removed or taken down."),
    (r"not available in your country|geo.?restrict|blocked it in your country",
     "This video is blocked in your country."),
    (r"premieres in|live event will begin|this live event|is upcoming",
     "This hasn't started yet — try again once it's live or published."),
    (r"\bdrm\b",
     "This video is DRM-protected, so it can't be downloaded."),
    (r"requested format is not available",
     "That quality isn't offered for this video — try “Best quality”."),
    (r"ffmpeg|ffprobe",
     "ffmpeg is missing or failed — install it from the bar at the top."),
    (r"blob:",
     "That address only exists inside the browser tab (a blob: link). Send the "
     "page from the YTGrab extension instead — it can see the real stream."),
    (r"unsupported url|no video formats found|no video could be found|"
     r"unable to extract|no media found",
     "Couldn't find a video on that page."),
    (r"http error 401|login required|logged.in|log in to|sign in to view",
     "This needs you to be logged in — send it from the YTGrab extension "
     "while logged in on that site."),
    (r"http error 403|forbidden",
     "The site refused the download (access denied)."),
    (r"http error 404|\b404\b",
     "Nothing at that link — it's broken or the video was deleted."),
    (r"http error 429|too many requests",
     "The site says we're asking too often. Wait a few minutes and retry."),
    (r"http error 5\d\d",
     "The site is having problems right now. Try again later."),
    (r"errno 28|no space left",
     "Your disk is full."),
    (r"errno 13|permission denied|access is denied",
     "Couldn't write to the download folder — is it read-only, or is the file "
     "open somewhere?"),
    (r"timed out|connection (reset|refused|aborted)|getaddrinfo|"
     r"name or service not known|temporary failure in name resolution|"
     r"network is unreachable|remote end closed",
     "Couldn't reach the site — check your connection and retry."),
    (r"certificate verify failed|ssl",
     "Secure connection to the site failed."),
]


ANSI_RX = re.compile(r"\x1b\[[0-9;]*m")


def humanize_error(raw: str) -> str:
    """Turn yt-dlp's error text into one plain sentence."""
    text = ANSI_RX.sub("", str(raw or ""))
    for pattern, human in _HUMAN_ERRORS:
        if re.search(pattern, text, re.I):
            return human
    # unknown error: at least strip the plumbing
    text = re.sub(r"^\s*(ERROR:\s*)?(\[[\w:.-]+\]\s*)?([\w-]+:\s*)?", "", text)
    text = re.sub(r"\s*\(caused by .*$", "", text, flags=re.S)
    text = re.sub(r";?\s*please report this issue.*$", "", text, flags=re.I | re.S)
    text = text.strip().rstrip(".")
    return (text[:1].upper() + text[1:] + ".") if text else "Something went wrong."


# --------------------------------------------------------------------------
# finding video on pages yt-dlp has no extractor for
# --------------------------------------------------------------------------
_MEDIA_EXT = r"(?:m3u8|mpd|mp4|m4v|webm|mov|mkv|flv|mp3|m4a)"
_URL_END = r"[\s\"'<>()\\,\]]"
_MEDIA_RX = re.compile(
    r"https?://[^\s\"'<>()\\]+?\." + _MEDIA_EXT + r"(?:\?[^\s\"'<>()\\]*)?(?=" + _URL_END + r"|$)",
    re.I)
_REL_MEDIA_RX = re.compile(
    r"[\"'](/[^\"'\s<>]+?\.(?:m3u8|mpd|mp4|webm|m4v))(\?[^\"'\s<>]*)?[\"']", re.I)
# pieces of a stream rather than the stream itself
_SEGMENT_RX = re.compile(
    r"\.(?:ts|m4s|aac)$|(?:^|[/_.-])(?:seg(?:ment)?|chunk|frag(?:ment)?|part)[-_]?\d+",
    re.I)


def find_media_urls(text: str, base: str = "") -> list[str]:
    """Every stream / video-file address in a page, best guess first.

    Players often keep their source inside a script as JSON, with the slashes
    escaped (https:\\/\\/…) — unescape first, then sweep. Segments (.ts, .m4s,
    seg-12…) are pieces of a stream and are skipped; manifests beat files,
    'master' beats a single quality, previews and trailers sink to the bottom.
    """
    import html as _html
    from urllib.parse import urljoin, urlsplit
    # undo both layers, in either order: HTML entities (&quot; &#x2F;) and
    # script escapes (\/ \u0026) — sites stack them both ways round
    t = text or ""
    for _ in range(2):
        t = _html.unescape(t)
        t = t.replace("\\/", "/").replace("\\u002F", "/").replace("\\u002f", "/")
        t = t.replace("\\u0026", "&").replace("\\u003d", "=").replace("\\u003D", "=")
    found: list[str] = []
    seen: set[str] = set()

    def keep(u: str) -> None:
        u = u.rstrip(".,;")
        if u in seen:
            return
        seen.add(u)
        path = urlsplit(u).path
        if _SEGMENT_RX.search(path) and not re.search(r"\.(?:m3u8|mpd)$", path, re.I):
            return
        found.append(u)

    for m in _MEDIA_RX.finditer(t):
        keep(m.group(0))
    if base:
        for m in _REL_MEDIA_RX.finditer(t):
            keep(urljoin(base, m.group(1) + (m.group(2) or "")))

    def rank(u: str) -> int:
        low = u.lower()
        path = urlsplit(low).path
        score = 0
        if path.endswith((".m3u8", ".mpd")):
            score += 100
        if any(k in path for k in ("master", "playlist", "manifest", "index.m3u8")):
            score += 20
        for q, pts in (("2160", 14), ("1440", 12), ("1080", 10), ("720", 6), ("480", 3)):
            if q in low:
                score += pts
                break
        if any(k in low for k in ("preview", "thumb", "sprite", "trailer", "teaser",
                                  "sample", "/ads/", "advert")):
            score -= 60
        if path.endswith((".mp3", ".m4a")):
            score -= 40
        return -score

    return sorted(found, key=rank)


_FILE_EXT_RX = re.compile(
    r"\.(?:zip|rar|7z|tar|gz|tgz|bz2|xz|pdf|epub|cbz|cbr|exe|msi|apk|ipa|dmg|iso|"
    r"img|bin|jar|mp4|mkv|webm|mov|avi|wmv|flv|m4v|mp3|m4a|flac|wav|ogg|opus|"
    r"jpe?g|png|gif|webp|psd|txt|docx?|xlsx?|pptx?)$", re.I)


def find_download_links(text: str, base: str) -> list[str]:
    """The links a page itself marks as its Download button — how simple file
    hosts (MediaFire and the like) hand out the file. Only links the page
    labels as a download count; a link that merely ends in .pdf doesn't."""
    import html as _html
    from urllib.parse import urljoin, urlsplit
    found: dict[str, int] = {}
    for m in re.finditer(r"<a\b([^>]*)>", text or "", re.I):
        attrs = m.group(1)
        hm = re.search(r"""href\s*=\s*["']([^"']+)["']""", attrs, re.I)
        if not hm:
            continue
        href = _html.unescape(hm.group(1)).strip()
        if href.startswith(("#", "javascript:", "mailto:")):
            continue
        u = urljoin(base, href)
        if not u.startswith("http") or u.split("#")[0] == base.split("#")[0]:
            continue
        low = attrs.lower()
        marked = (re.search(r"\bdownload\b", re.sub(r"""href\s*=\s*["'][^"']*["']""", "", low))
                  or re.search(r"""(?:id|class)\s*=\s*["'][^"']*(?:download|dl-?btn)""", low))
        if not marked:
            continue
        score = 3 + (2 if _FILE_EXT_RX.search(urlsplit(u).path) else 0)
        found[u] = max(found.get(u, 0), score)
    return [u for u, _ in sorted(found.items(), key=lambda kv: -kv[1])]


def page_title_of(html_text: str) -> str:
    import html as _html
    for rx in (r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)',
               r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title',
               r"<title[^>]*>([^<]+)</title>"):
        m = re.search(rx, html_text or "", re.I)
        if m:
            t = _html.unescape(m.group(1)).strip()
            if t:
                return t[:200]
    return ""


def clean_name(title: str, limit: int = 150) -> str:
    """A title as a Windows-safe file name."""
    t = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", str(title or ""))
    return re.sub(r"\s+", " ", t).strip().strip(".")[:limit].strip()


def safe_filename(title: str) -> str:
    """A title as a Windows-safe file name, with yt-dlp's % escaped."""
    return clean_name(title).replace("%", "%%") or "video"


def fetch_page(opts: dict, url: str, limit: int = 6_000_000) -> str:
    """Read a page with the same login / headers / disguise as the download."""
    import yt_dlp
    from yt_dlp.networking.common import Request
    keep = ("cookiefile", "cookiesfrombrowser", "http_headers", "proxy",
            "socket_timeout", "nocheckcertificate")
    o = {k: v for k, v in opts.items() if k in keep}
    o.update(quiet=True, no_warnings=True)
    ext = {}
    if "generic" in (opts.get("extractor_args") or {}) and impersonation_available():
        from yt_dlp.networking.impersonate import ImpersonateTarget
        ext["impersonate"] = ImpersonateTarget.from_str("chrome")
    with yt_dlp.YoutubeDL(o) as ydl:
        with ydl.urlopen(Request(url, extensions=ext)) as r:
            return r.read(limit).decode("utf-8", "ignore")


# --------------------------------------------------------------------------
# file-host albums (Bunkr)
# --------------------------------------------------------------------------
# yt-dlp doesn't know Bunkr, so YTGrab brings its own extractor. An album
# becomes a playlist whose entries are only resolved — file id → storage path
# → signed link — right before each one downloads, because the links expire.
# If Bunkr changes its site under us, gallery-dl (which the updater keeps
# fresh) takes over.

BUNKR_ROOT = "https://bunkr.cr"
BUNKR_API = "https://dl.bunkr.cr/api/_001_v2"
BUNKR_SIGN = "https://glb-apisign.cdn.cr/sign"
# old domains that only 404 or bounce now
BUNKR_LEGACY = {"bunkr.ax", "bunkr.cat", "bunkr.ru", "bunkrr.ru", "bunkr.su",
                "bunkrr.su", "bunkr.la", "bunkr.is", "bunkr.to"}
BUNKR_MIRRORS = ("https://bunkr.cr", "https://bunkr.si", "https://bunkr.ph")
_BUNKR_HOST = r"(?:app\.)?(?P<host>bunkr+\.[a-z]{2,10})"
BUNKR_ALBUM_PATTERN = r"(?i)^https?://" + _BUNKR_HOST + r"/a/(?P<id>[\w-]+)"
BUNKR_FILE_PATTERN = (r"(?i)^https?://(?:" + _BUNKR_HOST + r"/[fvid]/(?P<id>[\w.-]+)"
                      r"|(?:dl|get)\.bunkr+\.[a-z]{2,10}/file/(?P<num>\d+))")
BUNKR_ALBUM_RX = re.compile(BUNKR_ALBUM_PATTERN)
BUNKR_FILE_RX = re.compile(BUNKR_FILE_PATTERN)


def album_kind(url: str) -> str:
    """'album' or 'file' for a Bunkr link, '' for anything else."""
    u = (url or "").strip()
    if BUNKR_ALBUM_RX.match(u):
        return "album"
    if BUNKR_FILE_RX.match(u):
        return "file"
    return ""


def bunkr_root(host: str | None) -> str:
    host = (host or "").lower()
    return BUNKR_ROOT if not host or host in BUNKR_LEGACY else "https://" + host


def split_name(name: str, fallback_ext: str = "") -> tuple[str, str]:
    """'Clip.MP4' -> ('Clip', 'mp4'), keeping any other dots in the name."""
    name = (name or "").strip()
    stem, dot, ext = name.rpartition(".")
    if dot and stem.strip() and 1 <= len(ext) <= 5 and ext.isalnum():
        return stem.strip(), ext.lower()
    return name or "file", (fallback_ext or "").lower()


def media_extension_ok(ext: str) -> bool:
    """Would yt-dlp write a file with this extension? It refuses anything
    that isn't video, audio, an image or a subtitle — album files like that
    (zips, PDFs…) are fetched directly instead, so a mixed album still comes
    down whole."""
    ext = (ext or "").lower()
    try:
        from yt_dlp.utils import _UnsafeExtensionError
        return ext in _UnsafeExtensionError.ALLOWED_EXTENSIONS
    except Exception:
        return ext in {"mp4", "mkv", "webm", "mov", "m4v", "avi", "jpg", "jpeg",
                       "png", "gif", "webp", "mp3", "m4a", "flac", "wav", "ogg"}


def bunkr_album_title(page: str) -> str:
    import html as _html
    m = (re.search(r'property="og:title"\s+content="([^"]*)"', page or "")
         or re.search(r"<h1[^>]*>([^<]+)</h1>", page or ""))
    t = _html.unescape(_html.unescape(m.group(1))) if m else ""
    return re.sub(r"\s+", " ", t).strip()


def bunkr_album_items(page: str) -> list[dict]:
    """The file list Bunkr's advanced album view embeds as window.albumFiles."""
    _, _, rest = (page or "").partition("window.albumFiles = [")
    if not rest:
        return []
    body = rest.split("</script>", 1)[0]
    items = []
    for block in re.findall(r"\{(.*?)\n\s*\}", body, re.S):
        def num(key):
            m = re.search(rf"\b{key}:\s*(\d+)", block)
            return int(m.group(1)) if m else None

        def txt(key):
            m = re.search(rf'\b{key}:\s*("(?:[^"\\]|\\.)*")', block)
            if not m:
                return ""
            try:
                return str(json.loads(m.group(1).replace("\\'", "'")))
            except Exception:
                return m.group(1).strip('"')

        fid, slug = num("id"), txt("slug")
        if not fid and not slug:
            continue
        items.append({"id": fid, "slug": slug,
                      "name": txt("original") or txt("name"),
                      "ext": split_name(txt("name"))[1],     # the stored file's own
                      "size": num("size"), "thumb": txt("thumbnail")})
    return items


def bunkr_page_info(page: str) -> dict:
    """File id, name and thumbnail from a Bunkr file page."""
    import html as _html
    out = {}
    m = re.search(r'data-file-id="(\d+)"', page or "") or re.search(r"/file/(\d+)", page or "")
    out["id"] = m.group(1) if m else ""
    m = (re.search(r'property="og:title"\s+content="([^"]*)"', page or "")
         or re.search(r"<h1[^>]*>([^<]+)</h1>", page or ""))
    out["name"] = _html.unescape(m.group(1)).strip() if m else ""
    m = re.search(r'property="og:image"\s+content="([^"]*)"', page or "")
    out["thumb"] = _html.unescape(m.group(1)) if m else ""
    return out


def _ydl_json(ydl, url: str, body: dict | None = None, headers: dict | None = None):
    from yt_dlp.networking.common import Request
    data = json.dumps(body).encode() if body is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    with ydl.urlopen(Request(url, data=data, headers=hdrs)) as r:
        return json.loads(r.read(2_000_000).decode("utf-8", "ignore") or "{}")


def bunkr_signed_url(ydl, file_id, name: str = "") -> tuple[str, str]:
    """A file id -> (signed download link, original name) — the way Bunkr's
    own Download button gets one: ask where the file lives, then have that
    path signed."""
    from urllib.parse import quote, urlencode
    hdrs = {"Referer": "https://dl.bunkr.cr/", "Origin": "https://dl.bunkr.cr"}
    meta = _ydl_json(ydl, BUNKR_API, {"id": str(file_id)}, hdrs)
    base, path = str(meta.get("mediafiles") or ""), str(meta.get("path") or "")
    if not base.startswith("http") or not path.startswith("/"):
        raise ValueError("Bunkr doesn't know where this file is — it was probably deleted")
    sign = _ydl_json(ydl, BUNKR_SIGN + "?path=" + quote(path, safe=""), None,
                     {"Referer": "https://dl.bunkr.cr/"})
    if not sign.get("token"):
        raise ValueError("Bunkr wouldn't sign the download link")
    original = str(meta.get("original") or "")
    query = {"token": sign["token"], "ex": sign.get("ex", "")}
    if name or original:
        query["n"] = name or original
    return base.rstrip("/") + quote(path, safe="/") + "?" + urlencode(query), original


def bunkr_check_link(ydl, url: str) -> int | None:
    """Make sure a link leads to the file itself — while Bunkr's storage is
    in maintenance it quietly redirects to a placeholder video, which would
    otherwise be saved under the real name. Returns the size when known."""
    from yt_dlp.networking.common import Request
    with ydl.urlopen(Request(url, headers={"Range": "bytes=0-0",
                                           "Referer": BUNKR_ROOT + "/"})) as r:
        final = str(r.url or url)
        span = r.headers.get("Content-Range") or ""
        r.read(1)
    if re.search(r"/maint(?:enance)?[\w-]*\.mp4$", final.split("?")[0], re.I):
        raise ValueError("Bunkr's file server is down for maintenance — try again later")
    m = re.search(r"/(\d+)\s*$", span)
    return int(m.group(1)) if m else None


def gallery_dl_available() -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec("gallery_dl") is not None
    except Exception:
        return False


def gallery_dl_files(url: str, warn=None) -> tuple[str, list[dict]]:
    """Ask gallery-dl for every file behind a link: (album name, files).

    The fallback for when Bunkr changes its site — gallery-dl usually has a
    fix out within days, and the updater brings it in.
    """
    import logging
    from gallery_dl import extractor as gext
    from gallery_dl.extractor.message import Message
    ex = gext.find(url)
    if ex is None:
        return "", []

    class _Forward(logging.Handler):
        def emit(self, record):
            if warn and record.levelno >= logging.WARNING:
                warn("gallery-dl: " + record.getMessage())

    log = logging.getLogger(getattr(ex, "category", "") or "gallery-dl")
    handler = _Forward()
    log.addHandler(handler)
    title, files = "", []
    try:
        for msg in ex:
            kw = msg[-1] if isinstance(msg[-1], dict) else {}
            if msg[0] == Message.Directory:
                title = str(kw.get("album_name") or kw.get("title") or title)
            elif msg[0] == Message.Url:
                hdrs = {k: v for k, v in (kw.get("_http_headers") or {}).items()
                        if k.lower() in ("referer", "user-agent")}
                files.append({
                    "url": msg[1],
                    "name": f"{kw.get('filename') or 'file'}.{kw.get('extension') or 'bin'}",
                    "slug": str(kw.get("slug") or ""),
                    "headers": hdrs, "thumb": kw.get("thumbnail") or "",
                    "size": kw.get("size") or None,
                })
                title = title or str(kw.get("album_name") or "")
    finally:
        log.removeHandler(handler)
    return title, files


# --------------------------------------------------------------------------
# any other picture / file host: gallery-dl
# --------------------------------------------------------------------------
# gallery-dl reads hundreds of picture and file hosts (gofile, pixeldrain,
# filester, cyberdrop, saint, jpg5, imgbox, erome, kemono…). A link goes its
# way when gallery-dl has a reader made for that site and yt-dlp doesn't, and
# then comes down like a Bunkr album: one row, files as uploaded, in a folder
# named after the album.

# gallery-dl readers that match anything — not "it knows this site"
# gallery-dl's readers report a failure with log.traceback(exc), a method its
# own command line adds to its loggers. Used as a library they're plain
# loggers, and the real error turns into "'Logger' object has no attribute
# 'traceback'" — so plain loggers get it too.
if not hasattr(logging.Logger, "traceback"):
    # a reader that catches an error and goes on to say "not found" logs the
    # real one here first: show it (as a warning, so it reaches the job's log)
    logging.Logger.traceback = lambda self, exc=None: exc is not None and self.warning(
        "%s: %s", type(exc).__name__, str(exc)[:300])


# Instagram blocks accounts that ask too much too fast: one Instagram read at
# a time across the whole app (the picker's listing and every download)
INSTAGRAM_LOCK = threading.Lock()

GDL_CATCH_ALL = {"generic", "directlink", "ytdl", "recursive", "noop",
                 "urlshortener", "oauth"}
# kinds of gallery-dl link that are one file rather than an album
GDL_SINGLE = {"file", "media", "image", "direct-link", "video", "gif", "show"}
# …except where "media" is a profile's Media tab (X, Bluesky, Nitter, Boosty)
GDL_MEDIA_TABS = {"twitter", "bluesky", "nitter", "boosty"}


def gdl_single(ex) -> bool:
    """Is this gallery-dl link one file (not an album or a profile)?"""
    sub = getattr(ex, "subcategory", "")
    return sub in GDL_SINGLE and not (sub == "media"
                                      and getattr(ex, "category", "") in GDL_MEDIA_TABS)


def url_folder_name(url: str) -> str:
    """A folder name from a link, for a collection that doesn't say what
    it's called: "x.com myveedoll", "simpcity.cr emmiep.411907"."""
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(url)
    except Exception:  # noqa: BLE001
        return ""
    host = parts.netloc.lower().removeprefix("www.")
    skip = {"media", "status", "stories", "highlights", "threads", "posts", "a", "album",
            "albums", "gallery", "u", "user", "users", "f", "d", "folder", "l", "s", "p"}
    segs = [x for x in parts.path.split("/") if x and x.lower() not in skip
            and not re.fullmatch(r"page-\d+|post-\d+", x, re.I)]
    return safe_filename(" ".join([host] + segs[:2]))[:120]
# yt-dlp extractors that only know a site in order to refuse it
YTDLP_REFUSERS = {"KnownPiracy", "KnownDRM"}

# files not worth Turbo: pictures, and anything under 16 MB
SMALL_FILE_EXTS = {"jpg", "jpeg", "jpe", "jfif", "png", "gif", "webp", "avif", "bmp",
                   "heic", "tif", "tiff", "svg", "ico"}
SMALL_FILE_BYTES = 16 << 20
PLAIN_HTTP = "http_plain"     # a protocol name only yt-dlp's own downloader takes

_ROUTES: dict[str, str] = {}
_YTDLP_IES: list = []
_ROUTE_LOCK = threading.Lock()


def gallery_dl_extractor(url: str):
    """gallery-dl's reader for a link, or None if it only has a catch-all."""
    if not gallery_dl_available():
        return None
    try:
        from gallery_dl import extractor as gext
        ex = gext.find(url)
    except Exception:
        return None
    return ex if ex is not None and ex.category not in GDL_CATCH_ALL else None


def ytdlp_knows(url: str) -> bool:
    """Does yt-dlp have an extractor made for this site (not its catch-all)?"""
    with _ROUTE_LOCK:
        if not _YTDLP_IES:
            from yt_dlp.extractor import gen_extractor_classes
            _YTDLP_IES.extend(c for c in gen_extractor_classes()
                              if c.ie_key() not in ("Generic", *YTDLP_REFUSERS))
    return any(c.suitable(url) for c in _YTDLP_IES)


def prewarm_routes() -> None:
    """Load gallery-dl's and yt-dlp's site lists ahead of the first download
    (about a second, once) — run in the background shortly after start."""
    try:
        gallery_dl_extractor("https://example.com/")
        ytdlp_knows("https://example.com/")
    except Exception:
        pass


X_HOST = r"https?://(?:www\.|mobile\.)?(?:(?:[fv]x)?twitter|(?:fix(?:up|v))?x)\.com"
# first parts of an X address that aren't someone's profile
X_NOT_USERS = {"i", "home", "explore", "search", "settings", "messages", "notifications",
               "compose", "hashtag", "intent", "share", "login", "logout", "signup", "tos",
               "privacy", "jobs", "about", "download", "account"}


def x_link(url: str) -> str:
    """'post' for a post on X (Twitter), 'profile' for someone's profile or
    one of its tabs (media, likes…), '' for anything else."""
    url = (url or "").strip()
    if re.match(X_HOST + r"/(?:[^/?#]+|i/web)/status/\d+", url, re.I):
        return "post"
    m = re.match(X_HOST + r"/([^/?#]+)/?(?:media|tweets|with_replies|highlights|likes)?"
                          r"/?(?:[?#]|$)", url, re.I)
    if m and m.group(1).lower() not in X_NOT_USERS:
        return "profile"
    return ""


# sites a forum post links to that are someone's profile / feed, not media
LINKED_PROFILE_SITES = {"twitter", "instagram", "tiktok", "reddit", "fansly", "onlyfans",
                        "patreon", "bluesky", "facebook", "pinterest", "tumblr", "threads",
                        "weibo", "vk", "deviantart", "fanbox", "subscribestar", "boosty",
                        "youtube", "twitch", "linktree", "kick"}
# kinds of gallery-dl link that are a whole profile or feed
PROFILE_KINDS = {"user", "profile", "timeline", "tweets", "media", "posts", "likes",
                 "favorite", "favorites", "following", "followers", "search", "tag",
                 "channel", "home", "list", "highlights", "stories", "saved", "info",
                 "avatar", "background", "forum", "thread", "post", "members"}


def forum_link_is_media(qurl: str, sub, src) -> bool:
    """Is a link found in a forum post media worth following (a picture's
    page, a Bunkr / GoFile / Pixeldrain album, a video) — or someone's
    profile, another thread, a social feed?"""
    if x_link(qurl) == "profile" or ig_link(qurl):
        return False
    if sub is not None:
        cat, kind = getattr(sub, "category", ""), getattr(sub, "subcategory", "")
        if cat in ("kemono", "coomer") and "/post/" not in qurl:
            return False                         # a creator's whole archive
        if cat == getattr(src, "category", None):
            return kind.startswith("media")      # the forum's own media pages only
        if cat in LINKED_PROFILE_SITES and kind in PROFILE_KINDS:
            return False
        # anyone's whole profile or feed, on any site (Kemono, Redgifs…)
        return kind not in {"user", "profile", "timeline", "tweets", "likes", "favorite",
                            "favorites", "following", "followers", "home", "channel",
                            "search", "tag", "forum", "thread", "members", "info",
                            "avatar", "background"}
    ie = ytdlp_ie(qurl)
    if ie is not None:
        try:
            single = ie.is_single_video(qurl)
        except Exception:  # noqa: BLE001
            single = None
        if single is not None:
            return single                            # a channel / playlist: no
        # yt-dlp doesn't say: go by the reader's name (YoutubeTab, …User…)
        return not re.search(r"tab|playlist|user|channel|profile|feed|search|list|live",
                             ie.ie_key(), re.I)
    return True


def login_cookie_sent(opts: dict, site: str) -> bool:
    """Is the site's logged-in cookie in the cookies this job carries?"""
    path = opts.get("cookiefile")
    if not path:
        return bool(opts.get("cookiesfrombrowser"))   # can't tell; assume so
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return True
    return any(f"\t{n}\t" in text for n in AUTH_COOKIES.get(site, ()))


def x_media_url(url: str) -> str:
    """A bare X profile means its videos and pictures: the Media tab (not
    the timeline, which is mostly other people's posts)."""
    m = re.match(r"(" + X_HOST + r"/[^/?#]+)/?(?:[?#].*)?$", (url or "").strip(), re.I)
    return m.group(1) + "/media" if m and x_link(url) == "profile" else url


IG_HOST = r"https?://(?:www\.)?instagram\.com"
IG_NOT_USERS = {"p", "reel", "reels", "tv", "stories", "explore", "accounts", "direct",
                "about", "legal", "developer", "web", "emails", "challenge", "s", "share"}


def ig_link(url: str) -> str:
    """'stories' for Instagram stories and highlights, 'profile' for
    someone's profile, '' for anything else (posts and reels stay with
    yt-dlp, which reads them without a login)."""
    url = (url or "").strip()
    if re.match(IG_HOST + r"/(?:stories/|s/aGlnaGxpZ2h0)", url, re.I):
        return "stories"
    m = re.match(IG_HOST + r"/([^/?#]+)/?(?:posts|reels|tagged)?/?(?:[?#]|$)", url, re.I)
    if m and m.group(1).lower() not in IG_NOT_USERS:
        return "profile"
    return ""


def ig_posts_url(url: str) -> str:
    """A bare Instagram profile means all its posts: the Posts tab, read
    straight (gallery-dl would otherwise hand it over as one "posts" album)."""
    m = re.match(r"(" + IG_HOST + r"/[^/?#]+)/?(?:[?#].*)?$", (url or "").strip(), re.I)
    return m.group(1) + "/posts/" if m and ig_link(url) == "profile" else url


def gdl_first(url: str) -> str:
    """Sites where gallery-dl reads better than yt-dlp even though yt-dlp
    knows them: X (profiles, and a post's pictures as well as its videos)
    and Instagram stories, highlights and profiles (yt-dlp's reader there
    breaks whenever Instagram changes its pages; gallery-dl asks Instagram's
    API). Returns which ('x', 'instagram') or ''."""
    if x_link(url):
        return "x"
    if ig_link(url):
        return "instagram"
    return ""


# the cookie that says you're logged in, per site
AUTH_COOKIES = {"x": ("auth_token",), "instagram": ("sessionid",)}
SITE_NAMES = {"x": "X", "instagram": "Instagram"}


def album_route(url: str) -> str:
    """Which way a link goes: 'bunkr' (YTGrab's own reader), 'gallery'
    (gallery-dl knows the site and yt-dlp doesn't), or '' (yt-dlp, as ever).
    Loads gallery-dl the first time — call it off the UI thread."""
    url = (url or "").strip()
    if album_kind(url):
        return "bunkr"
    if url in _ROUTES:
        return _ROUTES[url]
    route = ""
    try:
        # X: gallery-dl reads profiles (yt-dlp can't) and a post's pictures
        # as well as its videos (yt-dlp only the videos)
        if gallery_dl_extractor(url) is not None and (gdl_first(url) or not ytdlp_knows(url)):
            route = "gallery"
    except Exception:
        pass
    if len(_ROUTES) > 500:
        _ROUTES.clear()
    _ROUTES[url] = route
    return route


def gallery_folder(ex, kw: dict, url: str) -> str:
    """The album's folder name, the way gallery-dl itself would name it
    (the last part of its directory format), or '' for a single file."""
    sub = getattr(ex, "subcategory", "")
    if gdl_single(ex):
        return ""
    fmts = tuple(getattr(ex, "directory_fmt", ()) or ())
    name = ""
    title = kw.get("album_name") or kw.get("title")
    if sub == "album" and isinstance(title, str) and title.strip() \
            and not any(k in (fmts[-1] if fmts else "") for k in ("album", "title")):
        # some sites file albums under their uploader (erome: "{user}");
        # an album link should land in a folder named after the album
        aid = kw.get("album_id") or kw.get("id")
        name = f"{title.strip()} ({aid})" if aid else title.strip()
    elif len(fmts) >= 2:
        try:
            from gallery_dl import formatter
            name = formatter.parse(fmts[-1]).format_map(kw)
        except Exception:
            name = ""
    # fields the site didn't fill come out as "None"; drop them, and any
    # brackets left empty, but keep the rest ("Album (abc123)") intact
    name = re.sub(r"\bNone\b", "", str(name or ""))
    name = re.sub(r"\(\s*\)|\[\s*\]", "", name).strip(" -_")
    if not name:
        for key in ("album_name", "title", "name", "folder", "gallery", "user"):
            if isinstance(kw.get(key), str) and kw[key].strip():
                name = kw[key]
                break
    if not name:
        # still an album: name it after the site and the link's id
        tail = [p for p in (urlsplit_path(url) or "").split("/") if p]
        name = f"{ex.category} {tail[-1] if tail else ''}"
    return re.sub(r"\s+", " ", name).strip()[:150]


def urlsplit_path(url: str) -> str:
    from urllib.parse import urlsplit
    try:
        return urlsplit(url).path
    except Exception:
        return ""


def gallery_error(exc: Exception) -> str:
    """gallery-dl's exceptions as one plain sentence."""
    name = type(exc).__name__
    status = getattr(exc, "status", None)
    if name == "NotFoundError" or status == 404:
        return "Nothing at that link — it was deleted, or the link is wrong"
    if name in ("AuthRequired", "AuthorizationError", "AuthenticationError") or status == 401:
        return ("This needs you to be logged in — send it from the YTGrab extension "
                "while logged in on that site")
    if name == "ChallengeError" or status in (403, 503):
        return ("The site's bot check stopped us — open the page in your browser and "
                "send it from the YTGrab extension (it brings the pass along)")
    if status == 429:
        return "The site says we're asking too often. Wait a few minutes and retry"
    text = str(exc).strip() or name
    return text[:1].upper() + text[1:200]


def fetch_direct(ydl, url: str, dest: Path, headers: dict, on_progress,
                 stop: threading.Event) -> None:
    """Plain HTTP download with resume, for album files yt-dlp won't write."""
    from yt_dlp.networking.common import Request
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    hdrs = dict(headers or {})
    if have:
        hdrs["Range"] = f"bytes={have}-"
    with ydl.urlopen(Request(url, headers=hdrs)) as r:
        if have and r.status != 206:
            have = 0                       # the server ignored the range
        m = re.search(r"/(\d+)\s*$", r.headers.get("Content-Range") or "")
        length = int(r.headers.get("Content-Length") or 0)
        total = int(m.group(1)) if m else (have + length if length else 0)
        got = have
        with open(part, "ab" if have else "wb") as f:
            while True:
                if stop.is_set():
                    raise Cancelled()
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                on_progress(got, total)
    if total and got < total:
        raise OSError("the connection dropped before the end — retry to resume")
    os.replace(part, dest)


_ALBUM_IES: list = []


def album_extractors() -> list:
    """YTGrab's own extractors, built on first use (they need yt-dlp)."""
    if not _ALBUM_IES:
        _ALBUM_IES.extend(_make_album_extractors())
    return _ALBUM_IES


def install_album_extractors(ydl) -> None:
    """Put YTGrab's extractors in front of yt-dlp's own — its catch-all
    generic extractor would claim the link first otherwise."""
    try:
        _install_mega_downloader()
    except Exception:  # noqa: BLE001
        pass
    try:
        classes = album_extractors()
        for cls in classes:
            ydl.add_info_extractor(cls())
        keys = [c.ie_key() for c in classes]
        ydl._ies = {**{k: ydl._ies[k] for k in keys}, **ydl._ies}
    except Exception:
        pass


# --------------------------------------------------------------------------
# YouTube posts (community tab): neither yt-dlp nor gallery-dl reads them
# --------------------------------------------------------------------------
YT_POST_RX = re.compile(
    r"https?://(?:www\.|m\.)?youtube\.com/(?:post/(?P<id>[\w-]+)"
    r"|(?:channel/[\w-]+|@[^/?#]+|c/[^/?#]+)/community\?(?:[^#]*&)?lb=(?P<lb>[\w-]+))", re.I)


def yt_post_id(url: str) -> str:
    """The post's id for a YouTube post link, '' for anything else."""
    m = YT_POST_RX.match((url or "").strip())
    return (m.group("id") or m.group("lb")) if m else ""


_YT_POSTS: dict = {}            # post id -> what's in it (read once per job)


def youtube_post(ie, post_id: str) -> dict:
    """What a YouTube post holds: its author, text, pictures (original size,
    uncropped) and videos. `ie` is any yt-dlp extractor — its downloader
    brings the job's cookies and network settings."""
    if post_id in _YT_POSTS:
        return _YT_POSTS[post_id]
    from yt_dlp.networking import HEADRequest
    if not ie._get_cookies("https://www.youtube.com/").get("SOCS"):
        ie._set_cookie(".youtube.com", "SOCS", "CAI")   # the EU consent page: no thanks
    page = ie._download_webpage(f"https://www.youtube.com/post/{post_id}", post_id,
                                headers={"Accept-Language": "en-US,en;q=0.9"})
    data = ie._search_json(r"var\s+ytInitialData\s*=", page, "post data", post_id)

    def find(o, key):
        if isinstance(o, dict):
            if key in o:
                yield o[key]
            for v in o.values():
                yield from find(v, key)
        elif isinstance(o, list):
            for v in o:
                yield from find(v, key)

    post = next(find(data, "backstagePostRenderer"), None)
    if not post:
        from yt_dlp.utils import ExtractorError
        raise ExtractorError("That YouTube post is gone, or it's members-only", expected=True)
    runs = lambda o: "".join(r.get("text", "") for r in (o or {}).get("runs") or [])  # noqa: E731
    att = post.get("backstageAttachment") or {}
    pictures = []
    for img in ([i.get("backstageImageRenderer") for i in
                 (att.get("postMultiImageRenderer") or {}).get("images") or []]
                + [att.get("backstageImageRenderer")]):
        thumbs = ((img or {}).get("image") or {}).get("thumbnails") or []
        if thumbs:
            # "=s4284-c-fcrop64…" is a square crop; "=s0" is the original
            base = thumbs[-1]["url"].split("=", 1)[0]
            pictures.append(base + "=s0")
    videos = [v for v in find(att, "videoId") if isinstance(v, str)]
    exts = []
    for u in pictures:
        ext = "jpg"
        try:
            r = ie._request_webpage(HEADRequest(u), post_id, note=False, fatal=False)
            ctype = (r.headers.get("Content-Type") or "") if r else ""
            ext = {"image/png": "png", "image/webp": "webp", "image/gif": "gif"}.get(
                ctype.split(";")[0].strip(), "jpg")
        except Exception:  # noqa: BLE001
            pass
        exts.append(ext)
    info = {"id": post_id, "author": runs(post.get("authorText")).strip() or "YouTube",
            "text": re.sub(r"\s+", " ", runs(post.get("contentText"))).strip(),
            "pictures": list(zip(pictures, exts)), "videos": list(dict.fromkeys(videos))}
    if len(_YT_POSTS) > 50:
        _YT_POSTS.clear()
    _YT_POSTS[post_id] = info
    return info



def yt_post_has_pictures(opts: dict, url: str) -> bool:
    """Does this YouTube post hold pictures? (Read once; the reader reuses it.)"""
    import yt_dlp
    from yt_dlp.extractor.common import InfoExtractor
    keep = ("cookiefile", "cookiesfrombrowser", "http_headers", "proxy", "socket_timeout")
    try:
        with yt_dlp.YoutubeDL({**{k: v for k, v in opts.items() if k in keep},
                               "quiet": True, "no_warnings": True}) as ydl:
            return bool(youtube_post(InfoExtractor(ydl), yt_post_id(url))["pictures"])
    except Exception:  # noqa: BLE001
        return False

# --------------------------------------------------------------------------
# Mega: folders and files. Everything on Mega is encrypted with the key in
# the link (the part after #); the files are decrypted as they download.
# --------------------------------------------------------------------------
MEGA_PROTOCOL = "ytgrab_mega"          # yt-dlp hands these to MegaFD below
MEGA_ERRORS = {
    -2: "That Mega link is broken — copy the whole link, including the part after #",
    -9: "Nothing at that Mega link — the folder or file was deleted",
    -11: "Mega refused access to that folder",
    -16: "Mega has taken this down",
    -17: "Mega's free download limit is used up for now — wait a few hours, then retry "
         "(files already saved are skipped)",
    -4: "Mega's free download limit is used up for now — wait a few hours, then retry "
        "(files already saved are skipped)",
}


def mega_parse(url: str) -> dict | None:
    """A Mega link's parts: {'kind': 'folder'|'file', 'id', 'key', 'sub', 'file'}
    — or None when it isn't one. Knows /folder/ID#KEY (with /folder/SUB or
    /file/X after the key), /file/ID#KEY and the old #F!ID!KEY / #!ID!KEY."""
    u = (url or "").strip()
    m = re.match(r"https?://(?:www\.)?mega(?:\.co)?\.nz/(folder|file)/([\w-]+)(?:#([\w-]+))?"
                 r"(?:/folder/([\w-]+))?(?:/file/([\w-]+))?", u, re.I)
    if m:
        return {"kind": m.group(1).lower(), "id": m.group(2), "key": m.group(3) or "",
                "sub": m.group(4) or "", "file": m.group(5) or ""}
    m = re.match(r"https?://(?:www\.)?mega(?:\.co)?\.nz/#(F)?!([\w-]+)!([\w-]+)", u, re.I)
    if m:
        return {"kind": "folder" if m.group(1) else "file", "id": m.group(2),
                "key": m.group(3), "sub": "", "file": ""}
    return None


def _mega_b64(s: str) -> bytes:
    import base64
    s = s.replace("-", "+").replace("_", "/").replace(",", "")
    return base64.b64decode(s + "=" * (-len(s) % 4))


def _mega_err(code: int):
    from yt_dlp.utils import ExtractorError
    return ExtractorError(MEGA_ERRORS.get(code, f"Mega said no (error {code})"), expected=True)


def mega_api(ydl, cmd: dict, folder: str = "") -> dict:
    """One Mega API call, retried while Mega says "busy, try again"."""
    import random
    from yt_dlp.networking.common import Request
    url = f"https://g.api.mega.co.nz/cs?id={random.randint(0, 10**9)}"
    if folder:
        url += f"&n={folder}"
    for attempt in range(6):
        with ydl.urlopen(Request(url, data=json.dumps([cmd]).encode(),
                                 headers={"Content-Type": "application/json"})) as r:
            res = json.loads(r.read().decode("utf-8", "replace"))
        if isinstance(res, list) and res:
            res = res[0]
        if isinstance(res, int):
            if res in (-3, -18) and attempt < 5:          # busy / temporarily unavailable
                time.sleep(min(2 ** attempt, 16))
                continue
            raise _mega_err(res)
        if isinstance(res, dict) and isinstance(res.get("e"), int) and res["e"] < 0:
            raise _mega_err(res["e"])
        return res
    raise _mega_err(-3)


def _mega_node_key(raw: bytes) -> tuple[bytes, int]:
    """(AES key, CTR nonce) from a file's 32-byte key."""
    import struct
    k = struct.unpack(">8I", raw)
    aes = struct.pack(">4I", k[0] ^ k[4], k[1] ^ k[5], k[2] ^ k[6], k[3] ^ k[7])
    return aes, (k[4] << 32) | k[5]


def _mega_attrs(enc: str, key: bytes) -> dict | None:
    from Cryptodome.Cipher import AES
    plain = AES.new(key, AES.MODE_CBC, b"\0" * 16).decrypt(_mega_b64(enc)).rstrip(b"\0")
    if not plain.startswith(b"MEGA{"):
        return None
    try:
        return json.loads(plain[4:].decode("utf-8", "replace"))
    except ValueError:
        return None


def mega_list(ydl, link: dict) -> tuple[str, list[dict]]:
    """A Mega folder's (or file's) name and its files: [{'name', 'size',
    'path' (subfolders, flattened), 'spec' (what the downloader needs)}]."""
    from Cryptodome.Cipher import AES
    from yt_dlp.utils import ExtractorError
    if not link["key"]:
        raise ExtractorError("That Mega link has no key — copy the whole link, including "
                             "the part after #", expected=True)
    try:
        lkey = _mega_b64(link["key"])
    except Exception:  # noqa: BLE001
        raise _mega_err(-2)
    if link["kind"] == "file":
        if len(lkey) != 32:
            raise _mega_err(-2)
        info = mega_api(ydl, {"a": "g", "p": link["id"]})
        aes, _ = _mega_node_key(lkey)
        attrs = _mega_attrs(info.get("at", ""), aes)
        if attrs is None:
            raise ExtractorError("The key in that Mega link doesn't fit (the part after #)",
                                 expected=True)
        name = str(attrs.get("n") or link["id"])
        return "", [{"name": name, "size": info.get("s"), "path": "", "h": link["id"],
                     "spec": f"!{link['id']}!{link['key']}"}]
    if len(lkey) != 16:
        raise _mega_err(-2)
    res = mega_api(ydl, {"a": "f", "c": 1, "ca": 1, "r": 1}, folder=link["id"])
    nodes = res.get("f") or []
    ecb = AES.new(lkey, AES.MODE_ECB)
    info: dict[str, dict] = {}
    for n in nodes:
        raw = None
        for pair in str(n.get("k") or "").split("/"):
            _h, _, enc = pair.partition(":")
            if enc:
                try:
                    raw = ecb.decrypt(_mega_b64(enc))
                    break
                except Exception:  # noqa: BLE001
                    raw = None
        if raw is None:
            continue
        akey = _mega_node_key(raw)[0] if n.get("t") == 0 and len(raw) == 32 else raw[:16]
        attrs = _mega_attrs(n.get("a", ""), akey)
        if attrs is None:
            continue
        info[n["h"]] = {"t": n.get("t"), "p": n.get("p"), "name": str(attrs.get("n") or n["h"]),
                        "size": n.get("s"), "raw": raw}
    if nodes and not info:
        raise ExtractorError("The key in that Mega link doesn't fit (the part after #)",
                             expected=True)
    # the folder the link points at: a subfolder when it names one, else the top
    roots = [h for h, v in info.items() if v["t"] == 1 and v["p"] not in info]
    top = link["sub"] if link["sub"] in info else (roots[0] if roots else "")

    def under(h):                     # the folders between `top` and h, or None
        parts, cur = [], info.get(h, {}).get("p")
        while cur and cur != top:
            if cur not in info:
                return None
            parts.append(info[cur]["name"])
            cur = info[cur]["p"]
        return list(reversed(parts)) if cur == top or not top else None

    files = []
    import base64
    for h, v in info.items():
        if v["t"] != 0 or (link["file"] and h != link["file"]):
            continue
        sub = under(h)
        if sub is None:
            continue
        key = base64.urlsafe_b64encode(v["raw"]).decode().rstrip("=")
        files.append({"name": v["name"], "size": v["size"], "path": " - ".join(sub),
                      "h": h, "spec": f"{link['id']}!{h}!{key}"})
    files.sort(key=lambda f: (f["path"], f["name"].lower()))
    return (info[top]["name"] if top in info else link["id"]), files


def mega_fetch(ydl, spec: str, dest: str, on_progress=None, stop=None) -> int:
    """Download one Mega file into `dest`, decrypting as it comes, picking up
    where an earlier try stopped. `spec` is 'FOLDER!NODE!KEY' (or
    '!FILE!KEY'). Returns the size."""
    from Cryptodome.Cipher import AES
    from yt_dlp.networking.common import Request
    folder, node, key = spec.split("!", 2)
    aes, nonce = _mega_node_key(_mega_b64(key))
    cmd = {"a": "g", "g": 1, "ssl": 1}
    cmd["n" if folder else "p"] = node
    info = mega_api(ydl, cmd, folder=folder)
    link, size = info.get("g"), int(info.get("s") or 0)
    if not link:
        raise _mega_err(-17 if info.get("tl") else -9)
    path = Path(dest)
    have = path.stat().st_size if path.exists() else 0
    have -= have % 16                       # whole cipher blocks only
    if size and have >= size:
        return size
    with open(path, "ab") as fh:
        fh.truncate(have)
    try:
        r = ydl.urlopen(Request(f"{link}/{have}-" if have else link))
    except Exception as exc:  # noqa: BLE001
        if "509" in str(exc):
            raise _mega_err(-17)
        raise
    cipher = AES.new(aes, AES.MODE_CTR, nonce=b"", initial_value=(nonce << 64) + have // 16)
    got = have
    with r, open(path, "ab") as fh:
        while True:
            if stop is not None and stop.is_set():
                raise Cancelled()
            chunk = r.read(1 << 20)
            if not chunk:
                break
            fh.write(cipher.decrypt(chunk))
            got += len(chunk)
            if on_progress is not None:
                on_progress(got, size)
    if size and got < size:
        raise IOError(f"Mega stopped sending after {human(got)} of {human(size)} — retry to "
                      "pick up from there")
    return size or got


def _install_mega_downloader() -> None:
    """Teach yt-dlp the Mega protocol: decrypting downloads, with the usual
    progress, .part files and resuming. (aria2c can't decrypt, so it never
    claims these.)"""
    from yt_dlp.downloader import PROTOCOL_MAP
    if MEGA_PROTOCOL in PROTOCOL_MAP:
        return
    from yt_dlp.downloader.common import FileDownloader

    class MegaFD(FileDownloader):
        def real_download(self, filename, info_dict):
            spec = info_dict["url"].split("#ytgrab!", 1)[1]
            tmp = self.temp_name(filename)
            self.report_destination(filename)
            start = time.time()

            def prog(got, total):
                spent = max(time.time() - start, 0.001)
                self._hook_progress({
                    "status": "downloading", "downloaded_bytes": got, "total_bytes": total,
                    "filename": filename, "tmpfilename": tmp, "elapsed": spent,
                    "speed": got / spent,
                    "eta": (total - got) / (got / spent) if total and got else None,
                }, info_dict)

            size = mega_fetch(self.ydl, spec, tmp, prog)
            self.try_rename(tmp, filename)
            self._hook_progress({"status": "finished", "downloaded_bytes": size,
                                 "total_bytes": size, "filename": filename,
                                 "elapsed": time.time() - start}, info_dict)
            return True

    PROTOCOL_MAP[MEGA_PROTOCOL] = MegaFD


def _make_album_extractors() -> list:
    from urllib.parse import urlsplit
    from yt_dlp.extractor.common import InfoExtractor
    from yt_dlp.utils import ExtractorError, smuggle_url, unsmuggle_url

    def gone():
        return ExtractorError("Nothing at that Bunkr link — the album or file was "
                              "deleted (404)", expected=True)

    class BunkrBase(InfoExtractor):
        def _page(self, url: str, video_id: str, note: str) -> tuple[str, str]:
            """Fetch a Bunkr page -> (html, the root it came from). Bunkr
            rotates domains and Cloudflare guards some, so a refusal on one
            is retried on a mirror."""
            p = urlsplit(url)
            path = p.path + (f"?{p.query}" if p.query else "")
            first = f"{p.scheme}://{p.netloc}"
            last = None
            for root in [first] + [r for r in BUNKR_MIRRORS if r != first]:
                try:
                    page, urlh = self._download_webpage_handle(root + path, video_id, note=note)
                    final = urlsplit(urlh.url)
                    return page, f"{final.scheme}://{final.netloc}"
                except ExtractorError as exc:
                    if getattr(exc.cause, "status", None) == 404:
                        raise gone()
                    last = exc
            raise last

        def _extra_files(self):
            """Where non-media files go for the worker to fetch directly."""
            extra = self._downloader.params.get("ytgrab_extra_files")
            return extra if isinstance(extra, list) else None

    class BunkrFileIE(BunkrBase):
        IE_NAME = "bunkr:file"
        IE_DESC = "Bunkr files (YTGrab)"
        _VALID_URL = BUNKR_FILE_PATTERN
        # one file per link: yt-dlp then runs our match filter on an album
        # entry *before* resolving it, so Stop lands between two files
        _RETURN_TYPE = "video"

        def _real_extract(self, url):
            url, data = unsmuggle_url(url, {})
            data = (data or {}).get("ytgrab") or {}
            m = BUNKR_FILE_RX.match(url)
            slug = m.group("id") or ""
            root = bunkr_root(m.group("host")) if m.group("host") else BUNKR_ROOT
            file_id = data.get("id") or m.group("num")
            name, thumb = data.get("name") or "", data.get("thumb") or ""
            size, link = data.get("size"), data.get("url")
            headers = dict(data.get("headers") or {})
            vid = slug or str(file_id)
            webpage = f"{root}/f/{slug}" if slug else url
            if name and not link:
                # re-pasting an album to pick up new files: anything already
                # on disk needs no trip to Bunkr — yt-dlp just skips it
                stem, ext = split_name(name)
                try:
                    have = self._downloader.prepare_filename({
                        "id": vid, "title": stem, "ext": ext,
                        "playlist_title": data.get("album"), "playlist": data.get("album")})
                except Exception:  # noqa: BLE001
                    have = ""
                if ext and media_extension_ok(ext) and have and os.path.isfile(have):
                    return {"id": vid, "title": stem, "ext": ext, "url": webpage,
                            "thumbnail": thumb or None, "webpage_url": webpage}
            problem = None
            if not link:
                try:
                    if not file_id:
                        page, root = self._page(webpage, vid, "Reading the file page")
                        info = bunkr_page_info(page)
                        file_id, name = info["id"], name or info["name"]
                        thumb = thumb or info["thumb"]
                        if not file_id:
                            raise ValueError("the file page has no file id on it")
                    link, original = bunkr_signed_url(self._downloader, file_id, name)
                    name = name or original
                except ExtractorError as exc:
                    if exc.expected and "404" in str(exc):
                        raise
                    problem = exc
                except Exception as exc:  # noqa: BLE001
                    problem = exc
            if problem is not None:
                # their site changed? gallery-dl may already know the new way
                self.report_warning(f"Bunkr's usual way failed ({problem}) — asking gallery-dl")
                files = []
                if gallery_dl_available() and slug:
                    try:
                        files = gallery_dl_files(webpage, self.report_warning)[1]
                    except Exception as exc:  # noqa: BLE001
                        self.report_warning(f"gallery-dl couldn't either: {exc}")
                if not files:
                    raise ExtractorError(f"Couldn't get this file from Bunkr: {problem}",
                                         expected=True)
                f = files[0]
                link, name = f["url"], name or f["name"]
                thumb, size = thumb or f["thumb"], size or f["size"]
                headers.update(f["headers"])
            try:
                size = bunkr_check_link(self._downloader, link) or size
            except ValueError as exc:
                raise ExtractorError(str(exc), expected=True)
            except Exception:  # noqa: BLE001
                pass                       # the download itself will say what's wrong
            stem, ext = split_name(name, Path(urlsplit(link).path).suffix[1:])
            headers.setdefault("Referer", root + "/")
            if not media_extension_ok(ext):
                extra = self._extra_files()
                if extra is None:
                    raise ExtractorError(f"{stem}.{ext} isn't a video, audio or image "
                                         "file", expected=True)
                extra.append({"url": link, "name": f"{stem}.{ext}", "headers": headers,
                              "size": size, "album": data.get("album") or ""})
                return self.playlist_result([], vid, stem)
            return {
                "id": vid, "title": stem, "ext": ext, "url": link,
                "filesize": size, "thumbnail": thumb or None,
                "http_headers": headers, "webpage_url": webpage,
            }

    class BunkrAlbumIE(BunkrBase):
        IE_NAME = "bunkr:album"
        IE_DESC = "Bunkr albums (YTGrab)"
        _VALID_URL = BUNKR_ALBUM_PATTERN

        def _real_extract(self, url):
            m = BUNKR_ALBUM_RX.match(url)
            album_id, root = m.group("id"), bunkr_root(m.group("host"))
            title, items, problem = "", [], None
            try:
                page, root = self._page(f"{root}/a/{album_id}?advanced=1", album_id,
                                        "Reading the album")
                title = bunkr_album_title(page)
                items = bunkr_album_items(page)
                if not items:
                    items = self._linked_items(root, album_id)
            except ExtractorError as exc:
                if exc.expected and "404" in str(exc):
                    raise
                problem = exc
            if not items and gallery_dl_available():
                self.report_warning("Bunkr's album page didn't list its files the usual "
                                    "way — asking gallery-dl")
                try:
                    gtitle, files = gallery_dl_files(url, self.report_warning)
                except Exception as exc:  # noqa: BLE001
                    files, gtitle = [], ""
                    problem = problem or exc
                title = title or gtitle
                items = [{"slug": f["slug"], "name": f["name"], "url": f["url"],
                          "headers": f["headers"], "thumb": f["thumb"],
                          "size": f["size"]} for f in files if f["slug"]]
            if not items:
                if problem is not None:
                    raise ExtractorError(f"Couldn't read this Bunkr album: {problem}",
                                         expected=True)
                raise ExtractorError("This Bunkr album is empty", expected=True)
            title = title or album_id
            return self.playlist_result(self._entries(root, items, title), album_id, title)

        def _linked_items(self, root: str, album_id: str) -> list[dict]:
            """The plain album view: links to each file's page, maybe spread
            over several pages."""
            items, seen = [], set()
            for n in range(1, 51):
                page, root = self._page(f"{root}/a/{album_id}" + (f"?page={n}" if n > 1 else ""),
                                        album_id, f"Reading page {n} of the album")
                for slug in re.findall(r'href="(?:https?://[^"/]+)?/[fvi]/([\w.-]+)"', page):
                    if slug not in seen:
                        seen.add(slug)
                        items.append({"slug": slug})
                if not re.search(rf"[?&]page={n + 1}\b", page):
                    break
            return items

        def _entries(self, root: str, items: list[dict], title: str) -> list:
            used: dict[str, int] = {}
            extra = self._extra_files()
            entries = []
            for it in items:
                stem, ext = split_name(it.get("name") or "", it.get("ext") or "")
                if it.get("name"):
                    # two uploads called "video.mp4" must not overwrite or
                    # "already have" each other
                    key = f"{stem}.{ext}".lower()
                    used[key] = used.get(key, 0) + 1
                    if used[key] > 1:
                        stem = f"{stem} ({used[key]})"
                data = {"id": it.get("id"), "thumb": it.get("thumb"), "size": it.get("size"),
                        "url": it.get("url"), "headers": it.get("headers"), "album": title,
                        "name": (f"{stem}.{ext}" if ext else stem) if it.get("name") else ""}
                if it.get("name") and ext and not media_extension_ok(ext) and extra is not None:
                    extra.append(data)          # the worker fetches it after the rest
                    continue
                # size, picture and type ride along, so the picker can list
                # the album without resolving every file
                entries.append(self.url_result(
                    smuggle_url(f"{root}/f/{it['slug']}", {"ytgrab": data}), BunkrFileIE,
                    it["slug"], stem if it.get("name") else None,
                    filesize=it.get("size"), thumbnail=it.get("thumb") or None,
                    ext=ext or None))
            return entries

    class GalleryDLIE(InfoExtractor):
        IE_NAME = "gallery-dl"
        IE_DESC = "picture & file hosts via gallery-dl (YTGrab)"
        _VALID_URL = r"(?i)^https?://"

        @classmethod
        def suitable(cls, url):
            url, data = unsmuggle_url(url, {})
            if (data or {}).get("ytgrab_bundle"):       # the bundle reader's
                return False
            if (data or {}).get("ytgrab_gdl"):          # sent here on purpose
                return True
            return album_route(url) == "gallery"

        def _prime(self, ex) -> None:
            """Give gallery-dl the job's login (cookies sent from the
            extension) and browser identity before it reads the site.

            Some readers set themselves up from the cookies they hold when
            they start — X's decides there whether it's logged in or a guest —
            so the cookies go in between gallery-dl opening its session and
            the reader's own setup, not after both."""
            from gallery_dl.extractor.common import Extractor as GdlExtractor
            split = getattr(type(ex), "initialize", None) is GdlExtractor.initialize
            if split:
                ex._init = lambda: None                 # session and cookie jar only
                try:
                    ex.initialize()
                finally:
                    del ex._init
            else:
                ex.initialize()
            ua = (self._downloader.params.get("http_headers") or {}).get("User-Agent")
            if ua and getattr(ex, "session", None) is not None:
                ex.session.headers["User-Agent"] = ua
            for c in list(self._downloader.cookiejar):
                try:
                    ex.cookies.set_cookie(copy.copy(c))
                except Exception:  # noqa: BLE001
                    pass
            if getattr(ex, "basecategory", "") == "xenforo":
                # forums (SimpCity & co.): read pages in order, so a page link
                # ("…/page-3") means that page only, and a thread link the
                # whole thread from its first page (gallery-dl's default goes
                # newest-first and takes every earlier page along)
                try:
                    from gallery_dl import config as gconfig
                    gconfig.set(("extractor", ex.category), "order-posts", "asc")
                except Exception:  # noqa: BLE001
                    pass
            if split:
                ex._init()                              # now the reader, with the login
            if getattr(ex, "category", "") == "instagram" and getattr(ex, "cookies", None):
                # gallery-dl invents its own csrftoken; with a real session the
                # browser's own one belongs to it — use that, as the browser does
                real = next((c.value for c in self._downloader.cookiejar
                             if c.name == "csrftoken" and "instagram.com" in c.domain), None)
                if real:
                    ex.csrf_token = real
                    ex.cookies.set("csrftoken", real, domain=ex.cookies_domain)

        def _real_extract(self, url):
            from gallery_dl.extractor.message import Message
            url, data = unsmuggle_url(url, {})
            if self._downloader.params.get("ytgrab_use_ytdlp"):
                ie = ytdlp_ie(url)                          # the fallback: yt-dlp's reader
                if ie is not None:
                    return self.url_result(url, ie.ie_key())
            url = ig_posts_url(x_media_url(url))
            depth = int((data or {}).get("depth") or 0)
            # an album found inside a profile / thread goes in that one's folder
            parent = str((data or {}).get("parent") or "")
            ex = gallery_dl_extractor(url)
            if ex is None:
                raise ExtractorError("gallery-dl has no reader for this site", expected=True)
            log = logging.getLogger(ex.category)
            fwd = _GdlLogForward(self)
            log.addHandler(fwd)
            head = []
            try:
                self._prime(ex)
                self.to_screen(f"Reading it with gallery-dl ({ex.category})")
                stream = iter(ex)
                # read up to the first file: the album needs its name before
                # yt-dlp names the first file after it
                for msg in stream:
                    head.append(msg)
                    if msg[0] == Message.Url or len(head) > 60:
                        break
            except Exception as exc:  # noqa: BLE001
                log.removeHandler(fwd)
                why = gallery_error(exc)
                if ex.category == "instagram" and type(exc).__name__ == "NotFoundError":
                    why = ("Instagram wouldn't show this account to YTGrab — its answer is in "
                           "the Log. If the account opens in your browser, your Instagram "
                           "login may have expired: log out and back in on instagram.com, "
                           "then send it from the extension again")
                raise ExtractorError(why, expected=True)
            kw = next((m[-1] for m in head if m[0] == Message.Url and isinstance(m[-1], dict)),
                      None) or next((m[-1] for m in head if isinstance(m[-1], dict)), {})
            title = gallery_folder(ex, kw, url)
            if not title and not gdl_single(ex):
                title = url_folder_name(url)            # never loose in Downloads
            count = kw.get("count")
            count = int(count) if str(count or "").isdigit() and int(count) > 0 else None
            if not head:
                log.removeHandler(fwd)
                raise ExtractorError("Found nothing to download at that link", expected=True)
            entries = self._entries(ex, url, head, stream, title, count, depth, log, fwd,
                                    parent)
            return {"_type": "playlist", "id": f"{ex.category}-{abs(hash(url)) % 10**8}",
                    "title": title or None, "entries": entries, "playlist_count": count,
                    "webpage_url": url}

        def _entries(self, ex, page, head, stream, title, count, depth, log, fwd, parent):
            from gallery_dl.extractor.message import Message
            used: dict[str, int] = {}
            try:
                for msg in itertools.chain(head, stream):
                    if msg[0] == Message.Url:
                        entry = self._file(ex, msg[1], msg[-1], page, title, count, used,
                                           parent)
                        if entry is not None:
                            yield entry
                    elif msg[0] == Message.Queue:
                        yield from self._queued(msg[1], page, title, count, used, depth,
                                                parent, msg[-1] if isinstance(msg[-1], dict) else {},
                                                src=ex)
            except Exception as exc:  # noqa: BLE001
                if isinstance(exc, Cancelled) or type(exc).__name__ == "DownloadCancelled":
                    raise
                # what came down so far stays; say why the rest didn't
                self._downloader.report_error(f"gallery-dl stopped reading {ex.category}: "
                                              f"{gallery_error(exc)}")
            finally:
                log.removeHandler(fwd)

        def _queued(self, qurl, page, title, count, used, depth, parent, qkw=None, src=None):
            """A link the page points at (an image's own page, another
            album, a video elsewhere)."""
            from gallery_dl.extractor.message import Message
            if qurl.startswith("//"):                    # "//host/…": the page's own scheme
                qurl = "https:" + qurl
            sub = gallery_dl_extractor(qurl)
            if getattr(src, "basecategory", "") == "xenforo" and not forum_link_is_media(
                    qurl, sub, src):
                # a forum post links the person's Instagram / X / OnlyFans and
                # other threads too: those are not this post's media
                self.to_screen(f"Skipping a link to {host_of(qurl) or qurl} — a profile "
                               "or another thread, not media")
                return
            if sub is not None and gdl_single(sub) and depth < 3:
                # one picture behind its page: it belongs in this album
                try:
                    self._prime(sub)
                    for m in sub:
                        if m[0] == Message.Url:
                            entry = self._file(sub, m[1], m[-1], page, title, count, used,
                                               parent)
                            if entry is not None:
                                yield entry
                except Exception as exc:  # noqa: BLE001
                    self._downloader.report_error(f"{qurl}: {gallery_error(exc)}")
            elif album_kind(qurl):
                yield self.url_result(qurl, video_id=qurl)
            elif sub is not None and depth < 2:
                # a profile's albums: each in its own folder, inside the profile's
                yield self.url_result(smuggle_url(qurl, {"ytgrab_gdl": True, "depth": depth + 1,
                                                         "parent": title or parent}),
                                      GalleryDLIE, qurl,
                                      (qkw or {}).get("title") or (qkw or {}).get("album_name") or None)
            elif ytdlp_knows(qurl):
                yield self.url_result(qurl, video_id=qurl)
            else:
                self.report_warning(f"Skipping a link to {host_of(qurl) or qurl} — "
                                    "no reader for that site")

        def _file(self, src, furl, kw, page, title, count, used, parent=""):
            from urllib.parse import unquote
            if not isinstance(kw, dict):
                kw = {}
            if furl.startswith("//"):
                furl = "https:" + furl
            if furl.startswith("ytdl:"):                 # gallery-dl defers to yt-dlp
                # Instagram's videos come as "ytdl:<story page>4.mp4" plus a
                # plain MP4 (with sound) as the fallback: take the MP4. Handing
                # the page to yt-dlp would bring it straight back here, and the
                # whole highlight would be read again for every video.
                direct = next((u for u in (kw.get("_fallback") or ())
                               if isinstance(u, str) and u.startswith("http")), None)
                if direct:
                    furl = direct
                else:
                    target = furl[5:]
                    ie = ytdlp_ie(target)               # yt-dlp's own reader, never ours
                    if ie is None:
                        self.report_warning(f"Skipping {target} — no reader for it")
                        return None
                    return self.url_result(target, ie.ie_key())
            path = urlsplit_path(furl)
            from_link = unquote(path.rsplit("/", 1)[-1])
            fn, fext = str(kw.get("filename") or ""), str(kw.get("extension") or "")
            # some readers lose the real name (imgbox calls every picture
            # "Advertisement"); the link's own file name is the fallback
            name = f"{fn}.{fext}" if fn and fext else (from_link or fn or "file")
            stem, ext = split_name(name, Path(path).suffix[1:])
            key = f"{stem}.{ext}".lower()
            used[key] = used.get(key, 0) + 1
            if used[key] > 1:
                stem = f"{stem} ({used[key]})"
            headers = {k: v for k, v in (kw.get("_http_headers") or {}).items()
                       if k.lower() in ("referer", "origin", "user-agent")}
            ua = src.session.headers.get("User-Agent") if src.session is not None else None
            if ua:
                headers.setdefault("User-Agent", ua)
            headers.setdefault("Referer", page)
            # the site's cookies (bot-check pass, download tokens) go into
            # yt-dlp's jar, each scoped to its own domain
            for c in list(src.cookies or ()):
                try:
                    self._downloader.cookiejar.set_cookie(copy.copy(c))
                except Exception:  # noqa: BLE001
                    pass
            size = kw.get("size") if isinstance(kw.get("size"), int) else None
            thumb = kw.get("thumbnail")
            thumb = thumb if isinstance(thumb, str) and thumb.startswith("http") else None
            label = ""
            if getattr(src, "category", "") == "instagram" and kw.get("media_id"):
                # listed by date and caption, with the post's picture
                stem = str(kw["media_id"])
                text = re.sub(r"\s+", " ", str(kw.get("description") or "")).strip()
                day = kw.get("date")
                day = day.strftime("%Y-%m-%d") if hasattr(day, "strftime") else ""
                label = " · ".join(b for b in (day, text[:90] + ("…" if len(text) > 90 else ""))
                                   if b) or stem
                pic = kw.get("display_url")
                if isinstance(pic, str) and pic.startswith("http"):
                    thumb = pic
            elif getattr(src, "category", "") == "twitter" and kw.get("tweet_id"):
                # X's own file names are random letters; post id + number is
                # what gallery-dl calls them, and stays the same next time
                stem = f"{kw['tweet_id']}_{kw.get('num') or 1}"
                text = re.sub(r"https?://t\.co/\S+", "", str(kw.get("content") or ""))
                text = re.sub(r"\s+", " ", text).strip()
                day = kw.get("date")
                day = day.strftime("%Y-%m-%d") if hasattr(day, "strftime") else ""
                label = " · ".join(b for b in (day, text[:90] + ("…" if len(text) > 90 else ""))
                                   if b) or stem
                if ext in SMALL_FILE_EXTS and "pbs.twimg.com" in furl:
                    thumb = (re.sub(r"name=\w+", "name=small", furl) if "name=" in furl
                             else furl + ("&" if "?" in furl else "?") + "name=small")
            if thumb is None and ext in SMALL_FILE_EXTS and not used.get("_thumb"):
                # a picture album's own first picture stands in as its
                # thumbnail — once per album, not once per file
                used["_thumb"] = 1
                thumb = furl
            if not ext or not media_extension_ok(ext):
                extra = self._extra_files()
                if extra is not None:
                    extra.append({"url": furl, "name": f"{stem}.{ext}" if ext else stem,
                                  "headers": headers, "size": size, "album": title or "",
                                  "parent": parent})
                else:
                    self.report_warning(f"Skipping {stem}.{ext} — not a video, audio or image")
                return None
            entry = {
                # a number only within its post ("num") isn't one: the name,
                # kept unique above, is
                "id": stem if label else str(kw.get("id") or kw.get("slug") or stem),
                "title": stem, "ext": ext, "url": furl, "http_headers": headers,
                "filesize": size, "thumbnail": thumb, "webpage_url": page,
                "ytgrab_count": count, "ytgrab_parent": parent or None,
            }
            if label:
                entry["ytgrab_label"] = label          # what the picker shows
            dur = kw.get("duration")
            if isinstance(dur, (int, float)) and dur > 0:
                entry["duration"] = dur
            if ext in SMALL_FILE_EXTS or (size and size < SMALL_FILE_BYTES):
                # pictures and small files: starting aria2c and opening four
                # connections costs more than the file — an album of 90
                # pictures took 80 s that way. A protocol name aria2c doesn't
                # claim sends it to yt-dlp's own, lighter downloader instead.
                entry["protocol"] = PLAIN_HTTP
            return entry

        def _extra_files(self):
            extra = self._downloader.params.get("ytgrab_extra_files")
            return extra if isinstance(extra, list) else None

    class PageBundleIE(GalleryDLIE):
        """Media links read off a page in your browser by the extension (a
        SimpCity post or page, as you see it): pictures and videos posted
        into it come down as files, links to hosts are read like any other
        link. YTGrab never loads the page itself — so a site's bot check,
        which your browser already passed, doesn't stand in the way."""
        IE_NAME = "page-media"
        IE_DESC = "media links read from a page in your browser (YTGrab)"

        @classmethod
        def suitable(cls, url):
            return bool((unsmuggle_url(url, {})[1] or {}).get("ytgrab_bundle"))

        def _real_extract(self, url):
            import types
            page, data = unsmuggle_url(url, {})
            items = [u for u in (data or {}).get("ytgrab_bundle") or []
                     if isinstance(u, str) and u.startswith("http")]
            title = safe_filename(str((data or {}).get("title") or "").strip())[:150] \
                or url_folder_name(page)
            gex = gallery_dl_extractor(page)
            forum = getattr(gex, "basecategory", "") == "xenforo"
            # stands in for the page's reader: _queued / _file only look at these
            src = types.SimpleNamespace(
                category=getattr(gex, "category", "") or host_of(page),
                basecategory="xenforo" if forum else "", subcategory="page",
                session=None, cookies=None)
            return {"_type": "playlist", "id": f"page-{abs(hash(page)) % 10**8}",
                    "title": title, "entries": self._bundle(items, page, title, src),
                    "playlist_count": len(items), "webpage_url": page}

        def _bundle(self, items, page, title, src):
            used: dict[str, int] = {}
            count = len(items)
            media = VIDEO_EXTS | SMALL_FILE_EXTS | AUDIO_EXTS
            for u in items:
                # a forum attachment: /attachments/name-jpg.123/
                m = re.search(r"/attachments/([^/?#]+?)-(\w{2,5})\.\d+/?(?:[?#]|$)", u)
                ext = Path(urlsplit_path(u)).suffix[1:].lower()
                try:
                    if m and m.group(2).lower() in media:
                        entry = self._file(src, u, {"filename": m.group(1),
                                                    "extension": m.group(2).lower()},
                                           page, title, count, used)
                        if entry is not None:
                            yield entry
                    elif ext in media and gallery_dl_extractor(u) is None and not album_kind(u):
                        entry = self._file(src, u, {}, page, title, count, used)
                        if entry is not None:
                            yield entry
                    else:
                        yield from self._queued(u, page, title, count, used, 0, "", {}, src=src)
                except Exception as exc:  # noqa: BLE001
                    if isinstance(exc, Cancelled) or type(exc).__name__ == "DownloadCancelled":
                        raise
                    self.report_warning(f"{u}: {exc}")

    class YoutubePostIE(InfoExtractor):
        """A YouTube post (community tab): its pictures at full size, and the
        videos it shares. One thing comes down on its own; several go into a
        folder named after the post."""
        IE_NAME = "youtube:post"
        IE_DESC = "YouTube posts — pictures and videos (YTGrab)"
        _VALID_URL = r"https?://(?:www\.|m\.)?youtube\.com/"

        @classmethod
        def suitable(cls, url):
            return bool(yt_post_id(unsmuggle_url(url, {})[0]))

        def _real_extract(self, url):
            post_id = yt_post_id(unsmuggle_url(url, {})[0])
            info = youtube_post(self, post_id)
            author, text = info["author"], info["text"]
            entries = []
            for n, (pic, ext) in enumerate(info["pictures"], 1):
                entries.append({
                    # short names: the folder already says which post it is
                    "id": f"{post_id}_{n:02d}", "title": f"{n:02d}", "ext": ext,
                    "url": pic, "uploader": author, "description": text,
                    "webpage_url": f"https://www.youtube.com/post/{post_id}",
                    "thumbnail": pic, "protocol": PLAIN_HTTP,
                    "http_headers": {"Referer": "https://www.youtube.com/"},
                })
            for vid in info["videos"]:
                entries.append(self.url_result(f"https://www.youtube.com/watch?v={vid}",
                                               "Youtube", vid))
            if not entries:
                raise ExtractorError("That YouTube post has no pictures or videos — "
                                     "just text", expected=True)
            if len(entries) == 1:
                return entries[0]                      # one thing: no folder
            # the folder: author and the caption's start, without emoji and
            # hashtags — a long name would push past Windows' path limit
            line = re.sub(r"#\S+", "", text.split("\n")[0])
            line = re.sub(r"[^\w\s.,!?'&()+-]", "", line)
            line = re.sub(r"\s+", " ", line).strip()
            short = line[:40].rstrip() + ("…" if len(line) > 40 else "")
            title = safe_filename(f"{author} - {short}" if short else f"{author} - {post_id}")
            return self.playlist_result(entries, post_id, title)

    class MegaIE(InfoExtractor):
        """Mega folders and files: every file, decrypted with the link's key.
        A folder lists like an album (the picker shows names and sizes);
        files in subfolders keep the subfolder in their name."""
        IE_NAME = "mega"
        IE_DESC = "Mega folders and files (YTGrab)"
        _VALID_URL = r"https?://(?:www\.)?mega(?:\.co)?\.nz/"

        @classmethod
        def suitable(cls, url):
            return mega_parse(unsmuggle_url(url, {})[0]) is not None

        def _real_extract(self, url):
            link = mega_parse(unsmuggle_url(url, {})[0])
            title, files = mega_list(self._downloader, link)
            if not files:
                raise ExtractorError("That Mega folder is empty", expected=True)
            extra = self._downloader.params.get("ytgrab_extra_files")
            entries = []
            for f in files:
                stem, ext = split_name(f["name"])
                ext = ext.lower()
                shown = f"{f['path']} - {stem}" if f["path"] else stem
                packed = f"https://mega.nz/#ytgrab!{f['spec']}"
                if not media_extension_ok(ext):
                    # zips, PDFs…: fetched (and decrypted) next to the rest
                    if isinstance(extra, list):
                        extra.append({"name": f"{shown}.{ext}" if ext else shown,
                                      "size": f["size"], "album": title, "parent": "",
                                      "url": packed, "mega": f["spec"]})
                    continue
                entries.append({"id": f["h"], "title": shown, "ext": ext, "url": packed,
                                "protocol": MEGA_PROTOCOL, "filesize": f["size"],
                                "webpage_url": url})
            if link["kind"] == "file" and len(entries) == 1:
                return entries[0]
            return self.playlist_result(entries, link["id"], title or None)

    return [MegaIE, YoutubePostIE, PageBundleIE, BunkrAlbumIE, BunkrFileIE, GalleryDLIE]


class _GdlLogForward(logging.Handler):
    """gallery-dl's own warnings and errors, into the job's log (errors also
    mark the job as partly failed)."""

    def __init__(self, ie):
        super().__init__(logging.WARNING)
        self.ie = ie

    def emit(self, record):
        try:
            text = "gallery-dl: " + record.getMessage()
            if record.levelno >= logging.ERROR:
                self.ie._downloader.report_error(text)
            else:
                self.ie.report_warning(text)
        except Exception:  # noqa: BLE001
            pass


def probe_link(opts: dict, url: str) -> dict:
    """What a link actually is, without reading it: {'file': True} when it's
    a download rather than a web page, with the name it should be saved as."""
    import mimetypes
    import yt_dlp
    from urllib.parse import unquote
    from yt_dlp.networking.common import Request
    keep = ("cookiefile", "cookiesfrombrowser", "http_headers", "proxy",
            "socket_timeout", "nocheckcertificate")
    o = {k: v for k, v in opts.items() if k in keep}
    o.update(quiet=True, no_warnings=True)
    with yt_dlp.YoutubeDL(o) as ydl:
        with ydl.urlopen(Request(url, headers={"Range": "bytes=0-0"})) as r:
            final = str(r.url or url)
            ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            disp = r.headers.get("Content-Disposition") or ""
    name = ""
    m = (re.search(r"filename\*\s*=\s*[\w-]+''([^;]+)", disp, re.I)
         or re.search(r'filename\s*=\s*"([^"]+)"', disp, re.I)
         or re.search(r"filename\s*=\s*([^;]+)", disp, re.I))
    if m:
        name = unquote(m.group(1).strip())
    if not name:
        name = unquote(urlsplit_path(final).rsplit("/", 1)[-1])
    if name and "." not in name and ctype:
        name += mimetypes.guess_extension(ctype) or ""
    page = ctype in ("", "text/html", "application/xhtml+xml", "text/plain",
                     "application/json", "text/xml", "application/xml",
                     "text/javascript", "application/javascript")
    return {"file": bool(name) and ("attachment" in disp.lower() or not page),
            "type": ctype, "name": name, "url": final}


def ffmpeg_path() -> str | None:
    """Bundled copy first, then anything on PATH."""
    local = BIN_DIR / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if local.exists():
        return str(local)
    found = shutil.which("ffmpeg")
    return found or None


_CHILDREN: dict[int, weakref.WeakSet] = {}
_CHILDREN_LOCK = threading.Lock()


def track_child_processes() -> None:
    """Remember every process yt-dlp spawns, per worker thread.

    yt-dlp only notices our cancel flag inside its progress hooks, and an
    external downloader never calls those — so Stop has to kill aria2c (and
    any ffmpeg it started) directly.
    """
    import yt_dlp.utils as u
    if getattr(u.Popen, "_ytgrab_tracked", False):
        return
    orig = u.Popen.__init__

    def patched(self, *args, **kwargs):
        orig(self, *args, **kwargs)
        with _CHILDREN_LOCK:
            _CHILDREN.setdefault(threading.get_ident(), weakref.WeakSet()).add(self)

    u.Popen.__init__ = patched
    u.Popen._ytgrab_tracked = True


def kill_children(ident: int) -> int:
    with _CHILDREN_LOCK:
        procs = list(_CHILDREN.get(ident, ()))
    killed = 0
    for p in procs:
        try:
            if p.poll() is None:
                p.kill()
                killed += 1
        except Exception:
            pass
    return killed


def aria2_path() -> str | None:
    """aria2c: bundled copy, PATH, or winget's install locations."""
    local = BIN_DIR / ("aria2c.exe" if os.name == "nt" else "aria2c")
    if local.exists():
        return str(local)
    found = shutil.which("aria2c")
    if found:
        return found
    if os.name == "nt":
        la = Path(os.environ.get("LOCALAPPDATA", ""))
        link = la / "Microsoft" / "WinGet" / "Links" / "aria2c.exe"
        if link.exists():
            return str(link)
        try:
            for p in (la / "Microsoft" / "WinGet" / "Packages").glob(
                    "aria2.aria2*/**/aria2c.exe"):
                return str(p)
        except Exception:
            pass
    return None


def js_runtimes() -> dict:
    """yt-dlp solves YouTube's JavaScript challenges with an outside runtime.
    It only looks for Deno unless told otherwise, but Node and Bun do the
    job too — use whichever this PC has (a copy in YTGrab's bin folder
    first). With none, yt-dlp falls back to YouTube apps that need no
    JavaScript, which works today but is the first thing YouTube breaks."""
    deno = BIN_DIR / ("deno.exe" if os.name == "nt" else "deno")
    return {"deno": {"path": str(deno)} if deno.exists() else {}, "node": {}, "bun": {}}


PARTIAL_SUFFIXES = (".part", ".aria2", ".ytdl", ".temp")


def job_partials(targets) -> list[Path]:
    """Unfinished files belonging to these downloads, and nothing else.

    A target is the final path yt-dlp picked ("…/Title.mp4"); on disk that
    becomes Title.mp4.part, Title.f137.mp4.part, Title.mp4.part.aria2 and so
    on. Matching on "Title." keeps a parallel download's files out of it.
    """
    out: list[Path] = []
    for t in targets:
        p = Path(t)
        stem, folder = p.stem + ".", p.parent
        if not folder.is_dir():
            continue
        try:
            for f in folder.iterdir():
                if not f.name.startswith(stem) or not f.is_file():
                    continue
                if f.name.endswith(PARTIAL_SUFFIXES) or ".part-Frag" in f.name:
                    out.append(f)
        except Exception:
            pass
    return out


def stale_partials(folder: str, older_than: float = 120.0) -> list[Path]:
    """Leftovers anywhere in the download folder (one level deep), skipping
    anything touched recently — that would be a live download."""
    out: list[Path] = []
    now = time.time()
    try:
        root = Path(folder)
        dirs = [root] + [d for d in root.iterdir() if d.is_dir()][:200]
    except Exception:
        return out
    for d in dirs:
        try:
            for f in d.iterdir():
                if (f.is_file() and f.name.endswith(PARTIAL_SUFFIXES)
                        and now - f.stat().st_mtime > older_than):
                    out.append(f)
        except Exception:
            pass
    return out


def remove_files(paths) -> int:
    gone = 0
    for p in paths:
        try:
            Path(p).unlink()
            gone += 1
        except Exception:
            pass
    return gone


def aria2_progress(folder: str, prefix: str | None = None,
                   where: Path | None = None) -> tuple[int, int] | None:
    """Read aria2's control file to get real progress.

    aria2 writes its pieces at their own offsets, so the .part file's size
    means nothing — but the .aria2 control file carries a bitfield of the
    pieces that are actually done. Layout: version(2) ext(4) infoHashLen(4)
    infoHash(n) pieceLen(4) totalLen(8) uploadLen(8) bitfieldLen(4) bitfield.

    `where` is the folder the file is going to, when known: two albums can
    both be fetching a "1.mp4", and only the one in the right folder counts.
    """
    try:
        root = Path(folder)
        if where is not None and Path(where).is_dir():
            ctrls = [c for c in Path(where).iterdir() if c.name.endswith(".aria2")]
        else:
            ctrls = list(root.glob("*.aria2")) + list(root.glob("*/*.aria2"))
        if prefix:
            ctrls = [c for c in ctrls if c.name.startswith(prefix)]
        if not ctrls:
            return None
        ctrl = max(ctrls, key=lambda p: p.stat().st_mtime)
        b = ctrl.read_bytes()
        ihl = int.from_bytes(b[6:10], "big")
        if ihl > 64 or len(b) < 34 + ihl:
            return None
        piece = int.from_bytes(b[10 + ihl:14 + ihl], "big")
        total = int.from_bytes(b[14 + ihl:22 + ihl], "big")
        bf_len = int.from_bytes(b[30 + ihl:34 + ihl], "big")
        bits = b[34 + ihl:34 + ihl + bf_len]
        if not piece or not total or total > 10 << 40:
            return None
        done = min(total, sum(bin(byte).count("1") for byte in bits) * piece)
        return done, total
    except Exception:
        return None


YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")


def is_youtube(url: str) -> bool:
    h = host_of(url)
    return any(h == d or h.endswith("." + d) for d in YOUTUBE_HOSTS)


def build_opts(cfg: dict, fmt_key: str, playlist: bool, cookies: str,
               turbo: bool = False, impersonate: bool = False,
               album: bool = False, url: str = "") -> dict:
    kind, detail = FORMATS.get(fmt_key, FORMATS["Video · Best quality (MP4)"])
    outdir = cfg["download_dir"]

    if playlist:
        outtmpl = os.path.join(
            outdir,
            "%(playlist_title,playlist_id|)s",
            "%(playlist_index|)s%(playlist_index& - |)s%(title).150B.%(ext)s",
        )
    else:
        # one video: straight into the folder; a link that still turns out
        # to hold several (a post with three videos) gets a folder of its own
        outtmpl = os.path.join(outdir, "%(playlist_title,playlist_id|)s", "%(title).180B.%(ext)s")

    opts: dict = {
        "outtmpl": {"default": outtmpl},
        "noplaylist": not playlist,
        "ignoreerrors": "only_download" if playlist else False,
        "retries": 10,
        "fragment_retries": 10,
        "concurrent_fragment_downloads": 8,
        "continuedl": True,
        "noprogress": True,          # we render our own
        "quiet": True,
        "no_warnings": False,
        "consoletitle": False,
        "windowsfilenames": os.name == "nt",
        "trim_file_name": 200,
        "restrictfilenames": False,
        "overwrites": False,
        "postprocessors": [],
        "js_runtimes": js_runtimes(),
    }

    ff = ffmpeg_path()
    if ff:
        opts["ffmpeg_location"] = str(Path(ff).parent)

    if kind == "video":
        height = detail
        if height:
            opts["format"] = (
                f"bv*[height<={height}][ext=mp4]+ba[ext=m4a]/"
                f"bv*[height<={height}]+ba/b[height<={height}]/bv*+ba/b"
            )
        else:
            opts["format"] = "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b"
        opts["merge_output_format"] = "mp4"
        opts["postprocessors"].append(
            {"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": True}
        )
    else:
        codec, quality = detail
        opts["format"] = "ba/b"
        opts["postprocessors"].append(
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": codec,
                "preferredquality": quality,
                "nopostoverwrites": False,
            }
        )
        opts["postprocessors"].append(
            {"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": None}
        )

    if cookies and cookies != "None":
        opts["cookiesfrombrowser"] = (cookies.lower(),)

    client = str(cfg.get("yt_client", "Auto"))
    if client and client != "Auto":
        # "default" stays on the end as a fallback: if YouTube gives the
        # preferred client nothing (it often gives most clients nothing now),
        # yt-dlp drops through to its own working strategy instead of failing
        opts["extractor_args"] = {"youtube": {"player_client": [client, "default"]}}

    if impersonate:
        # a site we've already seen behind Cloudflare: go straight in as Chrome
        opts.setdefault("extractor_args", {})["generic"] = {"impersonate": ["chrome"]}

    # Not for YouTube: yt-dlp's own downloader asks it for the file in 10 MB
    # pieces, which YouTube serves at full speed, while plain requests like
    # aria2c's are held to about playback speed — measured 2-4x slower on a
    # 1080p video, and 20x on a short clip.
    if turbo and not is_youtube(url):
        a2 = aria2_path()
        if a2:
            # aria2c pulls one file over 16 connections at once; yt-dlp falls
            # back to its own downloader for protocols aria2c can't handle
            opts["external_downloader"] = {"default": a2}
            opts["external_downloader_args"] = {"aria2c": aria2_args(16)}

    if album:
        make_album_opts(opts, outdir, playlist)
    return opts


def aria2_args(conns: int) -> list[str]:
    # falloc needs admin rights on Windows; without them aria2 falls back to
    # writing zeros over the whole file before it downloads a byte, which
    # halves the speed. Plain writes at offsets are fine on NTFS.
    alloc = "none" if os.name == "nt" else "falloc"
    return [
        f"--max-connection-per-server={conns}", f"--split={conns}",
        "--min-split-size=1M", "--auto-save-interval=1",
        "--max-tries=5", "--retry-wait=2", "--connect-timeout=15",
        "--disk-cache=64M", f"--file-allocation={alloc}",
        "--lowest-speed-limit=0", "--enable-http-keep-alive=true",
    ]


def make_album_opts(opts: dict, outdir: str, playlist: bool = True,
                    lazy: bool = False) -> dict:
    """Turn a job's options into a file host's: every file exactly as it was
    uploaded, under its own name, in a folder named after the album. Nothing
    to pick or convert — and re-pasting the album later only fetches what's
    new. Changes `opts` in place and returns it."""
    opts["outtmpl"] = {"default": os.path.join(
        outdir, "%(ytgrab_parent|)s", "%(playlist_title|)s", "%(title).180B.%(ext)s")}
    opts["format"] = "b"
    opts["postprocessors"] = []
    opts.pop("merge_output_format", None)
    opts["noplaylist"] = not playlist
    opts["ignoreerrors"] = "only_download"
    # start on the first file while the rest of a big album is still being
    # read (gallery-dl hands them over one by one)
    opts["lazy_playlist"] = lazy
    opts["ytgrab_album"] = True
    if opts.get("external_downloader"):
        # 16 is aria2's ceiling, but file hosts answer "too many requests"
        # when an album opens that many connections file after file (Bunkr's
        # CDN does at 8), and 4 already fills a gigabit line from them
        opts["external_downloader_args"] = {"aria2c": aria2_args(4)}
    return opts


# --------------------------------------------------------------------------
# Qt
# --------------------------------------------------------------------------
try:
    from PySide6.QtCore import (
        Qt, QThread, Signal, QSize, QUrl, QTimer, QRectF, QPointF,
    )
    from PySide6.QtGui import (
        QColor, QDesktopServices, QFont, QFontMetricsF, QGuiApplication, QIcon,
        QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
    )
    from PySide6.QtWidgets import (
        QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame,
        QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
        QProgressBar, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QSystemTrayIcon,
        QTableWidgetItem, QVBoxLayout, QWidget,
    )
except Exception as exc:  # pragma: no cover
    sys.stderr.write(
        "PySide6 is not installed.\n"
        "Run Setup.bat once, or: pip install PySide6 yt-dlp\n\n%s\n" % exc
    )
    sys.exit(1)


# ---------------------------------------------------------------------------
# the look — "Vivid": a cinematic dark void. Near-white type at weight 400,
# where scale (not boldness) carries the hierarchy; square, outlined
# controls with no fills and no shadows; cool slate "veil" surfaces. Colour
# appears in exactly two places: the thumbnail of what you're grabbing,
# which melts into the top of the window, and — when there's nothing to
# show — a prism of glass cubes splitting light into red, blue and green.
# ---------------------------------------------------------------------------
HERO_FRACTION = 0.62                 # how far down the window the thumbnail reaches

# Animations can be switched off (Settings); every duration goes through ms().
MOTION = {"on": True}


def ms(duration: int) -> int:
    return duration if MOTION["on"] else 0


def focus_curve():
    """The design's one easing curve: a slow start and a decisive stop, like
    a lens pulling focus — cubic-bezier(0.52, 0.01, 0, 1)."""
    from PySide6.QtCore import QEasingCurve
    c = QEasingCurve(QEasingCurve.BezierSpline)
    c.addCubicBezierSegment(QPointF(0.52, 0.01), QPointF(0.0, 1.0), QPointF(1.0, 1.0))
    return c


FONT_DIR = Path(__file__).resolve().parent / "fonts"
# The design's face is Neue Montreal; Inter is the free stand-in it names. Its
# variable file carries an optical-size axis: the "display" cut (opsz 32) is
# the tight grotesk the big type wants, the text cut (14) reads best small.
FONTS = {"ui": "Inter"}


def load_fonts() -> None:
    from PySide6.QtGui import QFontDatabase
    if FONTS.get("loaded"):
        return
    FONTS["loaded"] = True
    fid = -1
    try:
        fid = QFontDatabase.addApplicationFont(str(FONT_DIR / "Inter.ttf"))
    except Exception:
        pass
    if fid < 0:
        FONTS["ui"] = "Helvetica Neue" if sys.platform == "darwin" else "Segoe UI"


def ui_font(px: int, caps: bool = False, bold: bool = False) -> QFont:
    """Inter at a size, with the design's tracking: -0.02em on display type,
    -0.01em on headings, +0.01em on body, +0.02em on uppercase labels."""
    f = QFont(FONTS["ui"])
    f.setPixelSize(px)
    if bold:
        f.setWeight(QFont.Bold)
    if FONTS["ui"] == "Inter" and hasattr(f, "setVariableAxis"):
        try:
            f.setVariableAxis(QFont.Tag("opsz"), 32 if px >= 28 else 14)
        except Exception:
            pass
    if caps:
        track = 0.02
    elif px >= 80:
        track = -0.02
    elif px >= 28:
        track = -0.01
    else:
        track = 0.01
    f.setLetterSpacing(QFont.AbsoluteSpacing, round(px * track, 2))
    return f


display_font = ui_font                 # older name, kept for anything still using it

BONE, OBSIDIAN, VEIL, ASH, FOG = "#FFFDF9", "#101010", "#495764", "#403F3F", "#8597A9"
# the prism's three channels — only ever inside the artwork, never on a control
PRISM = ("#FF2A2A", "#2A7FFF", "#2AFF2A")

# One theme: the design is dark by nature. (Colours with alpha are #AARRGGBB.)
PALETTES = {
    "dark": dict(canvas="#050605", text="#F2F5F3", muted="#8D9792", faint="#59625E",
                 line="#2A332F", line_soft="#1B211E",
                 card="#C8181D1B", card_hover="#D8202624", field="#B80D100F",
                 hover="#18FFFFFF", track="#22302A", popup="#121614", mint="#C9F5DD",
                 mint_deep="#8AE4C1"),
}

STYLE = Template("""
* { color: $text; }
QWidget#page, QWidget#clear { background: transparent; }
QDialog, QMessageBox { background: $popup; }
QMenu { background: $popup; border: 1px solid $line; border-radius: 5px; padding: 6px; }
QMenu::item { padding: 8px 22px 8px 12px; border-radius: 3px; }
QMenu::item:selected { background: $hover; }
QMenu::item:disabled { color: $faint; }
QMenu::separator { height: 1px; background: $line; margin: 6px 8px; }
QToolTip { background: $text; color: $canvas; border: none; padding: 6px 9px; }

QLabel#muted { color: $muted; font-size: 14px; }
QLabel#faint { color: $faint; font-size: 13px; }
QLabel#eyebrow { color: $muted; }
QLabel#statusText { color: $muted; font-size: 13px; }
QLabel#rowTitle { font-size: 16px; }
QLabel#rowStatus { color: $muted; font-size: 13px; }
QLabel#rowStatus[tone="good"] { color: $text; }
QLabel#rowStatus[tone="bad"] { color: $text; }
QLabel#tag { background: transparent; color: $text; border: 1px solid $muted; border-radius: 10px;
    padding: 1px 9px; font-size: 11px; min-height: 16px; }
QLabel#tag[tone="bad"] { border-color: $text; }
QLabel#thumb { background: transparent; }
QLabel#emptyTitle { color: $muted; }

QLineEdit { background: $field; border: 1px solid $line; border-radius: 20px; padding: 9px 16px;
    font-size: 15px; selection-background-color: $text; selection-color: $canvas; }
QLineEdit:hover { border-color: $muted; }
QLineEdit:focus { border-color: $text; }
QLineEdit:disabled { color: $faint; }
QLineEdit#bigUrl { font-size: 17px; padding: 14px 22px; border-radius: 22px; }

QComboBox { background: $field; border: 1px solid $line; border-radius: 19px; padding: 9px 16px;
    font-size: 14px; min-height: 20px; }
QComboBox:hover { border-color: $muted; }
QComboBox:focus { border-color: $text; }
QComboBox:disabled { color: $faint; }
QComboBox::drop-down { border: none; width: 30px; }
QComboBox::down-arrow { image: url($arrow); width: 12px; height: 8px; margin-right: 12px; }
QComboBox QAbstractItemView { background: $popup; border: 1px solid $line; padding: 6px; border-radius: 12px;
    outline: none; selection-background-color: $hover; selection-color: $text; }

QPushButton { background: transparent; border: 1px solid $line; border-radius: 20px;
    padding: 9px 16px; font-size: 13px; min-height: 18px; }
QPushButton:hover { background: $hover; border-color: $muted; }
QPushButton:pressed { background: $muted; border-color: $muted; color: $canvas; }
QPushButton:focus { border-color: $text; }
QPushButton:disabled { color: $faint; border-color: $line; background: transparent; }
QPushButton#primary { font-size: 15px; padding: 15px 30px; border-radius: 22px; color: $canvas;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 $mint, stop:1 $mint_deep); border: none; }
QPushButton#primary:hover { background: $mint; color: $canvas; }
QPushButton#tall { padding: 15px 22px; border-radius: 22px; }
QPushButton#ghost { border: none; padding: 8px 10px; color: $mint; }
QPushButton#ghost:hover { background: transparent; color: $muted; }
QPushButton#ghost:disabled { color: $faint; }
QPushButton#link { border: none; padding: 4px 6px; color: $muted; font-size: 13px; text-align: left; }
QPushButton#link:hover { background: transparent; color: $text; }
QPushButton#iconButton { border: none; padding: 0; min-width: 36px; min-height: 36px;
    max-width: 36px; max-height: 36px; }
QPushButton#iconButton:hover { background: $hover; border-radius: 18px; }
QPushButton#roundIcon { border: 1px solid $line; border-radius: 28px; background: #CC141816; padding: 0; }
QPushButton#roundIcon:hover { background: $hover; }
QPushButton#avatar { border: 2px solid $mint; border-radius: 24px; background: #CC141816; padding: 0; }
QProgressBar#mintBar { background: $track; border: none; border-radius: 2px; }
QProgressBar#mintBar::chunk { border-radius: 2px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 $mint_deep, stop:1 $mint); }

QCheckBox { spacing: 10px; background: transparent; font-size: 14px; }
QCheckBox::indicator { width: 18px; height: 18px; image: url($box_off); }
QCheckBox::indicator:checked { image: url($box_on); }
QCheckBox::indicator:disabled { image: url($box_dis); }
QCheckBox:disabled { color: $faint; }

QFrame#notice { background: #C8181D1B; border: 1px solid $line; border-radius: 22px; }
QFrame#notice QLabel { color: $text; font-size: 14px; }
QFrame#hairline { background: $line; border: none; max-height: 1px; min-height: 1px; }
QFrame#vline { background: $line; border: none; max-width: 1px; min-width: 1px; }

QProgressBar { background: $track; border: none; border-radius: 0; }
QProgressBar::chunk { background: $text; }
QProgressBar[tone="bad"]::chunk { background: $muted; }

QTableWidget { background: $card; border: none; border-radius: 15px; gridline-color: transparent;
    selection-background-color: $hover; selection-color: $text; outline: none; font-size: 14px; }
QTableWidget::item { padding: 2px 8px; border-bottom: 1px solid $line_soft; }
QTableWidget::item:selected { background: $card_hover; }
QTableWidget::indicator { width: 18px; height: 18px; image: url($box_off); }
QTableWidget::indicator:checked { image: url($box_on); }
QHeaderView { background: transparent; }
QHeaderView::section { background: transparent; color: $muted; border: none;
    border-bottom: 1px solid $line; padding: 10px 8px; font-size: 11px; }
QHeaderView::up-arrow, QHeaderView::down-arrow { image: none; width: 0px; height: 0px; }
QTableCornerButton::section { background: transparent; border: none; }

QPlainTextEdit#log { background: $card; border: none; border-radius: 15px; padding: 12px;
    font-family: "Cascadia Mono", "Consolas", "Menlo", monospace; font-size: 12px; color: $text; }

QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 4px 1px; }
QScrollBar::handle:vertical { background: $line; min-height: 36px; }
QScrollBar::handle:hover { background: $text; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 6px; margin: 1px 4px; }
QScrollBar::handle:horizontal { background: $line; min-width: 36px; border-radius: 3px; }
QScrollBar::handle:vertical { border-radius: 3px; }
""")

# The painters read the current theme from here.
THEME: dict = {}


def build_theme(mode: str = "dark") -> dict:
    pal = dict(PALETTES["dark"])
    pal.update(mode="dark", bone=BONE, obsidian=OBSIDIAN, veil=VEIL, ash=ASH, fog=FOG)
    return pal


def glyph_png(kind: str, name: str = "dark") -> str:
    """Qt stylesheets can't draw chevrons or tick boxes, so they are small
    images rendered into the app's folder (at 2x, for sharpness)."""
    t = THEME
    p = app_dir() / f"{kind}-v-{name}.png"
    try:
        size = {"arrow": (12, 8)}.get(kind, (18, 18))
        pm = QPixmap(size[0] * 2, size[1] * 2)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.scale(2, 2)
        if kind == "arrow":
            pen = QPen(QColor(t["text"]), 1.3)
            pen.setCapStyle(Qt.SquareCap)
            painter.setPen(pen)
            painter.drawPolyline([QPointF(1.5, 2), QPointF(6, 6.2), QPointF(10.5, 2)])
        else:
            # a square box: outlined when off, bone with a dark tick when on
            box = QRectF(0.5, 0.5, 17, 17)
            if kind == "box_on":
                painter.fillRect(box, QColor(t["text"]))
                pen = QPen(QColor(t["canvas"]), 1.8)
                pen.setCapStyle(Qt.SquareCap)
                painter.setPen(pen)
                painter.drawPolyline([QPointF(4.5, 9.2), QPointF(7.6, 12.2), QPointF(13.6, 5.8)])
            else:
                painter.setPen(QPen(QColor(t["text"] if kind == "box_off" else t["line"]), 1))
                painter.drawRect(box)
        painter.end()
        pm.save(str(p))
        return str(p).replace("\\", "/")
    except Exception:
        return ""


def apply_theme(app, *_ignored) -> None:
    """Build the theme and hand Qt the stylesheet for it."""
    THEME.clear()
    THEME.update(build_theme())
    # the face goes on the application, not in the stylesheet: a stylesheet
    # font would override every font set in code (the display type above all)
    app.setFont(ui_font(15))
    app.setStyleSheet(STYLE.substitute(
        THEME, arrow=glyph_png("arrow"), box_on=glyph_png("box_on"),
        box_off=glyph_png("box_off"), box_dis=glyph_png("box_dis")))


def system_is_dark() -> bool:
    return True


def set_title_bar_dark(widget: QWidget, dark: bool = True) -> None:
    """Match the native Windows title bar to the theme (DWMWA_USE_IMMERSIVE_DARK_MODE)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        value = ctypes.c_int(1 if dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(int(widget.winId()), 20, ctypes.byref(value),
                                                   ctypes.sizeof(value))
    except Exception:
        pass


def set_tone(widget: QWidget, tone: str) -> None:
    """Property selectors only re-evaluate on a re-polish."""
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def draw_icon(kind: str, color: str, size: int = 18) -> QIcon:
    """Thin monoline icons drawn in code, so the app ships no image files."""
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(2, 2)
    pen = QPen(QColor(color), 1.3)
    pen.setCapStyle(Qt.SquareCap)
    pen.setJoinStyle(Qt.MiterJoin)
    p.setPen(pen)
    s = size
    if kind == "folder":
        path = QPainterPath()
        path.moveTo(s * .14, s * .3)
        path.lineTo(s * .4, s * .3)
        path.lineTo(s * .48, s * .38)
        path.lineTo(s * .86, s * .38)
        path.lineTo(s * .86, s * .76)
        path.lineTo(s * .14, s * .76)
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "close":
        p.drawLine(QPointF(s * .3, s * .3), QPointF(s * .7, s * .7))
        p.drawLine(QPointF(s * .7, s * .3), QPointF(s * .3, s * .7))
    elif kind == "paste":
        p.drawRect(QRectF(s * .26, s * .22, s * .48, s * .58))
        p.drawLine(QPointF(s * .38, s * .22), QPointF(s * .62, s * .22))
        p.drawLine(QPointF(s * .36, s * .46), QPointF(s * .64, s * .46))
        p.drawLine(QPointF(s * .36, s * .6), QPointF(s * .56, s * .6))
    elif kind == "retry":
        p.drawArc(QRectF(s * .22, s * .22, s * .56, s * .56), 100 * 16, 290 * 16)
        p.drawPolyline([QPointF(s * .44, s * .12), QPointF(s * .56, s * .22),
                        QPointF(s * .44, s * .32)])
    elif kind == "stop":
        p.drawRect(QRectF(s * .32, s * .32, s * .36, s * .36))
    elif kind == "log":
        for y, w in ((.3, .56), (.46, .42), (.62, .5)):
            p.drawLine(QPointF(s * .22, s * y), QPointF(s * (.22 + w), s * y))
    p.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


def brand_mark(size: int, *_ignored) -> QPixmap:
    """The app mark: a bone arrow landing on a tray on obsidian, its edges
    split into the prism's red and blue."""
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(2, 2)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), size * .16, size * .16)
    p.fillPath(path, QColor(OBSIDIAN))
    w = max(1.3, size * .085)
    shift = max(0.6, size * .035)

    def glyph(color: str, dx: float) -> None:
        pen = QPen(QColor(color), w)
        pen.setCapStyle(Qt.SquareCap)
        pen.setJoinStyle(Qt.MiterJoin)
        p.setPen(pen)
        p.drawLine(QPointF(size * .5 + dx, size * .2), QPointF(size * .5 + dx, size * .58))
        p.drawPolyline([QPointF(size * .33 + dx, size * .43), QPointF(size * .5 + dx, size * .6),
                        QPointF(size * .67 + dx, size * .43)])
        p.drawPolyline([QPointF(size * .25 + dx, size * .66), QPointF(size * .25 + dx, size * .78),
                        QPointF(size * .75 + dx, size * .78), QPointF(size * .75 + dx, size * .66)])

    p.setCompositionMode(QPainter.CompositionMode_Plus)
    glyph(PRISM[0], -shift)
    glyph(PRISM[1], shift)
    p.setCompositionMode(QPainter.CompositionMode_SourceOver)
    glyph(BONE, 0)
    p.end()
    pm.setDevicePixelRatio(2)
    return pm


def opal_mark(size: int) -> QPixmap:
    """The app icon: the white ring on a dark rounded tile, a mint glow
    behind it."""
    from PySide6.QtGui import QRadialGradient
    px = size * 2
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    tile = QRectF(px * 0.04, px * 0.04, px * 0.92, px * 0.92)
    g = QLinearGradient(tile.topLeft(), tile.bottomLeft())
    g.setColorAt(0, QColor("#1B2420"))
    g.setColorAt(1, QColor("#050605"))
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawRoundedRect(tile, px * 0.22, px * 0.22)
    glow = QRadialGradient(tile.center(), px * 0.42)
    glow.setColorAt(0, QColor(140, 230, 190, 90))
    glow.setColorAt(1, QColor(140, 230, 190, 0))
    p.setBrush(glow)
    p.drawRoundedRect(tile, px * 0.22, px * 0.22)
    ring = QRectF(px * 0.27, px * 0.27, px * 0.46, px * 0.46)
    p.setPen(QPen(QColor("#F2F5F3"), px * 0.075))
    p.setBrush(Qt.NoBrush)
    p.drawPath(gem_path(ring, "ring"))
    p.end()
    pm.setDevicePixelRatio(2)
    return pm


def app_icon(*_ignored) -> QIcon:
    icon = QIcon()
    for s in (16, 32, 64, 128, 256):
        icon.addPixmap(opal_mark(s))
    return icon


def make_icon() -> QIcon:
    return app_icon()


def fade_in(widget: QWidget, duration: int = 500) -> None:
    """Fade a widget in, then drop the effect so text renders crisply again."""
    if not ms(duration):
        return
    from PySide6.QtWidgets import QGraphicsOpacityEffect
    from PySide6.QtCore import QPropertyAnimation
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)
    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(duration)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(focus_curve())
    anim.finished.connect(lambda: widget.setGraphicsEffect(None))
    anim.start(QPropertyAnimation.DeleteWhenStopped)


def blur_image(img: QImage, width: int = 480, steps: int = 24) -> QImage:
    """A soft blur from repeated halving and doubling with smooth filtering.
    Plain QImage work, so it is safe in worker threads."""
    if img.isNull():
        return img
    small = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    while small.width() > steps:
        small = small.scaled(max(1, small.width() // 2), max(1, small.height() // 2),
                             Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    while small.width() < width:
        small = small.scaled(small.width() * 2, small.height() * 2, Qt.IgnoreAspectRatio,
                             Qt.SmoothTransformation)
    return small


def fill_rect(p: QPainter, target: QRectF, img, align_x: float = 0.5, align_y: float = 0.5) -> None:
    """Draw an image (QImage or QPixmap) covering target, cropping only the overflow."""
    dpr = img.devicePixelRatio() if isinstance(img, QPixmap) else 1.0
    iw, ih = img.width(), img.height()
    if not iw or not ih:
        return
    scale = max(target.width() * dpr / iw, target.height() * dpr / ih)
    sw, sh = target.width() * dpr / scale, target.height() * dpr / scale
    src = QRectF((iw - sw) * align_x, (ih - sh) * align_y, sw, sh)
    if isinstance(img, QPixmap):
        p.drawPixmap(target, img, src)
    else:
        p.drawImage(target, img, src)


_PRISM: dict = {}


def prism(w: int, h: int, dpr: float = 1.0) -> QPixmap:
    """The design's signature artwork: a staggered cluster of black glass
    cubes, their edges splitting light into red, blue and green that bleeds
    out as a glow. Transparent around it; cached per size."""
    key = (int(w), int(h), round(dpr, 2))
    if key in _PRISM:
        return _PRISM[key]
    w, h = max(1, int(w)), max(1, int(h))
    W, H = int(w * dpr), int(h * dpr)
    # one cube's edge: the cluster spans about 4.1 edges across and 3.8
    # down, plus room on every side for the glow to fade out
    s = min(w / 5.3, h / 4.7)
    cx, cy = w * 0.49, h * 0.53
    # isometric cube corners from a centre point
    dx, dy = s * 0.866, s * 0.5

    def cube(x: float, y: float) -> dict:
        top = [QPointF(x, y - s), QPointF(x + dx, y - s + dy), QPointF(x, y - s + 2 * dy),
               QPointF(x - dx, y - s + dy)]
        left = [QPointF(x - dx, y - s + dy), QPointF(x, y - s + 2 * dy), QPointF(x, y + s),
                QPointF(x - dx, y + s - dy)]
        right = [QPointF(x, y - s + 2 * dy), QPointF(x + dx, y - s + dy), QPointF(x + dx, y + s - dy),
                 QPointF(x, y + s)]
        return {"top": top, "left": left, "right": right}

    # back to front, so nearer cubes cover farther ones
    spots = [(-1.15, -0.55), (0.55, -0.85), (-0.35, 0.1), (1.25, 0.15), (0.35, 0.95)]
    cubes = [cube(cx + a * s, cy + b * s) for a, b in sorted(spots, key=lambda ab: ab[1])]

    def edges(painter: QPainter, c: dict) -> None:
        for face in ("top", "left", "right"):
            painter.drawPolygon(c[face])

    # 1. the light: each channel's edges, nudged apart, thick, then blurred
    glow = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
    glow.fill(Qt.transparent)
    g = QPainter(glow)
    g.setRenderHint(QPainter.Antialiasing)
    g.scale(dpr, dpr)
    g.setCompositionMode(QPainter.CompositionMode_Plus)
    g.setBrush(Qt.NoBrush)
    for color, (ox, oy) in zip(PRISM, ((-s * .2, s * .04), (s * .2, -s * .02), (s * .02, -s * .17))):
        pen = QPen(QColor(color), s * .08)
        pen.setJoinStyle(Qt.MiterJoin)
        g.setPen(pen)
        g.translate(ox, oy)
        for c in cubes:
            edges(g, c)
        g.translate(-ox, -oy)
    g.end()
    soft = blur_image(glow, max(64, W // 2), steps=max(24, W // 14)).scaled(
        W, H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

    pm = QPixmap(W, H)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setCompositionMode(QPainter.CompositionMode_Plus)
    p.drawImage(QRectF(0, 0, w, h), soft)          # the bleed, twice for strength
    p.setOpacity(0.7)
    p.drawImage(QRectF(0, 0, w, h), soft)
    p.setOpacity(1.0)
    p.setCompositionMode(QPainter.CompositionMode_SourceOver)
    # 2. the glass: near-black faces, the top catching a little light
    for c in cubes:
        p.setPen(Qt.NoPen)
        for face, shade in (("left", "#050505"), ("right", "#0B0B0C"), ("top", "#18191B")):
            p.setBrush(QColor(shade))
            p.drawPolygon(c[face])
        # 3. the split edges, crisp, then a bone highlight on top
        p.setCompositionMode(QPainter.CompositionMode_Plus)
        for color, (ox, oy) in zip(PRISM, ((-2.2, 0.3), (2.2, -0.2), (0.2, -1.8))):
            p.setPen(QPen(QColor(color), 1.2))
            p.setBrush(Qt.NoBrush)
            p.translate(ox, oy)
            edges(p, c)
            p.translate(-ox, -oy)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        hl = QColor(BONE)
        hl.setAlpha(150)
        p.setPen(QPen(hl, 1.0))
        p.drawPolyline(c["top"] + [c["top"][0]])
        p.drawLine(c["left"][1], c["left"][2])
    p.end()
    if len(_PRISM) > 6:
        _PRISM.clear()
    _PRISM[key] = pm
    return pm


# ---------------------------------------------------------------------------
# the background, and surfaces
# ---------------------------------------------------------------------------
class Backdrop(QWidget):
    """The window background: the obsidian void. The thumbnail of what you're
    grabbing fills the top right, softened, and dissolves into the dark to the
    left and below; a new one cross-fades in with a slow settle, like a lens
    pulling focus. With nothing to show, the prism sits there instead. Each
    state is rendered once into a window-sized pixmap — repaints are blits."""

    def __init__(self):
        super().__init__()
        from PySide6.QtCore import QVariantAnimation
        self.current: QImage | None = None
        self.previous: QImage | None = None
        self.layers: dict[int, QPixmap] = {}
        self.mix = 1.0
        self.quiet = False                 # other pages: just the void
        self.anim = QVariantAnimation(self)
        self.anim.setEasingCurve(focus_curve())
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.valueChanged.connect(self._step)

    def _step(self, v):
        self.mix = float(v)
        self.update()

    def set_art(self, img: QImage | None) -> None:
        img = None if img is None or img.isNull() else img
        if img is self.current:
            return
        self.previous, self.current = self.current, img
        self.anim.stop()
        if ms(1100):
            self.mix = 0.0
            self.anim.setDuration(ms(1100))
            self.anim.start()
        else:
            self.mix = 1.0
            self.update()

    def invalidate(self) -> None:
        self.layers.clear()
        self.update()

    def set_quiet(self, quiet: bool) -> None:
        """Settings and the like get the plain void: art behind form cards
        is only noise."""
        if quiet != self.quiet:
            self.quiet = quiet
            self.anim.stop()
            self.mix = 1.0
            self.update()

    def resizeEvent(self, event):
        self.layers.clear()
        super().resizeEvent(event)

    def hero_rect(self) -> QRectF:
        return QRectF(0, 0, self.width(), self.height() * HERO_FRACTION)

    def layer(self, img: QImage | None) -> QPixmap:
        key = -1 if self.quiet else (id(img) if img is not None else 0)
        if key in self.layers:
            return self.layers[key]
        w, h = max(1, self.width()), max(1, self.height())
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(w * dpr), int(h * dpr))
        pm.setDevicePixelRatio(dpr)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        void = QColor(OBSIDIAN)
        p.fillRect(QRectF(0, 0, w, h), void)
        band = self.hero_rect()
        left = round(w * 0.30)
        art = QRectF(left, 0, w - left + 1, round(band.height()))
        if self.quiet:
            pass
        elif img is not None:
            # softened, not sharp: it sets the mood behind the type rather
            # than competing with it
            soft = blur_image(img, 720, steps=96)
            fill_rect(p, art, soft, 0.5, 0.35)
            dim = QColor(OBSIDIAN)
            dim.setAlpha(70)
            p.fillRect(art, dim)
        else:
            # beside the big type, above the link panel — never behind it
            ph = min(236.0, h * 0.27)
            pw = ph / 0.68
            p.drawPixmap(QPointF(w - pw - 40, 92), prism(pw, ph, dpr))

        def fade(x1, y1, x2, y2, stops):
            g = QLinearGradient(x1, y1, x2, y2)
            for pos, alpha in stops:
                c = QColor(void)
                c.setAlpha(alpha)
                g.setColorAt(pos, c)
            p.fillRect(art.adjusted(-1, -1, 1, 2), g)

        if img is not None and not self.quiet:
            fade(art.left(), 0, w * 0.74, 0, ((0, 255), (0.35, 200), (0.75, 70), (1, 0)))
            fade(0, art.height() * 0.35, 0, art.height(),
                 ((0, 0), (0.6, 180), (0.96, 255), (1, 255)))
            fade(0, 0, 0, 110, ((0, 160), (1, 0)))
        p.end()
        if len(self.layers) > 6:
            self.layers.clear()
        self.layers[key] = pm
        return pm

    def paintEvent(self, event):
        if not THEME:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setClipRect(event.rect())
        cur = self.layer(self.current)
        if self.mix < 1.0 and not self.quiet:
            p.drawPixmap(0, 0, self.layer(self.previous))
            p.setOpacity(self.mix)
            # settle-in: the new art starts a touch enlarged and eases to rest
            s = 1.0 + 0.04 * (1.0 - self.mix)
            c = self.hero_rect().center()
            p.translate(c)
            p.scale(s, s)
            p.translate(-c)
        p.drawPixmap(0, 0, cur)
        p.end()


Canvas = Backdrop


class Card(QFrame):
    """A surface: the design's slate "veil", partly see-through so the
    backdrop glows faintly behind it — never blurred, never shadowed. 15px
    corners. 'outline' draws a 1px bone border (pointing at something)."""

    def __init__(self, radius: int = 15, role: str = "surface"):
        super().__init__()
        self.radius, self.role = radius, role
        self.outlined = False
        self.hovering = False

    def set_role(self, role: str) -> None:
        if role != self.role:
            self.role = role
            self.update()

    def set_outlined(self, on: bool) -> None:
        if on != self.outlined:
            self.outlined = on
            self.update()

    def paintEvent(self, _event):
        t = THEME
        if not t or self.role == "clear":
            if self.outlined and t:
                p = QPainter(self)
                p.setPen(QPen(QColor(t["text"]), 1))
                p.drawRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5))
                p.end()
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        rad = min(self.radius, r.height() / 2, r.width() / 2)
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        p.fillPath(path, QColor(t["card_hover"] if self.hovering else t["card"]))
        if self.outlined:
            p.setPen(QPen(QColor(t["text"]), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), rad, rad)
        p.end()


Glass = Card                       # older name, kept for anything still using it


def hairline(vertical: bool = False) -> QFrame:
    """The design's 1px ash divider."""
    f = QFrame()
    f.setObjectName("vline" if vertical else "hairline")
    return f


dots = hairline


class Segmented(QWidget):
    """Ghost navigation: uppercase labels, the chosen one in bone with a 1px
    outline (5px corners), the rest in fog. Keyboard: arrows."""
    changed = Signal(str)

    def __init__(self, items: list[tuple[str, str]], solid: bool = False, height: int = 36,
                 px: int = 13, pad: int = 14, framed: bool = False):
        super().__init__()
        from PySide6.QtCore import QVariantAnimation
        self.keys = [k for k, _ in items]
        self.labels = {k: v.upper() for k, v in items}
        self.current = self.keys[0]
        self.h, self.pad, self.framed = height, pad, framed
        self.hover: str | None = None
        self.setFont(ui_font(px, caps=True))
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedHeight(height)
        self.indicator = QRectF()
        self.anim = QVariantAnimation(self)
        self.anim.setEasingCurve(focus_curve())
        self.anim.valueChanged.connect(self._slide)
        self._relayout()

    def _slide(self, rect):
        self.indicator = QRectF(rect)
        self.update()

    def rects(self) -> dict[str, QRectF]:
        out, x = {}, 1.0
        fm = self.fontMetrics()
        for k in self.keys:
            w = fm.horizontalAdvance(self.labels[k]) + 2 * self.pad
            out[k] = QRectF(x, 1, w, self.h - 2)
            x += w + 4
        return out

    def sizeHint(self):
        r = self.rects()
        return QSize(int(max((v.right() for v in r.values()), default=1) + 1), self.h)

    def minimumSizeHint(self):
        return self.sizeHint()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() in (e.Type.FontChange, e.Type.StyleChange) and hasattr(self, "anim"):
            self._relayout()

    def _relayout(self):
        self.setFixedWidth(self.sizeHint().width())
        self.anim.stop()
        self.indicator = self.rects().get(self.current, QRectF())
        self.update()

    def set_current(self, key: str, emit: bool = False) -> None:
        target = self.rects().get(key)
        if target is not None and key != self.current:
            if self.isVisible() and not self.indicator.isNull() and ms(500):
                self.anim.stop()
                self.anim.setDuration(ms(500))
                self.anim.setStartValue(QRectF(self.indicator))
                self.anim.setEndValue(target)
                self.anim.start()
            else:
                self.indicator = target
            self.current = key
            self.update()
        if emit:
            self.changed.emit(key)

    def keyPressEvent(self, event):
        keys = list(self.rects())
        if event.key() in (Qt.Key_Left, Qt.Key_Right) and self.current in keys:
            i = keys.index(self.current) + (1 if event.key() == Qt.Key_Right else -1)
            if 0 <= i < len(keys):
                self.set_current(keys[i], emit=True)
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event):
        t = THEME
        if not t:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.indicator.isNull():
            p.setPen(QPen(QColor(t["text"] if not self.hasFocus() else t["muted"]), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(self.indicator.adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
        for k, r in self.rects().items():
            color = t["text"] if k == self.current or k == self.hover else t["muted"]
            p.setPen(QColor(color))
            p.drawText(r, Qt.AlignCenter, self.labels[k])
        p.end()

    def mouseMoveEvent(self, event):
        pos = event.position()
        hover = next((k for k, r in self.rects().items() if r.contains(pos)), None)
        if hover != self.hover:
            self.hover = hover
            self.update()

    def leaveEvent(self, _event):
        self.hover = None
        self.update()

    def mousePressEvent(self, event):
        for k, r in self.rects().items():
            if r.contains(event.position()):
                self.set_current(k, emit=True)
                return


class StatusRing(QWidget):
    """A thin bone arc turning while something downloads; a still dot when
    all is quiet."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(18, 18)
        self.busy, self.angle = False, 0
        self.timer = QTimer(self)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self._tick)

    def _tick(self):
        self.angle = (self.angle + 8) % 360
        self.update()

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        if busy and MOTION["on"] and not self.timer.isActive():
            self.timer.start()
        elif not busy or not MOTION["on"]:
            self.timer.stop()
        self.update()

    def paintEvent(self, _event):
        t = THEME
        if not t:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(2.5, 2.5, 13, 13)
        if self.busy:
            p.setPen(QPen(QColor(t["line"]), 1.4))
            p.drawEllipse(r)
            p.setPen(QPen(QColor(t["text"]), 1.4))
            p.drawArc(r, (90 - self.angle) * 16, -100 * 16)
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(t["muted"]))
            p.drawEllipse(QPointF(9, 9), 3, 3)
        p.end()


class ElidedLabel(QLabel):
    """A one-line label that ends in … instead of pushing the layout wider;
    the whole text is in the tooltip."""

    def __init__(self, text: str = ""):
        super().__init__()
        self._full = ""
        self.setMinimumWidth(40)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:        # noqa: N802 (Qt naming)
        self._full = text or ""
        self.setToolTip(self._full if len(self._full) > 40 else "")
        self._elide()

    def text(self) -> str:                       # noqa: N802
        return self._full

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._elide()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() in (e.Type.FontChange, e.Type.StyleChange):
            self._elide()

    def _elide(self) -> None:
        w = max(10, self.width())
        QLabel.setText(self, self.fontMetrics().elidedText(self._full, Qt.ElideRight, w))


class AmbientDialog(QDialog):
    """Dialogs: the surface colour from the stylesheet, and a dark title bar
    on Windows."""

    def showEvent(self, e) -> None:
        super().showEvent(e)
        set_title_bar_dark(self, True)


class ArtLoader(QThread):
    """Fetches thumbnails one after another, off the UI thread."""
    loaded = Signal(str, object)          # url, QImage (null on failure)

    def __init__(self) -> None:
        super().__init__()
        self.q: queue.Queue = queue.Queue()
        self.cache: dict[str, QImage] = {}
        self._quit = False

    def want(self, url: str) -> None:
        if url in self.cache:
            self.loaded.emit(url, self.cache[url])
        else:
            self.q.put(url)

    def shutdown(self) -> None:
        self._quit = True

    def run(self) -> None:
        import urllib.request
        while not self._quit:
            try:
                url = self.q.get(timeout=0.3)
            except queue.Empty:
                continue
            img = QImage()
            if url not in self.cache:
                try:
                    req = urllib.request.Request(url, headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"})
                    with urllib.request.urlopen(req, timeout=12) as r:
                        data = r.read(8_000_000)
                    img = QImage.fromData(data)
                    if not img.isNull() and img.width() > 1600:
                        img = img.scaledToWidth(1600, Qt.SmoothTransformation)
                except Exception:
                    img = QImage()
                self.cache[url] = img
            self.loaded.emit(url, self.cache[url])


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} GB"


class Rate:
    """Speed over a short rolling window.

    yt-dlp's own `speed` is the average since the download began, so it takes
    minutes to catch up with reality — this is what's actually happening now.
    """

    def __init__(self, window: float = 4.0, hold: float = 8.0) -> None:
        self.window = window
        self.hold = hold                # keep showing the last real figure
        self.samples: deque = deque()
        self.last: float | None = None
        self.last_t = 0.0

    def push(self, got: int) -> float | None:
        now = time.monotonic()
        if self.samples and got < self.samples[-1][1]:
            self.samples.clear()           # a new file started
        self.samples.append((now, got))
        while len(self.samples) > 1 and now - self.samples[0][0] > self.window:
            self.samples.popleft()
        spd = None
        if len(self.samples) >= 2:
            dt = self.samples[-1][0] - self.samples[0][0]
            db = self.samples[-1][1] - self.samples[0][1]
            if dt > 0.5 and db > 0:
                spd = db / dt
        if spd:
            self.last, self.last_t = spd, now
            return spd
        # a quiet window (aria2 writes its progress in 1 MB steps) shouldn't
        # blank out the speed and ETA
        if self.last and now - self.last_t < self.hold:
            return self.last
        return None


def fmt_status(got: int, total: int, spd: float | None, suffix: str = "") -> str:
    bits = []
    if total:
        bits.append(f"{human(got)} / {human(total)}")
    elif got:
        bits.append(human(got))
    if spd:
        bits.append(f"{human(spd)}/s")
        if total and total > got:
            bits.append(f"ETA {human_time((total - got) / spd)}")
    if suffix:
        bits.append(suffix)
    return "  ·  ".join(bits) or "Downloading…"


def human_time(sec) -> str:
    try:
        sec = int(sec)
    except Exception:
        return "--:--"
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


# --------------------------------------------------------------------------
# download worker
# --------------------------------------------------------------------------

class Cancelled(Exception):
    """Raised from our hooks when Stop is pressed. Rebound below as a
    subclass of yt-dlp's DownloadCancelled once yt-dlp is loaded: any other
    exception counts as one bad playlist entry, and yt-dlp carries on with
    the rest of the playlist."""


def ensure_cancel_class() -> None:
    global Cancelled
    if getattr(Cancelled, "_interrupts_ytdlp", False):
        return
    try:
        from yt_dlp.utils import DownloadCancelled
    except Exception:
        return

    class Cancelled(DownloadCancelled):          # noqa: F811
        msg = "Stopped"
        _interrupts_ytdlp = True


# --------------------------------------------------------------------------
# picking files: what a link holds, read before anything downloads
# --------------------------------------------------------------------------
VIDEO_EXTS = {"mp4", "mkv", "webm", "mov", "m4v", "avi", "wmv", "flv", "ts", "mpg", "mpeg", "3gp"}
PICTURE_EXTS = SMALL_FILE_EXTS
AUDIO_EXTS = {"mp3", "m4a", "aac", "flac", "wav", "ogg", "opus", "wma", "alac", "aiff"}


def ytdlp_ie(url: str):
    """yt-dlp's own extractor for a link (not its catch-all), or None."""
    ytdlp_knows("https://example.com/")          # fills the cache
    return next((c for c in _YTDLP_IES if c.suitable(url)), None)


def maybe_playlist(url: str) -> bool:
    """Could this link hold several videos (with "Whole playlist" on)?"""
    if re.search(r"[?&]list=|/playlist\b|/channel/|/c/|/user/|/@[\w.-]+/?"
                 r"(videos|shorts|streams|playlists)?/?$", url or "", re.I):
        return True
    try:
        ie = ytdlp_ie(url)
        return ie is not None and ie.is_single_video(url) is False
    except Exception:
        return False


def entry_key(entry: dict, n: int) -> set:
    """Every name an entry of a link's list may be picked by: its id, its
    link, and its place (n, from 1) for one that has neither. The picker
    and the download read the list the same way, so they agree."""
    from yt_dlp.utils import unsmuggle_url
    keys = {str(entry.get("id") or ""), f"#{n}"}
    if entry.get("url"):
        keys.add(unsmuggle_url(str(entry["url"]))[0])
    keys.discard("")
    return keys


def download_picked(ydl, url: str, picked, cancel, prepared=None) -> int:
    """Download only the picked entries of a link's list. The list is read
    as the picker read it (unprocessed), and the rest are blanked out —
    yt-dlp passes over an empty place in a list without a word, and every
    entry keeps its number, so a playlist's file names are the same as a
    full download's and a later 'Download all' finds them already there.
    Everything inside a picked sub-album comes along.

    `prepared` is the list the picker already read (Instagram): used as it
    is, so the site isn't asked for the same list a second time. `picked`
    None means all of it."""
    if prepared:
        res = dict(prepared["meta"], entries=list(prepared["entries"]))
    else:
        res = ydl.extract_info(url, download=False, process=False)
    if not res:
        return 1
    if res.get("_type") in ("playlist", "multi_video"):
        kept, n = [], 0
        for e in res.get("entries") or []:
            if cancel.is_set():
                raise Cancelled()
            if isinstance(e, dict):
                n += 1
                kept.append(e if picked is None or entry_key(e, n) & picked else None)
            else:
                kept.append(None)
        res["entries"] = kept
    ydl.process_ie_result(res, download=True)
    return ydl._download_retcode


def list_item(e: dict, n: int) -> dict:
    """One playlist entry as a row of the picker."""
    from yt_dlp.utils import unsmuggle_url
    url = unsmuggle_url(str(e.get("url") or ""))[0]
    ext = str(e.get("ext") or "").lower()
    if e.get("_type") in ("playlist", "multi_video") or (
            e.get("_type") == "url" and (e.get("ie_key") == "GalleryDL"
                                         or album_kind(url) == "album")):
        kind = "album"
    elif ext == "gif" or "redgifs." in url or ext == "gifv":
        kind = "gif"
    elif ext in VIDEO_EXTS or (not ext and e.get("_type") == "url"):
        kind = "video"
    elif ext in PICTURE_EXTS:
        kind = "picture"
    elif ext in AUDIO_EXTS:
        kind = "audio"
    else:
        kind = "video" if not ext else "other"
    thumb = e.get("thumbnail") or ((e.get("thumbnails") or [{}])[-1] or {}).get("url") or ""
    size = e.get("filesize") or e.get("filesize_approx")
    title = e.get("ytgrab_label") or e.get("title") or url.rstrip("/").rsplit("/", 1)[-1] \
        or f"Item {n + 1}"
    if ext and kind != "album" and not e.get("ytgrab_label") \
            and not str(title).lower().endswith("." + ext):
        title = f"{title}.{ext}"
    dur = e.get("duration")
    return {"id": str(e.get("id") or url or f"#{n + 1}"), "url": url, "title": str(title),
            "kind": kind,
            "size": int(size) if isinstance(size, (int, float)) and size > 0 else None,
            "duration": dur if isinstance(dur, (int, float)) else None,
            "thumb": thumb if isinstance(thumb, str) and thumb.startswith("http") else "",
            "n": n}


def holds_several(url: str, playlist: bool) -> bool:
    """Could this link hold several files — so it's worth opening the
    picker? A cheap look at the link only; nothing is fetched."""
    try:
        from yt_dlp.utils import unsmuggle_url
        bundle = (unsmuggle_url(url, {})[1] or {}).get("ytgrab_bundle")
        if bundle is not None:
            return len(bundle) > 1
        if yt_post_id(url):
            return False                  # a post: whatever's in it, straight away
        mega = mega_parse(url)
        if mega is not None:
            return mega["kind"] == "folder" and not mega["file"]
        kind = album_kind(url)
        if kind:
            return kind == "album"
        if x_link(url) == "post":
            return False                  # a post: whatever's in it, straight away
        return album_route(url) == "gallery" or (playlist and maybe_playlist(url))
    except Exception:  # noqa: BLE001
        return False


class _QuietLogger:
    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        pass


class Lister(QThread):
    """Reads what a link holds — an album's files, a playlist's videos —
    without downloading any of it, so you can pick. A link that turns out
    to be one file says so straight away."""
    single = Signal()
    opened = Signal(str, str)                 # title, host
    items = Signal(object)                    # [item, …] as they're read
    finished_listing = Signal(bool, str)      # ok, what went wrong

    def __init__(self, url: str, opts: dict, playlist: bool) -> None:
        super().__init__()
        self.url, self.opts, self.playlist = url, opts, playlist
        self._stop = False
        self.raw, self.meta, self.complete = [], None, False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        import yt_dlp
        self.raw, self.meta, self.complete = [], None, False
        url = self.url
        if not holds_several(url, self.playlist):
            self.single.emit()
            return
        o = {k: v for k, v in self.opts.items()
             if k not in ("match_filter", "progress_hooks", "postprocessor_hooks")}
        o.update(quiet=True, no_warnings=True, logger=_QuietLogger(), extract_flat="in_playlist",
                 lazy_playlist=True, noplaylist=False, ytgrab_extra_files=[])
        extra = o["ytgrab_extra_files"]
        gate = INSTAGRAM_LOCK if gdl_first(url) == "instagram" else None
        if gate is not None:
            while not gate.acquire(timeout=0.5):
                if self._stop:
                    return
        try:
            with yt_dlp.YoutubeDL(o) as ydl:
                install_album_extractors(ydl)
                res = ydl.extract_info(url, download=False, process=False)
                if not res or res.get("_type") not in ("playlist", "multi_video"):
                    self.single.emit()
                    return
                self.meta = {k: v for k, v in res.items() if k != "entries"}
                self.opened.emit(str(res.get("title") or res.get("id") or host_of(url)),
                                 host_of(url))
                batch, last, n = [], time.monotonic(), 0
                for entry in res.get("entries") or []:
                    if self._stop:
                        break
                    if not isinstance(entry, dict):
                        continue
                    self.raw.append(entry)
                    batch.append(list_item(entry, n))
                    n += 1
                    if len(batch) >= 30 or time.monotonic() - last > 0.4:
                        self.items.emit(batch)
                        batch, last = [], time.monotonic()
                for f in extra:
                    name = str(f.get("name") or "file")
                    batch.append({"id": f"extra:{name}", "title": name, "kind": "other",
                                  "size": f.get("size") if isinstance(f.get("size"), int) else None,
                                  "duration": None, "thumb": "", "n": n})
                    n += 1
                if batch:
                    self.items.emit(batch)
                self.complete = not self._stop and not extra
            self.finished_listing.emit(True, "")
        except Exception as exc:  # noqa: BLE001
            self.finished_listing.emit(False, humanize_error(str(exc)))
        finally:
            if gate is not None:
                gate.release()

    def prepared(self) -> dict | None:
        """What was read, for the download to use instead of reading it
        again — when the whole list was read."""
        if self.complete and self.meta is not None:
            return {"meta": self.meta, "entries": self.raw}
        return None


class Downloader(QThread):
    started_job = Signal(int)
    progress = Signal(int, float, str)     # job id, percent, status text
    finished_job = Signal(int, bool, str)  # job id, ok, message
    title_found = Signal(int, str)
    thumb_found = Signal(int, str)         # job id, thumbnail url
    note = Signal(int, str)                # job id, note kind
    saved = Signal(int, str)               # job id, where it ended up (file or folder)
    idle = Signal()
    log = Signal(str)

    def __init__(self, shared_q: queue.Queue, skip: set | None = None) -> None:
        super().__init__()
        self.q = shared_q
        self.skip = skip if skip is not None else set()   # removed before they started
        self._quit = False
        self._cancel_current = threading.Event()
        self._busy = False
        self._ident: int | None = None
        self.current_id: int | None = None

    # -- public (called from the GUI thread) -------------------------------
    def cancel_current(self) -> None:
        self._cancel_current.set()
        if self._ident:
            kill_children(self._ident)

    def retire(self) -> None:
        """Finish the current job, then exit."""
        self._quit = True

    def shutdown(self) -> None:
        self._quit = True
        self.cancel_current()

    # -- thread ------------------------------------------------------------
    def run(self) -> None:
        import yt_dlp
        track_child_processes()
        self._ident = threading.get_ident()

        class _Logger:
            """Passes yt-dlp's chatter to the log pane, and turns two
            messages people actually need to see into row notes."""

            def __init__(self, sig, note, job_id, counts, stopping):
                self.sig, self.note, self.job = sig, note, job_id
                self.counts = counts          # shared by every attempt of the job
                self.stopping = stopping      # -> True once Stop was pressed
                self.cloudflare = False
                self.already = False
                self.blocked = False          # any 403 — Cloudflare or not
                self.last_error = ""

            def _scan(self, msg):
                m = str(msg)
                low = m.lower()
                if "cloudflare anti-bot" in low or "generic:impersonate" in low:
                    self.cloudflare = True
                if "has already been downloaded" in m:
                    self.already = True
                    hit = re.search(r"\[download\]\s+(.+?) has already been downloaded", m)
                    self.counts["already"].add(hit.group(1) if hit else m)
                    self.note.emit(self.job, "already")
                elif "--no-playlist" in m:
                    self.note.emit(self.job, "noplaylist")

            def debug(self, msg):
                if msg and not msg.startswith("[debug]"):
                    self._scan(msg)
                    self.sig.emit(msg)

            def info(self, msg):
                self._scan(msg)
                self.sig.emit(msg)

            def warning(self, msg):
                self._scan(msg)
                if "falling back on generic information extractor" in str(msg).lower():
                    self.sig.emit("ℹ No dedicated support for this site — using the "
                                  "general video finder")
                    return
                self.sig.emit("⚠ " + re.sub(r"^\[[\w:.-]+\]\s*([\w-]+:\s*)?", "",
                                            ANSI_RX.sub("", str(msg))))

            def error(self, msg):
                self._scan(msg)
                # yt-dlp colours its errors when it thinks it has a console
                raw = ANSI_RX.sub("", str(msg)).replace("ERROR: ", "").strip()
                # pressing Stop kills aria2c, and yt-dlp reports that as a
                # failure — it isn't one; nor is a blank line from its stderr
                if not raw or self.stopping():
                    return
                self.last_error = raw[:300]
                if re.search(r"http error 403|forbidden", raw, re.I):
                    self.blocked = True
                # "nothing I recognize here" isn't the end — the page sweep
                # comes next — so don't paint it red
                if re.search(r"unsupported url|no video formats|unable to extract|"
                             r"no video could be found", raw, re.I):
                    self.sig.emit("ℹ Nothing on the page the usual way — "
                                  "digging deeper")
                    return
                # plain sentence first; the technical bit, trimmed, after it
                code = re.search(r"HTTP Error (\d{3})", raw)
                tech = f"HTTP {code.group(1)}" if code else ""
                self.sig.emit("✖ " + humanize_error(raw)
                              + (f"   [{tech}]" if tech else ""))

        while not self._quit:
            try:
                job_id, url, opts, folder, clean = self.q.get(timeout=0.25)
            except queue.Empty:
                if self._busy:
                    self._busy = False
                    self.idle.emit()
                continue
            if job_id in self.skip:            # removed from the queue meanwhile
                self.skip.discard(job_id)
                continue

            self._busy = True
            self._cancel_current.clear()
            self.current_id = job_id
            self.started_job.emit(job_id)

            # a picture / file host yt-dlp doesn't know but gallery-dl does:
            # it comes down as an album (decided here, not when queued — the
            # first look loads gallery-dl, which would stall the window)
            plain_opts = opts
            if not opts.get("ytgrab_album") and mega_parse(url) is not None:
                opts = make_album_opts(dict(opts), folder, lazy=False)
                if mega_parse(url)["kind"] == "folder":
                    self.note.emit(job_id, "album")
            if not opts.get("ytgrab_album") and yt_post_id(url) and yt_post_has_pictures(opts, url):
                opts = make_album_opts(dict(opts), folder, lazy=False)
                self.note.emit(job_id, "album")
            if not opts.get("ytgrab_album") and album_route(url) == "gallery":
                opts = make_album_opts(dict(opts), folder, lazy=True)
                self.note.emit(job_id, "album")
            album_job = {"on": bool(opts.get("ytgrab_album"))}
            # the files picked in the picker (None: everything)
            picked = set(opts["ytgrab_select"]) if opts.get("ytgrab_select") else None
            # which playlist is the link's own (the first one yt-dlp walks),
            # and how many of the picked ones have started
            pick = {"top": None, "no": 0}

            last_title = {"v": ""}
            sent_thumb = {"v": ""}
            rate = Rate()
            last_native = [0.0]
            got_files: list[str] = []          # anything already saved this job
            # items that came down / were already there, for the summary
            counts = {"new": set(), "already": set(), "multi": False,
                      "last": ""}                # the last file saved, for "Show in folder"
            # an album row keeps the album's name; which file it's on, and how
            # far through the whole album, goes in the status line instead
            album = {"on": False, "idx": 0, "n": 0, "label": ""}

            def overall(pct: float) -> float:
                if album["on"] and album["n"]:
                    return min(100.0, (album["idx"] - 1 + pct / 100) / album["n"] * 100)
                return pct

            def labelled(text: str) -> str:
                return f"{album['label']}  ·  {text}" if album["on"] else text

            def show_title(info, _id=job_id):
                th = info.get("thumbnail") or ((info.get("thumbnails") or [{}])[-1] or {}).get("url")
                if isinstance(th, str) and th.startswith("http") and th != sent_thumb["v"]:
                    sent_thumb["v"] = th
                    self.thumb_found.emit(_id, th)
                t = info.get("title")
                if not t:
                    return
                idx = info.get("playlist_index")
                if idx:
                    counts["multi"] = True
                if idx and picked is not None and pick["no"]:
                    # only some were picked: count through those, not the album
                    k, n = pick["no"], len(picked)
                    album.update(on=True, idx=k, n=n, label=f"{k} of {n} picked: {t}")
                    t = info.get("playlist_title") or t
                elif idx and album_job["on"] and info.get("playlist_title"):
                    # a lazily read album doesn't know its size ("N/A") —
                    # the host's own count, when it gave one, does
                    n = next((v for v in (info.get("n_entries"), info.get("playlist_count"),
                                          info.get("ytgrab_count"))
                              if isinstance(v, int) and v > 0), 0)
                    album.update(on=True, idx=int(idx), n=n,
                                 label=f"{idx} of {n}: {t}" if n else f"{idx}. {t}")
                    t = info["playlist_title"]
                elif idx and album_job["on"]:
                    pass             # a single file from a file host: its own name
                elif idx:
                    t = f"{idx}. {t}"
                if t != last_title["v"]:
                    last_title["v"] = t
                    self.title_found.emit(_id, t)

            ydl_ref = {"v": None}
            targets: list[str] = []

            def announce(info, *, incomplete=False):
                # match_filter runs before each item starts: the only place we
                # learn the title (and the filename) when aria2c fetches — and
                # the place to stop a playlist between two items
                if self._cancel_current.is_set():
                    raise Cancelled()
                if picked is not None and incomplete is True:
                    # which pick is under way, for "3 of 10 picked": yt-dlp
                    # vets each playlist as it opens (no index; the first is
                    # the link's own) and each file before it fetches it
                    pid = info.get("playlist_id")
                    if not info.get("playlist_index"):
                        if pick["top"] is None:
                            pick["top"] = pid
                        elif pid != pick["top"]:
                            pick["no"] += 1        # a picked sub-album opens
                    elif pid == pick["top"]:
                        pick["no"] += 1            # a picked file of the link's own
                if incomplete and album_job["on"]:
                    # yt-dlp vets every album entry up front; the row would
                    # flick through all their names — wait for the real one
                    return None
                show_title(info)
                if ydl_ref["v"] is not None:
                    try:
                        path = ydl_ref["v"].prepare_filename(info)
                        if path and path not in targets:
                            targets.append(path)
                    except Exception:
                        pass
                return None

            def hook(d, _id=job_id):
                if self._cancel_current.is_set():
                    raise Cancelled()
                info = d.get("info_dict") or {}
                show_title(info)
                if d.get("status") == "downloading":
                    last_native[0] = time.monotonic()
                    total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                    got = d.get("downloaded_bytes") or 0
                    pct = (got / total * 100) if total else 0.0
                    spd = rate.push(got) or d.get("speed")
                    self.progress.emit(_id, overall(pct), labelled(fmt_status(got, total, spd)))
                elif d.get("status") == "finished":
                    if d.get("filename"):
                        got_files.append(d["filename"])
                        counts["last"] = d["filename"]
                    # a video and its audio track are one item, not two; and a
                    # file yt-dlp skipped as already there isn't new
                    if d.get("filename") not in counts["already"]:
                        counts["new"].add((info.get("playlist_index"), info.get("id"),
                                           None if info.get("id") else d.get("filename")))
                    self.progress.emit(_id, overall(100.0), labelled("Processing…"))

            def pp_hook(d, _id=job_id):
                if self._cancel_current.is_set():
                    raise Cancelled()
                if d.get("status") == "started":
                    name = str(d.get("postprocessor", "")).replace("FFmpeg", "")
                    name = {"MoveFiles": "Finishing"}.get(name, name)
                    self.progress.emit(_id, overall(100.0), labelled(f"{name or 'Converting'}…"))
                elif d.get("status") == "finished":
                    # after merging / converting: the file as it finally is
                    fp = (d.get("info_dict") or {}).get("filepath")
                    if fp:
                        counts["last"] = fp

            opts = dict(opts)
            opts["progress_hooks"] = [hook]
            opts["postprocessor_hooks"] = [pp_hook]
            opts["match_filter"] = announce

            stop_watch = threading.Event()
            if opts.get("external_downloader"):
                # aria2c gives yt-dlp no progress, so read its control file
                def watch(_id=job_id, _dir=folder):
                    wrate = Rate(window=6.0)
                    fresh = {"pct": 0.0, "text": "Connecting · Turbo…"}
                    last, on = dict(fresh), None
                    while not stop_watch.wait(1.0):
                        if time.monotonic() - last_native[0] < 3.0:
                            continue          # yt-dlp is downloading this one
                        if targets and targets[-1] != on:
                            # the next file of a playlist: don't show the
                            # last one's figures under its name
                            on, last, wrate = targets[-1], dict(fresh), Rate(window=6.0)
                        prefix = (Path(targets[-1]).stem + ".") if targets else None
                        where = Path(targets[-1]).parent if targets else None
                        pr = aria2_progress(_dir, prefix, where)
                        if not pr:
                            self.progress.emit(_id, overall(last["pct"]), labelled(last["text"]))
                            continue
                        got, total = pr
                        if total:
                            last["pct"] = got / total * 100
                        last["text"] = fmt_status(got, total, wrate.push(got), "turbo")
                        self.progress.emit(_id, overall(last["pct"]), labelled(last["text"]))
                threading.Thread(target=watch, daemon=True).start()

            def attempt(o: dict, target: str | None = None):
                lg = _Logger(self.log, self.note, job_id, counts, self._cancel_current.is_set)
                lg.last_raw = ""
                o = dict(o)
                o["logger"] = lg
                # album files yt-dlp won't write (zips, PDFs…) collect here
                o["ytgrab_extra_files"] = extra = []
                ok, msg = True, "Done"
                gate = INSTAGRAM_LOCK if gdl_first(url) == "instagram" else None
                if gate is not None and not gate.acquire(blocking=False):
                    self.progress.emit(job_id, 0.0, "Waiting for the other Instagram download "
                                                    "to finish (one at a time, so Instagram "
                                                    "doesn't block you)…")
                    while not gate.acquire(timeout=0.5):
                        if self._cancel_current.is_set():
                            return False, "Cancelled", lg
                try:
                    with yt_dlp.YoutubeDL(o) as ydl:
                        install_album_extractors(ydl)
                        ydl_ref["v"] = ydl
                        prepared = None if o.get("ytgrab_use_ytdlp") else o.get("ytgrab_prepared")
                        if (picked is not None or prepared) and not target:
                            code = download_picked(ydl, url, picked, self._cancel_current,
                                                   prepared)
                        else:
                            code = ydl.download([target or url])
                        if extra and not self._cancel_current.is_set():
                            if picked is not None:
                                extra[:] = [f for f in extra
                                            if f"extra:{f.get('name') or 'file'}" in picked]
                            code = self._fetch_extras(job_id, ydl, extra, counts) or code
                    if code:
                        ok = False
                        msg = humanize_error(lg.last_error) if lg.last_error else \
                            "Some files failed — open the log for which."
                except Cancelled:
                    ok, msg = False, "Cancelled"
                except Exception as exc:  # noqa: BLE001
                    ok = False
                    raw = str(exc)
                    lg.last_raw = raw
                    if re.search(r"http error 403|forbidden", raw, re.I):
                        lg.blocked = True
                    msg = humanize_error(raw)
                    if not lg.last_error:          # don't log the same line twice
                        self.log.emit("✖ " + msg)
                finally:
                    if gate is not None:
                        gate.release()
                return ok, msg, lg

            # a link straight to a file that no reader knows (a zip, a PDF,
            # an installer): yt-dlp's catch-all would save it as
            # "unknown_video" and try to convert it — save it as it is
            direct = None
            if not album_job["on"] and not self._cancel_current.is_set():
                try:
                    if not ytdlp_knows(url):
                        p = probe_link(opts, url)
                        if p["file"] and not media_extension_ok(split_name(p["name"])[1]):
                            direct = p
                except Exception:  # noqa: BLE001
                    direct = None
            handled = direct is not None
            if handled:
                ok, msg = self._save_link(job_id, url, opts, folder, direct, clean)
                lg = _Logger(self.log, self.note, job_id, counts, self._cancel_current.is_set)
                lg.last_raw = ""
            else:
                ok, msg, lg = attempt(opts)

            # The site said no (403). Two things commonly get past that:
            # looking like a real Chrome (Cloudflare & co. fingerprint the
            # connection), and saying which page we came from (Referer —
            # many CDNs refuse requests without one). Try both, once.
            already = "generic" in (opts.get("extractor_args") or {})
            if (not ok and not handled and (lg.cloudflare or lg.blocked)
                    and not self._cancel_current.is_set()):
                can_imp = impersonation_available()
                o2 = dict(opts)
                parts = urlsplit_safe(url)
                if parts:
                    hdrs = dict(o2.get("http_headers") or {})
                    hdrs.setdefault("Referer", parts + "/")
                    o2["http_headers"] = hdrs
                tried_imp = already
                if can_imp and not already:
                    ea = dict(o2.get("extractor_args") or {})
                    ea["generic"] = {"impersonate": ["chrome"]}
                    o2["extractor_args"] = ea
                    tried_imp = True
                self.progress.emit(job_id, 0.0, "The site refused us — retrying "
                                   "as a regular browser…")
                self.log.emit("ℹ Refused — trying again as a regular browser")
                ok, msg, lg = attempt(o2)
                if ok:
                    if tried_imp:
                        self.note.emit(job_id, "impersonated")
                elif not self._cancel_current.is_set():
                    if not can_imp:
                        msg = ("The site blocks downloaders. Imitating a real "
                               "browser often gets through — install the add-on "
                               "from the bar at the top, then retry.")
                        self.note.emit(job_id, "need_impersonation")
                    elif lg.blocked or lg.cloudflare:
                        has_login = bool(opts.get("cookiefile")
                                         or opts.get("cookiesfrombrowser"))
                        msg = ("This site only lets a real browser in (a bot check) "
                               "— YTGrab can't load it. Open the video in Chrome, "
                               "press play, open the YTGrab extension, pick the "
                               "“Video file” it found and press “Save with Chrome”: "
                               "Chrome downloads it itself.")

            # "Done" with nothing saved is nothing found: a playlist of no
            # items (yt-dlp's Imgur reader only collects videos, so an album
            # of pictures is empty to it)
            if (ok and not handled and not got_files and not lg.already
                    and not counts["new"] and not counts["already"]
                    and not self._cancel_current.is_set()):
                ok, msg = False, ("Found nothing to download there — the album is "
                                  "empty, or its files were taken down."
                                  if album_job["on"] else "Found nothing to download there.")
                lg.last_error = lg.last_error or "no media found"

            # Nothing the usual way. Only when nothing came down at all: if part
            # of an album or post saved and one item failed, looking again
            # would fetch the same files under other names.
            why = f"{lg.last_error} {getattr(lg, 'last_raw', '')}"
            no_media = bool(re.search(r"unsupported url|no video formats|no video could "
                                      r"be found|unable to extract|no media found", why, re.I))

            def nothing_yet() -> bool:
                return (not ok and not handled and not got_files and not lg.already
                        and not self._cancel_current.is_set())

            # an X post or Instagram story gallery-dl couldn't read: yt-dlp's
            # own reader for the site gets another go (for X, the videos)
            if nothing_yet() and album_job["on"] and not picked and ytdlp_ie(url) is not None \
                    and (x_link(url) == "post" or ig_link(url) == "stories"):
                site = SITE_NAMES[gdl_first(url)]
                self.log.emit(f"ℹ gallery-dl couldn't read it ({msg}) — trying yt-dlp's "
                              f"{site} reader")
                self.progress.emit(job_id, 0.0, "Trying another way to read it…")
                album_job["on"] = False
                first_msg = msg
                ok, msg, lg = attempt(dict(plain_opts, ytgrab_use_ytdlp=True))
                if not ok and re.search(r"logged in|log in|login", first_msg, re.I):
                    msg = first_msg            # the first answer said more
                why = f"{lg.last_error} {getattr(lg, 'last_raw', '')}"
                no_media = bool(re.search(r"unsupported url|no video formats|no video could "
                                          r"be found|unable to extract|no media found", why, re.I))
                if not ok and no_media and not got_files:
                    msg = ("Couldn't read that post. If it has pictures, or the account is "
                           "private or marked sensitive, send it from the YTGrab extension "
                           "while logged in to X.")

            # yt-dlp knows the site but found no video there — a picture
            # post, a gallery: gallery-dl reads those
            if nothing_yet() and no_media and not album_job["on"] \
                    and gallery_dl_extractor(url) is not None:
                from yt_dlp.utils import smuggle_url
                self.log.emit("ℹ No video there — trying gallery-dl, which reads "
                              "pictures and file hosts")
                self.progress.emit(job_id, 0.0, "No video there — looking for pictures "
                                                "and files…")
                album_job["on"] = True
                ok, msg, lg = attempt(make_album_opts(dict(opts), folder, lazy=True),
                                      smuggle_url(url, {"ytgrab_gdl": True}))
                if ok or got_files:
                    self.note.emit(job_id, "album")
                else:
                    album_job["on"] = False

            # No reader knows this page: a file link (a zip, a PDF…) comes
            # down as it is; a page is read for every stream / video file it
            # mentions, best guess first. (Not for a file host gallery-dl
            # read: it saw the whole album, so the page holds nothing more.)
            if nothing_yet() and no_media and not album_job["on"]:
                ok, msg = self._sweep_page(job_id, url, opts, folder, attempt)

            if not ok and got_files and not self._cancel_current.is_set():
                n = len(counts["new"]) or len(set(got_files))
                had = len(counts["already"])
                msg = (f"Saved {n} file{'s' if n != 1 else ''}"
                       + (f" ({had} already in your folder)" if had else "")
                       + " — the rest of this link's items failed. Show log says "
                         "which, and why.")
            elif ok and (counts["multi"] or len(counts["new"]) + len(counts["already"]) > 1):
                n, had = len(counts["new"]), len(counts["already"])
                if n:
                    msg = (f"Saved {n} file{'s' if n != 1 else ''}"
                           + (f" · {had} already in your folder" if had else ""))
                elif had:
                    msg = f"All {had} files were already in your folder — nothing new"
                else:
                    msg = "Nothing to download in that playlist / album"

            if self._cancel_current.is_set():
                ok, msg = False, "Cancelled"
                if clean:
                    time.sleep(0.4)          # let the killed process let go
                    gone = remove_files(job_partials(targets))
                    if gone:
                        msg = f"Cancelled — {gone} unfinished file(s) removed"
                        self.log.emit(f"ℹ removed {gone} unfinished file(s)")

            stop_watch.set()
            where = counts["last"] or next((p for p in counts["already"]
                                            if os.path.exists(p)), "")
            if where and not self._cancel_current.is_set():
                # an album's place is its folder, a single download's its file
                self.saved.emit(job_id, str(Path(where).parent) if album_job["on"]
                                and counts["multi"] else where)
            site = gdl_first(url)
            if not ok and site and re.search(r"logged in|log in|login|unreachable", msg or "",
                                             re.I):
                name = SITE_NAMES[site]
                if not opts.get("cookiefile") and not opts.get("cookiesfrombrowser"):
                    msg = (f"{name} only shows this to people who are logged in, and no "
                           "login came with the link. Open it in your browser, click the "
                           "YTGrab extension, press ALLOW once (lets YTGrab use your "
                           f"{name} login), make sure “Bring my login” is ticked, then "
                           "Download from the extension.")
                elif not login_cookie_sent(opts, site):
                    msg = (f"Your browser's cookies came along, but not a {name} login — "
                           f"this browser isn't logged in to {name}. Log in there, then "
                           "send it from the extension again.")
                else:
                    msg = (f"Your {name} login came along, but {name} still refused. "
                           f"It may be private to you, expired, or {name} is limiting "
                           f"requests — open it in the browser to check, wait a few "
                           "minutes, then try again.")
            self.current_id = None
            self.finished_job.emit(job_id, ok, msg)

        if self._busy:                           # retired mid-job: say we're done
            self.idle.emit()

    def _fetch_extras(self, job_id: int, ydl, files: list[dict], counts: dict) -> int:
        """Album files that aren't media, fetched straight into the album's
        folder. Returns 1 if any of them failed."""
        failed = 0
        for i, f in enumerate(files, 1):
            if self._cancel_current.is_set():
                raise Cancelled()
            name = clean_name(f.get("name") or "file", 200) or "file"
            try:
                probe = {"id": "x", "title": "x", "ext": "mp4",
                         "playlist_title": f.get("album") or None,
                         "ytgrab_parent": f.get("parent") or None,
                         "playlist": f.get("album") or None}
                folder = Path(ydl.prepare_filename(probe)).parent
                dest = folder / name
                if dest.exists():
                    counts["already"].add(str(dest))
                    self.log.emit(f"ℹ {name} is already in your folder")
                    continue
                folder.mkdir(parents=True, exist_ok=True)
                link = f.get("url")
                if not link:
                    link = bunkr_signed_url(ydl, f["id"], name)[0]
                label = f"Other files {i} of {len(files)}: {name}"
                rate = Rate()
                last = [0.0]

                def report(got, total, _label=label, _rate=rate, _last=last):
                    now = time.monotonic()
                    if now - _last[0] >= 0.5:
                        _last[0] = now
                        self.progress.emit(job_id, got / total * 100 if total else 0.0,
                                           f"{_label}  ·  {fmt_status(got, total, _rate.push(got))}")

                self.log.emit(f"ℹ Fetching {name} directly (not a video, audio or image)")
                if f.get("mega"):
                    part = str(dest) + ".part"
                    mega_fetch(ydl, f["mega"], part, report, self._cancel_current)
                    os.replace(part, dest)
                else:
                    headers = {"Referer": BUNKR_ROOT + "/", **(f.get("headers") or {})}
                    fetch_direct(ydl, link, dest, headers, report, self._cancel_current)
                counts["new"].add(("extra", name, None))
                counts["last"] = str(dest)
            except Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                failed = 1
                self.log.emit(f"✖ {name}: {humanize_error(str(exc))}")
        return failed


def _sweep_page(self, job_id, url, opts, folder, attempt):
    # a link straight to a file (a zip, a PDF, an installer…) isn't a page
    # at all: just save it
    try:
        probe = probe_link(opts, url)
    except Exception:  # noqa: BLE001
        probe = None
    if probe and probe["file"]:
        return self._save_link(job_id, url, opts, folder, probe, False)
    self.progress.emit(job_id, 0.0, "No known player here — looking through the "
                       "page for video…")
    self.log.emit("ℹ Looking through the page for video streams")
    try:
        page = fetch_page(opts, url)
    except Exception as exc:  # noqa: BLE001
        self.log.emit("⚠ Couldn't read the page: " + humanize_error(str(exc)))
        return False, humanize_error(str(exc))
    cands = find_media_urls(page, url)[:4]
    if not cands:
        ok, msg = self._download_button(job_id, page, url, opts, folder)
        if ok or msg:
            return ok, msg
        return False, ("Couldn't find any video on that page. If it plays in your "
                       "browser, start it playing and send it from the YTGrab "
                       "extension — it sees the stream the player loads.")
    title = page_title_of(page)
    if title:
        self.title_found.emit(job_id, title)
    ok, msg = False, ""
    for i, cand in enumerate(cands, 1):
        if self._cancel_current.is_set():
            break
        short = cand.split("?")[0].rsplit("/", 2)[-2:]
        self.log.emit(f"ℹ Trying video {i} of {len(cands)} found on the page "
                      f"(…/{'/'.join(short)})")
        self.progress.emit(job_id, 0.0, f"Found {len(cands)} on the page — "
                           f"trying #{i}…")
        o = dict(opts)
        hdrs = dict(o.get("http_headers") or {})
        hdrs.setdefault("Referer", url)
        o["http_headers"] = hdrs
        if title:
            o["outtmpl"] = {"default": os.path.join(folder, safe_filename(title)
                                                    + ".%(ext)s")}
        ok, msg, _lg = attempt(o, cand)
        if ok:
            self.log.emit("ℹ Got it from the page's own video stream")
            break
    if not ok and not self._cancel_current.is_set():
        ok2, msg2 = self._download_button(job_id, page, url, opts, folder)
        if ok2 or msg2:
            return ok2, msg2
        msg = ("Found video on the page, but none of it would download — "
               + msg[:1].lower() + msg[1:])
    return ok, msg


def _download_button(self, job_id, page, url, opts, folder):
    """A file host's Download button (MediaFire and the like): follow it,
    and save what's behind it if that's a file. (False, '') if the page has
    no such button."""
    links = find_download_links(page, url)[:3]
    if not links:
        return False, ""
    o = dict(opts)
    o["http_headers"] = {**(opts.get("http_headers") or {}), "Referer": url}
    for link in links:
        if self._cancel_current.is_set():
            break
        try:
            probe = probe_link(o, link)
        except Exception:  # noqa: BLE001
            continue
        if probe["file"]:
            self.log.emit("ℹ Following the page's Download button")
            return self._save_link(job_id, link, o, folder, probe, False)
    return False, ""


def _save_link(self, job_id, url, opts, folder, probe, clean=False):
    import yt_dlp
    name = clean_name(probe["name"], 200) or "download"
    dest = Path(folder) / name
    self.title_found.emit(job_id, name)
    if dest.exists():
        self.note.emit(job_id, "already")
        self.log.emit(f"ℹ {name} is already in your folder")
        self.saved.emit(job_id, str(dest))
        return True, "Done"
    self.log.emit(f"ℹ That link is a file ({probe['type'] or 'unknown type'}) — saving it as it is")
    rate, last = Rate(), [0.0]

    def report(got, total):
        now = time.monotonic()
        if now - last[0] >= 0.5:
            last[0] = now
            self.progress.emit(job_id, got / total * 100 if total else 0.0,
                               fmt_status(got, total, rate.push(got)))

    o = {k: v for k, v in opts.items() if k in ("cookiefile", "cookiesfrombrowser",
                                                  "http_headers", "proxy", "nocheckcertificate")}
    o.update(quiet=True, no_warnings=True)
    try:
        with yt_dlp.YoutubeDL(o) as ydl:
            fetch_direct(ydl, probe["url"], dest, dict(opts.get("http_headers") or {}),
                         report, self._cancel_current)
    except Cancelled:
        if clean:
            remove_files([dest.with_name(dest.name + ".part")])
        return False, "Cancelled"
    except Exception as exc:  # noqa: BLE001
        self.log.emit("✖ " + humanize_error(str(exc)))
        return False, humanize_error(str(exc))
    self.saved.emit(job_id, str(dest))
    return True, "Done"


Downloader._sweep_page = _sweep_page
Downloader._save_link = _save_link
Downloader._download_button = _download_button


def brew_install(formula: str, say=None) -> bool:
    """Install a tool with Homebrew on the Mac (it's the usual way there)."""
    brew = shutil.which("brew")
    if not brew:
        return False
    if say:
        say(f"Installing {formula} with Homebrew (a minute or two)…")
    try:
        r = subprocess.run([brew, "install", formula], capture_output=True, timeout=900)
        return r.returncode == 0
    except Exception:
        return False


class FfmpegFetcher(QThread):
    progress = Signal(str)
    done = Signal(bool, str)

    def run(self) -> None:
        import urllib.request

        if sys.platform == "darwin":
            ok = brew_install("ffmpeg", self.progress.emit)
            self.done.emit(bool(ok and ffmpeg_path()),
                           "ffmpeg is ready." if ok and ffmpeg_path() else
                           "Couldn't install ffmpeg — install Homebrew (brew.sh), then run "
                           "'brew install ffmpeg' in Terminal.")
            return
        try:
            BIN_DIR.mkdir(parents=True, exist_ok=True)
            tmp = BIN_DIR / "ffmpeg_download.zip"
            self.progress.emit("Downloading ffmpeg…")

            def report(block, bsize, total):
                if total > 0:
                    pct = min(100, block * bsize * 100 // total)
                    self.progress.emit(f"Downloading ffmpeg… {pct}%")

            urllib.request.urlretrieve(FFMPEG_URL, tmp, reporthook=report)
            self.progress.emit("Extracting…")
            wanted = {"ffmpeg.exe", "ffprobe.exe", "ffmpeg", "ffprobe"}
            with zipfile.ZipFile(tmp) as z:
                for member in z.namelist():
                    base = os.path.basename(member)
                    if base in wanted:
                        with z.open(member) as src, open(BIN_DIR / base, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        os.chmod(BIN_DIR / base, 0o755)
            tmp.unlink(missing_ok=True)
            if ffmpeg_path():
                self.done.emit(True, "ffmpeg is ready.")
            else:
                self.done.emit(False, "Could not find ffmpeg inside the archive.")
        except Exception as exc:  # noqa: BLE001
            self.done.emit(False, str(exc))


class SpeedTest(QThread):
    """Measures one connection's throughput per YouTube client.

    YouTube attaches its rate limit to the media URL, and different clients
    get differently throttled URLs — that's why a browser-grabbed link can be
    ten times faster than the one yt-dlp picked. (Turbo doesn't apply to
    YouTube: yt-dlp's chunked requests already beat it there.)
    """

    row = Signal(str, str)
    done = Signal(str)

    def __init__(self, url: str, cookies: str) -> None:
        super().__init__()
        self.url, self.cookies = url, cookies
        self.speeds: dict[str, float] = {}
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def measure(self, url: str, headers, cap: int = 12 << 20,
                seconds: float = 8.0) -> tuple[float, int]:
        import urllib.request
        h = dict(headers or {})
        h["Range"] = f"bytes=0-{cap - 1}"
        req = urllib.request.Request(url, headers=h)
        got, start, t0 = 0, None, time.monotonic()
        with urllib.request.urlopen(req, timeout=15) as r:
            while got < cap and time.monotonic() - t0 < seconds and not self._stop:
                chunk = r.read(1 << 18)
                if not chunk:
                    break
                if start is None:
                    start = time.monotonic()     # don't count connect time
                got += len(chunk)
        return got / max(0.05, time.monotonic() - (start or t0)), got

    def run(self) -> None:
        import yt_dlp
        for client in YT_CLIENTS:
            if self._stop:
                break
            self.row.emit(client, "testing…")
            try:
                opts = {
                    "quiet": True, "no_warnings": True, "skip_download": True,
                    "noplaylist": True,
                    "format": "bv*/b",       # whatever this client can offer
                    "js_runtimes": js_runtimes(),
                }
                if client != "Auto":
                    opts["extractor_args"] = {
                        "youtube": {"player_client": [client]}}
                if self.cookies and self.cookies != "None":
                    opts["cookiesfrombrowser"] = (self.cookies.lower(),)
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(self.url, download=False)
                fmt = (info.get("requested_formats") or [info])[0]
                spd, got = self.measure(fmt["url"], fmt.get("http_headers"))
                if got < (1 << 20):
                    self.row.emit(client, "no data came back")
                    continue
                self.speeds[client] = spd
                note = f"  ({fmt.get('height') or '?'}p)" if client != "Auto" else \
                    f"  ({fmt.get('height') or '?'}p, what you use now)"
                self.row.emit(client, f"{human(spd)}/s on one connection{note}")
            except Exception as exc:  # noqa: BLE001
                self.row.emit(client, "unavailable — " + self.explain(exc))

        auto = self.speeds.get("Auto", 0.0)
        if not self.speeds:
            self.done.emit("")
            return
        name, spd = max(self.speeds.items(), key=lambda kv: kv[1])
        # only worth switching away from Auto if it's clearly faster
        self.done.emit(name if name != "Auto" and spd > auto * 1.25 else "Auto")

    @staticmethod
    def explain(exc: Exception) -> str:
        m = str(exc).replace("ERROR: ", "").split("\n")[0]
        low = m.lower()
        if "requested format is not available" in low or "no video formats" in low:
            return "YouTube handed this client no formats (it wants a PO token)"
        if "403" in m:
            return "blocked by YouTube (HTTP 403)"
        if "reloaded" in low:
            return "YouTube refused the request"
        if "sign in" in low or "bot" in low:
            return "wants a signed-in session — set Cookies in the main window"
        return m[:70]


class SpeedTestDialog(AmbientDialog):
    def __init__(self, parent, main: "Main") -> None:
        super().__init__(parent)
        self.main = main
        self.test: SpeedTest | None = None
        self.results: dict[str, str] = {}
        self.setWindowTitle("Find the fastest YouTube source")
        self.setMinimumWidth(560)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 20)
        lay.setSpacing(12)

        t = QLabel("FASTEST YOUTUBE SOURCE")
        t.setObjectName("h2")
        t.setFont(display_font(32))
        lay.addWidget(t)

        why = QLabel(
            "YouTube pins its speed limit to the media link it hands out, and "
            "how hard it throttles depends on which of its apps we ask as. "
            "This grabs a few MB from one video through each of them and times "
            "it. “Auto” is what you use today; the rest only win if they clearly "
            "beat it. Most clients return nothing at all these days — that's "
            "normal, not a fault."
        )
        why.setWordWrap(True)
        why.setObjectName("muted")
        lay.addWidget(why)

        self.url = QLineEdit()
        self.url.setPlaceholderText("A YouTube link to test with…")
        lay.addWidget(self.url)

        self.run_btn = QPushButton("Run test")
        self.run_btn.setObjectName("primary")
        self.run_btn.setCursor(Qt.PointingHandCursor)
        self.run_btn.clicked.connect(self.toggle)
        lay.addWidget(self.run_btn)

        from PySide6.QtWidgets import QPlainTextEdit
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)
        self.out.setFixedHeight(210)
        self.out.setObjectName("log")
        lay.addWidget(self.out)

        self.verdict = QLabel("")
        self.verdict.setWordWrap(True)
        lay.addWidget(self.verdict)

    def toggle(self) -> None:
        if self.test and self.test.isRunning():
            self.test.stop()
            self.run_btn.setText("Run test")
            return
        url = self.url.text().strip()
        if "youtu" not in url:
            self.verdict.setText("Paste a YouTube link first.")
            return
        self.results.clear()
        self.out.setPlainText("")
        self.verdict.setText("")
        self.run_btn.setText("Stop")
        self.test = SpeedTest(url, self.main.cookies.currentText())
        self.test.row.connect(self.on_row)
        self.test.done.connect(self.on_done)
        self.test.start()

    def on_row(self, client: str, text: str) -> None:
        self.results[client] = text
        self.out.setPlainText("\n".join(
            f"{c:<12} {self.results[c]}" for c in YT_CLIENTS[1:] if c in self.results))

    def on_done(self, best: str) -> None:
        self.run_btn.setText("Run test")
        if not best:
            self.verdict.setText(
                "Nothing came back at all — check the link, try Cookies set to "
                "your browser, and run Update.bat. YouTube changes which "
                "clients work every few weeks.")
            return
        if best == "Auto":
            self.main.cfg["yt_client"] = "Auto"
            save_config(self.main.cfg)
            for dlg in (self.parent(), getattr(self.main, "ext_dialog", None)):
                if dlg is not None and hasattr(dlg, "ytc"):
                    dlg.ytc.setCurrentText("Auto")
                    break
            self.verdict.setText(
                "<b>Auto</b> is already as fast as anything else here — left as "
                "it is. That's the usual outcome; the limit is YouTube's, not "
                "the app's.")
            return
        self.main.cfg["yt_client"] = best
        save_config(self.main.cfg)
        for dlg in (self.parent(), getattr(self.main, "ext_dialog", None)):
            if dlg is not None and hasattr(dlg, "ytc"):
                dlg.ytc.setCurrentText(best)
                break
        self.verdict.setText(f"Fastest: <b>{best}</b> — saved as your YouTube "
                             f"source. Re-run this if downloads slow down "
                             f"again; YouTube moves the goalposts often.")


class ImpersonationInstaller(QThread):
    """pip-installs yt-dlp's curl_cffi extra into the app's own Python."""

    progress = Signal(str)
    done = Signal(bool, str)

    def run(self) -> None:
        self.progress.emit("Installing the browser-impersonation add-on…")
        try:
            r = subprocess.run(
                [console_python(), "-m", "pip", "install", "--upgrade",
                 "yt-dlp[default,curl-cffi]"],
                capture_output=True, text=True, timeout=600,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if r.returncode != 0:
                tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or ["?"]
                self.done.emit(False, "Install failed: " + tail[0][:160])
                return
        except Exception as exc:  # noqa: BLE001
            self.done.emit(False, f"Install failed: {exc}")
            return
        self.done.emit(True, "Installed — restarting YTGrab to load it…")


class Aria2Installer(QThread):
    progress = Signal(str)
    done = Signal(bool, str)

    def run(self) -> None:
        if sys.platform == "darwin":
            ok = brew_install("aria2", self.progress.emit)
            self.done.emit(bool(ok and aria2_path()),
                           "Turbo ready — aria2c installed." if ok and aria2_path() else
                           "Couldn't install aria2 — run 'brew install aria2' in Terminal.")
            return
        if os.name != "nt":
            self.done.emit(False, "Install aria2 with your package manager.")
            return
        try:
            self.progress.emit("Installing aria2c via winget…")
            subprocess.run(
                ["winget", "install", "-e", "--id", "aria2.aria2",
                 "--accept-source-agreements", "--accept-package-agreements"],
                capture_output=True, timeout=420,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            pass
        if aria2_path():
            self.done.emit(True, "Turbo ready — aria2c installed.")
        else:
            self.done.emit(False, "Couldn't install aria2c automatically — run "
                                  "'winget install aria2.aria2' in a terminal.")


# --------------------------------------------------------------------------
# keeping the download engine fresh
# --------------------------------------------------------------------------
# Sites change every few weeks and yt-dlp / gallery-dl follow within days, so
# a month-old copy is the usual reason downloads break. YTGrab looks for new
# versions in the background and installs them *between* two runs of the app,
# never under a running one: yt-dlp loads its site modules lazily, and half
# old, half new code breaks in odd ways.

UPDATE_PACKAGES = ("yt-dlp", "gallery-dl")
PIP_SPECS = ("yt-dlp[default,curl-cffi]", "gallery-dl")
UPDATE_EVERY = 12 * 3600


def package_version(name: str) -> str:
    from importlib import metadata
    try:
        return metadata.version(name)
    except Exception:
        return ""


def version_key(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def latest_on_pypi(name: str, timeout: float = 8.0) -> str:
    import urllib.request
    req = urllib.request.Request(f"https://pypi.org/pypi/{name}/json", headers={
        "Accept": "application/json", "User-Agent": f"{APP_NAME}/{APP_VERSION}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return str((json.loads(r.read(8_000_000)).get("info") or {}).get("version") or "")


def pending_updates() -> list[tuple[str, str, str]] | None:
    """(package, installed, newest) for each one that's behind or missing;
    None when PyPI couldn't be reached at all."""
    out, reached = [], False
    for name in UPDATE_PACKAGES:
        try:
            new = latest_on_pypi(name)
        except Exception:
            continue
        reached = True
        have = package_version(name)
        if new and (not have or version_key(new) > version_key(have)):
            out.append((name, have, new))
    return out if reached else None


def console_python() -> str:
    """python.exe next to pythonw.exe — pip needs the console interpreter."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        exe = exe.with_name("python.exe")
    return str(exe)


def run_pip_update(timeout: int = 600) -> tuple[bool, str]:
    """Upgrade the engine. Only what's named moves; its dependencies only
    when the new version needs them (curl_cffi's binaries stay put)."""
    try:
        r = subprocess.run(
            [console_python(), "-m", "pip", "install", "--upgrade",
             "--upgrade-strategy", "only-if-needed", "--disable-pip-version-check",
             "--no-input", *PIP_SPECS],
            capture_output=True, text=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or ["?"]
        return False, tail[0][:200]
    return True, ""


def describe_updates(updates) -> str:
    return ", ".join(f"{n} {old} → {new}" if old else f"{n} {new} (new)"
                     for n, old, new in updates or [])


class UpdateCheck(QThread):
    done = Signal(object)          # [(package, installed, newest)], or None offline

    def run(self) -> None:
        try:
            self.done.emit(pending_updates())
        except Exception:  # noqa: BLE001
            self.done.emit(None)


def wait_for_exit(pid: int, seconds: float = 20.0) -> None:
    """Let the copy we're replacing quit first — it still holds the port
    the extension talks to, and its loaded libraries."""
    if pid <= 0 or pid == os.getpid():
        return
    if os.name == "nt":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            handle = k32.OpenProcess(0x00100000, False, pid)        # SYNCHRONIZE
            if handle:
                k32.WaitForSingleObject(handle, int(seconds * 1000))
                k32.CloseHandle(handle)
        except Exception:
            pass
        return
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.2)


def apply_pending_update(app, quiet: bool) -> None:
    """Install a waiting engine update before yt-dlp is loaded, with a small
    window saying so (none when starting minimised with Windows)."""
    cfg = load_config()
    if not (cfg.get("update_pending") or "--update" in sys.argv):
        return
    # cleared up front: a failing update must not slow every start down
    cfg["update_pending"] = False
    save_config(cfg)
    result: dict = {}
    worker = threading.Thread(target=lambda: result.update(r=run_pip_update()), daemon=True)
    splash = None
    if not quiet:
        splash = AmbientDialog()
        splash.setWindowTitle(APP_NAME)
        splash.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        lay = QVBoxLayout(splash)
        lay.setContentsMargins(26, 22, 26, 22)
        lay.setSpacing(12)
        head = QLabel("Updating the download engine…")
        head.setObjectName("h2")
        lay.addWidget(head)
        why = QLabel("A fresh yt-dlp / gallery-dl keeps up with the sites' latest "
                     "changes. This takes a few seconds.")
        why.setObjectName("muted")
        why.setWordWrap(True)
        lay.addWidget(why)
        bar = QProgressBar()
        bar.setRange(0, 0)
        bar.setFixedHeight(6)
        lay.addWidget(bar)
        splash.setFixedWidth(420)
        splash.show()
    worker.start()
    from PySide6.QtCore import QEventLoop
    loop = QEventLoop()
    poll = QTimer()
    poll.timeout.connect(lambda: None if worker.is_alive() else loop.quit())
    poll.start(100)
    loop.exec()
    poll.stop()
    if splash is not None:
        splash.close()
    ok, why = result.get("r", (False, "?"))
    cfg = load_config()
    if ok:
        cfg.pop("update_error", None)
    else:
        cfg["update_error"] = why
    save_config(cfg)


# --------------------------------------------------------------------------
# local API for the browser extension  (127.0.0.1 only, token protected)
# --------------------------------------------------------------------------

class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, SO_REUSEADDR lets a *second* process bind the same port —
    # two YTGrabs would both answer on 8787 and the extension would talk to a
    # random one. Claim the port exclusively there instead.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):  # keep the console quiet
        pass


class ApiServer(QThread):
    """Tiny JSON API the browser extension talks to.

    Security: bound to 127.0.0.1 only; every real endpoint needs a token in a
    custom header (which forces a CORS preflight, so no web page can reach it);
    requests are only accepted from an extension origin; and the token is only
    handed out during a short pairing window the user opens from the app.
    """

    add_requested = Signal(str, str, bool, object)   # url, fmt, playlist, extras
    cancel_requested = Signal(int)                   # job id
    show_requested = Signal()
    folder_requested = Signal()
    stop_requested = Signal()
    paired = Signal()
    bound = Signal(int)

    def __init__(self, token: str, snapshot) -> None:
        super().__init__()
        self.token = token
        self.snapshot = snapshot          # thread-safe callable -> dict
        self.will_pick = None             # (url, playlist) -> does the picker open?
        self.port = 0
        self.pair_until = 0.0
        self._httpd: _Server | None = None

    def open_pairing(self, seconds: int = 90) -> None:
        self.pair_until = time.time() + seconds

    def pairing_left(self) -> int:
        return max(0, int(self.pair_until - time.time()))

    def run(self) -> None:
        srv = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "YTGrab/" + APP_VERSION

            def log_message(self, *a):
                pass

            # -- helpers
            def _origin(self) -> str:
                return self.headers.get("Origin", "")

            def _ext_origin(self) -> bool:
                o = self._origin()
                return o.startswith("chrome-extension://") or \
                    o.startswith("moz-extension://")

            def _send(self, code: int, obj=None):
                body = json.dumps(obj if obj is not None else {}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                if self._ext_origin():
                    self.send_header("Access-Control-Allow-Origin", self._origin())
                elif not self._origin():
                    # no Origin header at all (some GETs) — still fine, the
                    # token is what actually guards this; web pages send an
                    # Origin and get no CORS header, so they can't read it
                    self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers",
                                 "Content-Type, X-YTGrab-Token")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Max-Age", "600")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

            def _authed(self) -> bool:
                return bool(srv.token) and \
                    self.headers.get("X-YTGrab-Token", "") == srv.token

            def _body(self) -> dict:
                try:
                    n = int(self.headers.get("Content-Length", 0))
                    return json.loads(self.rfile.read(n) or b"{}")
                except Exception:
                    return {}

            # -- routes
            def do_OPTIONS(self):
                self._send(200, {})

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/ping":
                    self._send(200, {
                        "app": "ytgrab",
                        "version": APP_VERSION,
                        "ext_version": extension_version(),
                        "pairing": srv.pairing_left() > 0,
                    })
                elif path == "/state":
                    if not self._authed():
                        return self._send(401, {"error": "not paired"})
                    self._send(200, srv.snapshot())
                else:
                    self._send(404, {"error": "no such endpoint"})

            def do_POST(self):
                path = self.path.split("?")[0]
                if not self._ext_origin():
                    return self._send(403, {"error": "forbidden"})
                if path == "/pair":
                    if srv.pairing_left() <= 0:
                        return self._send(403, {
                            "error": "pairing is closed — click "
                                     "“Browser extension → Pair” in YTGrab first"})
                    srv.paired.emit()
                    return self._send(200, {"token": srv.token})
                if not self._authed():
                    return self._send(401, {"error": "not paired"})
                if path == "/add":
                    d = self._body()
                    url = str(d.get("url", "")).strip()
                    if not url.startswith("http"):
                        return self._send(400, {"error": "bad url"})
                    extras = {}
                    ck = d.get("cookies")
                    if isinstance(ck, list) and ck:
                        extras["cookies"] = [c for c in ck if isinstance(c, dict)][:500]
                    ua = d.get("user_agent")
                    if isinstance(ua, str) and 10 < len(ua) < 600:
                        extras["user_agent"] = ua
                    ref = d.get("referer")
                    if isinstance(ref, str) and ref.startswith("http"):
                        extras["referer"] = ref[:2000]
                    title = d.get("title")
                    if isinstance(title, str) and title.strip():
                        extras["title"] = title.strip()[:300]
                    if d.get("kind") in ("page", "stream", "embed", "bundle"):
                        extras["kind"] = d["kind"]
                    items = d.get("items")
                    if isinstance(items, list) and items:
                        extras["items"] = [u for u in items if isinstance(u, str)
                                           and u.startswith("http") and len(u) < 4000][:3000]
                    thumb = d.get("thumb")
                    if isinstance(thumb, str) and thumb.startswith("http") and len(thumb) < 2000:
                        extras["thumb"] = thumb
                    srv.add_requested.emit(
                        url, str(d.get("format", "")), bool(d.get("playlist")),
                        extras)
                    try:                          # so the popup can say "pick in YTGrab"
                        pick = bool(srv.will_pick and srv.will_pick(url, bool(d.get("playlist"))))
                    except Exception:
                        pick = False
                    return self._send(200, {"ok": True, "pick": pick,
                                            "login": bool(extras.get("cookies"))})
                if path == "/stop":
                    srv.stop_requested.emit()
                    return self._send(200, {"ok": True})
                if path == "/cancel":
                    try:
                        job = int(self._body().get("id"))
                    except (TypeError, ValueError):
                        return self._send(400, {"error": "bad id"})
                    srv.cancel_requested.emit(job)
                    return self._send(200, {"ok": True})
                if path == "/show":
                    srv.show_requested.emit()
                    return self._send(200, {"ok": True})
                if path == "/folder":
                    srv.folder_requested.emit()
                    return self._send(200, {"ok": True})
                self._send(404, {"error": "no such endpoint"})

        for port in API_PORTS:
            try:
                self._httpd = _Server(("127.0.0.1", port), H)
                self.port = port
                break
            except OSError:
                continue
        if not self._httpd:
            return
        self.bound.emit(self.port)
        self._httpd.serve_forever(poll_interval=0.3)

    def stop(self) -> None:
        if self._httpd:
            try:
                self._httpd.shutdown()
            except Exception:
                pass


def instance_key() -> str:
    user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    return "ytgrab-single-" + re.sub(r"[^A-Za-z0-9_.-]", "_", user)


def hand_over_to_running_instance(show: bool) -> bool:
    """If YTGrab is already running, ask it to come forward and say so."""
    from PySide6.QtNetwork import QLocalSocket
    sock = QLocalSocket()
    sock.connectToServer(instance_key())
    if not sock.waitForConnected(500):
        return False
    sock.write(b"show\n" if show else b"noop\n")
    sock.flush()
    sock.waitForBytesWritten(500)
    sock.disconnectFromServer()
    return True


def startup_shortcut() -> Path:
    return (Path(os.environ.get("APPDATA", Path.home()))
            / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
            / f"{APP_NAME}.lnk")


def mac_launch_agent() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / "com.ytgrab.app.plist"


def set_autostart(enable: bool) -> bool:
    """Start with the computer: a Startup-folder shortcut on Windows, a
    LaunchAgent on the Mac."""
    if sys.platform == "darwin":
        plist = mac_launch_agent()
        try:
            if not enable:
                plist.unlink(missing_ok=True)
                return True
            plist.parent.mkdir(parents=True, exist_ok=True)
            import plistlib
            plist.write_bytes(plistlib.dumps({
                "Label": "com.ytgrab.app",
                "ProgramArguments": [sys.executable, str(Path(__file__).resolve()), "--minimized"],
                "WorkingDirectory": str(Path(__file__).resolve().parent),
                "RunAtLoad": True,
            }))
            return True
        except Exception:
            return False
    if os.name != "nt":
        return False
    lnk = startup_shortcut()
    try:
        if not enable:
            lnk.unlink(missing_ok=True)
            return True
        exe = Path(sys.executable)
        pyw = exe.with_name("pythonw.exe")
        if pyw.exists():
            exe = pyw
        script = Path(__file__).resolve()
        ps = (
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
            "$s.TargetPath='{exe}';$s.Arguments='\"{script}\" --minimized';"
            "$s.WorkingDirectory='{cwd}';$s.Save()"
        ).format(lnk=lnk, exe=exe, script=script, cwd=script.parent)
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            capture_output=True, timeout=25,
        )
        return lnk.exists()
    except Exception:
        return False


# --------------------------------------------------------------------------
# queue row
# --------------------------------------------------------------------------

def rounded_pixmap(img, w: int, h: int, radius: float, dpr: float) -> QPixmap:
    pm = QPixmap(int(w * dpr), int(h * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
    p.setClipPath(path)
    fill_rect(p, QRectF(0, 0, w, h), img)
    p.end()
    return pm


def placeholder_thumb(w: int, h: int, dpr: float) -> QPixmap:
    """For rows with no picture: a small opal on dark stone, round corners."""
    pm = QPixmap(int(w * dpr), int(h * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, w, h), 12, 12)
    p.setClipPath(path)
    p.fillRect(QRectF(0, 0, w, h), QColor("#101412"))
    g = min(w, h) * 0.78
    paint_gem(p, QRectF((w - g * 0.8) / 2, (h - g) / 2, g * 0.8, g), "opal", 2.0, glow=0.7)
    p.end()
    return pm


class QueueRow(Card):
    """One download: its thumbnail, title, a sulfur tag saying what it is, a
    thin ember progress line, a plain sentence about where it's at — and the
    actions that make sense right now: show it, try it again, stop/remove."""

    THUMB = QSize(128, 72)

    def __init__(self, job_id: int, url: str, fmt: str, main: "Main") -> None:
        super().__init__(26)
        self.job_id, self.main, self.url = job_id, main, url
        self.setProperty("state", "queued")
        # rows keep their height; the list scrolls instead of squashing them
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.image: QImage | None = None

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(16)
        self.thumb = QLabel()
        self.thumb.setObjectName("thumb")
        self.thumb.setFixedSize(self.THUMB)
        lay.addWidget(self.thumb, 0, Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.title = ElidedLabel(url)
        self.title.setObjectName("rowTitle")
        top.addWidget(self.title, 1)
        self.badge = QLabel(fmt.split(" · ")[0].upper())
        self.badge.setObjectName("tag")
        self.badge.setFont(ui_font(11, caps=True))
        top.addWidget(self.badge, 0, Qt.AlignVCenter)
        col.addLayout(top)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(2)
        col.addWidget(self.bar)
        self.status = QLabel("Waiting in the queue")
        self.status.setObjectName("rowStatus")
        self.status.setWordWrap(True)        # error advice can run long
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        col.addWidget(self.status)
        lay.addLayout(col, 1)

        acts = QHBoxLayout()
        acts.setSpacing(2)
        self.retry_btn = self._button(lambda: main.retry_job(self.job_id))
        self.folder_btn = self._button(lambda: main.reveal_job(self.job_id))
        self.remove_btn = self._button(lambda: main.remove_row(self))
        for b in (self.retry_btn, self.folder_btn, self.remove_btn):
            acts.addWidget(b, 0, Qt.AlignVCenter)
        lay.addLayout(acts)
        self.retheme()
        self.sync_actions()

    def _button(self, slot) -> QPushButton:
        b = QPushButton()
        b.setObjectName("iconButton")
        b.setCursor(Qt.PointingHandCursor)
        b.setIconSize(QSize(18, 18))
        b.clicked.connect(slot)
        return b

    def state(self) -> str:
        return str(self.property("state") or "queued")

    def sync_actions(self) -> None:
        st = self.state()
        self.retry_btn.setVisible(st == "error")
        self.retry_btn.setToolTip("Try again")
        self.folder_btn.setVisible(st == "done")
        self.folder_btn.setToolTip("Show in folder  (or double-click the row)")
        self.remove_btn.setToolTip({"running": "Stop this download",
                                    "queued": "Take it out of the queue"}.get(st, "Remove from the list"))
        if THEME:
            self.remove_btn.setIcon(draw_icon("stop" if st == "running" else "close",
                                              THEME["muted"], 18))

    def retheme(self) -> None:
        if THEME:
            self.retry_btn.setIcon(draw_icon("retry", THEME["text"], 18))
            self.folder_btn.setIcon(draw_icon("folder", THEME["text"], 18))
            self.sync_actions()
        if self.image is not None:
            self.set_thumb(self.image)
        else:
            # no picture yet: a little prism stands in
            w, h = self.THUMB.width(), self.THUMB.height()
            self.thumb.setPixmap(placeholder_thumb(w, h, self.devicePixelRatioF() or 1.0))
        self.update()

    def set_thumb(self, img: QImage | None) -> None:
        if img is None or img.isNull():
            return
        self.image = img
        self.thumb.setPixmap(rounded_pixmap(img, self.THUMB.width(), self.THUMB.height(), 5,
                                            self.devicePixelRatioF() or 1.0))

    def _restyle(self, state: str) -> None:
        self.setProperty("state", state)
        tone = {"done": "good", "error": "bad"}.get(state, "")
        set_tone(self.bar, tone)
        set_tone(self.status, tone)
        self.sync_actions()

    def set_title(self, text: str) -> None:
        self.title.setText(text)

    def set_badge(self, text: str) -> None:
        self.badge.setText(text.upper())

    def set_progress(self, pct: float, text: str) -> None:
        if self.state() == "queued":
            self._restyle("running")
        self.bar.setValue(int(pct))
        self.status.setText(text)

    def set_done(self, ok: bool, msg: str) -> None:
        self._restyle("done" if ok else "error")
        self.bar.setValue(100 if ok else self.bar.value())
        self.status.setText(("✓  " if ok else "") + msg)

    def flash(self) -> None:
        """Point at this row (the link you pasted is already here)."""
        self.set_outlined(True)
        QTimer.singleShot(1600, lambda: self.set_outlined(False))

    def mouseDoubleClickEvent(self, e):
        if self.state() == "done":
            self.main.reveal_job(self.job_id)
        super().mouseDoubleClickEvent(e)

    def contextMenuEvent(self, e):
        st = self.state()
        m = QMenu(self)
        if st == "done":
            m.addAction("Open", lambda: self.main.open_job(self.job_id))
            m.addAction("Show in folder", lambda: self.main.reveal_job(self.job_id))
            m.addSeparator()
        if st == "error":
            m.addAction("Try again", lambda: self.main.retry_job(self.job_id))
            m.addAction("Copy the error", lambda: QGuiApplication.clipboard().setText(
                self.status.text()))
            m.addSeparator()
        m.addAction("Copy link", lambda: QGuiApplication.clipboard().setText(self.url))
        m.addAction("Open the page in your browser",
                    lambda: QDesktopServices.openUrl(QUrl(self.url)))
        m.addSeparator()
        m.addAction({"running": "Stop", "queued": "Take out of the queue"}.get(st, "Remove from list"),
                    lambda: self.main.remove_row(self))
        m.exec(e.globalPos())


class NowCard(QWidget):
    """The billboard: what's happening, in big type straight on the backdrop
    (the thumbnail glowing behind it, or the prism) — no box around it. The
    number is the hierarchy: 47%, Saved, Didn't work, or Ready."""
    action = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.setFixedHeight(258)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 14, 6, 6)
        lay.setSpacing(4)
        self.eyebrow = QLabel("")
        self.eyebrow.setObjectName("eyebrow")
        self.eyebrow.setFont(ui_font(13, caps=True))
        lay.addWidget(self.eyebrow)
        self.big = QLabel("Ready")
        self.big.setFont(ui_font(104))
        self.big.setFixedHeight(112)
        lay.addWidget(self.big)
        self.title = ElidedLabel("")
        self.title.setFont(ui_font(22))
        self.title.setMaximumWidth(720)
        lay.addWidget(self.title)
        self.sub = ElidedLabel("")
        self.sub.setObjectName("muted")
        self.sub.setFont(ui_font(15))
        self.sub.setMaximumWidth(720)
        lay.addWidget(self.sub)
        lay.addSpacing(6)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(2)
        self.bar.setMaximumWidth(560)
        lay.addWidget(self.bar)
        lay.addSpacing(8)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.tags = []
        self.buttons = []
        for _ in range(2):
            b = QPushButton("")
            b.setCursor(Qt.PointingHandCursor)
            b.hide()
            b.clicked.connect(lambda _c=False, b=b: self.action.emit(b.property("key") or ""))
            btns.addWidget(b)
            self.buttons.append(b)
        btns.addSpacing(6)
        for _ in range(3):
            t = QLabel("")
            t.setObjectName("tag")
            t.hide()
            btns.addWidget(t, 0, Qt.AlignVCenter)
            self.tags.append(t)
        btns.addStretch(1)
        lay.addLayout(btns)
        lay.addStretch(1)

    def show_state(self, role: str, big: str, eyebrow: str, title: str, sub: str = "",
                   tags=(), pct: int | None = None, buttons=(), image=None,
                   big_px: int = 104) -> None:
        if self.big.font().pixelSize() != big_px:
            self.big.setFont(ui_font(big_px))
        self.big.setText(big)
        self.eyebrow.setText(eyebrow.upper())
        self.title.setText(title)
        self.title.setVisible(bool(title))
        self.sub.setText(sub)
        self.sub.setVisible(bool(sub))
        for i, lab in enumerate(self.tags):
            lab.setVisible(i < len(tags))
            if i < len(tags):
                lab.setText(tags[i].upper())
        self.bar.setVisible(pct is not None)
        if pct is not None:
            self.bar.setValue(int(pct))
        set_tone(self.bar, "bad" if role == "surface" else "")
        for i, b in enumerate(self.buttons):
            if i < len(buttons):
                b.setText(buttons[i][0].upper())
                b.setProperty("key", buttons[i][1])
                b.show()
            else:
                b.hide()



# --------------------------------------------------------------------------
# the picker: choose which files of an album (or videos of a playlist)
# --------------------------------------------------------------------------
KIND_LABEL = {"video": "Video", "gif": "GIF", "picture": "Picture", "audio": "Audio",
              "album": "Album", "other": "File"}
KIND_ORDER = ("video", "gif", "picture", "audio", "album", "other")
KIND_PLURAL = {"video": "Videos", "gif": "GIFs", "picture": "Pictures", "audio": "Audio",
               "album": "Albums", "other": "Other files"}


class PageMeta(QThread):
    """A sub-album in a profile is often just a link (erome.com/a/TdbZ4ogi):
    read its page's title and cover picture, one after another, so the
    picker can show what each one is."""
    found = Signal(str, str, str)             # id, title, picture

    def __init__(self) -> None:
        super().__init__()
        self.q: queue.Queue = queue.Queue()
        self._stop = False

    def want(self, key: str, url: str) -> None:
        self.q.put((key, url))

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        import html as htmllib
        import urllib.request
        while not self._stop:
            try:
                key, url = self.q.get(timeout=0.3)
            except queue.Empty:
                continue
            try:
                req = urllib.request.Request(url, headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                  "(KHTML, like Gecko) Chrome/140.0 Safari/537.36"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    page = r.read(400_000).decode("utf-8", "replace")
            except Exception:
                continue

            def meta(*names):
                # <meta property="og:title" content="…">, attributes either way round
                for tag in re.findall(r"<meta\b[^>]*>", page, re.I):
                    k = re.search(r'(?:property|name)\s*=\s*(["\'])(.*?)\1', tag, re.I)
                    v = re.search(r'content\s*=\s*(["\'])(.*?)\1', tag, re.I | re.S)
                    if k and v and k.group(2).lower() in names:
                        return htmllib.unescape(v.group(2)).strip()
                return ""
            title = meta("og:title", "twitter:title")
            if not title:
                m = re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)
                title = htmllib.unescape(m.group(1)).strip() if m else ""
            title = re.sub(r"\s+", " ", title)[:200]
            pic = meta("og:image", "twitter:image")
            if not pic.startswith("http"):
                pic = ""
            if title or pic:
                self.found.emit(key, title, pic)


class _SortItem(QTableWidgetItem):
    """Sorts by the number behind it (bytes, seconds), not the text shown."""

    def __lt__(self, other):
        a, b = self.data(Qt.UserRole), other.data(Qt.UserRole)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a < b
        return super().__lt__(other)


class PickerDialog(AmbientDialog):
    """Choose what to download from a link that holds several files — with
    what each one is, how big and how long. Everything starts ticked:
    'Download all' keeps it one click (and the whole album stays the job, so
    pasting it again later fetches only what's new); untick what you don't
    want, or 'None' and tick the few you do."""
    chosen = Signal(object)                 # None = everything, or a set of ids

    def __init__(self, main: "Main", url: str, title: str, host: str) -> None:
        super().__init__(main)
        from PySide6.QtWidgets import QHeaderView, QTableWidget, QAbstractItemView
        self.main, self.url = main, url
        self.items: list[dict] = []
        self.reading = True
        self._bulk = False
        self.setWindowTitle(f"{APP_NAME} — choose what to download")
        self.setMinimumSize(760, 520)
        self.resize(1000, 700)
        self.setAttribute(Qt.WA_DeleteOnClose)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 22, 28, 22)
        lay.setSpacing(10)
        eyebrow = QLabel(f"CHOOSE WHAT TO DOWNLOAD  ·  {host.upper()}")
        eyebrow.setObjectName("eyebrow")
        eyebrow.setFont(ui_font(12, caps=True))
        lay.addWidget(eyebrow)
        self.title = ElidedLabel(title)
        self.title.setFont(ui_font(33))
        lay.addWidget(self.title)
        self.sub = QLabel("Reading what's there…")
        self.sub.setObjectName("muted")
        lay.addWidget(self.sub)
        lay.addSpacing(4)

        tools = QHBoxLayout()
        tools.setSpacing(6)
        self.all_btn = caps_button("All", "ghost")
        self.all_btn.setToolTip("Tick everything shown")
        self.all_btn.clicked.connect(lambda: self.set_all(True))
        tools.addWidget(self.all_btn)
        self.none_btn = caps_button("None", "ghost")
        self.none_btn.setToolTip("Untick everything shown")
        self.none_btn.clicked.connect(lambda: self.set_all(False))
        tools.addWidget(self.none_btn)
        # one box per kind of file (videos, GIFs, pictures…) — shown once
        # there's more than one kind to choose between
        self.filter_line = hairline(vertical=True)
        self.filter_line.hide()
        self.type_box = QHBoxLayout()
        self.type_box.setContentsMargins(10, 0, 0, 0)
        self.type_box.setSpacing(18)
        self.type_checks: dict[str, QCheckBox] = {}
        self.kind_by_id: dict[str, str] = {}
        tools.addSpacing(6)
        tools.addWidget(self.filter_line)
        tools.addLayout(self.type_box)
        tools.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by name")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(230)
        self.search.textChanged.connect(lambda _t: self.apply_filter())
        tools.addWidget(self.search)
        lay.addLayout(tools)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["", "NAME", "TYPE", "SIZE", "LENGTH"])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setIconSize(QSize(64, 36))
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.verticalHeader().setDefaultSectionSize(46)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Fixed)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        for c, w in ((0, 44), (2, 96), (3, 104), (4, 84)):
            if c:
                h.setSectionResizeMode(c, QHeaderView.Fixed)
            self.table.setColumnWidth(c, w)
        h.setHighlightSections(False)
        for c, align in ((1, Qt.AlignLeft), (3, Qt.AlignRight), (4, Qt.AlignRight)):
            self.table.horizontalHeaderItem(c).setTextAlignment(align | Qt.AlignVCenter)
        h.setSortIndicator(0, Qt.AscendingOrder)      # the album's own order
        h.sortIndicatorChanged.connect(self._sorted)
        self.table.setSortingEnabled(True)
        self.table.itemChanged.connect(self._changed)
        self.table.cellClicked.connect(self._clicked)
        lay.addWidget(self.table, 1)
        under = QHBoxLayout()
        hint = QLabel("Click a row to tick it · Shift / Ctrl-click and Space for several · "
                      "click a heading to sort")
        hint.setObjectName("faint")
        under.addWidget(hint, 1)
        self.never = QCheckBox("Don't ask again — always download everything")
        self.never.setToolTip("You can turn the picker back on in Settings → Downloads")
        under.addWidget(self.never)
        lay.addLayout(under)
        lay.addSpacing(6)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.count = QLabel("")
        self.count.setFont(ui_font(15))
        foot.addWidget(self.count)
        foot.addStretch(1)
        cancel = caps_button("Cancel", "ghost")
        cancel.clicked.connect(self.reject)
        foot.addWidget(cancel)
        self.all_go = caps_button("Download all")
        self.all_go.clicked.connect(lambda: self.finish(None))
        foot.addWidget(self.all_go)
        self.go = caps_button("Download picked", "primary")
        self.go.setDefault(True)
        self.go.clicked.connect(lambda: self.finish(self.picked_ids()))
        foot.addWidget(self.go)
        lay.addLayout(foot)

        from PySide6.QtGui import QKeySequence, QShortcut
        QShortcut(QKeySequence(Qt.Key_Space), self.table,
                  activated=lambda: self.toggle_rows(sorted({i.row() for i in
                                                             self.table.selectedIndexes()})))
        self.thumb_rows: dict[str, list[QTableWidgetItem]] = {}
        self.name_cells: dict[str, QTableWidgetItem] = {}
        main.art_loader.loaded.connect(self.on_art)
        # sub-albums: their own pages say what they are
        self.meta = PageMeta()
        self.meta.found.connect(self.on_meta)
        main._listers.append(self.meta)
        self.meta.finished.connect(
            lambda m=self.meta: main._listers.remove(m) if m in main._listers else None)
        self.meta_asked = 0
        self.meta.start()
        self.refresh()

    # ---------------------------------------------------------------- filling
    def add_items(self, batch: list) -> None:
        self._bulk = True
        self.table.setSortingEnabled(False)
        for it in batch:
            self.items.append(it)
            r = self.table.rowCount()
            self.table.insertRow(r)
            tick = _SortItem()
            # the box is drawn from its state; clicks on the row flip it
            tick.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.kind_by_id[it["id"]] = it["kind"]
            tick.setCheckState(Qt.Checked if self.kind_on(it["kind"]) else Qt.Unchecked)
            tick.setData(Qt.UserRole, it["n"])
            tick.setData(Qt.UserRole + 1, it["id"])
            self.table.setItem(r, 0, tick)
            name = _SortItem(it["title"])
            name.setToolTip(it["title"])
            name.setData(Qt.UserRole, it["n"])
            self.table.setItem(r, 1, name)
            kind = QTableWidgetItem(KIND_LABEL.get(it["kind"], "File").upper())
            kind.setFont(ui_font(11, caps=True))
            kind.setForeground(QColor(THEME["muted"]))
            self.table.setItem(r, 2, kind)
            size = _SortItem(human(it["size"]) if it["size"] else "—")
            size.setData(Qt.UserRole, it["size"] or 0)
            size.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(r, 3, size)
            dur = _SortItem(human_time(it["duration"]) if it["duration"] else "—")
            dur.setData(Qt.UserRole, it["duration"] or 0)
            dur.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(r, 4, dur)
            name.setIcon(self.placeholder(it["kind"]))
            self.name_cells[it["id"]] = name
            if it["kind"] == "album" and not it["thumb"] and it.get("url", "").startswith("http") \
                    and self.meta_asked < 200:
                self.meta_asked += 1
                self.meta.want(it["id"], it["url"])
            if it["thumb"] and len(self.thumb_rows) < 400:
                self.thumb_rows.setdefault(it["thumb"], []).append(name)
                self.main.art_loader.want(it["thumb"])
        self.table.setSortingEnabled(True)
        self._bulk = False
        self.apply_filter()
        self.refresh()

    def done_reading(self, ok: bool, problem: str) -> None:
        self.reading = False
        if not ok and problem:
            self.sub.setText(f"Stopped reading: {problem}")
        self.refresh()

    _PLACEHOLDERS: dict = {}

    def placeholder(self, kind: str) -> QIcon:
        if kind not in self._PLACEHOLDERS:
            dpr = self.devicePixelRatioF() or 1.0
            pm = placeholder_thumb(64, 36, dpr) if kind in ("video", "album") else None
            if pm is None:
                pm = QPixmap(int(64 * dpr), int(36 * dpr))
                pm.setDevicePixelRatio(dpr)
                pm.fill(Qt.transparent)
                p = QPainter(pm)
                p.setRenderHint(QPainter.Antialiasing)
                path = QPainterPath()
                path.addRoundedRect(QRectF(0, 0, 64, 36), 5, 5)
                p.fillPath(path, QColor("#1C1F22"))
                p.setPen(QColor(THEME["muted"]))
                p.setFont(ui_font(10, caps=True))
                p.drawText(QRectF(0, 0, 64, 36), Qt.AlignCenter,
                           {"picture": "IMG", "gif": "GIF", "audio": "AUDIO"}.get(kind, "FILE"))
                p.end()
            self._PLACEHOLDERS[kind] = QIcon(pm)
        return self._PLACEHOLDERS[kind]

    def on_meta(self, key: str, title: str, pic: str) -> None:
        cell = self.name_cells.get(key)
        it = next((i for i in self.items if i["id"] == key), None)
        if cell is None or it is None:
            return
        if title and title != it["title"]:
            # keep the short id too: it's what the folder is called
            short = it["title"]
            it["title"] = f"{title}  ·  {short}" if short and short not in title else title
            try:
                cell.setText(it["title"])
                cell.setToolTip(it["title"])
            except RuntimeError:
                return
        if pic and not it["thumb"]:
            it["thumb"] = pic
            self.thumb_rows.setdefault(pic, []).append(cell)
            self.main.art_loader.want(pic)

    def done(self, r) -> None:
        self.meta.stop()
        super().done(r)

    def on_art(self, url: str, img) -> None:
        cells = self.thumb_rows.get(url)
        if not cells or img is None or img.isNull():
            return
        icon = QIcon(rounded_pixmap(img, 64, 36, 5, self.devicePixelRatioF() or 1.0))
        for cell in cells:
            try:
                cell.setIcon(icon)
            except RuntimeError:          # the table is gone
                pass

    # ---------------------------------------------------------------- picking
    def _rows(self, visible_only: bool = False):
        for r in range(self.table.rowCount()):
            if visible_only and self.table.isRowHidden(r):
                continue
            yield r, self.table.item(r, 0)

    def _clicked(self, row: int, _col: int) -> None:
        # Shift / Ctrl clicks select (for Space); a plain click flips the row
        mods = QGuiApplication.keyboardModifiers()
        if not mods & (Qt.ShiftModifier | Qt.ControlModifier):
            self.toggle_rows([row])

    def toggle_rows(self, rows) -> None:
        cells = [self.table.item(r, 0) for r in rows if self.table.item(r, 0)]
        if not cells:
            return
        # several at once: tick them all unless they're all ticked already
        target = Qt.Unchecked if all(c.checkState() == Qt.Checked for c in cells) else Qt.Checked
        self._bulk = True
        for c in cells:
            c.setCheckState(target)
        self._bulk = False
        self.refresh()

    def set_all(self, on: bool) -> None:
        self._bulk = True
        for _r, cell in self._rows(visible_only=True):
            cell.setCheckState(Qt.Checked if on else Qt.Unchecked)
        self._bulk = False
        self.refresh()

    def _changed(self, item) -> None:
        if not self._bulk and item.column() == 0:
            self.refresh()

    HEADINGS = ["", "NAME", "TYPE", "SIZE", "LENGTH"]

    def _sorted(self, col: int, order) -> None:
        # the heading says how it's sorted (Qt's own arrow is hidden)
        arrow = "  ↑" if order == Qt.AscendingOrder else "  ↓"
        for c, label in enumerate(self.HEADINGS):
            item = self.table.horizontalHeaderItem(c)
            if item is not None:
                item.setText(label + (arrow if c == col and c else ""))

    def kind_on(self, kind: str) -> bool:
        cb = self.type_checks.get(kind)
        return cb is None or cb.isChecked()

    def _update_filter(self, kinds: dict) -> None:
        """One box per kind of file this link has — "Videos 12", "GIFs 3",
        "Pictures 40". Untick one and those files are left out (unticked,
        and out of the list); tick it again and they're all back in."""
        for k in KIND_ORDER:
            n = kinds.get(k, 0)
            if n and k not in self.type_checks:
                cb = QCheckBox()
                cb.setChecked(True)
                cb.setCursor(Qt.PointingHandCursor)
                cb.setToolTip(f"Untick to leave out every {KIND_LABEL[k].lower()} — tick "
                              "again to put them all back")
                cb.toggled.connect(lambda on, kind=k: self.set_kind(kind, on))
                at = sum(1 for kk in KIND_ORDER[:KIND_ORDER.index(k)] if kk in self.type_checks)
                self.type_checks[k] = cb
                self.type_box.insertWidget(at, cb)
            if k in self.type_checks:
                self.type_checks[k].setText(f"{KIND_PLURAL[k]}  {n}")
        several = len(self.type_checks) > 1
        self.filter_line.setVisible(several)
        for cb in self.type_checks.values():
            cb.setVisible(several)

    def set_kind(self, kind: str, on: bool) -> None:
        self._bulk = True
        for _r, cell in self._rows():
            if self.kind_by_id.get(cell.data(Qt.UserRole + 1)) == kind:
                cell.setCheckState(Qt.Checked if on else Qt.Unchecked)
        self._bulk = False
        self.apply_filter()
        self.refresh()

    def apply_filter(self) -> None:
        text = self.search.text().strip().lower()
        by_id = {it["id"]: it for it in self.items}
        for r, cell in self._rows():
            it = by_id.get(cell.data(Qt.UserRole + 1), {})
            show = self.kind_on(it.get("kind", "")) and \
                (not text or text in it.get("title", "").lower())
            self.table.setRowHidden(r, not show)

    def picked_ids(self) -> set:
        return {cell.data(Qt.UserRole + 1) for _r, cell in self._rows()
                if cell.checkState() == Qt.Checked}

    def refresh(self) -> None:
        by_id = {it["id"]: it for it in self.items}
        picked = self.picked_ids()
        total = len(self.items)

        def size_of(ids):
            known = [by_id[i]["size"] for i in ids if by_id.get(i, {}).get("size")]
            if not known:
                return ""
            more = "+" if len(known) < len(ids) else ""
            return f" · {human(sum(known))}{more}"

        kinds: dict[str, int] = {}
        for it in self.items:
            kinds[it["kind"]] = kinds.get(it["kind"], 0) + 1
        self._update_filter(kinds)
        # a column nobody has a value for is just a row of dashes
        self.table.setColumnHidden(2, len(kinds) < 2)
        self.table.setColumnHidden(3, not any(it["size"] for it in self.items))
        self.table.setColumnHidden(4, not any(it["duration"] for it in self.items))
        what = ", ".join(f"{n} {KIND_LABEL[k].lower()}{'s' if n != 1 else ''}"
                         for k, n in sorted(kinds.items(), key=lambda kv: -kv[1]))
        if self.reading:
            self.sub.setText(f"Reading what's there… {total} so far" + (f" ({what})" if what else ""))
        elif not self.sub.text().startswith("Stopped"):
            self.sub.setText(f"{total} item{'s' if total != 1 else ''}"
                             + size_of({it['id'] for it in self.items})
                             + (f"  —  {what}" if what else ""))
        self.count.setText(f"{len(picked)} of {total} picked{size_of(picked)}")
        self.go.setText(f"DOWNLOAD {len(picked)} PICKED" if picked else "PICK SOMETHING")
        self.go.setEnabled(bool(picked))

    def finish(self, ids) -> None:
        if self.never.isChecked():
            self.main.cfg["pick_files"] = False
            save_config(self.main.cfg)
            cb = getattr(self.main.settings_page, "pick_cb", None)
            if cb is not None:
                cb.setChecked(False)
        if ids is not None and not self.reading and ids == {it["id"] for it in self.items}:
            ids = None                    # all of them: the whole album
        self.chosen.emit(ids)
        self.accept()

    def keyPressEvent(self, e):
        # Enter downloads what's picked; Space flips rows (above)
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.go.isEnabled():
            self.finish(self.picked_ids())
            return
        super().keyPressEvent(e)

# --------------------------------------------------------------------------
# settings page
# --------------------------------------------------------------------------

class SettingsPage(QWidget):
    """Everything that isn't downloading, as a grid of cards: how files come
    down, where from and as whom, the extension, the window, and updates."""

    def __init__(self, parent: "Main") -> None:
        super().__init__()
        from PySide6.QtWidgets import QGridLayout
        self.setObjectName("page")
        self.main = parent
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        inner.setObjectName("clear")
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 4, 8, 12)
        il.setSpacing(16)
        title = QLabel("Settings")
        title.setFont(ui_font(44, bold=True))
        il.addWidget(title)
        grid = QGridLayout()
        grid.setSpacing(16)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        il.addLayout(grid)
        il.addStretch(1)
        scroll.setWidget(inner)
        outer.addWidget(scroll)

        placed = [0]

        def card(heading: str, hint: str, row: int, col: int, span: int = 1) -> QVBoxLayout:
            # one column: the window is a phone-like column now
            c = Card(28)
            lay = QVBoxLayout(c)
            lay.setContentsMargins(26, 22, 26, 24)
            lay.setSpacing(12)
            h = QLabel(heading)
            h.setFont(ui_font(26, bold=True))
            lay.addWidget(h)
            if hint:
                d = QLabel(hint)
                d.setObjectName("muted")
                d.setWordWrap(True)
                lay.addWidget(d)
            lay.addSpacing(4)
            grid.addWidget(c, placed[0], 0, 1, 2, Qt.AlignTop)
            placed[0] += 1
            return lay

        def line(lay: QVBoxLayout, label: str, widget: QWidget) -> None:
            row = QHBoxLayout()
            row.addWidget(QLabel(label))
            row.addStretch(1)
            row.addWidget(widget)
            lay.addLayout(row)

        def buttons(lay: QVBoxLayout, *btns: QPushButton) -> None:
            row = QHBoxLayout()
            row.setSpacing(8)
            for b in btns:
                b.setCursor(Qt.PointingHandCursor)
                row.addWidget(b)
            row.addStretch(1)
            lay.addLayout(row)

        # ---- downloads -----------------------------------------------------
        lay = card("Downloads", "How many files come down at once, what happens to "
                                "half-finished ones, and picking from albums.", 0, 0)
        self.par = QComboBox()
        self.par.addItems(["1", "2", "3", "4"])
        self.par.setCurrentText(str(self.main.cfg.get("parallel", 2)))
        self.par.setFixedWidth(80)
        self.par.setToolTip(
            "More at once helps when a host caps each file rather than your "
            "line.\nUseful for posts and playlists with several files."
        )
        self.par.currentTextChanged.connect(lambda v: self.main.set_parallel(int(v)))
        line(lay, "Files at once", self.par)
        self.clean_cb = QCheckBox("Delete unfinished files when you press Stop")
        self.clean_cb.setToolTip(
            "On: stopping removes that download's .part / .aria2 files.\n"
            "Off: they stay, and starting the same link again resumes from there."
        )
        self.clean_cb.setChecked(bool(self.main.cfg.get("clean_on_stop", True)))
        self.clean_cb.toggled.connect(self.toggle_clean)
        lay.addWidget(self.clean_cb)
        self.pick_cb = QCheckBox("Let me pick the files when a link holds several")
        self.pick_cb.setToolTip(
            "On: an album or playlist opens a list of what's in it — sizes, lengths,\n"
            "pictures — so you can untick what you don't want. Everything starts ticked.\n"
            "Off: the whole thing downloads straight away."
        )
        self.pick_cb.setChecked(bool(self.main.cfg.get("pick_files", True)))
        self.pick_cb.toggled.connect(self.toggle_pick)
        lay.addWidget(self.pick_cb)
        self.sweep_btn = QPushButton("Clean up leftover unfinished files…")
        self.sweep_btn.clicked.connect(self.sweep)
        buttons(lay, self.sweep_btn)

        # ---- sources & logins ------------------------------------------------
        lay = card("Sources & logins", "Leave cookies on None. The extension brings your "
                                       "login along by itself; reading a browser's files only "
                                       "still works for Firefox on Windows.", 0, 1)
        self.main.cookies.setFixedWidth(130)
        line(lay, "Cookies from", self.main.cookies)
        self.ytc = QComboBox()
        self.ytc.addItems(YT_CLIENTS)
        self.ytc.setCurrentText(str(self.main.cfg.get("yt_client", "Auto")))
        self.ytc.setFixedWidth(150)
        self.ytc.currentTextChanged.connect(self.set_client)
        line(lay, "YouTube source", self.ytc)
        self.speed_btn = QPushButton("Find the fastest YouTube source…")
        self.speed_btn.clicked.connect(self.open_speedtest)
        buttons(lay, self.speed_btn)

        # ---- extension -------------------------------------------------------
        lay = card("Browser extension", "Send pages, streams and your login from the browser. "
                                        "Local only — nothing is exposed to the internet.", 1, 0)
        self.status = QLabel()
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.pair_btn = QPushButton("Pair with extension")
        self.pair_btn.setObjectName("primary")
        buttons(lay, self.pair_btn)
        self.pair_btn.clicked.connect(self.start_pairing)
        how = QLabel(
            "First time: open <b>chrome://extensions</b> → turn on <b>Developer mode</b> → "
            "<b>Load unpacked</b> → pick the <b>extension</b> folder that came with YTGrab. "
            "Then click <b>Pair</b> and press <b>Connect</b> in the extension within 90 "
            "seconds. You only do this once."
        )
        how.setWordWrap(True)
        how.setObjectName("muted")
        lay.addWidget(how)

        # ---- window & look ---------------------------------------------------
        lay = card("Window", "", 1, 1)
        self.motion_cb = QCheckBox("Animations (fades and sliding highlights)")
        self.motion_cb.setChecked(MOTION["on"])
        self.motion_cb.toggled.connect(self.main.set_motion)
        lay.addWidget(self.motion_cb)
        self.tray_cb = QCheckBox("Close button hides to the tray (keeps the extension working)")
        self.tray_cb.setChecked(bool(self.main.cfg.get("tray", True)))
        self.tray_cb.toggled.connect(self.toggle_tray)
        lay.addWidget(self.tray_cb)
        self.auto_cb = QCheckBox("Start when you log in (in the menu bar)" if sys.platform == "darwin"
                                 else "Start with Windows (in the tray)")
        self.auto_cb.setChecked(bool(self.main.cfg.get("autostart", False)))
        self.auto_cb.setEnabled(os.name == "nt" or sys.platform == "darwin")
        self.auto_cb.toggled.connect(self.toggle_autostart)
        lay.addWidget(self.auto_cb)

        # ---- updates ---------------------------------------------------------
        lay = card("Updates", "Sites change all the time; yt-dlp and gallery-dl catch up "
                              "within days, and an old copy is the usual reason a download "
                              "breaks. YTGrab looks twice a day and installs new versions "
                              "the next time it starts — straight away if it's sitting "
                              "in the tray with nothing to do.", 2, 0, 2)
        self.versions = QLabel()
        self.versions.setObjectName("muted")
        self.versions.setWordWrap(True)
        lay.addWidget(self.versions)
        self.upd_cb = QCheckBox("Keep the download engine up to date automatically")
        self.upd_cb.setChecked(bool(self.main.cfg.get("auto_update", True)))
        self.upd_cb.toggled.connect(self.toggle_updates)
        lay.addWidget(self.upd_cb)
        self.check_btn = QPushButton("Check for updates now")
        self.check_btn.clicked.connect(lambda: self.main.check_updates(manual=True))
        self.update_btn = QPushButton("Update && restart")
        self.update_btn.setObjectName("primary")
        self.update_btn.clicked.connect(self.main.update_now)
        self.update_btn.hide()
        buttons(lay, self.check_btn, self.update_btn)
        self.upd_status = QLabel("")
        self.upd_status.setObjectName("muted")
        self.upd_status.setWordWrap(True)
        lay.addWidget(self.upd_status)
        self.show_versions()
        lay.addSpacing(8)
        ah = QLabel("YTGrab itself")
        ah.setFont(ui_font(18, bold=True))
        lay.addWidget(ah)
        ad = QLabel("New features come from GitHub. YTGrab looks every half hour and asks "
                    "before it updates.")
        ad.setObjectName("muted")
        ad.setWordWrap(True)
        lay.addWidget(ad)
        self.app_check_btn = QPushButton("Check for a new YTGrab")
        self.app_check_btn.clicked.connect(lambda: self.main.check_app_update(manual=True))
        self.app_update_btn = QPushButton("Update && restart")
        self.app_update_btn.setObjectName("primary")
        self.app_update_btn.clicked.connect(lambda: self.main.offer_app_update())
        self.app_update_btn.hide()
        buttons(lay, self.app_check_btn, self.app_update_btn)
        self.app_status = QLabel("")
        self.app_status.setObjectName("muted")
        self.app_status.setWordWrap(True)
        lay.addWidget(self.app_status)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(500)
        self.refresh()


    def refresh(self) -> None:
        api = getattr(self.main, "api", None)
        port = api.port if api else 0
        if not port:
            self.status.setText("Starting the local service…" if api else "")
            self.pair_btn.setEnabled(False)
            return
        left = api.pairing_left()
        if left:
            self.pair_btn.setText(f"Waiting for the extension…  {left}s")
            self.pair_btn.setEnabled(False)
        else:
            self.pair_btn.setText("Pair with extension")
            self.pair_btn.setEnabled(True)
        self.status.setText(f"Listening on 127.0.0.1:{port}.")

    def start_pairing(self) -> None:
        self.main.api.open_pairing(90)
        self.refresh()

    def set_client(self, name: str) -> None:
        self.main.cfg["yt_client"] = name
        save_config(self.main.cfg)

    def open_speedtest(self) -> None:
        if getattr(self, "st_dialog", None) is None:
            self.st_dialog = SpeedTestDialog(self, self.main)
        # start from whatever link is to hand
        url = self.main.url.text().strip()
        if not url:
            for jid in sorted(self.main.job_state, reverse=True):
                cand = self.main.job_state[jid].get("url", "")
                if "youtu" in cand:
                    url = cand
                    break
        if "youtu" in url and not self.st_dialog.url.text().strip():
            self.st_dialog.url.setText(url)
        self.st_dialog.show()
        self.st_dialog.raise_()
        self.st_dialog.activateWindow()

    def toggle_clean(self, on: bool) -> None:
        self.main.cfg["clean_on_stop"] = on
        save_config(self.main.cfg)

    def toggle_pick(self, on: bool) -> None:
        self.main.cfg["pick_files"] = on
        save_config(self.main.cfg)

    def sweep(self) -> None:
        if self.main.running_jobs():
            QMessageBox.information(
                self, APP_NAME,
                "Something is still downloading — stop it first so I don't "
                "delete a file that's in use.")
            return
        folder = self.main.cfg["download_dir"]
        files = stale_partials(folder)
        if not files:
            QMessageBox.information(self, APP_NAME, "No leftover .part files in that folder.")
            return
        size = 0
        for f in files:
            try:
                size += f.stat().st_size
            except Exception:
                pass
        names = "\n".join("• " + f.name[:70] for f in files[:8])
        more = f"\n…and {len(files) - 8} more" if len(files) > 8 else ""
        if QMessageBox.question(
                self, APP_NAME,
                f"Delete {len(files)} unfinished file(s), {human(size)} in total, "
                f"from your download folder?\n\n{names}{more}",
                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        gone = remove_files(files)
        self.main.footer.setText(f"Removed {gone} leftover file(s).")
        QMessageBox.information(self, APP_NAME, f"Removed {gone} file(s).")

    def show_versions(self) -> None:
        self.versions.setText(
            f"YTGrab {APP_VERSION}  ·  yt-dlp {package_version('yt-dlp') or 'missing'}"
            f"  ·  gallery-dl {package_version('gallery-dl') or 'not installed yet'}")
        err = self.main.cfg.get("update_error")
        if err and not self.upd_status.text():
            self.upd_status.setText(f"The last update didn't go through: {err}")

    def show_update_state(self, text: str, can_update: bool) -> None:
        self.upd_status.setText(text)
        self.update_btn.setVisible(can_update)
        self.check_btn.setEnabled(True)

    def toggle_updates(self, on: bool) -> None:
        self.main.cfg["auto_update"] = on
        if not on:
            self.main.cfg["update_pending"] = False
        save_config(self.main.cfg)

    def toggle_tray(self, on: bool) -> None:
        self.main.cfg["tray"] = on
        save_config(self.main.cfg)

    def toggle_autostart(self, on: bool) -> None:
        ok = set_autostart(on)
        self.main.cfg["autostart"] = on and ok
        save_config(self.main.cfg)
        if on and not ok:
            self.auto_cb.setChecked(False)
            QMessageBox.warning(self, APP_NAME, "Couldn't create the startup shortcut.")


SettingsDialog = SettingsPage          # older name, kept for anything still using it


# --------------------------------------------------------------------------
# main window
# --------------------------------------------------------------------------

def caps_button(text: str, kind: str = "") -> QPushButton:
    """The design's button: square, outlined, an uppercase label with a
    little air in it. 'ghost' drops the outline, 'primary' is just bigger —
    there is no filled call to action."""
    b = QPushButton(text.upper())
    if kind:
        b.setObjectName(kind)
    b.setFont(ui_font(14 if kind == "primary" else 13, caps=True))
    b.setCursor(Qt.PointingHandCursor)
    return b


# what you want (video or audio), then how — the stored format keys stay the
# same, so settings, the extension and old configs keep working
FORMAT_GROUPS = {
    "video": [("Best quality", "Video · Best quality (MP4)"), ("4K · 2160p", "Video · 2160p 4K"),
              ("1440p", "Video · 1440p"), ("1080p", "Video · 1080p"), ("720p", "Video · 720p"),
              ("480p", "Video · 480p")],
    "audio": [("MP3 · 320 kbps", "Audio · MP3 320 kbps"), ("MP3 · 192 kbps", "Audio · MP3 192 kbps"),
              ("M4A · no re-encode", "Audio · M4A (best, no re-encode)"),
              ("Opus · smallest", "Audio · Opus (smallest)"), ("WAV · lossless", "Audio · WAV (lossless)"),
              ("FLAC · lossless", "Audio · FLAC (lossless)")],
}




# ==========================================================================
# The Opal look: a dark stone cave, a glowing gem, mint light, glass cards
# and a floating pill tab bar. Everything here is drawn in code.
# ==========================================================================
MINT, MINT_DEEP, TEAL, AMBER = "#C9F5DD", "#8AE4C1", "#5CC8AE", "#F5B356"
CAVE = "#050605"

# gem colours: the opal's fire is these, drifting under a milky skin
GEM_FIRES = {
    "opal": ("#6CF7E1", "#3FA8FF", "#9BFF6A", "#FFE36A", "#FF7AD9", "#B9F3FF"),
    "emerald": ("#3BFFA0", "#0FA86A", "#B6FFCF", "#2BD3A0", "#E3FFF1", "#00805A"),
    "sapphire": ("#3B7BFF", "#1A3FD6", "#7FC4FF", "#B3DBFF", "#5A5CFF", "#E0F2FF"),
    "amethyst": ("#B46BFF", "#7A33FF", "#E2B8FF", "#FF7AE6", "#5A2BD6", "#F3E6FF"),
    "fire": ("#FF7A2B", "#FFB13B", "#FF3B6B", "#FFE36A", "#FF5A2B", "#FFF0C2"),
    "night": ("#2B3BFF", "#7A2BFF", "#18D6FF", "#2BFFB0", "#0A0F3A", "#A6B8FF"),
    "citrine": ("#FFD23B", "#FF9F1A", "#FFF27A", "#FFB86B", "#E6FF6A", "#FFF8D6"),
    "rose": ("#FF8AC2", "#FF4F9B", "#FFD1E6", "#FFB08A", "#E06BFF", "#FFF0F6"),
}


def _seeded(seed: str):
    import random as _r
    return _r.Random(sum((i + 1) * ord(c) for i, c in enumerate(seed)))


def gem_path(rect: QRectF, seed: str = "opal") -> QPainterPath:
    """A tumbled-stone outline: a rounded, slightly lopsided pebble."""
    import math
    rnd = _seeded(seed)
    cx, cy = rect.center().x(), rect.center().y()
    rx, ry = rect.width() / 2, rect.height() / 2
    n = 9
    pts = []
    for i in range(n):
        a = -math.pi / 2 + i * 2 * math.pi / n + rnd.uniform(-0.12, 0.12)
        k = rnd.uniform(0.86, 1.0)
        pts.append(QPointF(cx + math.cos(a) * rx * k, cy + math.sin(a) * ry * k))
    path = QPainterPath()
    mids = [QPointF((pts[i].x() + pts[(i + 1) % n].x()) / 2,
                    (pts[i].y() + pts[(i + 1) % n].y()) / 2) for i in range(n)]
    path.moveTo(mids[-1])
    for i in range(n):
        path.quadTo(pts[i], mids[i])
    path.closeSubpath()
    return path


def paint_gem(p: QPainter, rect: QRectF, palette: str = "opal", t: float = 0.0,
              locked: bool = False, glow: float = 1.0, seed: str | None = None) -> None:
    """An opal: a milky, glassy pebble with drifting coloured fire, a bright
    rim and a soft glow around it. `t` (seconds) moves the fire."""
    import math
    seed = seed or palette
    fires = GEM_FIRES.get(palette, GEM_FIRES["opal"])
    path = gem_path(rect, seed)
    rnd = _seeded(seed + "fire")
    w, h = rect.width(), rect.height()
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    if glow > 0 and not locked:
        from PySide6.QtGui import QRadialGradient
        halo = QRadialGradient(rect.center(), max(w, h) * 0.62)
        c = QColor(fires[0])
        c.setAlpha(int(70 * glow))
        halo.setColorAt(0.0, c)
        c2 = QColor(fires[0])
        c2.setAlpha(0)
        halo.setColorAt(1.0, c2)
        p.setPen(Qt.NoPen)
        p.setBrush(halo)
        p.drawEllipse(rect.center(), max(w, h) * 0.62, max(w, h) * 0.62)
    p.setClipPath(path)
    if locked:
        from PySide6.QtGui import QRadialGradient
        g = QRadialGradient(rect.center() - QPointF(w * .15, h * .2), max(w, h) * .8)
        g.setColorAt(0, QColor("#4A4F4D"))
        g.setColorAt(1, QColor("#161918"))
        p.fillRect(rect, g)
    else:
        from PySide6.QtGui import QRadialGradient
        base = QRadialGradient(rect.center() - QPointF(w * .1, h * .15), max(w, h) * .75)
        base.setColorAt(0, QColor(fires[0]).darker(115))
        base.setColorAt(0.6, QColor(fires[1]).darker(190))
        base.setColorAt(1, QColor(fires[1]).darker(320))
        p.fillRect(rect, base)
        # the fire: soft colour patches drifting slowly
        p.setCompositionMode(QPainter.CompositionMode_Screen)
        for i in range(18):
            col = QColor(fires[i % 5])
            ph = rnd.uniform(0, 6.28)
            sp = rnd.uniform(0.15, 0.45)
            px = rect.left() + w * (0.5 + 0.38 * math.cos(ph + t * sp))
            py = rect.top() + h * (0.5 + 0.38 * math.sin(ph * 1.3 + t * sp * 0.8))
            r = max(w, h) * rnd.uniform(0.10, 0.26)
            g = QRadialGradient(QPointF(px, py), r)
            col.setAlpha(215)
            g.setColorAt(0, col)
            col2 = QColor(col)
            col2.setAlpha(0)
            g.setColorAt(1, col2)
            p.fillRect(rect, g)
        for i in range(26):
            col = QColor(fires[(i * 3) % 5])
            ph = rnd.uniform(0, 6.28)
            sp = rnd.uniform(0.1, 0.35)
            px = rect.left() + w * (0.5 + 0.42 * math.cos(ph + t * sp))
            py = rect.top() + h * (0.5 + 0.42 * math.sin(ph * 1.7 + t * sp * 0.7))
            r = max(w, h) * rnd.uniform(0.035, 0.085)
            g = QRadialGradient(QPointF(px, py), r)
            col.setAlpha(255)
            g.setColorAt(0, col)
            g.setColorAt(0.55, col)
            col2 = QColor(col)
            col2.setAlpha(0)
            g.setColorAt(1, col2)
            p.fillRect(rect, g)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        # milky skin
        skin = QColor("#FFFFFF")
        skin.setAlpha(22)
        p.fillRect(rect, skin)
    # shading: darker toward the bottom right
    sh = QLinearGradient(rect.topLeft(), rect.bottomRight())
    sh.setColorAt(0.0, QColor(255, 255, 255, 40))
    sh.setColorAt(0.55, QColor(0, 0, 0, 0))
    sh.setColorAt(1.0, QColor(0, 0, 0, 120))
    p.fillRect(rect, sh)
    # specular highlights
    from PySide6.QtGui import QRadialGradient
    for (fx, fy, fr, a) in ((0.32, 0.26, 0.20, 190), (0.62, 0.18, 0.08, 150),
                            (0.70, 0.72, 0.10, 60)):
        g = QRadialGradient(QPointF(rect.left() + w * fx, rect.top() + h * fy), max(w, h) * fr)
        g.setColorAt(0, QColor(255, 255, 255, a if not locked else a // 3))
        g.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillRect(rect, g)
    p.setClipping(False)
    # the rim
    rim = QLinearGradient(rect.topLeft(), rect.bottomRight())
    rim.setColorAt(0, QColor(255, 255, 255, 170 if not locked else 60))
    rim.setColorAt(1, QColor(255, 255, 255, 20))
    p.setPen(QPen(rim, max(1.0, w / 120)))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.restore()


def paint_pedestal(p: QPainter, cx: float, top: float, width: float) -> None:
    """The black stand the gem rests on."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    body = QRectF(cx - width / 2, top, width, width * 0.16)
    g = QLinearGradient(body.topLeft(), body.bottomLeft())
    g.setColorAt(0, QColor("#2A2E2C"))
    g.setColorAt(1, QColor("#0B0D0C"))
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawRoundedRect(body, width * 0.08, width * 0.08)
    p.setBrush(QColor("#3A403D"))
    p.drawEllipse(QRectF(cx - width / 2, top - width * 0.05, width, width * 0.12))
    p.restore()


_STONE: dict = {}


def stone_texture(w: int = 0, h: int = 0) -> QImage:
    """Rough rock: coarse lumps plus finer grain, from random noise. Made once
    at a fixed size and stretched to fit — it's texture, not detail."""
    if "tex" in _STONE:
        return _STONE["tex"]
    import random as _r
    rnd = _r.Random(11)
    W = H = 720
    out = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
    out.fill(QColor("#1A1D1C"))
    p = QPainter(out)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    for cells, alpha in ((24, 190), (90, 150), (180, 80)):
        small = QImage(cells, cells, QImage.Format_ARGB32_Premultiplied)
        for y in range(cells):
            for x in range(cells):
                v = rnd.randint(0, 255)
                small.setPixelColor(x, y, QColor(v, v, v))
        p.setOpacity(alpha / 255)
        p.setCompositionMode(QPainter.CompositionMode_Overlay)
        p.drawImage(QRectF(0, 0, W, H), small)
    p.end()
    _STONE["tex"] = out
    return out


class StoneBackdrop(QWidget):
    """The window background: a dark cave — rock walls on both sides, a
    mint light falling from above onto the middle, a few stars far away.
    Rendered once per size; repaints are a blit. (Keeps Backdrop's methods so
    the rest of the app needn't know which backdrop it has.)"""

    def __init__(self):
        super().__init__()
        self.layers: dict = {}
        self.quiet = False
        self.current = None

    def set_art(self, img) -> None:
        self.current = img                      # the gem stands in for art now

    def invalidate(self) -> None:
        self.layers.clear()
        self.update()

    def set_quiet(self, quiet: bool) -> None:
        if quiet != self.quiet:
            self.quiet = quiet
            self.update()

    def resizeEvent(self, event):
        self.layers.clear()
        super().resizeEvent(event)

    def layer(self) -> QPixmap:
        key = self.quiet
        if key in self.layers:
            return self.layers[key]
        import random as _r
        from PySide6.QtGui import QRadialGradient
        w, h = max(1, self.width()), max(1, self.height())
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(w * dpr), int(h * dpr))
        pm.setDevicePixelRatio(dpr)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(QRectF(0, 0, w, h), QColor(CAVE))
        cx = w / 2
        # light from above
        light = QRadialGradient(QPointF(cx, -h * 0.05), max(w, h) * (0.55 if not self.quiet else 0.45))
        light.setColorAt(0, QColor(140, 210, 180, 70 if not self.quiet else 35))
        light.setColorAt(0.5, QColor(60, 110, 90, 30 if not self.quiet else 14))
        light.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(0, 0, w, h), light)
        # stars in the opening
        rnd = _r.Random(3)
        for _ in range(int(w * h / 9000)):
            x, y = rnd.uniform(w * 0.25, w * 0.75), rnd.uniform(0, h * 0.35)
            a = rnd.randint(40, 160)
            p.fillRect(QRectF(x, y, 1.2, 1.2), QColor(255, 255, 255, a))
        # the rock walls, left and right
        tex = stone_texture(w, h)
        for side in (-1, 1):
            path = QPainterPath()
            edge = 0.0 if side < 0 else w
            inner = w * (0.24 if side < 0 else 0.76)
            path.moveTo(edge, 0)
            pts = 22
            for i in range(pts + 1):
                y = h * i / pts
                jag = rnd.uniform(-w * 0.03, w * 0.03)
                bulge = (1 - abs(i / pts - 0.45) * 1.4)
                x = inner + side * -1 * (w * 0.10 * bulge) + jag
                path.lineTo(x, y)
            path.lineTo(edge, h)
            path.closeSubpath()
            p.save()
            p.setClipPath(path)
            p.drawImage(QRectF(0, 0, w, h), tex)
            # rock lit from the opening: brighter toward the middle and top
            shade = QLinearGradient(edge, 0, inner, 0)
            shade.setColorAt(0, QColor(0, 0, 0, 225))
            shade.setColorAt(1, QColor(0, 0, 0, 120))
            p.fillRect(QRectF(0, 0, w, h), shade)
            tint = QLinearGradient(0, 0, 0, h * 0.7)
            tint.setColorAt(0, QColor(90, 140, 120, 34))
            tint.setColorAt(1, QColor(90, 140, 120, 0))
            p.fillRect(QRectF(0, 0, w, h), tint)
            p.restore()
        # the floor of the cave fades into black
        floor = QLinearGradient(0, h * 0.45, 0, h)
        floor.setColorAt(0, QColor(5, 6, 5, 0))
        floor.setColorAt(0.5, QColor(5, 6, 5, 200))
        floor.setColorAt(1, QColor(5, 6, 5, 255))
        p.fillRect(QRectF(0, 0, w, h), floor)
        if self.quiet:
            p.fillRect(QRectF(0, 0, w, h), QColor(5, 6, 5, 120))
        p.end()
        self.layers[key] = pm
        return pm

    def paintEvent(self, event):
        p = QPainter(self)
        p.drawPixmap(0, 0, self.layer())
        p.end()


class GemView(QWidget):
    """The hero: the gem on its stand. Idle it shimmers slowly; while
    downloading its glow breathes and a thin progress ring runs round it;
    when something's saved it flares once."""

    def __init__(self, size: int = 210):
        super().__init__()
        self.size_ = size
        self.setFixedHeight(int(size * 1.42))
        self.setMinimumWidth(int(size * 1.6))
        self.t = 0.0
        self.state = "idle"
        self.pct = 0
        self.flare = 0.0
        self.palette = "opal"
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(40)

    def _tick(self):
        if not self.isVisible():
            return
        speed = 1.0 if self.state != "running" else 2.2
        self.t += 0.04 * speed if MOTION["on"] else 0.0
        if self.flare > 0:
            self.flare = max(0.0, self.flare - 0.03)
        self.update()

    def set_state(self, state: str, pct: int = 0) -> None:
        if state == "done" and self.state != "done":
            self.flare = 1.0
        self.state, self.pct = state, pct

    def paintEvent(self, event):
        import math
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = self.size_
        cx = self.width() / 2
        gem = QRectF(cx - s * 0.40, s * 0.14, s * 0.80, s * 0.94)
        breathe = 0.8 + 0.2 * math.sin(self.t * 1.6) if self.state == "running" else 0.85
        glow = breathe + self.flare * 0.8
        paint_pedestal(p, cx, gem.bottom() - s * 0.10, s * 0.62)
        paint_gem(p, gem, self.palette, self.t, glow=glow)
        if self.state == "running":
            ring = gem.adjusted(-18, -14, 18, 14)
            pen = QPen(QColor(255, 255, 255, 30), 2)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(ring)
            pen = QPen(QColor(MINT), 2.4)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(ring, 90 * 16, int(-360 * 16 * max(0.01, self.pct / 100)))
        p.end()


def opal_icon(kind: str, color: str, size: int = 20) -> QPixmap:
    """Small line icons in the Opal manner: rounded, a little soft."""
    import math
    dpr = 2.0
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    c = QColor(color)
    s = float(size)
    pen = QPen(c, max(1.6, s / 11))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    if kind == "play":
        path = QPainterPath()
        path.moveTo(s * .30, s * .20)
        path.lineTo(s * .80, s * .50)
        path.lineTo(s * .30, s * .80)
        path.closeSubpath()
        p.setBrush(c)
        p.drawPath(path)
    elif kind == "image":
        p.drawRoundedRect(QRectF(s * .14, s * .20, s * .72, s * .60), s * .12, s * .12)
        p.drawPolyline([QPointF(s * .22, s * .70), QPointF(s * .42, s * .48),
                        QPointF(s * .58, s * .62), QPointF(s * .78, s * .42)])
        p.setBrush(c)
        p.drawEllipse(QPointF(s * .36, s * .36), s * .05, s * .05)
    elif kind == "gif":
        f = ui_font(int(s * .42), bold=True)
        p.setFont(f)
        p.drawRoundedRect(QRectF(s * .08, s * .24, s * .84, s * .52), s * .14, s * .14)
        p.drawText(QRectF(0, 0, s, s), Qt.AlignCenter, "GIF")
    elif kind == "disk":
        p.drawLine(QPointF(s * .5, s * .16), QPointF(s * .5, s * .62))
        p.drawPolyline([QPointF(s * .30, s * .44), QPointF(s * .5, s * .64), QPointF(s * .70, s * .44)])
        p.drawLine(QPointF(s * .20, s * .82), QPointF(s * .80, s * .82))
    elif kind == "flame":
        path = QPainterPath()
        path.moveTo(s * .5, s * .08)
        path.cubicTo(s * .78, s * .34, s * .86, s * .56, s * .74, s * .76)
        path.cubicTo(s * .64, s * .92, s * .36, s * .92, s * .26, s * .76)
        path.cubicTo(s * .14, s * .56, s * .30, s * .40, s * .38, s * .30)
        path.cubicTo(s * .40, s * .44, s * .46, s * .48, s * .50, s * .48)
        path.cubicTo(s * .50, s * .34, s * .46, s * .20, s * .5, s * .08)
        g = QLinearGradient(0, 0, 0, s)
        g.setColorAt(0, QColor("#FFE7A3"))
        g.setColorAt(1, QColor("#F08A2B"))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawPath(path)
    elif kind == "gear":
        p.drawEllipse(QPointF(s / 2, s / 2), s * .14, s * .14)
        for i in range(8):
            a = i * math.pi / 4
            p.drawLine(QPointF(s / 2 + math.cos(a) * s * .26, s / 2 + math.sin(a) * s * .26),
                       QPointF(s / 2 + math.cos(a) * s * .38, s / 2 + math.sin(a) * s * .38))
        p.drawEllipse(QPointF(s / 2, s / 2), s * .27, s * .27)
    elif kind == "back":
        p.drawPolyline([QPointF(s * .62, s * .22), QPointF(s * .34, s * .5), QPointF(s * .62, s * .78)])
    elif kind == "chev":
        p.drawPolyline([QPointF(s * .40, s * .24), QPointF(s * .64, s * .5), QPointF(s * .40, s * .76)])
    elif kind == "home":
        path = gem_path(QRectF(s * .14, s * .14, s * .72, s * .72), "ring")
        p.setPen(QPen(c, s * .11))
        p.drawPath(path)
    elif kind == "queue":
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        for (x, y) in ((.32, .32), (.68, .32), (.32, .68), (.68, .68)):
            p.drawEllipse(QPointF(s * x, s * y), s * .15, s * .15)
    elif kind == "person":
        p.setPen(Qt.NoPen)
        g = QLinearGradient(0, 0, 0, s)
        g.setColorAt(0, QColor(MINT))
        g.setColorAt(1, QColor(MINT_DEEP))
        p.setBrush(g)
        p.drawEllipse(QPointF(s * .5, s * .36), s * .17, s * .17)
        p.drawRoundedRect(QRectF(s * .22, s * .58, s * .56, s * .26), s * .13, s * .13)
    elif kind == "dots":
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        for x in (.25, .5, .75):
            p.drawEllipse(QPointF(s * x, s * .5), s * .07, s * .07)
    elif kind == "globe":
        p.drawEllipse(QPointF(s / 2, s / 2), s * .36, s * .36)
        p.drawEllipse(QRectF(s * .32, s * .14, s * .36, s * .72))
        p.drawLine(QPointF(s * .14, s * .5), QPointF(s * .86, s * .5))
    elif kind == "link":
        p.drawRoundedRect(QRectF(s * .12, s * .38, s * .42, s * .24), s * .12, s * .12)
        p.drawRoundedRect(QRectF(s * .46, s * .38, s * .42, s * .24), s * .12, s * .12)
    p.end()
    return pm


class RoundButton(QPushButton):
    """A circle with an icon in it: the avatar, the gear, back."""

    def __init__(self, icon: str, size: int = 56, ring: str = "", color: str = "#F2F5F3"):
        super().__init__("")
        self.icon_kind, self.ring, self.color = icon, ring, color
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.hover = False

    def enterEvent(self, e):
        self.hover = True
        self.update()

    def leaveEvent(self, e):
        self.hover = False
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        p.setBrush(QColor(28, 33, 31, 230) if self.hover else QColor(18, 22, 20, 220))
        p.setPen(QPen(QColor(self.ring) if self.ring else QColor(255, 255, 255, 36),
                      2 if self.ring else 1))
        p.drawEllipse(r)
        s = int(self.width() * 0.5)
        p.drawPixmap(QPointF((self.width() - s) / 2, (self.height() - s) / 2),
                     opal_icon(self.icon_kind, self.color, s))
        p.end()


class OpalLogo(QWidget):
    """The mark: an organic ring (the gem's outline) and the name."""

    def __init__(self, text: str = "YTGrab", px: int = 30):
        super().__init__()
        self.text, self.px = text, px
        f = ui_font(px, bold=True)
        fm = QFontMetricsF(f)
        self.setFixedSize(int(px * 1.15 + 8 + fm.horizontalAdvance(text) + 4), int(px * 1.4))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        px = self.px
        ring = QRectF(2, self.height() / 2 - px * 0.5, px * 0.98, px)
        p.setPen(QPen(QColor("#F2F5F3"), px * 0.15))
        p.drawPath(gem_path(ring, "ring"))
        p.setFont(ui_font(px, bold=True))
        p.setPen(QColor("#F2F5F3"))
        p.drawText(QRectF(px * 1.15 + 8, 0, self.width(), self.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, self.text)
        p.end()


class StatChip(QWidget):
    """A pill with a number in it and its label under it; a ring along the
    pill's outline fills with `frac` — Opal's Sleep / Focus / Rest chips."""
    clicked = Signal()

    def __init__(self, icon: str, label: str):
        super().__init__()
        self.icon, self.label, self.value, self.frac = icon, label, "0", 0.0
        self.setFixedSize(150, 96)
        self.setCursor(Qt.PointingHandCursor)

    def set_value(self, value: str, frac: float) -> None:
        self.value, self.frac = value, max(0.0, min(1.0, frac))
        self.update()

    def mouseReleaseEvent(self, e):
        self.clicked.emit()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pill = QRectF(8, 4, self.width() - 16, 52)
        path = QPainterPath()
        path.addRoundedRect(pill, 26, 26)
        p.setPen(QPen(QColor(255, 255, 255, 34), 3))
        p.setBrush(QColor(10, 14, 12, 160))
        p.drawPath(path)
        if self.frac > 0:
            length = path.length()
            pen = QPen(QColor(MINT), 3)
            pen.setCapStyle(Qt.RoundCap)
            on = max(0.01, length * self.frac / 3)
            pen.setDashPattern([on, length])
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        ic = opal_icon(self.icon, MINT, 18)
        f = ui_font(22)
        fm = QFontMetricsF(f)
        tw = fm.horizontalAdvance(self.value)
        total = 18 + 8 + tw
        x = pill.center().x() - total / 2
        p.drawPixmap(QPointF(x, pill.center().y() - 9), ic)
        p.setFont(f)
        p.setPen(QColor("#F2F5F3"))
        p.drawText(QRectF(x + 26, pill.top(), tw + 4, pill.height()), Qt.AlignVCenter, self.value)
        p.setFont(ui_font(15))
        p.setPen(QColor(MINT))
        p.drawText(QRectF(0, pill.bottom() + 8, self.width(), 24), Qt.AlignHCenter, self.label)
        p.end()


class Bracket(QWidget):
    """The thin line that hangs the three chips off the big number."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(34)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(255, 255, 255, 70), 1.6))
        w, h = self.width(), self.height()
        cx = w / 2
        span = min(w * 0.62, 470) / 2
        path = QPainterPath()
        path.moveTo(cx - span, h)
        path.quadTo(cx - span, h * .35, cx - span + 18, h * .35)
        path.lineTo(cx - 12, h * .35)
        path.quadTo(cx, h * .35, cx, 0)
        path.quadTo(cx, h * .35, cx + 12, h * .35)
        path.lineTo(cx + span - 18, h * .35)
        path.quadTo(cx + span, h * .35, cx + span, h)
        p.drawPath(path)
        p.drawLine(QPointF(cx, h * .35), QPointF(cx, h * .8))
        p.end()


class GlassCard(QFrame):
    """A frosted card: dark glass, a faint edge, rounded big."""

    def __init__(self, radius: int = 30):
        super().__init__()
        self.radius = radius
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setObjectName("clear")

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, QColor(36, 42, 39, 205))
        g.setColorAt(1, QColor(18, 21, 20, 215))
        p.setBrush(g)
        p.setPen(QPen(QColor(255, 255, 255, 22), 1))
        p.drawRoundedRect(r, self.radius, self.radius)
        p.end()


class PillButton(QPushButton):
    """The call to action: a glassy mint pill (Opal's 'Meditate and Sleep')."""

    def __init__(self, text: str, icon: str = "play"):
        super().__init__(text)
        self.icon_kind = icon
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(56)
        self.setObjectName("pill")
        self.hover = False

    def enterEvent(self, e):
        self.hover = True
        self.update()

    def leaveEvent(self, e):
        self.hover = False
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        g = QLinearGradient(r.topLeft(), r.topRight())
        a = 255 if self.isEnabled() else 110
        g.setColorAt(0, QColor(70, 98, 84, a))
        g.setColorAt(0.5, QColor(46, 70, 62, a))
        g.setColorAt(1, QColor(52, 92, 96, a))
        p.setBrush(g)
        p.setPen(QPen(QColor(255, 255, 255, 60 if self.hover else 30), 1.2))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        f = ui_font(21)
        p.setFont(f)
        fm = QFontMetricsF(f)
        tw = fm.horizontalAdvance(self.text())
        ic = 0 if not self.icon_kind else 22
        x = r.center().x() - (tw + ic + (10 if ic else 0)) / 2
        col = QColor(MINT if self.isEnabled() else "#6F7A75")
        if ic:
            p.drawPixmap(QPointF(x, r.center().y() - 11), opal_icon(self.icon_kind, col.name(), 22))
            x += ic + 10
        p.setPen(col)
        p.drawText(QRectF(x, r.top(), tw + 4, r.height()), Qt.AlignVCenter, self.text())
        p.end()


class FloatPill(QPushButton):
    """The small floating pill under a card: '2 downloading ›'."""

    def __init__(self):
        super().__init__("")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(54)
        self.thumbs: list[QPixmap] = []

    def set_text(self, text: str, thumbs=()) -> None:
        self.setText(text)
        self.thumbs = list(thumbs)[:2]
        f = ui_font(21, bold=True)
        w = QFontMetricsF(f).horizontalAdvance(text) + 90 + 26 * len(self.thumbs)
        self.setFixedWidth(int(w))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setBrush(QColor(20, 24, 22, 245))
        p.setPen(QPen(QColor(255, 255, 255, 26), 1))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        x = r.left() + 24
        for i, pm in enumerate(self.thumbs):
            p.drawPixmap(QRectF(x + i * 22, r.center().y() - 15, 30, 30), pm, QRectF(pm.rect()))
        x += (26 * len(self.thumbs) + 14) if self.thumbs else 0
        p.setFont(ui_font(21, bold=True))
        p.setPen(QColor("#F2F5F3"))
        tw = QFontMetricsF(p.font()).horizontalAdvance(self.text())
        p.drawText(QRectF(x, r.top(), tw + 4, r.height()), Qt.AlignVCenter, self.text())
        p.drawPixmap(QPointF(x + tw + 14, r.center().y() - 10), opal_icon("chev", "#9AA39F", 20))
        p.end()


class TabBar(QWidget):
    """The floating pill at the bottom: Home, Queue, Profile. The current
    one sits in a lighter pill."""
    changed = Signal(str)

    ITEMS = (("home", "Home", "home"), ("queue", "Queue", "queue"), ("profile", "Profile", "person"))

    def __init__(self):
        super().__init__()
        self.current = "home"
        self.badge = 0
        self.setFixedSize(420, 84)
        self.setCursor(Qt.PointingHandCursor)

    def set_current(self, key: str, emit: bool = False) -> None:
        key = "profile" if key == "settings" else ("home" if key == "downloads" else key)
        if key != self.current:
            self.current = key
            self.update()
            if emit:
                self.changed.emit(key)

    def set_badge(self, n: int) -> None:
        if n != self.badge:
            self.badge = n
            self.update()

    def mouseReleaseEvent(self, e):
        i = int(e.position().x() // (self.width() / len(self.ITEMS)))
        i = max(0, min(len(self.ITEMS) - 1, i))
        key = self.ITEMS[i][0]
        self.set_current(key)
        self.changed.emit(key)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setBrush(QColor(16, 19, 18, 236))
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        n = len(self.ITEMS)
        cw = r.width() / n
        for i, (key, label, icon) in enumerate(self.ITEMS):
            cell = QRectF(r.left() + i * cw, r.top(), cw, r.height())
            on = key == self.current
            if on:
                p.setBrush(QColor(255, 255, 255, 28))
                p.setPen(Qt.NoPen)
                p.drawRoundedRect(cell.adjusted(6, 6, -6, -6), (r.height() - 12) / 2,
                                  (r.height() - 12) / 2)
            col = "#F2F5F3" if on else "#B9C1BD"
            p.drawPixmap(QPointF(cell.center().x() - 14, cell.top() + 12),
                         opal_icon(icon if icon != "person" else "person", col, 28))
            p.setFont(ui_font(14))
            p.setPen(QColor(col))
            p.drawText(QRectF(cell.left(), cell.top() + 44, cell.width(), 22),
                       Qt.AlignHCenter, label)
            if key == "queue" and self.badge:
                p.setBrush(QColor(MINT))
                p.setPen(Qt.NoPen)
                bx = cell.center().x() + 12
                p.drawEllipse(QPointF(bx, cell.top() + 16), 9, 9)
                p.setPen(QColor(CAVE))
                p.setFont(ui_font(11, bold=True))
                p.drawText(QRectF(bx - 9, cell.top() + 7, 18, 18), Qt.AlignCenter,
                           str(min(self.badge, 99)))
        p.end()


class StatusCard(GlassCard):
    """What's happening, as a card: a crumb line (kind / host), a bold title,
    a muted line, the thumbnail on the right, and one big pill button.
    Speaks NowCard's show_state(), so the window drives it the same way."""
    action = Signal(str)

    def __init__(self):
        super().__init__(34)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 24, 30, 26)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.crumb_icon = QLabel()
        top.addWidget(self.crumb_icon)
        self.eyebrow = QLabel("")
        self.eyebrow.setFont(ui_font(17))
        self.eyebrow.setStyleSheet(f"color: {MINT};")
        top.addWidget(self.eyebrow)
        top.addStretch(1)
        self.more = QPushButton()
        self.more.setObjectName("iconButton")
        self.more.setIcon(QIcon(opal_icon("dots", "#F2F5F3", 22)))
        self.more.setIconSize(QSize(22, 22))
        self.more.setCursor(Qt.PointingHandCursor)
        self.more.clicked.connect(lambda: self.action.emit("menu"))
        top.addWidget(self.more)
        lay.addLayout(top)
        mid = QHBoxLayout()
        mid.setSpacing(16)
        words = QVBoxLayout()
        words.setSpacing(4)
        self.title = ElidedLabel("")
        self.title.setFont(ui_font(22, bold=True))
        words.addWidget(self.title)
        self.sub = QLabel("")
        self.sub.setWordWrap(True)
        self.sub.setFont(ui_font(18))
        self.sub.setStyleSheet("color: #B4BDB8;")
        words.addWidget(self.sub)
        mid.addLayout(words, 1)
        self.art = QLabel()
        self.art.setFixedSize(96, 96)
        self.art.setObjectName("thumb")
        mid.addWidget(self.art, 0, Qt.AlignVCenter)
        lay.addLayout(mid)
        lay.addSpacing(10)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        self.bar.setObjectName("mintBar")
        lay.addWidget(self.bar)
        self.button = PillButton("Paste & download", "play")
        self.button.clicked.connect(lambda: self.action.emit(self.button.property("key") or ""))
        lay.addWidget(self.button)
        self.second = QPushButton("")
        self.second.setObjectName("ghost")
        self.second.setCursor(Qt.PointingHandCursor)
        self.second.clicked.connect(lambda: self.action.emit(self.second.property("key") or ""))
        lay.addWidget(self.second, 0, Qt.AlignHCenter)
        self.big = QLabel("")                 # kept for old callers; the gem shows state now
        self.big.hide()

    def show_state(self, role: str, big: str, eyebrow: str, title: str, sub: str = "",
                   tags=(), pct: int | None = None, buttons=(), image=None,
                   big_px: int = 104) -> None:
        icon = {"running": "disk", "done": "image" if False else "disk", "surface": "dots"}.get(
            role, "link")
        self.crumb_icon.setPixmap(opal_icon(icon, MINT, 20))
        self.eyebrow.setText(eyebrow.replace(" · ", "  /  "))
        self.title.setText(title or big)
        self.sub.setText(sub or ("  ·  ".join(tags) if tags else ""))
        self.sub.setVisible(bool(self.sub.text()))
        self.bar.setVisible(pct is not None)
        if pct is not None:
            self.bar.setValue(int(pct))
        if image is not None and not image.isNull():
            self.art.setPixmap(rounded_pixmap(image, 96, 96, 22, self.devicePixelRatioF() or 1.0))
            self.art.show()
        else:
            self.art.setPixmap(gem_icon_pixmap("opal" if role != "surface" else "night", 84,
                                               self.devicePixelRatioF() or 1.0))
            self.art.show()
        if buttons:
            self.button.setText(buttons[0][0].replace("&&", "&"))
            self.button.setProperty("key", buttons[0][1])
            self.button.icon_kind = {"stop": "", "retry": "play", "reveal": "", "paste": "play"}.get(
                buttons[0][1], "play")
            self.button.show()
        else:
            self.button.hide()
        if len(buttons) > 1:
            self.second.setText(buttons[1][0].upper())
            self.second.setProperty("key", buttons[1][1])
            self.second.show()
        else:
            self.second.hide()
        self.button.update()


def gem_icon_pixmap(palette: str, size: int, dpr: float = 1.0, locked: bool = False,
                    seed: str | None = None) -> QPixmap:
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    m = size * 0.16
    paint_gem(p, QRectF(m, m * 0.8, size - 2 * m, size - 2 * m * 0.9), palette, 2.0,
              locked=locked, glow=0.6, seed=seed)
    p.end()
    return pm


# --------------------------------------------------------------------------
# stats: what came down, when, from where — for Home's numbers and Profile
# --------------------------------------------------------------------------
STAT_KINDS = ("video", "gif", "picture", "audio", "other")


def file_kind(path: str) -> str:
    ext = Path(path).suffix[1:].lower()
    if ext == "gif":
        return "gif"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in PICTURE_EXTS:
        return "picture"
    if ext in AUDIO_EXTS:
        return "audio"
    return "other"


class Stats:
    """A small diary of downloads (stats.json next to the settings): per day
    how many of each kind and how many bytes, per site how many, and the
    gems earned."""

    def __init__(self):
        self.path = app_dir() / "stats.json"
        self.data = {"days": {}, "hosts": {}, "albums": 0, "night": False, "first": ""}
        try:
            self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
        except Exception:
            pass

    def save(self) -> None:
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception:
            pass

    @staticmethod
    def today() -> str:
        return time.strftime("%Y-%m-%d")

    def record(self, files: list[str], host: str, album: bool = False) -> None:
        if not files:
            return
        day = self.data["days"].setdefault(self.today(), {k: 0 for k in STAT_KINDS} | {"bytes": 0})
        for f in files:
            k = file_kind(f)
            day[k] = day.get(k, 0) + 1
            try:
                day["bytes"] = day.get("bytes", 0) + os.path.getsize(f)
            except OSError:
                pass
        if host:
            self.data["hosts"][host] = self.data["hosts"].get(host, 0) + len(files)
        if album:
            self.data["albums"] = self.data.get("albums", 0) + 1
        if 0 <= time.localtime().tm_hour < 5:
            self.data["night"] = True
        if not self.data.get("first"):
            self.data["first"] = self.today()
        self.save()

    def day(self, key: str | None = None) -> dict:
        return self.data["days"].get(key or self.today(), {})

    def files_on(self, key: str) -> int:
        d = self.day(key)
        return sum(d.get(k, 0) for k in STAT_KINDS)

    def totals(self) -> dict:
        out = {k: 0 for k in STAT_KINDS} | {"bytes": 0}
        for d in self.data["days"].values():
            for k in out:
                out[k] += d.get(k, 0)
        out["files"] = sum(out[k] for k in STAT_KINDS)
        return out

    def streak(self) -> int:
        import datetime as dt
        day = dt.date.today()
        if not self.files_on(day.isoformat()):
            day -= dt.timedelta(days=1)            # today isn't over yet
        n = 0
        while self.files_on(day.isoformat()):
            n += 1
            day -= dt.timedelta(days=1)
        return n

    def week(self) -> list[tuple[str, int]]:
        import datetime as dt
        today = dt.date.today()
        return [((today - dt.timedelta(days=i)).strftime("%a"),
                 self.files_on((today - dt.timedelta(days=i)).isoformat()))
                for i in range(6, -1, -1)]

    def best_day(self, kind: str) -> float:
        vals = [d.get(kind, 0) for d in self.data["days"].values()]
        return max(vals) if vals else 0

    def gems(self) -> list[dict]:
        t = self.totals()
        sites = len(self.data["hosts"])
        streak = self.streak()
        G = [("First Light", "opal", t["files"] >= 1, "your first download"),
             ("Collector", "emerald", t["files"] >= 100, "100 files"),
             ("Hoarder", "sapphire", t["bytes"] >= 10 << 30, "10 GB saved"),
             ("Explorer", "amethyst", sites >= 5, "5 different sites"),
             ("On Fire", "fire", streak >= 7, "a 7-day streak"),
             ("Night Owl", "night", bool(self.data.get("night")), "a download after midnight"),
             ("Album Hunter", "rose", self.data.get("albums", 0) >= 10, "10 albums"),
             ("Archivist", "citrine", t["files"] >= 1000, "1,000 files")]
        return [{"name": n, "palette": pal, "owned": own, "how": how} for n, pal, own, how in G]


class Emblem(QWidget):
    """The profile's crest: a laurel wreath, the club's name around it, and
    the avatar badge in the middle."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(320, 300)

    def paintEvent(self, event):
        import math
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cx, cy = self.width() / 2, self.height() / 2
        # the name round the top
        text = "THE EVERYTHING GRABBER · EST. 2026 · "
        f = ui_font(17, bold=True)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255, 60))
        R = 130
        fm = QFontMetricsF(f)
        total = sum(fm.horizontalAdvance(ch) for ch in text)
        ang = -math.pi / 2 - (total / R) / 2
        for ch in text:
            adv = fm.horizontalAdvance(ch)
            a = ang + adv / 2 / R
            p.save()
            p.translate(cx + R * math.cos(a), cy + R * math.sin(a))
            p.rotate(math.degrees(a) + 90)
            p.drawText(QPointF(-adv / 2, 0), ch)
            p.restore()
            ang += adv / R
        # laurel leaves
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 34))
        r = 100
        for side in (-1, 1):
            for i in range(10):
                # left: from upper-left down to the bottom; right mirrors it
                deg = 215 - i * 11 if side < 0 else -35 + i * 11
                a = math.radians(deg)
                x, y = cx + r * math.cos(a), cy + r * math.sin(a)
                p.save()
                p.translate(x, y)
                p.rotate(deg + 90 + (35 if side < 0 else -35))
                p.drawEllipse(QRectF(-13, -5, 26, 10))
                p.restore()
        # the badge: a soft pentagon with the person in it
        badge = gem_path(QRectF(cx - 62, cy - 58, 124, 116), "badge")
        p.setBrush(QColor(22, 26, 24))
        p.setPen(QPen(QColor(MINT), 2))
        p.drawPath(badge)
        p.drawPixmap(QPointF(cx - 36, cy - 38), opal_icon("person", MINT, 72))
        p.end()


class TrioStat(QWidget):
    """Big glowing icon, a number on it, a caps label under it."""

    def __init__(self, icon: str, label: str, color: str):
        super().__init__()
        self.icon, self.label, self.color, self.value = icon, label, color, "—"
        self.setFixedSize(200, 190)

    def set_value(self, v: str) -> None:
        self.value = v
        self.update()

    def paintEvent(self, event):
        from PySide6.QtGui import QRadialGradient
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cx = self.width() / 2
        g = QRadialGradient(QPointF(cx, 52), 62)
        c = QColor(self.color)
        c.setAlpha(70)
        g.setColorAt(0, c)
        c2 = QColor(self.color)
        c2.setAlpha(0)
        g.setColorAt(1, c2)
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(QPointF(cx, 52), 62, 62)
        p.drawPixmap(QPointF(cx - 32, 18), opal_icon(self.icon, self.color, 64))
        p.setFont(ui_font(40, bold=True))
        p.setPen(QColor("#F2F5F3"))
        p.drawText(QRectF(0, 88, self.width(), 54), Qt.AlignCenter, self.value)
        p.setFont(ui_font(15, caps=True, bold=True))
        p.setPen(QColor(self.color))
        p.drawText(QRectF(0, 146, self.width(), 30), Qt.AlignCenter, self.label)
        p.end()


class GemTile(QWidget):
    """One gemstone on the profile: the gem, its name, how it's earned."""

    def __init__(self, gem: dict):
        super().__init__()
        self.gem = gem
        self.setFixedSize(176, 240)
        self.setToolTip(("Earned — " if gem["owned"] else "Locked — earn it with ") + gem["how"])

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cx = self.width() / 2
        g = self.gem
        paint_pedestal(p, cx, 132, 84)
        paint_gem(p, QRectF(cx - 38, 30, 76, 100), g["palette"], 2.0, locked=not g["owned"],
                  glow=0.8, seed=g["name"])
        p.setFont(ui_font(19, bold=True))
        p.setPen(QColor("#F2F5F3" if g["owned"] else "#7E8883"))
        p.drawText(QRectF(0, 166, self.width(), 28), Qt.AlignHCenter, g["name"])
        p.setFont(ui_font(14))
        p.setPen(QColor("#8D9792" if g["owned"] else "#5A635F"))
        p.drawText(QRectF(0, 196, self.width(), 40), Qt.AlignHCenter | Qt.TextWordWrap,
                   "Earned" if g["owned"] else g["how"].capitalize())
        p.end()


class WeekChart(QWidget):
    """Files per day, this week: rounded mint bars."""

    def __init__(self):
        super().__init__()
        self.days: list[tuple[str, int]] = []
        self.setFixedHeight(170)

    def set_days(self, days) -> None:
        self.days = list(days)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.days:
            return
        top = max(1, max(v for _, v in self.days))
        n = len(self.days)
        cw = self.width() / n
        for i, (label, v) in enumerate(self.days):
            x = i * cw + cw * 0.3
            bw = cw * 0.4
            hmax = self.height() - 62
            bh = max(6.0, hmax * v / top) if v else 6.0
            r = QRectF(x, self.height() - 28 - bh, bw, bh)
            g = QLinearGradient(r.topLeft(), r.bottomLeft())
            g.setColorAt(0, QColor(MINT if v else "#26302B"))
            g.setColorAt(1, QColor(TEAL if v else "#1A201D"))
            p.setPen(Qt.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(r, bw / 2, bw / 2)
            p.setPen(QColor("#8D9792"))
            p.setFont(ui_font(13))
            p.drawText(QRectF(i * cw, self.height() - 22, cw, 20), Qt.AlignHCenter, label)
            if v:
                p.setPen(QColor("#F2F5F3"))
                p.drawText(QRectF(i * cw, r.top() - 22, cw, 20), Qt.AlignHCenter, str(v))
        p.end()


class ProfilePage(QWidget):
    """You: the crest and your name, files saved / day streak / GB saved,
    the gemstones you've earned, this week, and the sites you grab from.
    The gear opens Settings."""
    settings_requested = Signal()

    def __init__(self, main: "Main"):
        super().__init__()
        self.main = main
        self.setObjectName("page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        body.setObjectName("clear")
        scroll.setWidget(body)
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 0, 120)
        col.setSpacing(18)
        top = QHBoxLayout()
        top.addStretch(1)
        gear = RoundButton("gear", 58)
        gear.setToolTip("Settings")
        gear.clicked.connect(self.settings_requested.emit)
        top.addWidget(gear)
        col.addLayout(top)
        col.addWidget(Emblem(), 0, Qt.AlignHCenter)
        self.name = QLabel("")
        self.name.setFont(ui_font(44, bold=True))
        self.name.setAlignment(Qt.AlignCenter)
        col.addWidget(self.name)
        trio = QHBoxLayout()
        trio.addStretch(1)
        self.files = TrioStat("disk", "Files saved", MINT)
        self.streak = TrioStat("flame", "Day streak", AMBER)
        self.gb = TrioStat("globe", "GB saved", "#9FE6FF")
        for w in (self.files, self.streak, self.gb):
            trio.addWidget(w)
        trio.addStretch(1)
        col.addLayout(trio)
        h = QLabel("Gemstones")
        h.setFont(ui_font(28, bold=True))
        col.addWidget(h)
        gs = QScrollArea()
        gs.setWidgetResizable(True)
        gs.setFrameShape(QFrame.NoFrame)
        gs.setFixedHeight(262)
        gs.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.gem_row_host = QWidget()
        self.gem_row_host.setObjectName("clear")
        self.gem_row = QHBoxLayout(self.gem_row_host)
        self.gem_row.setContentsMargins(0, 0, 0, 0)
        self.gem_row.setSpacing(6)
        gs.setWidget(self.gem_row_host)
        col.addWidget(gs)
        h2 = QLabel("This week")
        h2.setFont(ui_font(28, bold=True))
        col.addWidget(h2)
        self.chart = WeekChart()
        col.addWidget(self.chart)
        h3 = QLabel("Where it comes from")
        h3.setFont(ui_font(28, bold=True))
        col.addWidget(h3)
        self.sites = QVBoxLayout()
        self.sites.setSpacing(8)
        col.addLayout(self.sites)
        col.addStretch(1)

    def refresh(self, stats: "Stats") -> None:
        name = self.main.cfg.get("profile_name")
        if not name:
            import random as _r
            name = _r.choice(["Opal", "Jade", "Onyx", "Topaz", "Beryl", "Garnet", "Epidote",
                              "Quartz"]) + str(_r.randint(1000, 9999))
            self.main.cfg["profile_name"] = name
            save_config(self.main.cfg)
        self.name.setText(name)
        t = stats.totals()
        self.files.set_value(f"{t['files']:,}")
        self.streak.set_value(str(stats.streak()))
        self.gb.set_value(f"{t['bytes'] / (1 << 30):.1f}")
        while self.gem_row.count():
            it = self.gem_row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        gems = stats.gems()
        gems.sort(key=lambda g: not g["owned"])
        for g in gems:
            self.gem_row.addWidget(GemTile(g))
        self.gem_row.addStretch(1)
        self.chart.set_days(stats.week())
        while self.sites.count():
            it = self.sites.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        hosts = sorted(stats.data["hosts"].items(), key=lambda kv: -kv[1])[:6]
        if not hosts:
            lab = QLabel("Nothing yet — your sites show up here as you grab.")
            lab.setObjectName("muted")
            self.sites.addWidget(lab)
        top = hosts[0][1] if hosts else 1
        for host, n in hosts:
            row = QWidget()
            row.setObjectName("clear")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            gem = QLabel()
            pal = list(GEM_FIRES)[sum(map(ord, host)) % len(GEM_FIRES)]
            gem.setPixmap(gem_icon_pixmap(pal, 40, self.devicePixelRatioF() or 1.0, seed=host))
            rl.addWidget(gem)
            lab = QLabel(host)
            lab.setFont(ui_font(18))
            rl.addWidget(lab, 1)
            bar = QProgressBar()
            bar.setObjectName("mintBar")
            bar.setRange(0, 100)
            bar.setValue(int(100 * n / top))
            bar.setTextVisible(False)
            bar.setFixedSize(180, 6)
            rl.addWidget(bar)
            cnt = QLabel(f"{n:,}")
            cnt.setObjectName("muted")
            cnt.setFixedWidth(60)
            cnt.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            rl.addWidget(cnt)
            self.sites.addWidget(row)


class Splash(QWidget):
    """The opening: the ring draws itself in, the name joins it, then it
    all blurs away into the app — about a second and a half."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.t = 0.0
        self.resize(parent.size())
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(16)
        self.show()
        self.raise_()

    def _tick(self):
        self.t += 0.016
        if self.t > 1.9:
            self.timer.stop()
            self.deleteLater()
            return
        self.resize(self.parentWidget().size())
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = self.t
        fade = 1.0 if t < 1.4 else max(0.0, 1 - (t - 1.4) / 0.5)
        p.setOpacity(fade)
        p.fillRect(self.rect(), QColor(0, 0, 0))
        cx, cy = self.width() / 2, self.height() / 2
        px = 64
        ring = QRectF(cx - px / 2, cy - px / 2, px, px)
        name_in = min(1.0, max(0.0, (t - 0.55) / 0.35))
        shift = (px * 0.55 + 70) * name_in
        ring.translate(-shift, 0)
        a = min(1.0, t / 0.45)
        p.setPen(QPen(QColor(255, 255, 255, int(255 * a)), px * 0.15))
        p.setBrush(Qt.NoBrush)
        p.drawPath(gem_path(ring, "ring"))
        if name_in > 0:
            p.setFont(ui_font(int(px * 0.95), bold=True))
            p.setPen(QColor(255, 255, 255, int(255 * name_in)))
            p.drawText(QRectF(ring.right() + 14, cy - px, 400, px * 2), Qt.AlignVCenter, "YTGrab")
        p.end()


# --------------------------------------------------------------------------
# app updates from GitHub: the code itself (yt-dlp and gallery-dl update
# from PyPI on their own, above). The app folder is a git checkout of the
# private repo; a newer commit there is offered with a pop-up.
# --------------------------------------------------------------------------
APP_ROOT = Path(__file__).resolve().parent


def git_run(*args: str, timeout: int = 90) -> tuple[int, str]:
    """git in the app folder — never asks for a password in a terminal (a
    missing GitHub login shows up as an error instead of a hung prompt).
    Git's credential manager still uses the login it has stored; telling it
    'never interactive' would make it refuse even that."""
    git = shutil.which("git")
    if not git:
        return 127, "git isn't installed"
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        r = subprocess.run([git, *args], cwd=str(APP_ROOT), capture_output=True, text=True,
                           timeout=timeout, env=env,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, (r.stdout + r.stderr).strip()
    except Exception as exc:  # noqa: BLE001
        return 1, str(exc)


def extension_version() -> str:
    try:
        return json.loads((APP_ROOT / "extension" / "manifest.json").read_text(
            encoding="utf-8")).get("version", "")
    except Exception:
        return ""


class AppUpdateCheck(QThread):
    """Is there a newer YTGrab on GitHub? -> found({'version', 'behind',
    'notes'}) or nothing (quietly; `problem` says why for a manual check)."""
    found = Signal(object)
    problem = Signal(str)

    def run(self) -> None:
        if not (APP_ROOT / ".git").exists():
            self.problem.emit("This copy wasn't installed from GitHub, so it can't update "
                              "itself — see the README.")
            return
        code, out = git_run("fetch", "--quiet", "origin")
        if code:
            self.problem.emit("Couldn't reach GitHub" + (
                " — sign in to GitHub on this computer (see the README)"
                if re.search(r"auth|denied|403|401|credential|terminal prompts", out, re.I)
                else f": {out[:160]}"))
            return
        _c, branch = git_run("rev-parse", "--abbrev-ref", "HEAD")
        branch = branch.strip() or "main"
        _c, n = git_run("rev-list", "--count", f"HEAD..origin/{branch}")
        behind = int(n) if n.strip().isdigit() else 0
        if not behind:
            self.found.emit({"behind": 0})
            return
        _c, log = git_run("log", "--format=%s", f"HEAD..origin/{branch}", "-n", "8")
        _c, src = git_run("show", f"origin/{branch}:ytgrab.pyw", timeout=60)
        m = re.search(r'^APP_VERSION = "([^"]+)"', src, re.M)
        self.found.emit({"behind": behind, "branch": branch,
                         "version": m.group(1) if m else "",
                         "notes": [x for x in log.splitlines() if x.strip()]})


class AppUpdater(QThread):
    """Take the new version: git pull, and the Python packages it needs if
    the list changed. done(ok, message)."""
    done = Signal(bool, str)

    def run(self) -> None:
        _c, before = git_run("rev-parse", "HEAD")
        code, out = git_run("pull", "--ff-only", timeout=180)
        if code:
            self.done.emit(False, "The update didn't go through: " + out[:200])
            return
        _c, changed = git_run("diff", "--name-only", before.strip(), "HEAD")
        if "requirements.txt" in changed.split():
            try:
                subprocess.run([console_python(), "-m", "pip", "install", "--quiet", "-r",
                                str(APP_ROOT / "requirements.txt")], capture_output=True,
                               timeout=900,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except Exception:
                pass
        self.done.emit(True, "Updated")


class UpdateDialog(AmbientDialog):
    """'A new YTGrab is ready': the version, what's new, and the choice."""
    chosen = Signal(bool)

    def __init__(self, parent, info: dict, busy: int):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} — update")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(34, 30, 34, 28)
        lay.setSpacing(12)
        gem = QLabel()
        gem.setPixmap(gem_icon_pixmap("opal", 110, self.devicePixelRatioF() or 1.0))
        gem.setAlignment(Qt.AlignCenter)
        lay.addWidget(gem)
        t = QLabel(f"YTGrab {info.get('version') or ''} is ready".replace("  ", " "))
        t.setFont(ui_font(30, bold=True))
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        sub = QLabel(f"You have {APP_VERSION}.")
        sub.setObjectName("muted")
        sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(sub)
        if info.get("notes"):
            h = QLabel("What's new")
            h.setFont(ui_font(17, bold=True))
            h.setStyleSheet(f"color: {MINT};")
            lay.addWidget(h)
            notes = QLabel("\n".join(f"•  {n}" for n in info["notes"]))
            notes.setWordWrap(True)
            notes.setFont(ui_font(15))
            lay.addWidget(notes)
        if busy:
            warn = QLabel(f"{busy} download{'s are' if busy != 1 else ' is'} running — the "
                          "update waits until they're done.")
            warn.setObjectName("muted")
            warn.setWordWrap(True)
            lay.addWidget(warn)
        lay.addSpacing(6)
        go = PillButton("Update & restart" if not busy else "Update when done", "")
        go.clicked.connect(lambda: (self.chosen.emit(True), self.accept()))
        lay.addWidget(go)
        later = QPushButton("LATER")
        later.setObjectName("ghost")
        later.setCursor(Qt.PointingHandCursor)
        later.clicked.connect(lambda: (self.chosen.emit(False), self.reject()))
        lay.addWidget(later, 0, Qt.AlignHCenter)


class Main(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.cfg = load_config()
        self.rows: dict[int, QueueRow] = {}
        self._next_id = 1
        self.fetcher: FfmpegFetcher | None = None
        self.ext_dialog: SettingsDialog | None = None
        self.tray: QSystemTrayIcon | None = None
        self._really_quit = False
        self._tray_hint_shown = False
        self._state_lock = threading.Lock()
        self.job_state: dict[int, dict] = {}
        self.job_args: dict[int, tuple] = {}      # how each job was asked for (retry)
        self.listing: dict[str, dict] = {}        # links being read for the picker
        self._listers: list = []                  # their threads, until they end
        self.notes: dict[int, str] = {}
        self.need_impersonation = False
        self.cookie_files: dict[int, str] = {}
        self.skip_ids: set[int] = set()           # queued jobs the user removed
        self.retiring: list[Downloader] = []      # workers finishing their last job
        self.updates: list = []                   # engine updates waiting to install
        self.update_check: UpdateCheck | None = None
        self._clip_seen = ""                      # last clipboard link offered
        purge_cookie_files()                      # leftovers from a crash
        ensure_cancel_class()

        # one look now: the dark one
        self.theme = "dark"
        self.cfg["theme"] = "dark"
        MOTION["on"] = not self.cfg.get("reduce_motion", False)
        self.hero_id: int | None = None
        self.thumbs: dict[int, str] = {}          # job -> thumbnail url
        load_fonts()
        apply_theme(QApplication.instance())

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.setMinimumSize(980, 760)
        self.resize(1160, 900)
        self.setAcceptDrops(True)

        self.stats = Stats()
        self.started_at: dict[int, float] = {}
        self.backdrop = StoneBackdrop()
        self.setCentralWidget(self.backdrop)
        outer = QVBoxLayout(self.backdrop)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)

        def column(widget: QWidget, top: int = 26) -> QWidget:
            """A page: a scrolling, centred column, phone-like, with room at
            the bottom for the floating tab bar."""
            page = QWidget()
            page.setObjectName("page")
            pl = QVBoxLayout(page)
            pl.setContentsMargins(0, 0, 0, 0)
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setFrameShape(QFrame.NoFrame)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            pl.addWidget(sc)
            holder = QWidget()
            holder.setObjectName("clear")
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(28, top, 28, 120)
            hl.addStretch(1)
            widget.setMaximumWidth(760)
            hl.addWidget(widget, 100)
            hl.addStretch(1)
            sc.setWidget(holder)
            return page

        # ---- Home ------------------------------------------------------------
        home = QWidget()
        home.setObjectName("clear")
        dl = QVBoxLayout(home)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(14)
        self.downloads = home
        top = QHBoxLayout()
        self.mark = OpalLogo("YTGrab", 34)
        top.addWidget(self.mark)
        top.addStretch(1)
        self.streak_icon = QLabel()
        self.streak_icon.setPixmap(opal_icon("flame", AMBER, 30))
        top.addWidget(self.streak_icon)
        self.streak_lbl = QLabel("0")
        self.streak_lbl.setFont(ui_font(28))
        self.streak_lbl.setStyleSheet(f"color: {AMBER};")
        self.streak_lbl.setToolTip("Day streak — days in a row you've grabbed something")
        top.addWidget(self.streak_lbl)
        top.addSpacing(16)
        self.avatar = RoundButton("person", 56, ring=MINT, color=MINT)
        self.avatar.setToolTip("Your stats and gemstones")
        self.avatar.clicked.connect(lambda: self.show_page("profile"))
        top.addWidget(self.avatar)
        dl.addLayout(top)
        self.ring = StatusRing()                    # kept for old callers; not shown
        self.ring.hide()
        self.gem = GemView(240)
        dl.addWidget(self.gem, 0, Qt.AlignHCenter)
        self.today_lbl = QLabel("Today")
        self.today_lbl.setFont(ui_font(21))
        self.today_lbl.setAlignment(Qt.AlignCenter)
        self.today_lbl.setStyleSheet(f"color: {MINT};")
        dl.addWidget(self.today_lbl)
        self.today_num = QLabel("0")
        self.today_num.setFont(ui_font(84))
        self.today_num.setAlignment(Qt.AlignCenter)
        self.today_num.setStyleSheet(f"color: {MINT};")
        self.today_num.setToolTip("Files saved today")
        dl.addWidget(self.today_num)
        dl.addWidget(Bracket())
        chips = QHBoxLayout()
        chips.addStretch(1)
        self.chip_video = StatChip("play", "Videos")
        self.chip_pics = StatChip("image", "Pictures")
        self.chip_gb = StatChip("disk", "GB today")
        for c in (self.chip_video, self.chip_pics, self.chip_gb):
            c.clicked.connect(lambda: self.show_page("profile"))
            chips.addWidget(c)
            chips.addSpacing(18)
        chips.addStretch(1)
        dl.addLayout(chips)
        dl.addSpacing(10)

        # ---- missing-tool / update notice --------------------------------------
        self.banner = QFrame()
        self.banner.setObjectName("notice")
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(20, 10, 10, 10)
        self.banner_label = QLabel("")
        self.banner_label.setWordWrap(True)
        bl.addWidget(self.banner_label, 1)
        self.banner_btn = caps_button("Install")
        self.banner_btn.clicked.connect(self.banner_clicked)
        bl.addWidget(self.banner_btn, 0)
        dl.addWidget(self.banner)

        # ---- the link card -------------------------------------------------------
        self.grab_card = GlassCard(34)
        cl = QVBoxLayout(self.grab_card)
        cl.setContentsMargins(26, 24, 26, 22)
        cl.setSpacing(14)
        head = QHBoxLayout()
        hi = QLabel()
        hi.setPixmap(opal_icon("link", MINT, 22))
        head.addWidget(hi)
        ht = QLabel("Grab a link")
        ht.setFont(ui_font(17))
        ht.setStyleSheet(f"color: {MINT};")
        head.addWidget(ht)
        head.addStretch(1)
        cl.addLayout(head)
        urlrow = QHBoxLayout()
        urlrow.setSpacing(8)
        self.url = QLineEdit()
        self.url.setObjectName("bigUrl")
        self.url.setPlaceholderText("Paste a link — a video, an album, a profile, a post…")
        self.url.setClearButtonEnabled(True)
        self.url.returnPressed.connect(self.add_and_start)
        urlrow.addWidget(self.url, 1)
        self.paste_btn = caps_button("Paste", "tall")
        self.paste_btn.setIconSize(QSize(16, 16))
        self.paste_btn.setToolTip("Paste the link from the clipboard  (Ctrl+Shift+V pastes "
                                  "and downloads)")
        self.paste_btn.clicked.connect(self.paste_clipboard)
        urlrow.addWidget(self.paste_btn)
        self.go = caps_button("Download", "primary")
        self.go.setToolTip("Download  (Enter) — with the box empty, the link in your "
                           "clipboard")
        self.go.clicked.connect(self.add_and_start)
        urlrow.addWidget(self.go)
        cl.addLayout(urlrow)
        optrow = QHBoxLayout()
        optrow.setSpacing(12)
        self.kind = Segmented([("video", "Video"), ("audio", "Audio")], height=36)
        self.kind.changed.connect(self.on_kind)
        optrow.addWidget(self.kind)
        self.quality = QComboBox()
        self.quality.setMinimumWidth(170)
        self.quality.currentIndexChanged.connect(lambda _i: self.persist())
        optrow.addWidget(self.quality)
        optrow.addSpacing(6)
        self.playlist = QCheckBox("Whole playlist")
        self.playlist.setToolTip(
            "Off: only the single video, even if the link is part of a playlist.\n"
            "On: the entire playlist or post, into a subfolder named after it.\n"
            "(Album links from file hosts always come down whole.)"
        )
        self.playlist.setChecked(bool(self.cfg["playlist"]))
        self.playlist.toggled.connect(self.persist)
        optrow.addWidget(self.playlist)
        self.turbo = QCheckBox("Turbo")
        self.turbo.setToolTip(
            "Pull each file over 16 parallel connections (aria2c).\n"
            "Big speed-up on hosts that throttle a single connection;\n"
            "no difference when the limit is your own line.\n"
            "YouTube skips it — yt-dlp's own downloader is faster there."
        )
        self.turbo.setChecked(bool(self.cfg.get("turbo")))
        self.turbo.toggled.connect(self.toggle_turbo)
        optrow.addWidget(self.turbo)
        optrow.addStretch(1)
        cl.addLayout(optrow)
        frow = QHBoxLayout()
        self.folder_btn = QPushButton()
        self.folder_btn.setObjectName("link")
        self.folder_btn.setCursor(Qt.PointingHandCursor)
        self.folder_btn.setIconSize(QSize(16, 16))
        self.folder_btn.setMaximumWidth(420)
        self.folder_btn.clicked.connect(self.choose_folder)
        frow.addWidget(self.folder_btn)
        frow.addStretch(1)
        self.open_btn = QPushButton()
        self.open_btn.setObjectName("iconButton")
        self.open_btn.setCursor(Qt.PointingHandCursor)
        self.open_btn.setToolTip("Open the download folder")
        self.open_btn.setIconSize(QSize(18, 18))
        self.open_btn.clicked.connect(self.open_folder)
        frow.addWidget(self.open_btn)
        cl.addLayout(frow)
        dl.addWidget(self.grab_card)

        # ---- what's happening ------------------------------------------------------
        self.now = StatusCard()
        self.now.action.connect(self.on_now_action)
        dl.addWidget(self.now)
        self.queue_pill = FloatPill()
        self.queue_pill.clicked.connect(lambda: self.show_page("queue"))
        self.queue_pill.hide()
        dl.addWidget(self.queue_pill, 0, Qt.AlignHCenter)
        self.footer = ElidedLabel("")
        self.footer.setObjectName("statusText")
        self.footer.setAlignment(Qt.AlignCenter)
        dl.addWidget(self.footer)
        self.top_folder = self.open_btn              # older name
        self.bar = QWidget()                         # older name; the header is gone
        self.stack.addWidget(column(home, 22))

        # cookies live in Settings now, but the window owns the choice
        self.cookies = QComboBox()
        self.cookies.addItems(COOKIE_CHOICES)
        self.cookies.setCurrentText(self.cfg.get("cookies", "None"))
        self.cookies.setToolTip(
            "Read cookies straight from a browser's files.\n"
            "On Windows only Firefox still works — Chrome, Edge and Brave\n"
            "encrypt theirs. For those, send links from the YTGrab extension:\n"
            "it passes your login along by itself."
        )
        self.cookies.currentTextChanged.connect(self.persist)

        # ---- Queue ---------------------------------------------------------------
        qpage = QWidget()
        qpage.setObjectName("clear")
        ql = QVBoxLayout(qpage)
        ql.setContentsMargins(0, 0, 0, 0)
        ql.setSpacing(16)
        qt = QLabel("Queue")
        qt.setFont(ui_font(52, bold=True))
        ql.addWidget(qt)
        qhead = QHBoxLayout()
        qhead.setSpacing(6)
        self.counts = QLabel("")
        self.counts.setObjectName("muted")
        self.counts.setFont(ui_font(17))
        qhead.addWidget(self.counts, 0, Qt.AlignVCenter)
        qhead.addStretch(1)
        self.stop = caps_button("Stop all", "ghost")
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self.stop_all)
        qhead.addWidget(self.stop)
        self.clear = caps_button("Clear finished", "ghost")
        self.clear.clicked.connect(self.clear_finished)
        qhead.addWidget(self.clear)
        self.log_btn = caps_button("Log", "ghost")
        self.log_btn.setToolTip("What yt-dlp is doing — the thing to copy when something fails")
        self.log_btn.setIconSize(QSize(16, 16))
        self.log_btn.clicked.connect(self.toggle_log)
        qhead.addWidget(self.log_btn)
        ql.addLayout(qhead)
        holder = QWidget()
        holder.setObjectName("clear")
        self.qlay = QVBoxLayout(holder)
        self.qlay.setContentsMargins(0, 0, 0, 0)
        self.qlay.setSpacing(12)
        self.empty = QWidget()
        self.empty.setObjectName("clear")
        el = QVBoxLayout(self.empty)
        el.setContentsMargins(0, 40, 0, 0)
        el.setSpacing(8)
        eg = QLabel()
        eg.setPixmap(gem_icon_pixmap("opal", 120, 2.0, locked=True))
        eg.setAlignment(Qt.AlignCenter)
        el.addWidget(eg)
        et = QLabel("Nothing here yet")
        et.setObjectName("emptyTitle")
        et.setFont(ui_font(30, bold=True))
        et.setAlignment(Qt.AlignCenter)
        el.addWidget(et)
        eh = QLabel("Paste a link on Home, drop one anywhere on this window, or send it from "
                    "your browser.")
        eh.setObjectName("muted")
        eh.setWordWrap(True)
        eh.setAlignment(Qt.AlignCenter)
        el.addWidget(eh)
        self.qlay.addWidget(self.empty)
        self.qlay.addStretch(1)
        ql.addWidget(holder)
        from PySide6.QtWidgets import QPlainTextEdit
        self.logview = QPlainTextEdit()
        self.logview.setReadOnly(True)
        self.logview.setMaximumBlockCount(800)
        self.logview.setFixedHeight(220)
        self.logview.setObjectName("log")
        self.logview.hide()
        ql.addWidget(self.logview)
        ql.addStretch(1)
        self.queue_page = column(qpage, 40)
        self.scroll = self.queue_page.findChild(QScrollArea)
        self.stack.addWidget(self.queue_page)

        # ---- Profile, and Settings behind its gear ----------------------------
        self.profile = ProfilePage(self)
        self.profile.settings_requested.connect(lambda: self.show_page("settings"))
        self.stack.addWidget(column(self.profile, 24))
        self.settings_page = SettingsPage(self)
        self.ext_dialog = self.settings_page
        spage = QWidget()
        spage.setObjectName("clear")
        sl = QVBoxLayout(spage)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(14)
        shead = QHBoxLayout()
        back = RoundButton("back", 58)
        back.setToolTip("Back to your profile")
        back.clicked.connect(lambda: self.show_page("profile"))
        shead.addWidget(back)
        shead.addStretch(1)
        sl.addLayout(shead)
        sl.addWidget(self.settings_page)
        self.stack.addWidget(column(spage, 24))

        # ---- the floating tab bar ----------------------------------------------
        self.nav = TabBar()
        self.nav.setParent(self.backdrop)
        self.nav.changed.connect(self.show_page)
        self.nav.raise_()

        # the format: video or audio, then which
        fmt = self.cfg.get("format") if self.cfg.get("format") in FORMATS else \
            "Video · Best quality (MP4)"
        self.select_format(fmt)

        # thumbnails for the rows and the now card
        self.art_loader = ArtLoader()
        self.art_loader.loaded.connect(self.on_art)
        self.art_loader.start()

        # ---- worker pool ---------------------------------------------------
        self.jobq: queue.Queue = queue.Queue()
        self.workers: list[Downloader] = []
        self.set_parallel(int(self.cfg.get("parallel", 2)))

        # ---- local API for the browser extension -------------------------------
        if not self.cfg.get("token"):
            self.cfg["token"] = secrets.token_urlsafe(24)
            save_config(self.cfg)
        self.api = ApiServer(self.cfg["token"], self.api_snapshot)
        self.api.will_pick = lambda u, pl: bool(self.cfg.get("pick_files", True)) and             holds_several(u, pl)
        self.api.add_requested.connect(self.remote_add)
        self.api.stop_requested.connect(self.stop_all)
        self.api.cancel_requested.connect(self.cancel_from_extension)
        self.api.show_requested.connect(self.show_from_tray)
        self.api.folder_requested.connect(self.open_folder)
        self.api.paired.connect(self.on_paired)
        self.api.bound.connect(
            lambda p: self.footer.setText(f"Ready · extension service on port {p}"))
        self.api.start()

        self.setup_tray()
        self.setup_shortcuts()

        self.apply_look()
        self.update_hero()
        self.refresh_counts()
        self.refresh_stats()
        self.setMinimumSize(620, 760)
        self.resize(820, 1000)

        self.refresh_folder_btn()
        self.banner_kind = ""
        self.check_tools()
        if self.cfg.get("geometry"):
            try:
                from PySide6.QtCore import QByteArray
                self.restoreGeometry(QByteArray.fromBase64(
                    self.cfg["geometry"].encode()))
            except Exception:
                pass
        QTimer.singleShot(150, self.autofill_clipboard)

        # have the site lists loaded before the first link arrives
        QTimer.singleShot(3000, lambda: threading.Thread(
            target=prewarm_routes, daemon=True).start())

        # look for a newer yt-dlp / gallery-dl a little after start, then
        # hourly (it only really asks PyPI twice a day)
        QTimer.singleShot(15000, self.check_updates)
        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(self.check_updates)
        self.update_timer.start(3600 * 1000)

        # and the app itself, from GitHub: soon after start, then every 30 min
        self.app_check: AppUpdateCheck | None = None
        self.app_updater: AppUpdater | None = None
        self.app_update_info: dict | None = None
        self.app_update_wanted = False
        self.app_update_offered = ""
        QTimer.singleShot(20000, self.check_app_update)
        self.app_update_timer = QTimer(self)
        self.app_update_timer.timeout.connect(self.check_app_update)
        self.app_update_timer.start(30 * 60 * 1000)

    # ------------------------------------------------------------ worker pool
    def set_parallel(self, n: int) -> None:
        """Run n downloads at once (1-4). Takes effect immediately."""
        n = max(1, min(4, int(n)))
        self.cfg["parallel"] = n
        save_config(self.cfg)
        while len(self.workers) < n:
            w = Downloader(self.jobq, self.skip_ids)
            w.started_job.connect(self.on_started)
            w.progress.connect(self.on_progress)
            w.finished_job.connect(self.on_finished)
            w.title_found.connect(self.on_title)
            w.thumb_found.connect(self.on_thumb)
            w.note.connect(self.on_note)
            w.saved.connect(self.on_saved)
            w.idle.connect(self.on_idle)
            w.log.connect(self.on_log)
            w.start()
            self.workers.append(w)
        while len(self.workers) > n:
            # it finishes the download it's on first — keep hold of it till
            # then, so Stop still reaches that download and quitting waits
            w = self.workers.pop()
            w.retire()
            self.retiring.append(w)
            w.finished.connect(lambda w=w: self.retiring.remove(w)
                               if w in self.retiring else None)

    def all_workers(self) -> list:
        return self.workers + self.retiring

    def running_jobs(self) -> int:
        return sum(1 for w in self.all_workers() if w.current_id is not None)

    def busy(self) -> bool:
        return bool(self.running_jobs() or not self.jobq.empty())

    def cancel_job(self, job_id: int) -> bool:
        for w in self.all_workers():
            if w.current_id == job_id:
                w.cancel_current()
                return True
        return False

    def drop_cookie_file(self, job_id: int) -> None:
        cf = self.cookie_files.pop(job_id, None)
        if cf:                                    # never leave logins lying around
            try:
                Path(cf).unlink(missing_ok=True)
            except Exception:
                pass

    # -------------------------------------------------------------- tray / ext
    def setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu()
        act_show = menu.addAction("Show YTGrab")
        act_show.triggered.connect(self.show_from_tray)
        act_paste = menu.addAction("Download the link in the clipboard")
        act_paste.triggered.connect(self.paste_and_go)
        act_open = menu.addAction("Open download folder")
        act_open.triggered.connect(self.open_folder)
        menu.addSeparator()
        act_quit = menu.addAction("Quit")
        act_quit.triggered.connect(self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda r: self.show_from_tray()
            if r == QSystemTrayIcon.Trigger else None)
        self.tray.show()

    def setup_shortcuts(self) -> None:
        from PySide6.QtGui import QKeySequence, QShortcut
        for keys, slot in (("Ctrl+L", self.focus_link), ("Ctrl+Shift+V", self.paste_and_go),
                           ("Ctrl+1", lambda: self.show_page("downloads")),
                           ("Ctrl+2", lambda: self.show_page("settings")),
                           ("Ctrl+,", lambda: self.show_page("settings"))):
            QShortcut(QKeySequence(keys), self, activated=slot)
        QShortcut(QKeySequence("Escape"), self.url, activated=self.url.clear)

    def show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_app(self, confirm: bool = True) -> None:
        if confirm and self.busy():
            n = self.running_jobs() + self.jobq.qsize()
            self.show_from_tray()
            if QMessageBox.question(
                    self, APP_NAME,
                    f"{n} download{'s are' if n != 1 else ' is'} still going. Quit and stop "
                    f"{'them' if n != 1 else 'it'}?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        self._really_quit = True
        self.close()
        QApplication.quit()

    def show_extension_dialog(self) -> None:
        self.show_from_tray()
        self.show_page("settings")

    # ------------------------------------------------------------- appearance
    def apply_look(self) -> None:
        apply_theme(QApplication.instance())
        t = THEME
        self.paste_btn.setIcon(draw_icon("paste", t["text"], 16))
        self.folder_btn.setIcon(draw_icon("folder", t["muted"], 16))
        self.open_btn.setIcon(draw_icon("folder", t["text"], 18))
        self.log_btn.setIcon(draw_icon("log", t["text"], 16))
        icon = app_icon()
        self.setWindowIcon(icon)
        QApplication.instance().setWindowIcon(icon)
        if self.tray:
            self.tray.setIcon(icon)
        for r in self.rows.values():
            r.retheme()
        self.update_hero()
        for w in self.findChildren(QWidget):
            if isinstance(w, (Card, Segmented, StatusRing, GlassCard)):
                w.update()
        self.backdrop.invalidate()
        if self.isVisible():
            set_title_bar_dark(self, True)

    def set_theme(self, _name: str = "dark") -> None:
        self.apply_look()                       # one look; kept for old callers

    def set_motion(self, on: bool) -> None:
        MOTION["on"] = on
        self.cfg["reduce_motion"] = not on
        save_config(self.cfg)
        self.ring.set_busy(self.running_jobs() > 0)

    def show_page(self, key: str) -> None:
        key = "home" if key == "downloads" else key
        self.nav.set_current(key)
        self.backdrop.set_quiet(key not in ("home", "profile"))
        if key == "profile":
            self.profile.refresh(self.stats)
        index = {"home": 0, "queue": 1, "profile": 2, "settings": 3}.get(key, 0)
        if self.stack.currentIndex() != index:
            self.stack.setCurrentIndex(index)
            fade_in(self.stack.currentWidget(), 200)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        set_title_bar_dark(self, True)
        self.place_nav()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.place_nav()

    def place_nav(self) -> None:
        nav = getattr(self, "nav", None)
        if nav is not None:
            b = self.backdrop
            nav.move(int((b.width() - nav.width()) / 2), b.height() - nav.height() - 22)
            nav.raise_()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        # coming back to the window with a fresh link copied: offer it
        if event.type() == event.Type.ActivationChange and self.isActiveWindow():
            QTimer.singleShot(80, self.autofill_clipboard)

    # ------------------------------------------------------------ the format
    def current_format(self) -> str:
        items = FORMAT_GROUPS[self.kind.current]
        i = max(0, self.quality.currentIndex())
        return items[min(i, len(items) - 1)][1]

    def select_format(self, key: str) -> None:
        kind = "audio" if key.startswith("Audio") else "video"
        self.kind.set_current(kind)
        self._fill_quality(kind, key)

    def _fill_quality(self, kind: str, key: str | None = None) -> None:
        items = FORMAT_GROUPS[kind]
        self.quality.blockSignals(True)
        self.quality.clear()
        self.quality.addItems([label for label, _ in items])
        keys = [k for _, k in items]
        self.quality.setCurrentIndex(keys.index(key) if key in keys else 0)
        self.quality.blockSignals(False)

    def on_kind(self, kind: str) -> None:
        # each kind remembers its own last choice
        last = self.cfg.get(f"last_{kind}")
        self._fill_quality(kind, last)
        self.persist()

    # ------------------------------------------------------------- now card
    def set_hero(self, job_id: int | None) -> None:
        self.hero_id = job_id
        self.update_hero()

    def hero_image(self):
        url = self.thumbs.get(self.hero_id) if self.hero_id is not None else None
        img = self.art_loader.cache.get(url) if url else None
        return img if img is not None and not img.isNull() else None

    def update_hero(self) -> None:
        jid = self.hero_id
        with self._state_lock:
            st = dict(self.job_state.get(jid, {})) if jid is not None else {}
        active, waiting = self.running_jobs(), self.jobq.qsize()
        state = st.get("state") if st else None
        title = st.get("title") or st.get("url") or ""
        fmt = (st.get("fmt") or "").split(" · ")[0]
        host = host_of(st.get("url", ""))
        # the backdrop follows the billboard: this job's thumbnail glowing
        # behind the type, or the prism when there's none
        self.backdrop.set_art(self.hero_image() if st else None)
        if not st or (state == "queued" and not active):
            folder = Path(self.cfg["download_dir"])
            self.now.show_state(
                "idle", "Ready", "YTGrab · ready when you are",
                "Paste a link, drop one anywhere, or send it from your browser.",
                tags=("Turbo on" if self.turbo.isChecked() else "Turbo off",
                      f"Saving to {folder.name or folder}"),
                buttons=[("Paste && download", "paste")])
        elif state == "running":
            more = []
            if active > 1:
                more.append(f"{active} downloading")
            if waiting:
                more.append(f"{waiting} waiting")
            self.now.show_state(
                "running", f"{int(st.get('pct') or 0)}%",
                " · ".join(["Downloading", host] + more), title, st.get("status") or "",
                pct=int(st.get("pct") or 0), buttons=[("Stop", "stop")],
                image=self.hero_image())
        elif state == "done":
            self.now.show_state(
                "done", "Saved", " · ".join(x for x in ("Saved", fmt, host) if x), title,
                st.get("status") or "", buttons=[("Show in folder", "reveal"), ("Open", "open")],
                image=self.hero_image())
        else:
            self.now.show_state(
                "surface", "Didn't work", " · ".join(x for x in ("Failed", host) if x), title,
                st.get("status") or "", buttons=[("Try again", "retry"), ("Show log", "log")])
        self.gem.set_state(state or "idle", int(st.get("pct") or 0) if st else 0)
        busy = active + waiting
        self.nav.set_badge(busy)
        if busy:
            thumbs = []
            for jid2 in list(self.rows)[-2:]:
                img = self.art_loader.cache.get(self.thumbs.get(jid2) or "")
                if img is not None and not img.isNull():
                    thumbs.append(rounded_pixmap(img, 30, 30, 9, self.devicePixelRatioF() or 1.0))
            label = f"{active} downloading" if active else f"{waiting} waiting"
            if active and waiting:
                label += f" · {waiting} waiting"
            self.queue_pill.set_text(label, thumbs)
            self.queue_pill.show()
        else:
            self.queue_pill.hide()
        if state == "running":
            self.setWindowTitle(f"{int(st.get('pct') or 0)}% · {title[:60]} — {APP_NAME}")
            if self.tray:
                self.tray.setToolTip(f"{APP_NAME} — {int(st.get('pct') or 0)}% · {title[:50]}")
        else:
            self.setWindowTitle(APP_NAME)
            if self.tray:
                self.tray.setToolTip(APP_NAME)

    # ------------------------------------------------------------ app updates
    def check_app_update(self, manual: bool = False) -> None:
        if self.app_check is not None and self.app_check.isRunning():
            return
        self.app_check = AppUpdateCheck()
        self.app_check.found.connect(lambda info, m=manual: self.on_app_update(info, m))
        self.app_check.problem.connect(lambda why, m=manual: self.on_app_update_problem(why, m))
        self.app_check.start()
        if manual:
            self.settings_page.app_status.setText("Looking on GitHub…")

    def on_app_update_problem(self, why: str, manual: bool) -> None:
        self.settings_page.app_status.setText(why)

    def on_app_update(self, info: dict, manual: bool) -> None:
        sp = self.settings_page
        if not info.get("behind"):
            sp.app_status.setText(f"YTGrab {APP_VERSION} is the newest version.")
            return
        self.app_update_info = info
        ver = info.get("version") or "a new version"
        sp.app_status.setText(f"YTGrab {ver} is ready — {info['behind']} change"
                              f"{'s' if info['behind'] != 1 else ''}.")
        sp.app_update_btn.show()
        key = f"{ver}:{info['behind']}"
        if key == self.app_update_offered and not manual:
            return                      # asked already; Settings keeps the button
        self.app_update_offered = key
        if self.tray is not None:
            self.tray.showMessage(APP_NAME, f"YTGrab {ver} is ready — open YTGrab to update.",
                                  QSystemTrayIcon.Information, 8000)
        self.offer_app_update()

    def offer_app_update(self) -> None:
        if not self.app_update_info:
            return
        if not self.isVisible():
            self.show_from_tray()
        busy = self.running_jobs() + self.jobq.qsize()
        dlg = UpdateDialog(self, self.app_update_info, busy)
        dlg.chosen.connect(self.on_update_choice)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def on_update_choice(self, yes: bool) -> None:
        if not yes:
            return
        if self.running_jobs() + self.jobq.qsize():
            self.app_update_wanted = True       # on_finished applies it when idle
            self.footer.setText("The update installs when the downloads are done.")
            return
        self.apply_app_update()

    def apply_app_update(self) -> None:
        if self.app_updater is not None and self.app_updater.isRunning():
            return
        self.app_update_wanted = False
        self.footer.setText("Updating YTGrab…")
        self.settings_page.app_status.setText("Updating…")
        self.app_updater = AppUpdater()
        self.app_updater.done.connect(self.on_app_updated)
        self.app_updater.start()

    def on_app_updated(self, ok: bool, msg: str) -> None:
        if ok:
            self.restart_app()
        else:
            self.settings_page.app_status.setText(msg)
            self.footer.setText(msg)

    def refresh_stats(self) -> None:
        """Home's numbers: today's files, the three chips, the streak."""
        import datetime as dt
        st = self.stats
        today = st.day()
        n = st.files_on(st.today())
        yesterday = st.files_on((dt.date.today() - dt.timedelta(days=1)).isoformat())
        self.today_num.setText(f"{n}" + (" ▴" if n > yesterday else ""))
        vids = today.get("video", 0) + today.get("gif", 0)
        pics = today.get("picture", 0)
        gb = today.get("bytes", 0) / (1 << 30)
        self.chip_video.set_value(str(vids), vids / max(1, st.best_day("video")))
        self.chip_pics.set_value(str(pics), pics / max(1, st.best_day("picture")))
        best_gb = max([d.get("bytes", 0) for d in st.data["days"].values()] or [1]) / (1 << 30)
        self.chip_gb.set_value(f"{gb:.1f}", gb / max(0.001, best_gb))
        self.streak_lbl.setText(str(st.streak()))

    def on_now_action(self, key: str) -> None:
        jid = self.hero_id
        if key == "paste":
            self.paste_and_go()
        elif key == "stop" and jid is not None:
            self.cancel_job(jid)
        elif key == "reveal" and jid is not None:
            self.reveal_job(jid)
        elif key == "open" and jid is not None:
            self.open_job(jid)
        elif key == "retry" and jid is not None:
            self.retry_job(jid)
        elif key == "log":
            if not self.logview.isVisible():
                self.toggle_log()

    def on_thumb(self, job_id: int, url: str) -> None:
        if not url or self.thumbs.get(job_id) == url:
            return
        self.thumbs[job_id] = url
        self.set_job_state(job_id, thumb=url)      # the extension shows it too
        self.art_loader.want(url)

    def on_art(self, url: str, img) -> None:
        if img is None or img.isNull():
            return
        for jid, u in list(self.thumbs.items()):
            if u != url:
                continue
            row = self.rows.get(jid)
            if row:
                row.set_thumb(img)
            if jid == self.hero_id:
                self.update_hero()

    def on_paired(self) -> None:
        self.api.pair_until = 0.0
        self.footer.setText("Extension paired ✓")
        if self.tray:
            self.tray.showMessage(APP_NAME, "Browser extension paired.",
                                  QSystemTrayIcon.Information, 3000)

    def api_snapshot(self) -> dict:
        """Called from the HTTP threads — must not touch widgets."""
        with self._state_lock:
            jobs = [self.job_state[k] for k in sorted(self.job_state)][-12:]
        return {
            "folder": self.cfg["download_dir"],
            "formats": list(FORMATS.keys()),
            "default_format": self.cfg.get("format"),
            "playlist": bool(self.cfg.get("playlist")),
            "ffmpeg": ffmpeg_path() is not None,
            "turbo": bool(self.cfg.get("turbo")),
            "look": {"mode": THEME.get("mode", "light")},
            "jobs": jobs,
        }

    def set_job_state(self, job_id: int, **kw) -> None:
        with self._state_lock:
            st = self.job_state.setdefault(
                job_id, {"id": job_id, "title": "", "pct": 0, "status": "",
                         "state": "queued"})
            st.update(kw)

    def remote_add(self, url: str, fmt: str, playlist: bool, extras=None) -> None:
        fmt = fmt if fmt in FORMATS else self.current_format()
        extras = extras or {}
        if extras.get("items"):
            # a post / page read in the browser: its media links ride along
            # with the page's address, for the bundle reader
            from yt_dlp.utils import smuggle_url
            url = smuggle_url(url, {"ytgrab_bundle": extras["items"],
                                    "title": extras.get("title") or ""})
        self.enqueue(url, fmt_key=fmt, playlist=playlist, extras=extras or {})
        if self.tray and not self.isVisible():
            self.tray.showMessage(APP_NAME, "Added from browser: " + url[:70],
                                  QSystemTrayIcon.Information, 2500)

    def cancel_from_extension(self, job_id: int) -> None:
        row = self.rows.get(job_id)
        if row is not None:
            self.remove_row(row)

    # ------------------------------------------------- what happened to a job
    def job_path(self, job_id: int) -> Path | None:
        with self._state_lock:
            p = self.job_state.get(job_id, {}).get("path")
        return Path(p) if p else None

    def reveal_job(self, job_id: int) -> None:
        """Show the file (or the album's folder) in Explorer."""
        p = self.job_path(job_id)
        if p is not None and p.exists():
            if p.is_file() and sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(p)])
                return
            if p.is_file() and os.name == "nt":
                subprocess.Popen(["explorer", "/select,", str(p)],
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                return
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p if p.is_dir() else p.parent)))
            return
        self.open_folder()

    def open_job(self, job_id: int) -> None:
        p = self.job_path(job_id)
        if p is not None and p.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
        else:
            self.reveal_job(job_id)

    def retry_job(self, job_id: int) -> None:
        args = self.job_args.get(job_id)
        row = self.rows.get(job_id)
        if not args:
            return
        if row is not None and row.state() in ("done", "error"):
            self.remove_row(row)
        url, fmt_key, playlist, extras, select = args
        self.enqueue(url, fmt_key=fmt_key, playlist=playlist, extras=extras, select=select,
                     picked=True)

    def refresh_counts(self) -> None:
        states = [r.state() for r in self.rows.values()]
        bits = []
        for key, word in (("running", "downloading"), ("queued", "waiting"),
                          ("done", "done"), ("error", "failed")):
            n = states.count(key)
            if n:
                bits.append(f"{n} {word}")
        self.counts.setText(" · ".join(bits))
        self.empty.setVisible(not self.rows)
        self.clear.setEnabled(any(s in ("done", "error") for s in states))

    # ------------------------------------------------------------------ utils
    def persist(self) -> None:
        fmt = self.current_format()
        self.cfg["format"] = fmt
        self.cfg[f"last_{self.kind.current}"] = fmt
        self.cfg["playlist"] = self.playlist.isChecked()
        self.cfg["turbo"] = self.turbo.isChecked()
        self.cfg["cookies"] = self.cookies.currentText()
        save_config(self.cfg)

    def toggle_turbo(self, on: bool) -> None:
        self.persist()
        self.check_tools()
        self.update_hero()
        if on and aria2_path():
            self.footer.setText("Turbo on — 16 connections per file.")

    def refresh_folder_btn(self) -> None:
        p = self.cfg["download_dir"]
        name = Path(p).name or p
        self.folder_btn.setText(f"  {name}")
        self.folder_btn.setToolTip(f"Saving to: {p}\nClick to change (it's remembered).")
        if getattr(self, "hero_id", 0) is None:
            self.update_hero()

    def choose_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(
            self, "Where should downloads go?", self.cfg["download_dir"]
        )
        if d:
            self.cfg["download_dir"] = d
            save_config(self.cfg)
            self.refresh_folder_btn()

    def open_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.cfg["download_dir"]))

    def focus_link(self) -> None:
        self.show_page("downloads")
        self.url.setFocus()
        self.url.selectAll()

    def clipboard_link(self) -> str:
        text = (QGuiApplication.clipboard().text() or "").strip()
        return text if re.match(r"^https?://\S+$", text) else ""

    def paste_clipboard(self) -> None:
        text = QGuiApplication.clipboard().text().strip()
        if text:
            self.url.setText(text)
        self.url.setFocus()

    def paste_and_go(self) -> None:
        link = self.clipboard_link()
        if not link:
            self.footer.setText("There's no link in the clipboard.")
            return
        self.show_page("downloads")
        self.url.setText(link)
        self.add_and_start()

    def autofill_clipboard(self) -> None:
        """A link freshly copied is probably the next download: put it in the
        box (selected, so typing replaces it) — once per link."""
        link = self.clipboard_link()
        if not link or link == self._clip_seen or self.url.text().strip():
            return
        self._clip_seen = link
        with self._state_lock:
            known = any(j.get("url") == link for j in self.job_state.values())
        if not known:
            self.url.setText(link)
            self.url.selectAll()

    def toggle_log(self) -> None:
        vis = self.logview.isVisible()
        self.logview.setVisible(not vis)
        self.log_btn.setText("LOG" if vis else "HIDE LOG")

    def on_log(self, msg: str) -> None:
        self.logview.appendPlainText(msg.rstrip())

    # ------------------------------------------------------------- ffmpeg
    def check_tools(self) -> None:
        """One banner, whichever piece is missing."""
        self.banner_btn.setEnabled(True)
        if ffmpeg_path() is None:
            self.banner_kind = "ffmpeg"
            self.banner_label.setText(
                "ffmpeg not found — needed to merge HD video and to make MP3/WAV.")
            self.banner_btn.setText("Install ffmpeg")
            self.banner.show()
        elif self.need_impersonation and not impersonation_available():
            self.banner_kind = "impersonate"
            self.banner_label.setText(
                "A site blocked the download. Imitating a real browser often "
                "gets through — that needs one small add-on (curl_cffi), then "
                "a restart.")
            self.banner_btn.setText("Install && restart")
            self.banner.show()
        elif self.turbo.isChecked() and aria2_path() is None:
            self.banner_kind = "aria2"
            self.banner_label.setText(
                "Turbo needs aria2c — it pulls each file over 16 connections at "
                "once. Downloads still work without it, just slower.")
            self.banner_btn.setText("Install aria2c")
            self.banner.show()
        elif self.updates and self.cfg.get("auto_update", True):
            self.banner_kind = "update"
            self.banner_label.setText(
                f"Update ready: {describe_updates(self.updates)}. It installs in a "
                "few seconds and restarts YTGrab — or on its own next time "
                "YTGrab starts.")
            self.banner_btn.setText("Update now")
            self.banner.show()
        else:
            self.banner_kind = ""
            self.banner.hide()

    def banner_clicked(self) -> None:
        if self.banner_kind == "ffmpeg":
            self.install_ffmpeg()
        elif self.banner_kind == "aria2":
            self.install_aria2()
        elif self.banner_kind == "impersonate":
            self.install_impersonation()
        elif self.banner_kind == "update":
            self.update_now()

    # ------------------------------------------------------------- updates
    def check_updates(self, manual: bool = False) -> None:
        if not manual:
            due = time.time() - float(self.cfg.get("last_update_check") or 0) >= UPDATE_EVERY
            if not self.cfg.get("auto_update", True) or not due:
                return
        if self.update_check is not None and self.update_check.isRunning():
            return
        if manual:
            self.settings_page.check_btn.setEnabled(False)
            self.settings_page.upd_status.setText("Checking…")
        self.update_check = UpdateCheck()
        self.update_check.done.connect(lambda res, m=manual: self.on_update_check(res, m))
        self.update_check.start()

    def on_update_check(self, res, manual: bool) -> None:
        page = self.settings_page
        if res is None:
            page.show_update_state("Couldn't reach PyPI to check — are you online?"
                                   if manual else page.upd_status.text(), bool(self.updates))
            return
        self.cfg["last_update_check"] = time.time()
        self.updates = res
        self.cfg["update_pending"] = bool(res) and bool(self.cfg.get("auto_update", True))
        save_config(self.cfg)
        self.check_tools()
        if res:
            page.show_update_state(f"Available: {describe_updates(res)}.", True)
            self.on_log(f"ℹ Update available: {describe_updates(res)}")
            self.maybe_auto_update()
        else:
            page.show_update_state("Everything is up to date." if manual else "", False)

    def maybe_auto_update(self) -> None:
        """Sitting in the tray with nothing to do: install it now, quietly."""
        if (self.updates and self.cfg.get("auto_update", True)
                and not self.isVisible() and not self.busy()):
            self.on_log("ℹ Installing the update while YTGrab is idle in the tray")
            self.restart_app(update=True)

    def update_now(self) -> None:
        if self.busy():
            self.footer.setText("Let the downloads finish (or Stop them) first — "
                                "updating restarts YTGrab.")
            self.settings_page.upd_status.setText(
                "Downloads are running — it'll install when YTGrab next starts.")
            return
        self.banner_btn.setEnabled(False)
        self.banner_label.setText("Restarting to install the update…")
        self.restart_app(update=True)

    def install_ffmpeg(self) -> None:
        if os.name != "nt":
            QMessageBox.information(
                self, "ffmpeg",
                "Install ffmpeg with your package manager, then restart YTGrab.")
            return
        self.banner_btn.setEnabled(False)
        self.fetcher = FfmpegFetcher()
        self.fetcher.progress.connect(self.banner_label.setText)
        self.fetcher.done.connect(self.tool_done)
        self.fetcher.start()

    def install_aria2(self) -> None:
        self.banner_btn.setEnabled(False)
        self.installer = Aria2Installer()
        self.installer.progress.connect(self.banner_label.setText)
        self.installer.done.connect(self.tool_done)
        self.installer.start()

    def install_impersonation(self) -> None:
        if self.running_jobs():
            self.footer.setText("Let the current downloads finish (or Stop them) "
                                "first — installing needs a restart.")
            return
        self.banner_btn.setEnabled(False)
        self.imp_installer = ImpersonationInstaller()
        self.imp_installer.progress.connect(self.banner_label.setText)
        self.imp_installer.done.connect(self.impersonation_done)
        self.imp_installer.start()

    def impersonation_done(self, ok: bool, msg: str) -> None:
        self.banner_label.setText(msg)
        self.banner_btn.setEnabled(True)
        if ok:
            QTimer.singleShot(900, self.restart_app)

    def restart_app(self, update: bool = False) -> None:
        """New interpreter, so freshly installed packages actually load. The
        new copy waits for this one to exit (port, files) and, with
        update=True, installs the engine update before loading yt-dlp."""
        single = getattr(self, "single", None)
        if single is not None:
            single.close()
        flags = 0
        if os.name == "nt":
            flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                     | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        args = [sys.executable, str(Path(__file__).resolve()), "--wait-pid", str(os.getpid())]
        if update:
            args.append("--update")
        if not self.isVisible():
            args.append("--minimized")
        try:
            subprocess.Popen(args, cwd=str(Path(__file__).resolve().parent),
                             creationflags=flags, close_fds=True)
        except Exception as exc:  # noqa: BLE001
            self.banner_label.setText(f"Installed, but couldn't restart ({exc}) — "
                                      "please reopen YTGrab yourself.")
            return
        self.quit_app(confirm=False)

    def tool_done(self, ok: bool, msg: str) -> None:
        self.banner_btn.setEnabled(True)
        self.footer.setText(msg)
        if ok:
            self.check_tools()
        else:
            self.banner_label.setText(msg)

    # -------------------------------------------------------------- queue
    def add_and_start(self) -> None:
        raw = self.url.text().strip()
        if not raw:
            # nothing typed: the link you just copied is what you meant
            raw = self.clipboard_link()
            if not raw:
                self.footer.setText("Paste a link first.")
                self.url.setFocus()
                return
        urls = [u for u in re.split(r"[\s\n]+", raw) if u.startswith("http")]
        if not urls:
            self.footer.setText("That doesn't look like a link.")
            return
        for u in urls:
            self.enqueue(u)
        self._clip_seen = urls[-1]
        self.url.clear()
        self.persist()

    def enqueue(self, url: str, fmt_key: str | None = None, playlist: bool | None = None,
                extras: dict | None = None, select=None, picked: bool = False) -> None:
        """Queue a link. One that holds several files (an album, a playlist)
        opens the picker first, unless that's turned off or it was already
        picked from (a retry)."""
        rec = self.listing.get(url)
        if rec is not None:                       # its picker is already open
            dlg = rec.get("dialog")
            if dlg is not None:
                dlg.raise_()
                dlg.activateWindow()
            self.footer.setText("That link is already open in the picker.")
            return
        with self._state_lock:
            busy = next((j["id"] for j in self.job_state.values()
                         if j.get("url") == url and j.get("state") in ("queued", "running")),
                        None)
        if busy is not None:
            self.footer.setText("That link is already in the queue.")
            self.on_log("ℹ Skipped a duplicate — that link is already queued or downloading")
            row = self.rows.get(busy)
            if row is not None:
                self.show_page("downloads")
                self.scroll.ensureWidgetVisible(row)
                row.flash()
            return
        fmt_key = fmt_key or self.current_format()
        playlist = self.playlist.isChecked() if playlist is None else playlist
        extras = extras or {}
        if not picked and self.cfg.get("pick_files", True) and holds_several(url, playlist):
            self.list_then_pick(url, fmt_key, playlist, extras)
            return
        self._enqueue_now(url, fmt_key, playlist, extras, select)

    # ------------------------------------------------------------ the picker
    def list_then_pick(self, url: str, fmt_key: str, playlist: bool, extras: dict) -> None:
        """Read what the link holds, and open the picker as soon as there's
        something to show; it fills in while the rest is read."""
        tag = f"list-{self._next_id}-{len(self.listing)}"
        opts = self.job_opts(tag, url, fmt_key, playlist, extras)
        lister = Lister(url, opts, playlist)
        rec = {"lister": lister, "dialog": None, "args": (url, fmt_key, playlist, extras),
               "tag": tag, "n": 0}
        self.listing[url] = rec
        lister.single.connect(lambda u=url: self._listed_single(u))
        lister.opened.connect(lambda t, h, u=url: self._listed_open(u, t, h))
        lister.items.connect(lambda b, u=url: self._listed_items(u, b))
        lister.finished_listing.connect(lambda ok, why, u=url: self._listed_done(u, ok, why))
        self._listers.append(lister)
        lister.finished.connect(lambda lt=lister, t=tag: self._lister_gone(lt, t))
        self.footer.setText(f"Looking at what's in this {host_of(url)} link…")
        lister.start()

    def _lister_gone(self, lister, tag: str) -> None:
        self.drop_cookie_file(tag)
        if lister in self._listers:
            self._listers.remove(lister)

    def _listed_single(self, url: str) -> None:
        rec = self.listing.pop(url, None)
        if rec is not None:
            self._enqueue_now(*rec["args"])

    def _listed_open(self, url: str, title: str, host: str) -> None:
        rec = self.listing.get(url)
        if rec is None:
            return
        dlg = PickerDialog(self, url, title, host)
        rec["dialog"] = dlg
        rec["shown"] = False
        rec["first"] = None
        dlg.chosen.connect(lambda ids, u=url: self._picked(u, ids))
        dlg.rejected.connect(lambda u=url: self._pick_cancelled(u))
        # shown once there's a second file — one file just downloads

    def _show_picker(self, rec: dict) -> None:
        dlg = rec["dialog"]
        rec["shown"] = True
        if not self.isVisible():
            self.show_from_tray()
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        self.footer.setText("Pick what to download — everything is ticked to start with.")

    def _listed_items(self, url: str, batch: list) -> None:
        rec = self.listing.get(url)
        if rec is not None and rec["dialog"] is not None:
            rec["n"] += len(batch)
            if rec["first"] is None and batch:
                rec["first"] = batch[0]
            rec["dialog"].add_items(batch)
            if rec["n"] >= 2 and not rec["shown"]:
                self._show_picker(rec)

    def _listed_done(self, url: str, ok: bool, why: str) -> None:
        rec = self.listing.get(url)
        if rec is None:
            return
        dlg = rec["dialog"]
        if not rec["n"]:
            # nothing to pick from (it failed, or it's empty): the download
            # itself says what's wrong, on its row, as it always has
            self.listing.pop(url, None)
            if dlg is not None:
                dlg.blockSignals(True)
                dlg.close()
            self._enqueue_now(*rec["args"])
            return
        if rec["n"] == 1 and not rec.get("shown"):
            # just one thing there: no question to ask
            self.listing.pop(url, None)
            rec["lister"].stop()
            if dlg is not None:
                dlg.blockSignals(True)
                dlg.close()
            first = rec.get("first") or {}
            link, fmt_key, playlist, extras = rec["args"]
            inner = first.get("url") or ""
            if first.get("kind") == "album" and inner.startswith("http") and inner != link:
                # one album behind the link (a post with one Bunkr link): pick
                # from that album instead
                self.enqueue(inner, fmt_key, playlist, extras)
            else:
                self._enqueue_now(*rec["args"])
            return
        if dlg is not None:
            if not rec.get("shown"):
                self._show_picker(rec)
            dlg.done_reading(ok, why)

    def _picked(self, url: str, ids) -> None:
        rec = self.listing.pop(url, None)
        if rec is None:
            return
        lister = rec["lister"]
        lister.stop()
        ready = lister.prepared() if gdl_first(rec["args"][0]) == "instagram" else None
        self._enqueue_now(*rec["args"], select=ids, prepared=ready)

    def _pick_cancelled(self, url: str) -> None:
        rec = self.listing.pop(url, None)
        if rec is None:
            return
        rec["lister"].stop()
        self.footer.setText("Nothing downloaded — the picker was closed.")

    def job_opts(self, key, url: str, fmt_key: str, playlist: bool, extras: dict) -> dict:
        """yt-dlp's options for a link: format, login, headers. A login that
        came from the extension is written to a cookie file kept under `key`
        until drop_cookie_file(key)."""
        kind = album_kind(url)
        if kind:
            playlist = kind == "album"
        cookies = extras.get("cookies") or []
        cf_host = host_of(url) in self.cfg.get("impersonate_hosts", [])
        # a Cloudflare pass (cf_clearance) only works from something that
        # looks like the browser it was issued to — go in as Chrome at once
        cf_pass = any(c.get("name") == "cf_clearance" for c in cookies)
        opts = build_opts(self.cfg, fmt_key, playlist, self.cookies.currentText(),
                          turbo=self.turbo.isChecked(),
                          impersonate=(cf_host or cf_pass) and impersonation_available(),
                          album=bool(kind), url=url)
        if cookies:
            path = write_cookie_file(key, cookies)
            if path:
                opts["cookiefile"] = path
                opts.pop("cookiesfrombrowser", None)   # the browser's own is better
                self.cookie_files[key] = path
        hdrs = dict(opts.get("http_headers") or {})
        if extras.get("user_agent"):
            hdrs["User-Agent"] = extras["user_agent"]
        if extras.get("referer"):
            hdrs["Referer"] = extras["referer"]
        if hdrs:
            opts["http_headers"] = hdrs
        return opts

    def _enqueue_now(self, url: str, fmt_key: str, playlist: bool, extras: dict,
                     select=None, prepared=None) -> None:
        job_id = self._next_id
        self._next_id += 1
        select = set(select) if select else None
        self.job_args[job_id] = (url, fmt_key, playlist, dict(extras), select)
        # a Bunkr album link means the whole album, whatever the playlist
        # box says; its files come down as uploaded, so no format applies
        kind = album_kind(url)
        if kind:
            playlist = kind == "album"
        shown = {"album": "Album · original files",
                 "file": "File · as uploaded"}.get(kind, fmt_key)
        if select:
            shown = f"{len(select)} picked · {shown}"
        row = QueueRow(job_id, url, shown, self)
        self.rows[job_id] = row
        self.qlay.insertWidget(self.qlay.count() - 1, row)
        self.set_job_state(job_id, title=url, status="Waiting in the queue", state="queued",
                           pct=0, url=url, fmt=shown)
        cookies = extras.get("cookies") or []
        opts = self.job_opts(job_id, url, fmt_key, playlist, extras)
        if prepared:
            opts["ytgrab_prepared"] = prepared     # the picker's list: not read twice
        if select:
            opts["ytgrab_select"] = sorted(select)
            self.on_log(f"ℹ Downloading {len(select)} picked item"
                        f"{'s' if len(select) != 1 else ''} from {host_of(url)}")
        if kind == "album":
            self.on_log("ℹ Bunkr album — every file goes into the album's own "
                        "folder, saved exactly as uploaded")
        # a raw stream picked in the extension is called "master.m3u8" or
        # "video.mp4" — name the file after the page it came from instead
        if extras.get("kind") == "stream" and extras.get("title") and not playlist \
                and not kind:
            opts["outtmpl"] = {"default": os.path.join(
                self.cfg["download_dir"], safe_filename(extras["title"]) + ".%(ext)s")}
            row.set_title(extras["title"])
            self.set_job_state(job_id, title=extras["title"])
        if extras.get("items"):
            # a post / page read in the browser: its files, as uploaded, in a
            # folder named after the thread
            opts = make_album_opts(opts, self.cfg["download_dir"], lazy=True)
            label = extras.get("title") or host_of(url)
            row.set_title(label)
            self.set_job_state(job_id, title=label)
            self.on_log(f"ℹ {len(extras['items'])} media link"
                        f"{'s' if len(extras['items']) != 1 else ''} read from the page "
                        "in your browser")
        if cookies:
            site = gdl_first(url)
            names = {str(c.get("name")) for c in cookies}
            if site and not names & set(AUTH_COOKIES[site]):
                self.on_log(f"⚠ Cookies came from your browser, but no {SITE_NAMES[site]} "
                            f"login among them — log in to {SITE_NAMES[site]} in that browser")
            else:
                self.on_log(f"ℹ Using your browser login for {host_of(url)} "
                            f"({len(cookies)} cookies)")
        elif gdl_first(url):
            self.on_log(f"ℹ No login came with this link — {SITE_NAMES[gdl_first(url)]} "
                        "may need one (send it from the extension)")
        thumb = extras.get("thumb")
        if isinstance(thumb, str) and thumb.startswith("http"):
            self.on_thumb(job_id, thumb)
        if self.hero_id is None or not self.running_jobs():
            self.set_hero(job_id)
        self.jobq.put((job_id, url, opts, self.cfg["download_dir"],
                       bool(self.cfg.get("clean_on_stop", True))))
        self.stop.setEnabled(True)
        self.refresh_counts()
        self.update_hero()
        QTimer.singleShot(60, lambda: self.scroll.verticalScrollBar().setValue(
            self.scroll.verticalScrollBar().maximum()))

    def remove_row(self, row: QueueRow) -> None:
        if self.cancel_job(row.job_id):
            return
        if row.state() == "queued":
            # still waiting in the queue: make sure no worker picks it up
            self.skip_ids.add(row.job_id)
            self.drop_cookie_file(row.job_id)
        self.rows.pop(row.job_id, None)
        with self._state_lock:
            self.job_state.pop(row.job_id, None)
        row.setParent(None)
        row.deleteLater()
        if self.hero_id == row.job_id:
            self.set_hero(max(self.rows) if self.rows else None)
        self.refresh_counts()

    def clear_finished(self) -> None:
        for jid, row in list(self.rows.items()):
            if row.state() in ("done", "error"):
                self.rows.pop(jid, None)
                with self._state_lock:
                    self.job_state.pop(jid, None)
                row.setParent(None)
                row.deleteLater()
        if self.hero_id is not None and self.hero_id not in self.rows:
            self.set_hero(max(self.rows) if self.rows else None)
        self.refresh_counts()

    def stop_all(self) -> None:
        while True:                                   # drop whatever is waiting
            try:
                dropped = self.jobq.get_nowait()
            except queue.Empty:
                break
            self.drop_cookie_file(dropped[0])
        for w in self.all_workers():                  # kill what's running
            w.cancel_current()
        for job_id, row in self.rows.items():
            if row.state() == "queued":
                row.set_done(False, "Cancelled")
                self.set_job_state(job_id, state="error", status="Cancelled")
        self.footer.setText("Stopping…")
        self.refresh_counts()

    # ------------------------------------------------------------ signals
    def record_stats(self, job_id: int, ok: bool) -> None:
        """Count what a finished job saved: its file, or the album folder's
        new files since the job started."""
        with self._state_lock:
            st = dict(self.job_state.get(job_id, {}))
        path, start = st.get("path"), self.started_at.pop(job_id, None)
        if not path or start is None:
            return
        files = []
        try:
            pth = Path(path)
            if pth.is_file():
                if pth.stat().st_mtime >= start - 5:
                    files = [str(pth)]
            elif pth.is_dir():
                for f in pth.rglob("*"):
                    if f.is_file() and not f.name.endswith((".part", ".ytdl", ".aria2")) \
                            and f.stat().st_mtime >= start - 5:
                        files.append(str(f))
        except OSError:
            return
        from yt_dlp.utils import unsmuggle_url
        self.stats.record(files, host_of(unsmuggle_url(st.get("url") or "")[0]),
                          album=bool(len(files) > 1))
        self.refresh_stats()

    def on_started(self, job_id: int) -> None:
        self.started_at[job_id] = time.time()
        row = self.rows.get(job_id)
        if row:
            row.set_progress(0, "Starting…")
        self.set_job_state(job_id, status="Starting…", state="running")
        self.stop.setEnabled(True)
        self.ring.set_busy(True)
        self.footer.setText("Downloading…")
        self.set_hero(job_id)
        self.refresh_counts()

    def on_title(self, job_id: int, title: str) -> None:
        row = self.rows.get(job_id)
        if row:
            row.set_title(title)
        self.set_job_state(job_id, title=title)
        if job_id == self.hero_id:
            self.update_hero()

    def on_progress(self, job_id: int, pct: float, text: str) -> None:
        row = self.rows.get(job_id)
        if row:
            row.set_progress(pct, text)
        self.set_job_state(job_id, pct=int(pct), status=text, state="running")
        if job_id == self.hero_id:
            self.update_hero()

    def on_saved(self, job_id: int, path: str) -> None:
        self.set_job_state(job_id, path=path)

    def on_finished(self, job_id: int, ok: bool, msg: str) -> None:
        self.drop_cookie_file(job_id)
        if self.app_update_wanted:
            QTimer.singleShot(1500, lambda: self.app_update_wanted and not (
                self.running_jobs() + self.jobq.qsize()) and self.apply_app_update())
        QTimer.singleShot(300, lambda j=job_id, o=ok: self.record_stats(j, o))
        # a playlist or album comes back with its own count already
        if ok and msg == "Done":
            msg = ("Already in your folder — skipped"
                   if self.notes.get(job_id) == "already" else "Saved to your folder")
        row = self.rows.get(job_id)
        if row:
            row.set_done(ok, msg)
        self.set_job_state(
            job_id, pct=100 if ok else 0, state="done" if ok else "error",
            status=msg)
        # the card stays on what just finished unless something else is going
        if job_id == self.hero_id or not self.running_jobs():
            self.set_hero(job_id)
        self.refresh_counts()
        if self.tray and not self.isVisible():
            self.tray.showMessage(
                APP_NAME,
                ("✓ " if ok else "✖ ") + (self.job_state.get(job_id, {}).get("title")
                                          or "")[:70],
                QSystemTrayIcon.Information, 3000)

    def on_note(self, job_id: int, kind: str) -> None:
        row = self.rows.get(job_id)
        if kind == "album":
            # a picture / file host read by gallery-dl: it's an album now
            if row:
                row.set_badge("album")
            self.set_job_state(job_id, fmt="Album · original files")
            if job_id == self.hero_id:
                self.update_hero()
        elif kind == "already":
            self.notes[job_id] = "already"
            if row:
                row.set_progress(100, "Already in your folder")
        elif kind == "impersonated":
            host = host_of(self.job_state.get(job_id, {}).get("url", ""))
            hosts = self.cfg.setdefault("impersonate_hosts", [])
            if host and host not in hosts:
                hosts.append(host)
                save_config(self.cfg)
                self.on_log(f"ℹ {host} remembered — next time it goes straight "
                            "in as a browser")
        elif kind == "need_impersonation":
            self.need_impersonation = True
            self.check_tools()
        elif kind == "noplaylist":
            msg = ("This link holds more than one file — switch on “Whole playlist” "
                   "to grab them all.")
            self.footer.setText(msg)
            self.on_log("ℹ " + msg)

    def on_idle(self) -> None:
        if self.running_jobs():
            return
        self.stop.setEnabled(False)
        self.ring.set_busy(False)
        done = sum(1 for r in self.rows.values() if r.state() == "done")
        self.footer.setText(f"Idle · {done} finished this session")
        self.update_hero()
        QTimer.singleShot(3000, self.maybe_auto_update)

    # ------------------------------------------------------------ dnd/close
    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasText() or e.mimeData().hasUrls():
            e.acceptProposedAction()
            self.grab_card.set_outlined(True)             # "drop it here"

    def dragLeaveEvent(self, e) -> None:
        self.grab_card.set_outlined(False)

    def dropEvent(self, e) -> None:
        self.grab_card.set_outlined(False)
        text = e.mimeData().text().strip()
        if not text and e.mimeData().hasUrls():
            text = " ".join(u.toString() for u in e.mimeData().urls())
        if text:
            self.show_page("downloads")
            self.url.setText(text)
            self.add_and_start()

    def closeEvent(self, e) -> None:
        try:
            self.cfg["geometry"] = bytes(self.saveGeometry().toBase64()).decode()
            self.persist()
        except Exception:
            pass

        # hide to tray instead of quitting, so the extension stays usable
        if self.tray and self.cfg.get("tray", True) and not self._really_quit:
            e.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.showMessage(
                    APP_NAME,
                    "Still running in the tray — the browser extension can "
                    "reach it. Right-click the tray icon to quit.",
                    QSystemTrayIcon.Information, 4000)
            return
        if not self._really_quit and self.busy():
            n = self.running_jobs() + self.jobq.qsize()
            if QMessageBox.question(
                    self, APP_NAME,
                    f"{n} download{'s are' if n != 1 else ' is'} still going. Close and "
                    f"stop {'them' if n != 1 else 'it'}?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                e.ignore()
                return

        for w in self.all_workers():
            w.shutdown()
        for w in self.all_workers():
            w.wait(1500)
        for t in list(self._listers):              # pickers still reading a link
            t.stop()
        for t in list(self._listers):
            t.wait(800)
        purge_cookie_files()
        self.art_loader.shutdown()
        try:
            self.api.stop()
            self.api.wait(1000)
        except Exception:
            pass
        if self.tray:
            self.tray.hide()
        e.accept()


def main() -> None:
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "ytgrab.app.1")
        except Exception:
            pass

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    if "--export-icon" in sys.argv:
        # for the Mac setup: the icon as a 1024px PNG, made into an .icns there
        out = sys.argv[sys.argv.index("--export-icon") + 1]
        img = opal_mark(512).toImage()
        img.setDevicePixelRatio(1)
        img.save(out)
        return

    # started by a restart: the old copy has to be gone first
    if "--wait-pid" in sys.argv:
        try:
            wait_for_exit(int(sys.argv[sys.argv.index("--wait-pid") + 1]))
        except (IndexError, ValueError):
            pass

    # Already running (maybe hidden in the tray)? Bring that one forward
    # instead of starting a second copy that fights it for the extension.
    if hand_over_to_running_instance(show="--minimized" not in sys.argv):
        sys.exit(0)
    load_fonts()
    apply_theme(app)
    app.setWindowIcon(make_icon())

    # a newer yt-dlp / gallery-dl found last time goes in now, before either
    # is loaded
    apply_pending_update(app, quiet="--minimized" in sys.argv)

    try:
        import yt_dlp  # noqa: F401
    except Exception:
        QMessageBox.critical(
            None, APP_NAME,
            "yt-dlp isn't installed.\n\nRun Setup.bat once, or:\n"
            "pip install yt-dlp PySide6",
        )
        sys.exit(1)
    ensure_cancel_class()

    w = Main()

    from PySide6.QtNetwork import QLocalServer
    single = QLocalServer()
    QLocalServer.removeServer(instance_key())       # stale pipe from a crash
    single.listen(instance_key())

    def on_knock() -> None:
        conn = single.nextPendingConnection()
        if conn is None:
            return
        conn.waitForReadyRead(300)
        if bytes(conn.readAll()).strip() == b"show":
            w.show_from_tray()
        conn.disconnectFromServer()

    single.newConnection.connect(on_knock)
    w.single = single
    if w.tray is not None:
        # closing the window only hides it; the tray menu quits for real
        app.setQuitOnLastWindowClosed(False)
    if "--minimized" not in sys.argv or w.tray is None:
        w.show()
        if MOTION["on"]:
            Splash(w.backdrop)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
