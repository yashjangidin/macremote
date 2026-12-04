"""
MacRemote agent: control this computer (Windows or macOS) from any browser.

Two web apps:
  * control panel  http://127.0.0.1:8722  - this computer only, never tunnelled:
                    set the access code, see the remote link / QR, settings
  * remote app     http://127.0.0.1:8723  - published through a Cloudflare quick tunnel
                    (https://<random>.trycloudflare.com); login with the access code,
                    then terminal + screen + trackpad

Security
  * access code chosen by the user (min 10 chars), stored only as a salted scrypt hash
  * login -> random session cookie (HttpOnly, Secure over HTTPS, SameSite=Strict)
  * per-client lockout + global limit on failed logins (link is on the public internet)
  * Host allow-list (DNS rebinding), Origin checks (CSRF / WebSocket hijacking)
  * strict security headers and CSP; all web assets are local
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import WSMsgType, web

HERE = Path(__file__).resolve().parent
BUNDLE = Path(getattr(sys, "_MEIPASS", HERE.parent))          # PyInstaller bundle or source tree
WEB = BUNDLE / "web"
CONF = Path(os.environ.get("MACREMOTE_HOME") or Path.home() / ".macremote")
IS_WIN = os.name == "nt"
PANEL_PORT, REMOTE_PORT = 8722, 8723
SESSION_DAYS = 30
MIN_CODE = 10

SETTINGS: dict = {"allow_lan": False, "code_hash": "", "code_salt": ""}
SESSIONS: dict = {}            # sha256(session id) -> expiry epoch
_fails: dict = {}              # client -> [count, first_time]
_global_fails: list = []       # timestamps of recent failed logins (all clients)
MAX_FAILS, FAIL_WINDOW, LOCKOUT = 6, 600, 900
GLOBAL_MAX, GLOBAL_WINDOW = 30, 600


# ================================================================ storage
def _write_private(path: Path, text: str):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    if not IS_WIN:
        tmp.chmod(0o600)
    tmp.replace(path)


def load_state():
    CONF.mkdir(mode=0o700, exist_ok=True)
    for name, target in (("settings.json", SETTINGS), ("sessions.json", SESSIONS)):
        f = CONF / name
        if f.exists():
            try:
                target.update(json.loads(f.read_text(encoding="utf-8")))
            except (ValueError, OSError):
                pass
    now = time.time()
    for k in [k for k, exp in SESSIONS.items() if exp < now]:
        SESSIONS.pop(k)


def save_settings():
    _write_private(CONF / "settings.json", json.dumps(SETTINGS))


def save_sessions():
    _write_private(CONF / "sessions.json", json.dumps(SESSIONS))


# =================================================================== code
def _hash(code: str, salt: bytes) -> str:
    return hashlib.scrypt(code.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32).hex()


def code_is_set() -> bool:
    return bool(SETTINGS.get("code_hash"))


def set_code(code: str):
    salt = secrets.token_bytes(16)
    SETTINGS["code_salt"], SETTINGS["code_hash"] = salt.hex(), _hash(code, salt)
    save_settings()
    SESSIONS.clear()                       # changing the code signs every device out
    save_sessions()


def check_code(code: str) -> bool:
    if not code_is_set() or not isinstance(code, str) or len(code) > 200:
        return False
    return hmac.compare_digest(_hash(code, bytes.fromhex(SETTINGS["code_salt"])), SETTINGS["code_hash"])


def code_problem(code: str) -> str:
    if not isinstance(code, str) or len(code) < MIN_CODE:
        return f"Use at least {MIN_CODE} characters."
    if len(code) > 200:
        return "Too long."
    if len(set(code)) < 4:
        return "Too simple: use a mix of characters."
    return ""


# =============================================================== sessions
def _sid_key(sid: str) -> str:
    return hashlib.sha256(sid.encode()).hexdigest()


def new_session() -> str:
    sid = secrets.token_urlsafe(32)
    SESSIONS[_sid_key(sid)] = time.time() + SESSION_DAYS * 86400
    save_sessions()
    return sid


def session_ok(request: web.Request) -> bool:
    sid = request.cookies.get("mr_session", "")
    exp = SESSIONS.get(_sid_key(sid)) if sid else None
    return bool(exp and exp > time.time())


def end_session(request: web.Request):
    sid = request.cookies.get("mr_session", "")
    if sid and SESSIONS.pop(_sid_key(sid), None) is not None:
        save_sessions()


# ============================================================== networking
def local_ips() -> list:
    ips = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    try:
        ips.update(i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    return sorted(i for i in ips if not i.startswith("127."))


def client_id(request: web.Request) -> str:
    """Real client address. Tunnel traffic arrives from loopback with Cloudflare's header."""
    remote = request.remote or ""
    cf = request.headers.get("CF-Connecting-IP")
    if cf and remote in ("127.0.0.1", "::1"):
        return cf
    return remote


def host_name(request: web.Request) -> str:
    return (request.host or "").rsplit(":", 1)[0].strip("[]").lower()


def same_origin(request: web.Request) -> bool:
    origin = request.headers.get("Origin")
    return origin is not None and urlsplit(origin).netloc.lower() == (request.host or "").lower()


def is_https(request: web.Request) -> bool:
    return request.headers.get("X-Forwarded-Proto", "") == "https" or request.secure


# ============================================================ rate limits
def locked(cid: str) -> bool:
    now = time.time()
    _global_fails[:] = [t for t in _global_fails if now - t < GLOBAL_WINDOW]
    if len(_global_fails) >= GLOBAL_MAX:
        return True
    rec = _fails.get(cid)
    return bool(rec and rec[0] >= MAX_FAILS and now - rec[1] < LOCKOUT)


def note_fail(cid: str):
    now = time.time()
    _global_fails.append(now)
    rec = _fails.get(cid)
    if not rec or now - rec[1] > FAIL_WINDOW:
        _fails[cid] = [1, now]
    else:
        rec[0] += 1


# ================================================================ headers
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; "
       "connect-src 'self' ws: wss:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


async def security_headers(request, response):
    response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    if is_https(request):
        response.headers["Strict-Transport-Security"] = "max-age=31536000"


# =========================================================== remote app
TUNNEL = {"url": "", "status": "starting"}


def remote_host_ok(request: web.Request) -> bool:
    h = host_name(request)
    if h.endswith(".trycloudflare.com") or h in ("127.0.0.1", "localhost"):
        return True
    return h in local_ips()


def remote_network_ok(request: web.Request) -> bool:
    if request.headers.get("CF-Connecting-IP") and request.remote in ("127.0.0.1", "::1"):
        return True                                           # via the Cloudflare tunnel
    try:
        ip = ipaddress.ip_address(request.remote or "")
    except ValueError:
        return False
    return ip.is_loopback or (SETTINGS["allow_lan"] and ip.is_private)


@web.middleware
async def remote_guard(request: web.Request, handler):
    if not remote_host_ok(request) or not remote_network_ok(request):
        return web.Response(status=403, text="forbidden")
    p = request.path
    if p.startswith("/ws/"):
        if not session_ok(request) or not same_origin(request):
            return web.Response(status=401, text="sign in first")
    elif request.method == "POST" and not same_origin(request):
        return web.Response(status=403, text="bad origin")
    return await handler(request)


async def r_index(request):
    return web.FileResponse(WEB / "index.html")


async def r_status(request):
    return web.json_response({"signed_in": session_ok(request), "code_set": code_is_set(),
                              "host": socket.gethostname()})


async def r_login(request):
    cid = client_id(request)
    if locked(cid):
        return web.json_response({"ok": False, "error": "Too many attempts. Try again later."}, status=429)
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "bad request"}, status=400)
    if not code_is_set():
        return web.json_response({"ok": False, "error": "Set an access code on the computer first."}, status=409)
    if not check_code(body.get("code", "")):
        note_fail(cid)
        await asyncio.sleep(1.0)                              # slows guessing
        return web.json_response({"ok": False, "error": "Wrong access code."}, status=401)
    _fails.pop(cid, None)
    resp = web.json_response({"ok": True})
    resp.set_cookie("mr_session", new_session(), max_age=SESSION_DAYS * 86400, httponly=True,
                    secure=is_https(request), samesite="Strict", path="/")
    return resp


async def r_logout(request):
    end_session(request)
    resp = web.json_response({"ok": True})
    resp.del_cookie("mr_session", path="/")
    return resp


# ---------------------------------------------------------------- terminal
class Terminal:
    """Login shell in a pseudo-terminal: pty on macOS/Linux, ConPTY (pywinpty) on Windows."""

    def __init__(self, cols: int, rows: int):
        self.cols, self.rows = max(10, min(cols, 500)), max(5, min(rows, 200))
        self.fd = self.pid = self.win = None

    def start(self):
        home = str(Path.home())
        if IS_WIN:
            from winpty import PtyProcess
            self.win = PtyProcess.spawn("powershell.exe -NoLogo", cwd=home, dimensions=(self.rows, self.cols))
            return
        import pty
        shell = os.environ.get("SHELL", "/bin/zsh")
        pid, fd = pty.fork()
        if pid == 0:                                          # child process
            os.environ["TERM"] = "xterm-256color"
            os.chdir(home)
            os.execvp(shell, [shell, "-l"])
        self.pid, self.fd = pid, fd
        self.resize(self.cols, self.rows)

    def resize(self, cols: int, rows: int):
        self.cols, self.rows = max(10, min(cols, 500)), max(5, min(rows, 200))
        if self.win:
            self.win.setwinsize(self.rows, self.cols)
        elif self.fd is not None:
            import fcntl
            import termios
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", self.rows, self.cols, 0, 0))

    def write(self, data: str):
        if self.win:
            self.win.write(data)
        else:
            os.write(self.fd, data.encode())

    def read_blocking(self) -> bytes:
        """Runs in a worker thread; returns b'' when the shell exits."""
        try:
            if self.win:                                      # ConPTY reads can be empty while alive
                while True:
                    data = self.win.read(65536)
                    if data:
                        return data.encode("utf-8", "replace")
                    if not self.win.isalive():
                        return b""
                    time.sleep(0.02)
            return os.read(self.fd, 65536)
        except (OSError, EOFError):
            return b""

    def close(self):
        try:
            if self.win:
                self.win.terminate(force=True)
            elif self.pid:
                os.kill(self.pid, 1)                          # SIGHUP
                os.close(self.fd)
        except (OSError, ProcessLookupError):
            pass


_sockets: set = set()


async def ws_term(request: web.Request):
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1 << 20)
    await ws.prepare(request)
    _sockets.add(ws)
    loop = asyncio.get_running_loop()
    try:
        term = Terminal(int(request.query.get("cols", 80)), int(request.query.get("rows", 24)))
    except ValueError:
        term = Terminal(80, 24)
    await loop.run_in_executor(None, term.start)

    async def pump():
        while not ws.closed:
            data = await loop.run_in_executor(None, term.read_blocking)
            if not data:
                break
            await ws.send_bytes(data)
        await ws.close()

    task = asyncio.create_task(pump())
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                m = json.loads(msg.data)
                if m.get("type") == "input" and isinstance(m.get("data"), str):
                    term.write(m["data"])
                elif m.get("type") == "resize":
                    term.resize(int(m["cols"]), int(m["rows"]))
            except (ValueError, KeyError, TypeError, AttributeError, OSError):
                continue
    finally:
        task.cancel()
        term.close()
        _sockets.discard(ws)
    return ws


# ------------------------------------------------------------------ screen
def _clamp(v, lo, hi) -> float:
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return 0.0


CLIP_MAX = 50_000
POWER_ACTIONS = {"lock", "sleep", "shutdown", "restart", "vol_up", "vol_down", "mute", "bright_up", "bright_down"}


def _win_clip(text: str | None):
    """Read (text=None) or write the Windows clipboard as Unicode text."""
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    u.GetClipboardData.restype = wintypes.HANDLE
    u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    u.SetClipboardData.restype = wintypes.HANDLE
    k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k.GlobalAlloc.restype = wintypes.HGLOBAL
    k.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k.GlobalLock.restype = wintypes.LPVOID
    k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    k.GlobalFree.argtypes = [wintypes.HGLOBAL]
    for _ in range(10):                                       # another app may hold it briefly
        if u.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return "" if text is None else False
    try:
        if text is None:
            h = u.GetClipboardData(13)                        # CF_UNICODETEXT
            p = k.GlobalLock(h) if h else None
            if not p:
                return ""
            try:
                return ctypes.wstring_at(p)
            finally:
                k.GlobalUnlock(h)
        data = text.encode("utf-16-le") + b"\0\0"
        h = k.GlobalAlloc(0x0002, len(data))                  # GMEM_MOVEABLE
        p = k.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        k.GlobalUnlock(h)
        u.EmptyClipboard()
        if not u.SetClipboardData(13, h):
            k.GlobalFree(h)
            return False
        return True
    finally:
        u.CloseClipboard()


class Screen:
    KEYS = {"enter", "backspace", "tab", "esc", "up", "down", "left", "right",
            "space", "delete", "home", "end"}
    MODS = {"cmd", "ctrl", "alt", "shift"}

    def __init__(self):
        import mss
        from concurrent.futures import ThreadPoolExecutor
        from pynput.keyboard import Controller as Keys, Key
        from pynput.mouse import Button, Controller as Mouse
        with mss.mss() as probe:
            self.monitors = [dict(m) for m in probe.monitors[1:]]   # each display, in points
        self.mon_i = 0
        self.mon = self.monitors[0]
        # mss handles are thread-bound on Windows: capture on one dedicated thread
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="capture")
        self.tls = threading.local()
        self.mouse, self.Button, self.keys, self.Key = Mouse(), Button, Keys(), Key
        self._acc = [0.0, 0.0]                                    # fractional scroll carry-over

    def frame(self, max_w: int, quality: int) -> bytes:
        import mss
        from PIL import Image
        if getattr(self.tls, "sct", None) is None:
            self.tls.sct = mss.mss()
        shot = self.tls.sct.grab(self.mon)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        if img.width > max_w:
            img = img.resize((max_w, int(img.height * max_w / img.width)), Image.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality)
        return buf.getvalue()

    def cursor(self) -> dict:
        x, y = self.mouse.position
        return {"type": "cursor", "x": (x - self.mon["left"]) / self.mon["width"],
                "y": (y - self.mon["top"]) / self.mon["height"]}

    def pointer_info(self) -> dict:
        """Screen size in points and the computer's own pointer-speed setting (1.0 = default)."""
        speed = 1.0
        try:
            if IS_WIN:
                import ctypes
                v = ctypes.c_int(10)
                ctypes.windll.user32.SystemParametersInfoW(0x70, 0, ctypes.byref(v), 0)   # SPI_GETMOUSESPEED 1..20
                speed = max(1, min(20, v.value)) / 10
            elif sys.platform == "darwin":
                out = subprocess.run(["defaults", "read", "-g", "com.apple.trackpad.scaling"],
                                     capture_output=True, text=True, timeout=3).stdout.strip()
                speed = max(0.3, min(3.0, float(out) / 0.875)) if out else 1.0         # 0.875 = macOS default
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        return {"type": "pointer", "w": self.mon["width"], "h": self.mon["height"], "speed": speed,
                "monitors": len(self.monitors), "monitor": self.mon_i}

    # ---- clipboard (plain text) ----
    def clip_get(self) -> str:
        if IS_WIN:
            return _win_clip(None)
        if sys.platform == "darwin":
            return subprocess.run(["pbpaste"], capture_output=True, timeout=5).stdout.decode("utf-8", "replace")
        return ""

    def clip_set(self, text: str) -> bool:
        if IS_WIN:
            return bool(_win_clip(text))
        if sys.platform == "darwin":
            return subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=5).returncode == 0
        return False

    # ---- power, volume, brightness ----
    def power(self, action: str) -> str:
        K = self.Key
        media = {"vol_up": K.media_volume_up, "vol_down": K.media_volume_down, "mute": K.media_volume_mute}
        if action in media:
            self.keys.press(media[action])
            self.keys.release(media[action])
            return ""
        if IS_WIN:
            import ctypes
            if action == "lock":
                ctypes.windll.user32.LockWorkStation()
            elif action == "sleep":
                ctypes.windll.powrprof.SetSuspendState(0, 0, 0)
            elif action in ("shutdown", "restart"):
                subprocess.run(["shutdown", "/s" if action == "shutdown" else "/r", "/t", "5"],
                               creationflags=0x08000000, timeout=10)
                return "Shutting down in 5 s" if action == "shutdown" else "Restarting in 5 s"
            elif action in ("bright_up", "bright_down"):
                step = 10 if action == "bright_up" else -10
                ps = ("$b=@(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness)[0].CurrentBrightness;"
                      f"$n=[Math]::Max(0,[Math]::Min(100,$b+({step})));"
                      "$m=@(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods)[0];"
                      "Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness "
                      "-Arguments @{Timeout=[uint32]1;Brightness=[byte]$n} | Out-Null; $n")
                out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                                     capture_output=True, text=True, creationflags=0x08000000, timeout=15)
                lvl = out.stdout.strip().splitlines()[-1:] or [""]
                return f"Brightness {lvl[0]}%" if lvl[0].isdigit() else "Brightness not adjustable on this screen"
        elif sys.platform == "darwin":
            cmds = {"lock": ["pmset", "displaysleepnow"], "sleep": ["pmset", "sleepnow"],
                    "shutdown": ["osascript", "-e", 'tell app "System Events" to shut down'],
                    "restart": ["osascript", "-e", 'tell app "System Events" to restart']}
            if action in cmds:
                subprocess.run(cmds[action], timeout=15)
            elif action.startswith("bright"):
                return "Brightness not supported on Mac yet"
        return ""

    def wheel(self, dx_px: float, dy_px: float):
        """Smooth, touchpad-style scrolling by finger distance (natural direction)."""
        if IS_WIN:
            import ctypes
            self._acc[0] += dy_px * 2.0                           # 120 units = one notch ~ 60 px
            self._acc[1] += -dx_px * 2.0
            v, h = int(self._acc[0]), int(self._acc[1])
            self._acc[0] -= v
            self._acc[1] -= h
            if v:
                ctypes.windll.user32.mouse_event(0x0800, 0, 0, v, 0)    # MOUSEEVENTF_WHEEL
            if h:
                ctypes.windll.user32.mouse_event(0x01000, 0, 0, h, 0)   # MOUSEEVENTF_HWHEEL
        elif sys.platform == "darwin":
            import Quartz
            ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitPixel, 2,
                                                      int(round(dy_px)), int(round(dx_px)))
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        else:
            self._acc[0] += dy_px / 40
            lines = int(self._acc[0])
            self._acc[0] -= lines
            if lines:
                self.mouse.scroll(0, lines)

    def handle(self, m: dict):
        t = m.get("type")
        if t in ("move", "click", "dclick", "rclick", "down", "up") and "x" in m and "y" in m:
            self.mouse.position = (self.mon["left"] + _clamp(m["x"], 0, 1) * self.mon["width"],
                                   self.mon["top"] + _clamp(m["y"], 0, 1) * self.mon["height"])
        if t == "click":
            self.mouse.click(self.Button.left, 1)
        elif t == "dclick":
            self.mouse.click(self.Button.left, 2)
        elif t == "rclick":
            self.mouse.click(self.Button.right, 1)
        elif t == "down":
            self.mouse.press(self.Button.left)
        elif t == "up":
            self.mouse.release(self.Button.left)
        elif t == "wheel":
            self.wheel(_clamp(m.get("dx"), -2000, 2000), _clamp(m.get("dy"), -2000, 2000))
        elif t == "text" and isinstance(m.get("text"), str):
            self.keys.type(m["text"][:1000])
        elif t == "key":
            mods = m.get("mods") if isinstance(m.get("mods"), list) else []
            self._key(str(m.get("key", "")), [x for x in mods if x in self.MODS])
        elif t == "monitor":
            self.mon_i = int(_clamp(m.get("index", 0), 0, len(self.monitors) - 1))
            self.mon = self.monitors[self.mon_i]
            return self.pointer_info()
        elif t == "clip_get":
            return {"type": "clip", "text": self.clip_get()[:CLIP_MAX]}
        elif t == "clip_set" and isinstance(m.get("text"), str):
            ok = self.clip_set(m["text"][:CLIP_MAX])
            return {"type": "toast", "text": "Copied to computer" if ok else "Could not set clipboard"}
        elif t == "power" and m.get("action") in POWER_ACTIONS:
            msg = self.power(m["action"])
            return {"type": "toast", "text": msg} if msg else None
        return None

    def _key(self, k: str, mods: list):
        if k in self.KEYS:
            key = getattr(self.Key, k)
        elif len(k) == 1:
            key = k
        else:
            return
        if IS_WIN:                                            # Cmd shortcuts = Ctrl on Windows
            mods = ["ctrl" if x == "cmd" else x for x in mods]
        held = [getattr(self.Key, x) for x in mods]
        for x in held:
            self.keys.press(x)
        self.keys.press(key)
        self.keys.release(key)
        for x in reversed(held):
            self.keys.release(x)


_screen = None


async def ws_screen(request: web.Request):
    global _screen
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1 << 18)
    await ws.prepare(request)
    _sockets.add(ws)
    if _screen is None:
        _screen = Screen()
    scr, loop, q = _screen, asyncio.get_running_loop(), request.query
    opts = {"w": int(_clamp(q.get("w", 1280), 320, 2560)), "q": int(_clamp(q.get("q", 60), 20, 90)),
            "fps": _clamp(q.get("fps", 12), 1, 20)}
    await ws.send_str(json.dumps(scr.pointer_info()))        # read fresh on every connect

    async def stream():
        try:
            while not ws.closed:
                t0 = loop.time()
                data = await loop.run_in_executor(scr.pool, scr.frame, opts["w"], opts["q"])
                await ws.send_bytes(data)
                await asyncio.sleep(max(0.0, 1 / opts["fps"] - (loop.time() - t0)))
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        except Exception as e:                                # surface capture problems
            print(f"screen stream error: {type(e).__name__}: {e}", flush=True)

    async def cursor_feed():
        """Real pointer position ~30 times a second when it changes, and every 0.5 s anyway
        so the phone always re-syncs after you stop moving."""
        last, sent = None, 0.0
        try:
            while not ws.closed:
                c = scr.cursor()
                key = (round(c["x"], 4), round(c["y"], 4))
                if key != last or loop.time() - sent > 0.5:
                    await ws.send_str(json.dumps(c))
                    last, sent = key, loop.time()
                await asyncio.sleep(1 / 30)
        except (ConnectionResetError, asyncio.CancelledError):
            pass

    tasks = [asyncio.create_task(stream()), asyncio.create_task(cursor_feed())]
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                m = json.loads(msg.data)
            except ValueError:
                continue
            if not isinstance(m, dict):
                continue
            if m.get("type") in ("move", "wheel"):
                scr.handle(m)                                     # tiny calls: no thread hop, lowest lag
                continue
            reply = await loop.run_in_executor(None, scr.handle, m)
            if reply and not ws.closed:
                await ws.send_str(json.dumps(reply))
    finally:
        for t in tasks:
            t.cancel()
        _sockets.discard(ws)
    return ws


def build_remote_app() -> web.Application:
    app = web.Application(middlewares=[remote_guard], client_max_size=1 << 14)
    app.on_response_prepare.append(security_headers)
    app.router.add_get("/", r_index)
    app.router.add_get("/api/status", r_status)
    app.router.add_post("/api/login", r_login)
    app.router.add_post("/api/logout", r_logout)
    app.router.add_get("/ws/term", ws_term)
    app.router.add_get("/ws/screen", ws_screen)
    app.router.add_static("/static/", WEB, show_index=False, follow_symlinks=False)
    return app


# =========================================================== control panel
@web.middleware
async def panel_guard(request: web.Request, handler):
    """Only this computer, only addressed as 127.0.0.1/localhost, never via the tunnel."""
    if request.remote not in ("127.0.0.1", "::1") or request.headers.get("CF-Connecting-IP"):
        return web.Response(status=403, text="forbidden")
    if host_name(request) not in ("127.0.0.1", "localhost"):
        return web.Response(status=403, text="forbidden")
    if request.method == "POST":
        if not same_origin(request) or request.content_type != "application/json":
            return web.Response(status=403, text="bad origin")
    return await handler(request)


async def p_index(request):
    return web.FileResponse(WEB / "panel.html")


async def p_state(request):
    links = []
    if TUNNEL["url"]:
        links.append({"label": "Anywhere", "url": TUNNEL["url"]})
    if SETTINGS["allow_lan"]:
        for ip in local_ips():
            links.append({"label": "Same Wi-Fi (unencrypted)", "url": f"http://{ip}:{REMOTE_PORT}"})
    for item in links:
        item["qr"] = qr_svg(item["url"])
    return web.json_response({"code_set": code_is_set(), "tunnel": TUNNEL["status"], "links": links,
                              "allow_lan": SETTINGS["allow_lan"], "devices": len(SESSIONS),
                              "host": socket.gethostname()})


def qr_svg(text: str) -> str:
    import base64
    import qrcode
    import qrcode.image.svg
    svg = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=8).to_string()
    return "data:image/svg+xml;base64," + base64.b64encode(svg).decode()


async def p_code(request):
    body = await request.json()
    code = body.get("code", "")
    problem = code_problem(code)
    if problem:
        return web.json_response({"ok": False, "error": problem}, status=400)
    set_code(code)
    for ws in list(_sockets):
        await ws.close()
    return web.json_response({"ok": True})


async def p_settings(request):
    body = await request.json()
    if isinstance(body.get("allow_lan"), bool):
        SETTINGS["allow_lan"] = body["allow_lan"]
        save_settings()
    return web.json_response({"ok": True, "allow_lan": SETTINGS["allow_lan"]})


async def p_signout_all(request):
    SESSIONS.clear()
    save_sessions()
    for ws in list(_sockets):
        await ws.close()
    return web.json_response({"ok": True})


async def p_reset(request):
    """Forget the access code, every signed-in device and all settings."""
    SETTINGS.update({"allow_lan": False, "code_hash": "", "code_salt": ""})
    save_settings()
    SESSIONS.clear()
    save_sessions()
    _fails.clear()
    _global_fails.clear()
    for ws in list(_sockets):
        await ws.close()
    return web.json_response({"ok": True})


def build_panel_app() -> web.Application:
    app = web.Application(middlewares=[panel_guard], client_max_size=1 << 12)
    app.on_response_prepare.append(security_headers)
    app.router.add_get("/", p_index)
    app.router.add_get("/api/state", p_state)
    app.router.add_post("/api/code", p_code)
    app.router.add_post("/api/settings", p_settings)
    app.router.add_post("/api/signout-all", p_signout_all)
    app.router.add_post("/api/reset", p_reset)
    app.router.add_static("/static/", WEB, show_index=False, follow_symlinks=False)
    return app


# ================================================================== tunnel
def cloudflared_path():
    name = "cloudflared.exe" if IS_WIN else "cloudflared"
    for p in (BUNDLE / "bin" / name, CONF / "bin" / name):
        if p.exists():
            return str(p)
    return shutil.which("cloudflared")


async def run_tunnel():
    """Cloudflare quick tunnel to the remote app; restarts if it drops."""
    exe = cloudflared_path()
    if not exe:
        TUNNEL["status"] = "cloudflared missing"
        return
    url_re = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
    while True:
        TUNNEL["status"], TUNNEL["url"] = "starting", ""
        proc = await asyncio.create_subprocess_exec(
            exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{REMOTE_PORT}",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            creationflags=0x08000000 if IS_WIN else 0)
        try:
            async for raw in proc.stderr:
                line = raw.decode(errors="replace")
                m = url_re.search(line)
                if m and not TUNNEL["url"]:
                    TUNNEL["url"], TUNNEL["status"] = m.group(0), "online"
                    print(f"remote link: {TUNNEL['url']}", flush=True)
        finally:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()
        TUNNEL["status"], TUNNEL["url"] = "reconnecting", ""
        await asyncio.sleep(5)


# =============================================================== lifecycle
def remote_bind_addresses() -> set:
    addrs = {"127.0.0.1"}                                     # tunnel connects here
    if SETTINGS["allow_lan"]:
        addrs.update(local_ips())
    return addrs


async def serve_remote(runner: web.AppRunner):
    """One listener per allowed address; follows network changes every 30 s."""
    sites: dict = {}
    while True:
        want = remote_bind_addresses()
        for addr in want - sites.keys():
            site = web.TCPSite(runner, addr, REMOTE_PORT)
            try:
                await site.start()
                sites[addr] = site
            except OSError as e:
                print(f"cannot listen on {addr}:{REMOTE_PORT}: {e}", flush=True)
        for addr in list(sites.keys() - want):
            await sites.pop(addr).stop()
        await asyncio.sleep(30)


async def start_all(tunnel: bool = True) -> list:
    """Start panel, remote app and tunnel on the running loop. Returns runners and tasks."""
    load_state()
    panel = web.AppRunner(build_panel_app(), access_log=None)
    remote = web.AppRunner(build_remote_app(), access_log=None)
    await panel.setup()
    await remote.setup()
    await web.TCPSite(panel, "127.0.0.1", PANEL_PORT).start()
    tasks = [asyncio.create_task(serve_remote(remote))]
    if tunnel:
        tasks.append(asyncio.create_task(run_tunnel()))
    return [panel, remote, *tasks]


def main():
    import argparse
    ap = argparse.ArgumentParser(description="MacRemote agent (headless)")
    ap.add_argument("--no-tunnel", action="store_true", help="do not start the Cloudflare tunnel")
    a = ap.parse_args()

    async def run():
        await start_all(tunnel=not a.no_tunnel)
        print(f"MacRemote running. Control panel: http://127.0.0.1:{PANEL_PORT}", flush=True)
        await asyncio.Event().wait()

    asyncio.run(run())


if __name__ == "__main__":
    main()
