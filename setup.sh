#!/bin/bash
# YTGrab — first-time setup on a Mac. Run it from the folder it's in:
#   ./setup.sh
# It installs what YTGrab needs (with Homebrew), makes a private Python
# environment next to itself, and puts YTGrab.app in ~/Applications.
set -e
cd "$(dirname "$0")"
HERE="$(pwd)"

echo
echo "  =============================="
echo "   YTGrab  -  Mac setup"
echo "  =============================="
echo

if ! command -v brew >/dev/null 2>&1; then
  echo "  Homebrew isn't installed. Install it from https://brew.sh (one command"
  echo "  in Terminal), then run ./setup.sh again."
  exit 1
fi

echo "  [1/4] Python, ffmpeg and aria2 (Homebrew)..."
brew install python@3.12 ffmpeg aria2 >/dev/null 2>&1 || brew install python@3.12 ffmpeg aria2
PY="$(brew --prefix python@3.12)/bin/python3.12"
[ -x "$PY" ] || PY="$(command -v python3)"

echo "  [2/4] A private Python environment..."
"$PY" -m venv .venv
.venv/bin/python -m pip install --upgrade pip --quiet

echo "  [3/4] yt-dlp, gallery-dl and the interface (takes a minute)..."
.venv/bin/python -m pip install --upgrade -r requirements.txt

echo "  [4/4] YTGrab.app in your Applications folder..."
APP="$HOME/Applications/YTGrab.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cat > "$APP/Contents/MacOS/YTGrab" <<EOS
#!/bin/bash
cd "$HERE"
exec "$HERE/.venv/bin/python" "$HERE/ytgrab.pyw" "\$@"
EOS
chmod +x "$APP/Contents/MacOS/YTGrab"
cat > "$APP/Contents/Info.plist" <<EOS
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>YTGrab</string>
  <key>CFBundleDisplayName</key><string>YTGrab</string>
  <key>CFBundleIdentifier</key><string>com.ytgrab.app</string>
  <key>CFBundleExecutable</key><string>YTGrab</string>
  <key>CFBundleIconFile</key><string>YTGrab</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
EOS

# the icon: drawn by the app itself, turned into an .icns
TMP="$(mktemp -d)"
if .venv/bin/python ytgrab.pyw --export-icon "$TMP/icon.png" 2>/dev/null; then
  mkdir -p "$TMP/YTGrab.iconset"
  for s in 16 32 64 128 256 512; do
    sips -z $s $s "$TMP/icon.png" --out "$TMP/YTGrab.iconset/icon_${s}x${s}.png" >/dev/null
    d=$((s * 2))
    sips -z $d $d "$TMP/icon.png" --out "$TMP/YTGrab.iconset/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$TMP/YTGrab.iconset" -o "$APP/Contents/Resources/YTGrab.icns" || true
fi
rm -rf "$TMP"

echo
echo "  Done. YTGrab is in ~/Applications — drag it to the Dock if you like."
echo "  Starting it now..."
open "$APP"
