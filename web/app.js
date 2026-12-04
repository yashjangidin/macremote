const $ = id => document.getElementById(id);
// Auth: sign in once with the access code; the server sets an HttpOnly session cookie.
const wsURL = (p, q = {}) => `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${p}?` + new URLSearchParams(q);

function show(v) { for (const id of ['setup', 'vTerm', 'vScreen']) $(id).classList.toggle('on', id === v); }

async function status() {
  try { const r = await fetch('/api/status', { credentials: 'same-origin' }); return await r.json(); } catch (e) { return null; }
}
$('setup').addEventListener('submit', async e => {
  e.preventDefault(); $('err').textContent = ''; $('login').disabled = true;
  try {
    const r = await fetch('/api/login', { method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code: $('code').value }) });
    const j = await r.json();
    if (j.ok) { location.reload(); return; }
    $('err').textContent = j.error || 'Sign-in failed.';
  } catch (e2) { $('err').textContent = 'Cannot reach the computer.'; }
  $('login').disabled = false;
});
$('out').onclick = async () => {
  await fetch('/api/logout', { method: 'POST', credentials: 'same-origin' }); location.reload();
};

/* ------------------------------ terminal ------------------------------ */
const term = new Terminal({ fontSize: 13, cursorBlink: true, theme: { background: '#0d0f12' }, scrollback: 5000 });
const fit = new FitAddon.FitAddon(); term.loadAddon(fit);
let tws = null, ctrlOn = false;
function termConnect() {
  fit.fit();
  tws = new WebSocket(wsURL('/ws/term', { cols: term.cols, rows: term.rows }));
  tws.binaryType = 'arraybuffer';
  tws.onopen = () => $('dot').classList.add('on');
  tws.onmessage = e => term.write(new Uint8Array(e.data));
  tws.onclose = async () => {
    $('dot').classList.remove('on');
    const s = await status();
    if (!s || !s.signed_in) { location.reload(); return; }      // signed out or code changed
    term.write('\r\n[disconnected — reconnecting]\r\n'); setTimeout(termConnect, 2000);
  };
}
function tsend(s) { if (tws && tws.readyState === 1) tws.send(JSON.stringify({ type: 'input', data: s })); }
term.onData(d => {
  if (ctrlOn && d.length === 1) { const c = d.toUpperCase().charCodeAt(0); if (c >= 64 && c <= 95) d = String.fromCharCode(c - 64); ctrlOn = false; $('ctrl').classList.remove('on'); }
  tsend(d);
});
const TK = { esc: '\x1b', tab: '\t', up: '\x1b[A', down: '\x1b[B', right: '\x1b[C', left: '\x1b[D', '^c': '\x03', '^d': '\x04' };
$('tkeys').addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return;
  if (b.id === 'ctrl') { ctrlOn = !ctrlOn; b.classList.toggle('on', ctrlOn); term.focus(); return; }
  const k = b.dataset.k; tsend(TK[k] ?? k); term.focus(); });
new ResizeObserver(() => { fit.fit(); if (tws && tws.readyState === 1) tws.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows })); }).observe($('term'));

/* ------------------------------- screen ------------------------------- */
let sws = null, lastURL = null, dragMode = false;
let MON = { w: 1920, h: 1080 }, SYS_SPEED = 1;                 // filled from the computer on connect
const prefs = (() => { try { return JSON.parse(localStorage.getItem('mr_prefs') || '{}'); } catch (e) { return {}; } })();
let userSpeed = prefs.sp || 1, scrollSpeed = prefs.sc || 1, quality = prefs.q || 'auto';
function savePrefs() { try { localStorage.setItem('mr_prefs', JSON.stringify({ sp: userSpeed, sc: scrollSpeed, q: quality })); } catch (e) {} }

// Cursor shown on the phone: moved locally at once, corrected by the computer's real position.
let cx = 0.5, cy = 0.5, lastLocal = 0;
function drawCursor(onScreen = true) {
  const c = $('cur'); c.style.display = onScreen ? 'block' : 'none';
  c.style.left = (cx * 100) + '%'; c.style.top = (cy * 100) + '%';
}

let toastT = null;
function toast(t) { const el = $('toast'); el.textContent = t; el.hidden = false; clearTimeout(toastT); toastT = setTimeout(() => el.hidden = true, 2200); }

function monitorButtons(n, cur) {
  $('monWrap').hidden = n < 2;
  const seg = $('monSeg'); seg.textContent = '';
  for (let i = 0; i < n; i++) {
    const b = document.createElement('button'); b.textContent = `Screen ${i + 1}`;
    b.classList.toggle('on', i === cur); b.onclick = () => ssend({ type: 'monitor', index: i });
    seg.append(b);
  }
}

function screenConnect() {
  if (sws) return;
  const auto = Math.min(1600, Math.round(screen.width * devicePixelRatio * 1.4));
  const Q = { low: { w: 900, q: 40, fps: 8 }, auto: { w: auto, q: 55, fps: 12 }, high: { w: 2400, q: 78, fps: 15 } };
  sws = new WebSocket(wsURL('/ws/screen', Q[quality] || Q.auto));
  sws.binaryType = 'blob';
  sws.onmessage = e => {
    if (typeof e.data === 'string') {
      const m = JSON.parse(e.data);
      if (m.type === 'pointer') { MON = { w: m.w, h: m.h }; SYS_SPEED = m.speed; speedLabels(); monitorButtons(m.monitors || 1, m.monitor || 0); }
      else if (m.type === 'cursor' && Date.now() - lastLocal > 300) {
        const on = m.x >= 0 && m.x <= 1 && m.y >= 0 && m.y <= 1;      // off this screen = hide arrow
        if (on) { cx = m.x; cy = m.y; } drawCursor(on);
      }
      else if (m.type === 'clip') { $('clipTxt').value = m.text; toast(m.text ? 'Got computer clipboard' : 'Computer clipboard is empty'); }
      else if (m.type === 'toast') toast(m.text);
      return;
    }
    const u = URL.createObjectURL(e.data); $('shot').src = u; if (lastURL) URL.revokeObjectURL(lastURL); lastURL = u;
  };
  sws.onclose = () => { sws = null; if ($('vScreen').classList.contains('on')) setTimeout(screenConnect, 2000); };
}
function screenDisconnect() { if (sws) { const s = sws; sws = null; s.onclose = null; s.close(); } }
const ssend = m => { if (sws && sws.readyState === 1) sws.send(JSON.stringify(m)); };
function norm(t) { const r = $('shot').getBoundingClientRect(); return { x: Math.min(1, Math.max(0, (t.clientX - r.left) / r.width)), y: Math.min(1, Math.max(0, (t.clientY - r.top) / r.height)) }; }

// Pointer motion: draw locally now, send the exact position (not a step) once per frame,
// so the phone arrow and the computer pointer can never drift apart.
let qraf = null, sentX = -1, sentY = -1;
function flushRel() {
  qraf = null;
  if (cx === sentX && cy === sentY) return;
  sentX = cx; sentY = cy; ssend({ type: 'move', x: cx, y: cy });
}
function moveRel(dx, dy) {
  cx = Math.min(1, Math.max(0, cx + dx / MON.w)); cy = Math.min(1, Math.max(0, cy + dy / MON.h));
  lastLocal = Date.now(); drawCursor(); followCursor();
  if (!qraf) qraf = requestAnimationFrame(flushRel);
}

// Zoom of the screen picture (pinch on the picture, or the Zoom button). 1 = fit width.
let zoom = 1;
const sc = $('sc');
function setZoom(z, fx, fy) {          // fx/fy: point in the wrap (px) that stays still
  const w = $('wrap'), r = w.getBoundingClientRect();
  fx = fx ?? r.width / 2; fy = fy ?? r.height / 2;
  const px = (w.scrollLeft + fx) / zoom, py = (w.scrollTop + fy) / zoom;
  zoom = Math.min(4, Math.max(1, z));
  sc.style.width = (zoom * 100) + '%';
  w.scrollLeft = px * zoom - fx; w.scrollTop = py * zoom - fy;
  $('zoom').classList.toggle('on', zoom > 1.01);
}
function followCursor() {              // keep the arrow in view while zoomed
  if (zoom <= 1.01) return;
  const w = $('wrap'), x = cx * sc.offsetWidth, y = cy * sc.offsetHeight, m = 40;
  if (x < w.scrollLeft + m) w.scrollLeft = x - m; else if (x > w.scrollLeft + w.clientWidth - m) w.scrollLeft = x - w.clientWidth + m;
  if (y < w.scrollTop + m) w.scrollTop = y - m; else if (y > w.scrollTop + w.clientHeight - m) w.scrollTop = y - w.clientHeight + m;
}
const wheel = (dx, dy) => ssend({ type: 'wheel', dx: dx * scrollSpeed, dy: dy * scrollSpeed });
// finger pixels -> screen points: computer's speed setting x your fine-tune x gentle acceleration
const fingerToPoints = d => d * 1.6 * SYS_SPEED * userSpeed * (1 + Math.min(Math.abs(d), 20) / 10);

// Taps on the screen image (absolute)
let tPos = null, lpTimer = null, lastTap = 0, imgScroll = null, dragging = false, pan1 = null;
const wrap = $('wrap');
const mid = ts => ({ x: (ts[0].clientX + ts[1].clientX) / 2, y: (ts[0].clientY + ts[1].clientY) / 2 });
const dist = ts => Math.hypot(ts[0].clientX - ts[1].clientX, ts[0].clientY - ts[1].clientY) || 1;
wrap.addEventListener('touchstart', e => {
  e.preventDefault();
  if (e.touches.length === 2) {
    clearTimeout(lpTimer); tPos = null; pan1 = null;
    const m = mid(e.touches);
    imgScroll = { ...m, d0: dist(e.touches), z0: zoom, pinch: false };
    return;
  }
  tPos = norm(e.touches[0]);
  pan1 = { x: e.touches[0].clientX, y: e.touches[0].clientY };
  if (dragMode) { dragging = true; cx = tPos.x; cy = tPos.y; drawCursor(); ssend({ type: 'down', ...tPos }); return; }
  lpTimer = setTimeout(() => { ssend({ type: 'rclick', ...tPos }); tPos = null; navigator.vibrate && navigator.vibrate(15); }, 550);
}, { passive: false });
wrap.addEventListener('touchmove', e => {
  e.preventDefault();
  if (e.touches.length === 2 && imgScroll) {
    // two fingers: pinch = zoom the picture; drag = pan it when zoomed, else scroll the computer
    const m = mid(e.touches), d = dist(e.touches), s = imgScroll;
    if (!s.pinch && Math.abs(d / s.d0 - 1) > 0.08) s.pinch = true;
    if (s.pinch || zoom > 1.01) {
      const r = wrap.getBoundingClientRect();
      if (s.pinch) setZoom(s.z0 * d / s.d0, m.x - r.left, m.y - r.top);
      wrap.scrollLeft -= m.x - s.x; wrap.scrollTop -= m.y - s.y;
    } else wheel(m.x - s.x, m.y - s.y);
    s.x = m.x; s.y = m.y; return;
  }
  const t = e.touches[0], p = norm(t);
  if (dragging) { cx = p.x; cy = p.y; lastLocal = Date.now(); drawCursor(); ssend({ type: 'move', ...p }); return; }
  if (tPos && (Math.abs(p.x - tPos.x) > 0.02 || Math.abs(p.y - tPos.y) > 0.02)) { clearTimeout(lpTimer); tPos = null; }
  if (!tPos && pan1 && zoom > 1.01) {                // one finger moves the zoomed picture
    wrap.scrollLeft -= t.clientX - pan1.x; wrap.scrollTop -= t.clientY - pan1.y;
  }
  if (pan1) pan1 = { x: t.clientX, y: t.clientY };
}, { passive: false });
wrap.addEventListener('touchend', e => {
  e.preventDefault(); clearTimeout(lpTimer);
  if (e.touches.length) return;
  if (imgScroll) { imgScroll = null; return; }
  if (dragging) { dragging = false; ssend({ type: 'up', ...(e.changedTouches[0] ? norm(e.changedTouches[0]) : tPos) }); return; }
  if (!tPos) return;
  cx = tPos.x; cy = tPos.y; lastLocal = Date.now(); drawCursor();
  const now = Date.now();
  if (now - lastTap < 320) { ssend({ type: 'dclick', ...tPos }); lastTap = 0; } else { ssend({ type: 'click', ...tPos }); lastTap = now; }
  tPos = null;
}, { passive: false });

/* ---------------------- trackpad + joystick area ---------------------- */
const pad = $('pad'), knob = $('knob');
let joyOn = false, ps = null, lastPadTap = 0, padDrag = false, joy = null, joyRaf = null;
const JOY_R = 60;
function joyLoop() {
  if (!joy) { joyRaf = null; return; }
  const mag = Math.hypot(joy.vx, joy.vy);
  if (mag > 0.08) {
    const v = 18 * Math.pow(mag, 1.8) * SYS_SPEED * userSpeed;    // further push = faster
    moveRel(joy.vx / mag * v, joy.vy / mag * v);
  }
  joyRaf = requestAnimationFrame(joyLoop);
}
pad.addEventListener('touchstart', e => {
  e.preventDefault(); const now = Date.now();
  if (e.touches.length >= 2) { const m = mid(e.touches); ps = { two: true, t: now, moved: false, x: m.x, y: m.y }; joy = null; return; }
  const t = e.touches[0];
  ps = { two: false, t: now, moved: false, x: t.clientX, y: t.clientY };
  if (joyOn) {
    const r = $('joy').getBoundingClientRect();
    joy = { ox: r.left + r.width / 2, oy: r.top + r.height / 2, vx: 0, vy: 0 };
    if (!joyRaf) joyRaf = requestAnimationFrame(joyLoop);
    return;
  }
  if (now - lastPadTap < 300) { padDrag = true; ssend({ type: 'down' }); }
}, { passive: false });
pad.addEventListener('touchmove', e => {
  e.preventDefault(); if (!ps) return;
  if (ps.two && e.touches.length >= 2) { const m = mid(e.touches); wheel(m.x - ps.x, m.y - ps.y); ps.x = m.x; ps.y = m.y; ps.moved = true; return; }
  const t = e.touches[0];
  if (joy) {
    let dx = t.clientX - joy.ox, dy = t.clientY - joy.oy; const d = Math.hypot(dx, dy);
    if (d > JOY_R) { dx = dx / d * JOY_R; dy = dy / d * JOY_R; }
    knob.style.transform = `translate(${dx}px,${dy}px)`; joy.vx = dx / JOY_R; joy.vy = dy / JOY_R;
    if (d > 6) ps.moved = true;
    return;
  }
  const dx = t.clientX - ps.x, dy = t.clientY - ps.y;
  if (Math.abs(dx) + Math.abs(dy) > 2) ps.moved = true;
  moveRel(fingerToPoints(dx), fingerToPoints(dy)); ps.x = t.clientX; ps.y = t.clientY;
}, { passive: false });
pad.addEventListener('touchend', e => {
  e.preventDefault(); if (e.touches.length || !ps) return;
  const now = Date.now(); flushRel();
  if (joy) { joy = null; knob.style.transform = ''; }
  if (ps.two) { if (!ps.moved && now - ps.t < 300) ssend({ type: 'rclick' }); }
  else if (padDrag) { padDrag = false; ssend({ type: 'up' }); }
  else if (!ps.moved && now - ps.t < 250) { ssend({ type: 'click' }); lastPadTap = now; }
  ps = null;
}, { passive: false });

/* ------------------------------ bottom bar ------------------------------ */
function speedLabels() {
  $('sp').value = userSpeed; $('scs').value = scrollSpeed;
  $('spV').textContent = `x${(+userSpeed).toFixed(1)} (computer setting x${SYS_SPEED.toFixed(1)})`;
  $('scV').textContent = `x${(+scrollSpeed).toFixed(1)}`;
  for (const b of $('qSeg').children) b.classList.toggle('on', b.dataset.q === quality);
}
$('sp').oninput = e => { userSpeed = +e.target.value; savePrefs(); speedLabels(); };
$('scs').oninput = e => { scrollSpeed = +e.target.value; savePrefs(); speedLabels(); };
$('qSeg').onclick = e => { const b = e.target.closest('button'); if (!b || b.dataset.q === quality) return;
  quality = b.dataset.q; savePrefs(); speedLabels(); screenDisconnect(); screenConnect(); };

// Pop-up sheets (Settings, Clipboard, Power): one open at a time
document.querySelectorAll('[data-sheet]').forEach(btn => btn.onclick = () => {
  const open = $(btn.dataset.sheet).hidden;
  document.querySelectorAll('.sheet').forEach(s => s.hidden = true);
  document.querySelectorAll('[data-sheet]').forEach(b => b.classList.remove('on'));
  if (open) { $(btn.dataset.sheet).hidden = false; btn.classList.add('on'); speedLabels(); }
});

// Clipboard
$('clipGet').onclick = () => ssend({ type: 'clip_get' });
$('clipSet').onclick = () => { const t = $('clipTxt').value; if (t) ssend({ type: 'clip_set', text: t }); else toast('Nothing to send'); };
$('clipPaste').onclick = async () => {
  try { $('clipTxt').value = await navigator.clipboard.readText(); toast('Pasted from phone'); }
  catch (e) { toast('Phone blocked paste: long-press the box and Paste'); }
};
$('clipCopy').onclick = async () => {
  const t = $('clipTxt').value;
  try { await navigator.clipboard.writeText(t); toast('Copied to phone'); }
  catch (e) { $('clipTxt').select(); toast('Select the text and copy'); }
};

// Power, volume, brightness
$('powerBox').onclick = e => { const b = e.target.closest('button[data-p]'); if (!b) return;
  if (b.dataset.ask && !confirm(b.dataset.ask)) return;
  ssend({ type: 'power', action: b.dataset.p }); if (b.dataset.p === 'lock') toast('Locked'); };
$('joyBtn').onclick = e => { joyOn = !joyOn; pad.classList.toggle('joymode', joyOn); e.target.classList.toggle('on', joyOn); };
$('kb').onclick = () => $('kbd').focus();
$('kbd').addEventListener('input', e => { const v = e.target.value; if (v) ssend({ type: 'text', text: v }); e.target.value = ''; });
$('kbd').addEventListener('keydown', e => { const m = { Enter: 'enter', Backspace: 'backspace', Tab: 'tab', Escape: 'esc' }[e.key];
  if (m) { e.preventDefault(); ssend({ type: 'key', key: m }); } });
$('drag').onclick = e => { dragMode = !dragMode; e.target.classList.toggle('on', dragMode); };
$('zoom').onclick = () => { setZoom(zoom > 1.01 ? 1 : 2); followCursor(); };
$('skeys').addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return;
  if (b.dataset.s) ssend({ type: 'key', key: b.dataset.s });
  if (b.dataset.sm) { const parts = b.dataset.sm.split('+'); ssend({ type: 'key', key: parts.pop(), mods: parts }); } });

/* -------------------------------- tabs -------------------------------- */
$('tTerm').onclick = () => { $('tTerm').classList.add('on'); $('tScreen').classList.remove('on'); show('vTerm'); screenDisconnect(); setTimeout(() => fit.fit(), 50); };
$('tScreen').onclick = () => { $('tScreen').classList.add('on'); $('tTerm').classList.remove('on'); show('vScreen'); screenConnect(); };
document.addEventListener('visibilitychange', () => { if (document.hidden) screenDisconnect(); else if ($('vScreen').classList.contains('on')) screenConnect(); });

(async () => {
  const s = await status();
  if (s && s.host) $('host').textContent = s.host;
  if (!s || !s.signed_in) {
    if (s && !s.code_set) $('setupNote').textContent = 'No access code yet. Open MacRemote on your computer and set one.';
    show('setup'); $('code').focus(); return;
  }
  document.body.classList.add('in');
  term.open($('term')); termConnect();
})();
