const $ = id => document.getElementById(id);
const post = (u, body) => fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body || {}) }).then(r => r.json());
let editing = false;

function render(s) {
  $('host').textContent = s.host;
  const needCode = !s.code_set || editing;
  $('setCode').hidden = !needCode;
  $('ready').hidden = !s.code_set || editing;
  $('settings').hidden = !s.code_set || editing;
  $('codeTitle').textContent = s.code_set ? 'Change access code' : 'Choose your access code';
  $('cancel').hidden = !s.code_set;
  $('lan').checked = s.allow_lan;
  $('devices').textContent = s.devices;
  const online = s.tunnel === 'online';
  $('tdot').classList.toggle('on', online);
  $('tstatus').textContent = online ? 'Secure link is online' :
    s.tunnel === 'cloudflared missing' ? 'Secure link unavailable (cloudflared missing)' : 'Starting secure link…';
  const box = $('links');
  box.textContent = '';
  for (const l of s.links) {
    const row = document.createElement('div'); row.className = 'link';
    const img = document.createElement('img'); img.src = l.qr; img.alt = 'QR code';
    const right = document.createElement('div');
    const lab = document.createElement('div'); lab.className = 'l'; lab.textContent = l.label;
    const u = document.createElement('div'); u.className = 'u'; u.textContent = l.url;
    const btn = document.createElement('button'); btn.className = 'ghost'; btn.textContent = 'Copy link';
    btn.onclick = async () => { await navigator.clipboard.writeText(l.url); btn.textContent = 'Copied'; setTimeout(() => btn.textContent = 'Copy link', 1500); };
    right.append(lab, u, btn); row.append(img, right); box.append(row);
  }
}

async function refresh() {
  try { render(await fetch('/api/state').then(r => r.json())); } catch (e) { /* app closing */ }
}

$('codeForm').addEventListener('submit', async e => {
  e.preventDefault(); $('codeErr').textContent = '';
  if ($('c1').value !== $('c2').value) { $('codeErr').textContent = 'The two codes do not match.'; return; }
  const r = await post('/api/code', { code: $('c1').value });
  if (!r.ok) { $('codeErr').textContent = r.error; return; }
  $('c1').value = $('c2').value = ''; editing = false; refresh();
});
$('change').onclick = () => { editing = true; refresh(); };
$('cancel').onclick = () => { editing = false; refresh(); };
$('lan').onchange = () => post('/api/settings', { allow_lan: $('lan').checked }).then(refresh);
$('signout').onclick = async () => {
  if (confirm('Sign out every phone and computer using MacRemote?')) { await post('/api/signout-all'); refresh(); }
};

$('reset').onclick = async () => {
  if (!confirm('Reset everything?\n\nYour access code is deleted and every phone and computer is signed out. You will choose a new code.')) return;
  const r = await post('/api/reset');
  if (r.ok) { editing = false; refresh(); }
};

refresh();
setInterval(refresh, 3000);
