"""
MacRemote tray / menu-bar app (Windows and macOS).

Runs the agent, the Cloudflare tunnel and the local control panel in the background.
Menu: Open MacRemote / Start at login / Quit
"""
import asyncio
import sys
import threading
import webbrowser
from pathlib import Path

import pystray
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server  # noqa: E402

APP = "MacRemote"
IS_MAC = sys.platform == "darwin"
PANEL = f"http://127.0.0.1:{server.PANEL_PORT}"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
MAC_AGENT = Path.home() / "Library/LaunchAgents/com.macremote.agent.plist"


def icon_image():
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 10, 60, 46), radius=6, fill=(79, 140, 255, 255))
    d.rectangle((10, 16, 54, 40), fill=(13, 15, 18, 255))
    d.rectangle((24, 48, 40, 54), fill=(79, 140, 255, 255))
    d.polygon([(28, 22), (28, 34), (38, 28)], fill=(255, 255, 255, 255))
    return img


class Backend:
    """Agent + tunnel on their own event-loop thread."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.parts = []

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.parts = self.loop.run_until_complete(server.start_all())
        self.loop.run_forever()

    def stop(self):
        async def shutdown():
            for p in self.parts:
                if isinstance(p, asyncio.Task):
                    p.cancel()
                else:
                    await p.cleanup()
        try:
            asyncio.run_coroutine_threadsafe(shutdown(), self.loop).result(timeout=10)
        except Exception:
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)


# ------------------------------------------------------------ start at login
def launch_cmd() -> list:
    """Command used at login: starts quietly in the background (no browser window)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--background"]
    return [sys.executable, str(Path(__file__).resolve()), "--background"]


def already_running() -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(PANEL + "/api/state", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def autostart_on(_=None) -> bool:
    if IS_MAC:
        return MAC_AGENT.exists()
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP)
            return True
    except OSError:
        return False


def toggle_autostart(icon=None, item=None):
    if IS_MAC:
        if MAC_AGENT.exists():
            MAC_AGENT.unlink()
            return
        from xml.sax.saxutils import escape
        args = "".join(f"<string>{escape(a)}</string>" for a in launch_cmd())
        MAC_AGENT.parent.mkdir(parents=True, exist_ok=True)
        MAC_AGENT.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict>'
            "<key>Label</key><string>com.macremote.agent</string>"
            f"<key>ProgramArguments</key><array>{args}</array>"
            "<key>RunAtLoad</key><true/></dict></plist>\n")
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if autostart_on():
            winreg.DeleteValue(k, APP)
        else:
            winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, " ".join(f'"{a}"' for a in launch_cmd()))


def main():
    background = "--background" in sys.argv
    if already_running():                        # second click: just show the control page
        if not background:
            webbrowser.open(PANEL)
        return
    backend = Backend()
    backend.start()

    def open_panel(icon=None, item=None):
        webbrowser.open(PANEL)

    def quit_app(icon, item):
        backend.stop()
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("Open MacRemote", open_panel, default=True),
        pystray.MenuItem("Start at login", toggle_autostart, checked=autostart_on),
        pystray.MenuItem("Quit", quit_app),
    )
    icon = pystray.Icon(APP, icon_image(), "MacRemote: remote control is ON", menu)
    if not background:                           # opened by the user: show the control page
        threading.Timer(2.0, open_panel).start()
    icon.run()


if __name__ == "__main__":
    main()
