#!/bin/bash
# Build dist/MacRemote.app (macOS). Run on the Mac from this folder:  bash build_mac.sh
set -e
cd "$(dirname "$0")"
command -v python3 >/dev/null || { echo "Python 3 missing. Run: xcode-select --install"; exit 1; }
[ -d .venv ] || python3 -m venv .venv
./.venv/bin/pip install -q --upgrade pip
./.venv/bin/pip install -q -r agent/requirements.txt

# Cloudflare tunnel client: official release, checksum verified against GitHub
ARCH=$([ "$(uname -m)" = "arm64" ] && echo arm64 || echo amd64)
NAME="cloudflared-darwin-$ARCH.tgz"
INFO=$(curl -fsSL https://api.github.com/repos/cloudflare/cloudflared/releases/latest)
URL=$(echo "$INFO" | ./.venv/bin/python -c "import sys,json;a=[x for x in json.load(sys.stdin)['assets'] if x['name']=='$NAME'][0];print(a['browser_download_url'])")
SUM=$(echo "$INFO" | ./.venv/bin/python -c "import sys,json;a=[x for x in json.load(sys.stdin)['assets'] if x['name']=='$NAME'][0];print(a['digest'])")
mkdir -p bin && curl -fsSL "$URL" -o "bin/$NAME"
[ "sha256:$(shasum -a 256 "bin/$NAME" | cut -d' ' -f1)" = "$SUM" ] || { echo "cloudflared checksum mismatch"; exit 1; }
tar -xzf "bin/$NAME" -C bin && rm "bin/$NAME" && chmod +x bin/cloudflared

./.venv/bin/pyinstaller --noconfirm --clean --windowed --name MacRemote \
  --osx-bundle-identifier com.macremote.agent --add-data "web:web" \
  --add-binary "bin/cloudflared:bin" agent/tray.py
/usr/libexec/PlistBuddy -c "Add :LSUIElement bool true" dist/MacRemote.app/Contents/Info.plist 2>/dev/null || true
echo "Done: dist/MacRemote.app  (drag it to Applications, then open it)"
