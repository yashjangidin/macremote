#!/bin/bash
# MacRemote one-shot installer for macOS.
# Double-click this file (or run: bash install_mac.command).
# It installs everything, builds the app, puts a shortcut on the Desktop, and opens it.
set -e
cd "$(dirname "$0")"

echo "== MacRemote setup =="
command -v python3 >/dev/null || { echo "Python 3 missing. Run this first:  xcode-select --install"; exit 1; }

bash build_mac.sh                                  # venv, libraries, cloudflared, build the .app

APP="$(pwd)/dist/MacRemote.app"
[ -d "$APP" ] || { echo "Build failed: $APP not found"; exit 1; }

ln -sfn "$APP" "$HOME/Desktop/MacRemote"          # clickable Desktop shortcut
echo "Shortcut placed on Desktop."

open "$APP"                                         # launch now
echo "Done. MacRemote is starting. The control panel opens in your browser to set the code."
