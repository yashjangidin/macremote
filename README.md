# MacRemote

Control your Windows PC or Mac from any phone or browser — terminal, live screen,
trackpad, clipboard, power and more. **Free. No account. No app to install on the phone.**
The phone side is just a web page (works in iPhone Safari and Android Chrome).

| Phone sign-in | Control panel (on the computer) |
|---|---|
| ![Phone sign-in](docs/login.jpg) | ![Control panel](docs/control-panel.jpg) |

## Install

- **Windows:** run `MacRemote.exe` (or build it: `.\build_windows.ps1`).
  First run: Windows may say "Windows protected your PC" → More info → Run anyway.
- **Mac (one file):** double-click **`install_mac.command`**. It installs everything,
  builds the app, puts a **MacRemote** shortcut on your Desktop, and opens it.
  If double-click does nothing the first time, run once in Terminal:
  `chmod +x install_mac.command build_mac.sh`
  First launch: allow **Screen Recording** and **Accessibility** for MacRemote in
  System Settings → Privacy & Security, then reopen it.

## Set up (once)
1. MacRemote opens its control page on the computer. Choose your **access code** (10+ characters).
2. The page shows your **link** and a QR code.
3. On your phone or any computer: open the link, enter the code. Done.
   iPhone tip: Share → Add to Home Screen.

The tray / menu-bar icon has: Open MacRemote, Start at login, Quit.
The link is a free Cloudflare quick tunnel: it changes when MacRemote restarts,
and the control page always shows the current one.

## Use

**Terminal tab:** a real shell, with an Esc/Tab/Ctrl/arrows key row.

**Screen tab:**
- Trackpad area: drag = move, tap = click, 2-finger tap = right-click,
  2-finger drag = scroll, tap then tap-hold-drag = drag.
- Tap the screen picture to click there. **Pinch** to zoom it (1×–4×).
- **Joystick** button — turns the pad into a stick to steer the cursor.
- **Settings** — pointer speed (auto-matched to the computer), scroll speed,
  picture quality (Fast / Normal / Sharp), and which screen on a multi-monitor PC.
- **Clipboard** — copy text between phone and computer both ways.
- **Power** — volume, brightness, lock, sleep, restart, shut down (with confirm).

## Security
- Access code chosen by you; stored only as a salted scrypt hash.
- Sign-in gives a 30-day session cookie (HttpOnly, Secure, SameSite=Strict).
- Wrong codes: 6 per person → 15-minute lock; 30 overall in 10 minutes → pause.
- Control page works only on the computer itself and is never published through the tunnel.
- Blocks cross-site requests, DNS rebinding and WebSocket hijacking; strict security headers.
- HTTPS end to end through Cloudflare. Same-Wi-Fi access is off by default (unencrypted).
- Dependencies pinned and pip-audit clean; cloudflared checksum-verified at build.
- Anyone with your link AND code can control the computer. Use a strong code.
  Change it any time (signs out every device). "Reset everything" wipes the code and all sessions.

## How it works
Python server on the computer (screen capture, input, terminal) + a static web page for the
phone, joined by a Cloudflare quick tunnel. No cloud account, no data leaves your machine
except through your own encrypted tunnel.

## License
MIT — see [LICENSE](LICENSE).
