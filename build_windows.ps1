# Build dist\MacRemote.exe (Windows). Run in PowerShell from this folder:  .\build_windows.ps1
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
if (-not (Test-Path .venv)) { py -3 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -q --upgrade pip
.\.venv\Scripts\python.exe -m pip install -q -r agent\requirements.txt

# Cloudflare tunnel client: official release, checksum verified against GitHub
New-Item -ItemType Directory -Force bin | Out-Null
$rel = Invoke-RestMethod "https://api.github.com/repos/cloudflare/cloudflared/releases/latest" -Headers @{ "User-Agent" = "macremote-build" }
$asset = $rel.assets | Where-Object { $_.name -eq "cloudflared-windows-amd64.exe" }
Invoke-WebRequest $asset.browser_download_url -OutFile bin\cloudflared.exe -UseBasicParsing
$sum = "sha256:" + (Get-FileHash bin\cloudflared.exe -Algorithm SHA256).Hash.ToLower()
if ($sum -ne $asset.digest) { throw "cloudflared checksum mismatch" }

.\.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --noconsole --name MacRemote --icon assets\macremote.ico `
  --add-data "web;web" --add-binary "bin\cloudflared.exe;bin" `
  --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 `
  --hidden-import pystray._win32 --collect-all winpty agent\tray.py
Write-Host "Done: dist\MacRemote.exe"
