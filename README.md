# YTGrab

Grab any video you can see. Paste a link → pick a format → Download. It knows
YouTube and 1,800+ other sites by name, downloads **whole albums from file and
picture hosts** (Bunkr, GoFile, Pixeldrain, Filester, Cyberdrop, Saint, jpg5,
imgbox, Erome, Kemono and hundreds more) from just the album link, saves plain
file links as they are, and for everything else it reads the page itself and
finds the video stream the player uses. The browser extension goes further: it
looks at what the page is actually playing and lets you pick it.

Runs on **Windows and macOS** from this one repo. Both copies update themselves
from GitHub: push a new version here and every computer offers it within half
an hour (see [Updates](#updates)).

## Install on Windows (one time)

1. Clone the repo somewhere that isn't Program Files (YTGrab writes a `.venv`
   next to itself), e.g. in PowerShell:
   `git clone https://github.com/bobocelli/everything-grabber.git C:\Tools\YTGrab`
   — Git asks you to sign in to GitHub the first time (the repo is private).
2. Double-click **Setup.bat**.
3. When the app opens, click **Install ffmpeg** in the bar on Home (one click,
   ~100 MB, needed for 1080p+ merging and MP3/WAV).
4. Click the folder line under the link box and pick where downloads go.

Setup.bat also puts a **YTGrab** shortcut on your Desktop. After that, launch it
from the shortcut or `YTGrab.bat`.

## Install on a Mac (one time)

1. Install **Homebrew** if you haven't: the one-line command on
   [brew.sh](https://brew.sh), in Terminal.
2. Sign in to GitHub on the Mac (the repo is private), and get the code:
   ```
   brew install gh
   gh auth login
   gh repo clone bobocelli/everything-grabber ~/YTGrab
   ```
   `gh auth login` also lets YTGrab look for updates later without asking.
3. Run the setup:
   ```
   cd ~/YTGrab && ./setup.sh
   ```
   It installs Python, ffmpeg and aria2 with Homebrew, makes the private Python
   environment, and puts **YTGrab.app** in `~/Applications` (drag it to the
   Dock). It opens YTGrab when it's done.

On the Mac YTGrab lives in the **menu bar** when its window is closed, and
*Settings → Window → Start when you log in* starts it with the Mac.

## The browser extension (optional)

A private, unpacked extension — it never goes near the Chrome Web Store, nobody
else can install it, and it only talks to YTGrab on your own computer. It works
in any Chromium browser: Chrome, Edge, Brave, Arc, Helium and the like, on
Windows and on the Mac.

1. Open `chrome://extensions` (or your browser's extensions page).
2. Turn on **Developer mode**, top right.
3. **Load unpacked** → pick the `extension` folder from this package.
4. In YTGrab, open the **Settings** tab → **Pair with extension**.
5. Click the YTGrab icon in the toolbar → **Connect**. Done, once and for all.

Pin the icon to the toolbar and `Ctrl+Shift+Y` opens it from anywhere. The
two buttons in the popup's header bring YTGrab forward and open the download
folder, and every running download in *Activity* has its own × to stop it.

**What to grab.** When you open the popup it looks at the page and lists what it
found:

- **Let YTGrab find it** — the default, and right almost always: YouTube and the
  1,800+ sites yt-dlp knows, plus any page YTGrab can read on its own.
- **HLS / DASH stream** — the playlist the page's player is streaming from. Pick
  this when a site refuses YTGrab but plays fine in your browser.
- **Video file** — an .mp4/.webm the page loaded, with its resolution and length
  when the player knows them. Previews and hover clips sink to the bottom.
- **Embedded player** — a player the page borrowed from another site.

The popup also tells you when a video is **DRM-protected** (encrypted — nothing
can save those, not YTGrab, not IDM), and when a player streams in pieces and you
need to press play first so there's a stream to catch.

Right-clicking a link or a page gives **Send to YTGrab (video)** and **(MP3)**.

Keep the `extension` folder where it is — Chrome loads it from that path every
time it starts. After updating YTGrab, click the ↻ reload icon on the YTGrab card
in `chrome://extensions`.

### How it works / why it's safe

The extension can't run programs, so it talks to a tiny service inside YTGrab on
`127.0.0.1`. That service is local-only (nothing is exposed to the internet),
every request needs a secret token, the token is only handed out during the
90-second pairing window you open yourself, and downloads can only be requested
by an extension — not by any website you visit.

## Any site, not just the known ones

When yt-dlp doesn't recognise a page, YTGrab doesn't give up: it reads the page
and hunts for stream playlists and video files — including ones hidden inside the
player's script or encoded into the page — then tries them best first (full
streams before single qualities, 1080 before 480, previews and trailers last). The
file is named after the page's title, not "master.m3u8".

If that finds nothing, the message says so plainly and points you to the
extension, which can see what the player loads once it's playing.

## Using it

- Paste a link and hit **Download** (or just press Enter). With the box empty,
  **Download uses the link in your clipboard** — copy, switch to YTGrab, click.
  Coming back to the window with a fresh link copied fills it in for you.
- You can also **drop a link anywhere on the window** (the link panel lights up),
  or use **Paste & download** on the billboard, or the tray menu's *Download
  the link in the clipboard*.
- Paste **several links at once** (separated by spaces or newlines) — they all
  go into the queue and download one after another.
- **Video / Audio**, then the quality: each remembers its own last choice.
- **Whole playlist** off = only that one video even if the URL has `&list=`.
  On = the playlist into a subfolder named after it — after you've picked
  which of its videos you want (see below).
- The billboard at the top shows **what's happening now**: ready, the percentage
  while it downloads (with Stop), *Saved* (Show in folder / Open), or *Didn't
  work* (Try again / Show log). The window title shows the percentage too, so you can follow it
  from the taskbar.
- **Each row** has the actions that make sense for it: **Show in folder** when
  it's done (or double-click the row), **Try again** when it failed (same link,
  same options), and stop/remove. Right-click for *Open*, *Copy link*, *Copy the
  error*, *Open the page in your browser*.
- Pasting a link that's **already in the queue** points at its row instead of
  adding it twice.
- **Log** at the right of the QUEUE header reveals what yt-dlp is actually
  doing; that's the thing to copy if something fails.
- Quitting while downloads are running asks first.

**Shortcuts:** `Enter` download · `Ctrl+L` jump to the link box · `Esc` clear
it · `Ctrl+Shift+V` paste and download · `Ctrl+1` / `Ctrl+2` Downloads /
Settings. **Open folder** sits at the right of the header on every page.

**Cookies** (in *Settings → Sources & logins*): leave on `None`. Switch it to
the browser you're signed into if YouTube says *"sign in to confirm you're not
a bot"*, or for age-restricted / members-only videos. Close that browser first —
Chrome locks its cookie database while running. Usually the extension is the
better way to bring a login along.

## Albums from file and picture hosts

Paste an album, folder or gallery link from a file host and hit Download —
you don't need to know which hosts are supported. That's all:

- **You pick what comes down.** A link that holds several files (an album, a
  folder, a profile, a playlist) opens a list of what's in it first: every file
  with its picture, name, type, **size** and **length**, and the total. It opens
  as soon as the first files are read and fills in while the rest is.
  - Everything starts ticked, so **Download all** is still one click.
  - Want 10 videos out of a 30 GB album? **None**, then click the ones you
    want — a click anywhere on a row ticks it; Shift/Ctrl-click to select a
    run and **Space** to flip them all. Sort by size or length, or search by
    name. The footer keeps the count and the size of what's picked ("10 of
    214 picked · 4.2 GB").
  - **By type:** when a link mixes kinds of file, a box per kind sits above the
    list — ☑ Videos 12 ☑ GIFs 3 ☑ Pictures 40. Untick one and those are left
    out (and out of the list); tick it again and they're all back. Only
    videos, only pictures, videos + GIFs — two clicks at most. Redgifs count
    as GIFs.
  - **One file, no question:** the list only opens once a link turns out to
    hold two or more things. A link with a single file just downloads; a post
    whose only content is one album opens that album's list instead.
  - Picked files still go into the album's folder and stay **one row**
    ("3 of 10 picked: clip"); **Try again** fetches the same pick, not the
    whole album.
  - For a profile of albums (Erome, Kemono…) the list shows the albums —
    each one's title and cover are read from its page as you look — and
    picking one brings everything in it.
  - Don't want to be asked? Tick *Don't ask again* in the list, or turn it off
    in *Settings → Downloads* ("Let me pick the files…") — then album links
    come down whole straight away. Single videos and files never ask.
- **The files come down** into a folder named after the album, each under the
  name it was uploaded with. The "Whole playlist" box doesn't matter here — an
  album link always opens the whole album.
- **Originals, untouched.** Videos, pictures and audio are saved exactly as
  uploaded; the format picker doesn't apply. Zips, PDFs and other files in the
  album come along too.
- **One row for the album**, with its name and an ALBUM badge, the file it's on
  ("6 of 17: clip") and how far through the *whole album* it is.
- **Paste it again later to update it.** Files you already have are skipped, so
  with **Download all** only what's new in the album comes down — the row ends
  with e.g. "Saved 2 files · 15 already in your folder".
- A single file link (`bunkr.cr/f/…`, `pixeldrain.com/u/…`, `filester.me/d/…`)
  works too and fetches just that file.
- **Stop** stops the album between two files, and (with the cleanup setting on)
  deletes the half-done one.
- Videos use Turbo (4 connections — file hosts refuse more); pictures and small
  files skip it, because starting it costs more than the file (a 91-picture
  album: 80 s with it, 10 s without).

**How it decides.** Sites yt-dlp has a reader for (YouTube, Twitter, Reddit,
Imgur, Vimeo… 1,800 of them) go to yt-dlp as always. Bunkr goes through
YTGrab's own reader. Everything else that **gallery-dl** knows — hundreds of
file, picture and fan sites — goes to gallery-dl. And when yt-dlp knows a site
but finds no video there (an Imgur album of pictures, a picture post), gallery-dl
gets a turn before YTGrab gives up.

**Tested for real** (downloads checked byte for byte): Bunkr albums and files,
Filester files and folders, Saint and Turbo albums, Cyberfile, Catbox albums
(including a zip in one), imgbb albums, pixhost and postimg galleries, imgbox
galleries, Imgur albums, Erome albums, Kemono and Coomer posts, and MediaFire
files.

**Should work, not tested** (no public link to test with): GoFile, Pixeldrain,
Cyberdrop, jpg5/jpg6 (it answered with a bot check from here — sending the page
from the extension brings your browser's pass along).

**X (Twitter):**
- **A profile** (`x.com/name` or `x.com/name/media`) opens the picker with every
  video and picture on its Media tab: the date and what the post says, the
  length of each video, a preview of each picture. Pick some, or take them all.
- **A post** (`x.com/name/status/…`) downloads whatever is in it — every video
  and picture — straight away, no picker.
- Files land in a folder named after the account, called `<post id>_<n>`, so
  pasting the profile again later only fetches the new ones.
- X shows profiles only to logged-in people: **send the page from the YTGrab
  extension while logged in to X** (the popup offers "Videos and pictures on
  this profile" / "Everything in this post"). A post that can't be read that
  way still gets its videos through yt-dlp's own X reader.
- (Not tested yet.)

**SimpCity (and other XenForo forums gallery-dl knows):** YTGrab reads the
posts themselves — pictures and videos uploaded straight into a post,
attachments, GIFs — plus the albums the posts link to (Bunkr, GoFile,
Pixeldrain, jpg5…). It leaves out links that aren't media: someone's
Instagram / X / OnlyFans, a YouTube channel, a Kemono creator page, other
threads.
- **A page link** (`…/threads/name.123/page-7`) → just that page's posts.
- **A thread link** (`…/threads/name.123/`) → the whole thread, first page to
  last (the list fills in as it's read).
- **A post** — the link from *Share this post* (`…/threads/name.123/post-456`
  or `…/posts/456/`) → just that post.
- In the extension the popup offers all three: *Everything in this post* (when
  you're on one), *Media on this page* (the default), *The whole thread*.
- **This post / this page are read in your browser.** SimpCity has a bot check
  that stops programs loading its pages, and YTGrab doesn't try to get round
  it. Instead the extension reads the media links off the page you're looking
  at (your browser already passed the check) and sends those; YTGrab
  downloads the files from where they're hosted (jpg5, Bunkr, Redgifs…).
  *The whole thread* has YTGrab load every page itself, so the bot check can
  stop it — take a big thread page by page instead.
- Pictures uploaded to SimpCity itself (attachments) are fetched from
  SimpCity with your login; if its bot check refuses those, open them in the
  browser.
- Press **ALLOW** in the extension once on simpcity.cr so your login goes along.

**Folders:** anything that brings more than one file gets a folder of its own —
an album, a profile (X: the account's name), a forum post or page (the thread's
title), a post with several videos. Only a single video or file lands straight
in your download folder.

**Mega:** folder and file links work (`mega.nz/folder/…#key`, `mega.nz/file/…#key`)
— the key after `#` has to be in the link. A folder opens the picker with every
file's name and size; files are decrypted as they download, resume where they
stopped, and land in a folder named after the Mega folder (files from
subfolders keep the subfolder in their name). Mega limits free downloads to a
few GB every few hours per connection: when that's used up YTGrab says so —
wait, then press Try again (what's already saved is skipped).

**Not supported:** Google Drive folders, KrakenFiles, BuzzHeavier — none of the
tools has a reader for them yet.

### Plain file links, and "Download" buttons

- A link straight to a file — a `.zip`, a PDF, an installer — is saved as it is,
  under its real name, instead of being mistaken for a video.
- A page with an ordinary **Download** button that no reader knows (MediaFire,
  and many small hosts work like that) — YTGrab follows the button and saves
  the file behind it. It only follows links the page itself marks as its
  download, never just any link that ends in `.pdf`.

Bunkr, the file hosts and gallery-dl change all the time; the automatic updates
(below) keep gallery-dl and yt-dlp current, and if Bunkr changes its site
YTGrab's own reader hands over to gallery-dl.

## Formats

| Choice | What you get |
|---|---|
| Video · Best quality | Highest available video + audio, muxed to MP4 |
| Video · 2160p / 1440p / 1080p / 720p / 480p | Capped at that height (or the closest below) |
| Audio · MP3 320 / 192 | Re-encoded MP3, tags + chapters embedded |
| Audio · M4A | Grabs YouTube's native AAC stream, no quality loss from re-encoding |
| Audio · Opus | Native stream, smallest files, best quality-per-byte |
| Audio · WAV / FLAC | Lossless containers (note: the *source* is still lossy) |

## Speed

The number YTGrab shows is the **current** rate over the last few seconds. (yt-dlp's
own figure is the average since the download began, which crawls upward for minutes
after a slow start and makes a fast download look broken — that's not what you see
here.)

**Turbo** is on by default. It hands the download to aria2c, which pulls the file
over 16 connections at once — the fix for hosts that cap each single connection.
YouTube is left out on purpose: yt-dlp's own downloader is faster there (see
below).
If aria2c isn't installed, a bar at the top offers to install it in one click.

(Bunkr is the exception: its servers start answering "too many requests" when
an album opens 16 connections file after file, so albums use 4 per file —
which already fills a gigabit line from them.)

On Windows, Turbo also no longer makes aria2c write zeros over the whole file
before it starts (its default needs admin rights and falls back to that) — that
alone roughly doubled the speed in testing.

What Turbo can't do is beat the host. 16 is aria2's hard ceiling for connections
to one server, and most file hosts cap what one IP gets anyway, so a single file
at 6–8 MB/s is often simply that host's limit — no downloader gets more out of it.
(Tools like IDM open up to 32 connections, which is why they occasionally edge
ahead, but the same ceiling applies.) Where you *can* win back throughput is
across files: **Settings → Files downloading at once** runs 2 (default) to 4
downloads in parallel, so a post or playlist finishes several times sooner even
though each individual file crawls.

**A file you already have is skipped**, not re-downloaded, and the row says
"Already in your folder — skipped" instead of finishing suspiciously fast. Delete
the file first if you want a fresh copy.

**Only got one file from a post with several?** That's the **Whole playlist**
checkbox — off means "just this one video". YTGrab now tells you in the footer
when a link holds more than one file.

## YouTube speed, and why a browser grabber can be faster

**Turbo is skipped for YouTube.** yt-dlp's own downloader asks YouTube for the
file in 10 MB pieces, which YouTube serves at full speed; plain requests like
aria2c's are held to about playback speed. Measured here: a 1080p video at
32–73 MB/s without Turbo against 18 MB/s with it, and a 19-second clip in 2 s
instead of 33.

YouTube pins its rate limit to the media link it hands out. A download manager
hooked into your browser reuses the link the *player* already negotiated, which
usually isn't throttled — that's the trick, not the connection count. yt-dlp asks
YouTube itself, and which of YouTube's apps it asks as changes what it gets.

Which of YouTube's apps we ask as used to change this a lot. It changes less now:
YouTube wants a **PO token** for most clients, and without one they return no
formats at all. **Settings → Find the fastest YouTube source…** measures each of
them against **Auto** (what you already use) on one connection, and only switches
you if something clearly beats it — usually nothing does, and that's not a fault
in the app.

A client you pick is a *preference*, not a lock: yt-dlp's own strategy stays on
the end of the list, so a client that stops working can't break a download.

yt-dlp tracks YouTube's changes closely and a month-old copy is often the whole
problem — which is why YTGrab now keeps it up to date by itself (see *Updates*).

YouTube also makes downloaders solve a JavaScript puzzle. yt-dlp does that with
Deno, Node.js or Bun, whichever is on the PC (Node is the one most people
already have). Without any of them it falls back to YouTube apps that don't
need it — that works today, but it's the first thing YouTube breaks.

## Sites that refuse the download

Some sites answer with "access denied" (HTTP 403) — Cloudflare's bot check, a
login wall, or a server that dislikes downloaders. YTGrab retries those once on
its own, as a regular Chrome and saying which page the video came from. If that
works it remembers the site.

**When that isn't enough, send the link from the browser extension.** Your
browser has already passed the site's checks and is logged in; the extension can
bring that along. The first time on a site, the popup asks **Use your login on
site.com? → Allow** (Chrome shows its own permission prompt, once per site).
After that, links from that site go out with your login and the site's
bot-check pass, and YTGrab goes in as Chrome to match.

Why not the **Cookies** dropdown? On Windows, Chrome, Edge and Brave encrypt
their cookies so that other programs — yt-dlp included — can't read them, and
yt-dlp has no fix planned. Firefox still works there; for Chromium browsers the
extension is the way.

The extension only ever reads cookies for sites you've allowed, only when you
send a link from them, and only to hand them to YTGrab on your own PC. YTGrab
keeps them in a temporary file for that one download and deletes it the moment
the download ends (and on startup, in case of a crash). You can take a site's
access back any time: right-click the extension icon → *This can read and change
site data*, or chrome://extensions → YTGrab → Details → Site access.

Errors in the queue are written in plain language. The log keeps a short
technical tag (like `[HTTP 403]`) next to each one for when you need it.

## Updates

**YTGrab itself, from GitHub.** Every copy is a checkout of this repo. About 20
seconds after it starts, and then every half hour, YTGrab asks GitHub whether
there's a newer version. When there is:

- a pop-up shows the new version and what changed (the commit messages), with
  **Update & restart** and **Later**; a tray / menu-bar notification goes with
  it, so a Mac that's always on hears about it too;
- **Update & restart** pulls the new code, installs any new Python packages,
  and restarts YTGrab — if something is downloading, it waits until that's
  done;
- **Later** leaves the offer in *Settings → Updates* (**Check for a new YTGrab**
  looks on demand).

The **extension updates itself too**: every half hour (and when the browser
starts) it asks YTGrab which version is on disk and reloads itself if it's
older. Nothing to click in `chrome://extensions`.

To ship a change: commit it, bump `APP_VERSION` in `ytgrab.pyw` (and
`"version"` in `extension/manifest.json` when the extension changed), and push.

Looking for updates needs GitHub to know the computer: Git's sign-in on Windows
(it asks once, the first time), `gh auth login` on the Mac. Without it the
check just says it couldn't reach GitHub — nothing else stops working.

**The download engine, from PyPI.** YouTube and the other sites change things
every few weeks, and yt-dlp and gallery-dl patch it fast — so YTGrab keeps them
up to date on its own:

- Twice a day it asks PyPI whether there's a newer yt-dlp or gallery-dl.
- If YTGrab is sitting in the tray with nothing downloading, it installs the
  update straight away (a few seconds, then it's back in the tray).
- If you're using it, a bar offers **Update now**; otherwise the update goes in
  by itself the next time YTGrab starts, before anything is loaded.
- **Settings → Updates** shows the versions you have, checks on demand, and has
  the switch to turn all this off.

Updates are never installed under a running YTGrab: yt-dlp loads its site
support piece by piece, and swapping it mid-session breaks things in odd ways.

## When something breaks

If downloads suddenly start failing, check **Settings → Updates** first (or run
**Update.bat** after quitting YTGrab from the tray) — a fresh yt-dlp is almost
always the fix.

## The look

Dark, quiet, a little precious — after Opal: a stone cave lit from above, with
a glowing opal on a stand in the middle.

- **Home:** the gem (it shimmers, breathes while something downloads, a thin
  mint ring running round it, and flares when a file is saved), *Today* with
  the number of files saved today, and three pill chips — **Videos**,
  **Pictures**, **GB today** — whose rings fill compared with your best day.
  Under them the **Grab a link** card, and a card with what's happening now
  and its one big button (Paste & download, Stop, Show in folder, Try again).
  A small pill under it, *2 downloading ›*, jumps to the queue.
- **Queue:** every download as a glass card, with Stop all, Clear finished and
  the Log.
- **Profile:** your crest and a gem-name (e.g. *Epidote5687*), **Files saved**,
  **Day streak** and **GB saved**, the **Gemstones** you've earned (First Light,
  Collector — 100 files, Hoarder — 10 GB, Explorer — 5 sites, On Fire — a
  7-day streak, Night Owl, Album Hunter, Archivist — 1,000 files), this week's
  files per day, and the sites you grab from. The gear opens **Settings**.
- **The tab bar** floats at the bottom: Home, Queue, Profile (with a count on
  Queue while something's running).
- **The opening:** the ring draws itself in, the name joins it, and it blurs
  away into the app. *Settings → Window → Animations* turns motion off.

The stats live in `stats.json` next to the settings; nothing leaves the
computer.

The font ships in the `fonts` folder (Inter, free under the SIL Open Font
License — the licence sits next to it).

## Where things live

- Settings (folder, last format, window size, extension token) and your
  stats: `%APPDATA%\YTGrab\` on Windows, `~/Library/Application Support/YTGrab/`
  on the Mac (`config.json`, `stats.json`)
- Bundled ffmpeg (Windows): `%APPDATA%\YTGrab\bin\`; on the Mac ffmpeg and
  aria2 come from Homebrew
- Python environment (yt-dlp, gallery-dl, the interface): `.venv` inside the app
  folder

**Unfinished files:** pressing Stop deletes that download's `.part` / `.aria2`
leftovers (Settings → "Delete unfinished files when you press Stop"). Turn it off
if you'd rather keep them — starting the same link again then resumes from where
it stopped. **Settings → Clean up leftover unfinished files…** sweeps ones already
sitting in the download folder; it skips anything modified in the last two minutes
and refuses to run while a download is going.

**Stop** now really stops: it kills the aria2c/ffmpeg processes the download is
using, not just the queue behind it — and a playlist or album stops there too,
instead of carrying on with the next item. Removing a row that hasn't started
yet takes it out of the queue for good.

**Tray:** the close button hides YTGrab to the system tray so the extension can
always reach it — right-click the tray icon to quit for real. Both that and
"start with Windows" are toggles in **Settings**.

To uninstall, remove the extension from `chrome://extensions`, delete the app folder, the `%APPDATA%\YTGrab` folder and the
Desktop shortcut. Nothing else is touched.
