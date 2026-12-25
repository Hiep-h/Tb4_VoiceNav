'use strict';
/* TB4 delivery web: polls /api/state every second and draws it. No build step. */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const STATE_CLASS = {
  PENDING: 's-idle', TO_PICKUP: 's-move', TO_DROPOFF: 's-move', WAIT_LOADING: 's-wait',
  WAIT_UNLOADING: 's-wait', PAUSED: 's-stop', BLOCKED: 's-stop', FAILED: 's-stop',
  CANCELLED: 's-idle', COMPLETED: 's-done',
};
// shown words only: the data keeps its codes (kept in the tooltip)
const DECISION_TEXT = { ACCEPTED: 'Chấp nhận', REJECTED: 'Từ chối', INVALID: 'Không hợp lệ',
  FAILED: 'Thất bại', NEEDS_CONFIRMATION: 'Chờ duyệt' };
const CHANNEL_TEXT = { VOICE: 'Giọng nói', WEB: 'Web', ROS: 'ROS', SYSTEM: 'Hệ thống', AUTO: 'Tự động',
                       HMI: 'Nút trên robot', GESTURE: 'Cử chỉ tay', ROBOT: 'Cảm biến robot' };
const REASON_TEXT = { TIMEOUT: 'Quá giờ', BLOCKED: 'Bị chặn đường', NAV_FAILED: 'Không tới được trạm',
  CANCELLED_BY_USER: 'Người dùng hủy', INTERRUPTED: 'Chương trình dừng giữa chừng',
  ESTOP: 'Dừng khẩn' };
const STATE_TEXT = {
  PENDING: 'Chờ tới lượt', TO_PICKUP: 'Đang tới trạm lấy', WAIT_LOADING: 'Chờ bỏ hàng lên',
  TO_DROPOFF: 'Đang chở hàng', WAIT_UNLOADING: 'Chờ nhận hàng', PAUSED: 'Tạm dừng',
  BLOCKED: 'Dừng vì có người', COMPLETED: 'Hoàn thành', FAILED: 'Thất bại', CANCELLED: 'Đã hủy',
};
const INTENT_TEXT = {
  CREATE_DELIVERY: 'Tạo đơn', GET_STATUS: 'Hỏi trạng thái', PAUSE: 'Tạm dừng',
  RESUME: 'Tiếp tục', CHANGE_DESTINATION: 'Đổi đích', CANCEL: 'Hủy đơn', UNKNOWN: 'Không hiểu',
  CONFIRM_LOADED: 'Xác nhận nạp hàng', CONFIRM_UNLOADED: 'Xác nhận giao hàng',
  EMERGENCY_STOP: 'Dừng khẩn', RELEASE_STOP: 'Bỏ dừng khẩn', GO_DOCK: 'Về sạc', UNDOCK: 'Rời dock',
  GET_BATTERY: 'Hỏi pin', YES: 'Đồng ý', NO: 'Không', VERIFY_PIN: 'Đọc mã nhận hàng',
};
const ASR_TEXT = {
  muted: ['Tắt micro', ''], idle: ['Chờ bấm nói', ''], calibrating: ['Đang đo tiếng ồn', 'busy'],
  listening: ['Đang nghe', 'listen'], speech: ['Có người nói', 'speech'],
  recognizing: ['Đang nhận dạng', 'busy'],
};
const intentText = s => {
  const [base, ...rest] = String(s || '').split(' ');
  return [INTENT_TEXT[base] || base, ...rest].join(' ');
};
// the route sign used everywhere a route is shown: station label ┄┄ station label
// (sentences in Activity, Voice and Audit keep the words "A → B")
function routeTag(src, dst) {
  return el('span', { class: 'route-tag', title: `${src} → ${dst}`, 'aria-label': `${src} → ${dst}` },
    el('span', { class: 'stn' }, src), el('span', { class: 'leg', 'aria-hidden': 'true' }),
    el('span', { class: 'stn' }, dst));
}
const routeTagFromText = t => {
  const parts = String(t).split(/\s*→\s*/);
  return parts.length === 2 ? routeTag(parts[0], parts[1]) : t;
};

const STEPS = [
  ['TO_PICKUP', 'Tới trạm lấy'], ['WAIT_LOADING', 'Bỏ hàng lên'],
  ['TO_DROPOFF', 'Chở tới trạm giao'], ['WAIT_UNLOADING', 'Nhận hàng'],
];

let me = null;
let snap = null;
let pollTimer = null;
let camTimer = null;
const keys = {};          // last rendered key per list, to keep user edits in selects
const mapImg = { version: null, img: null };
// Nav2's layers over the map, each on / off per browser: the global costmap, the proxemics
// costs around people (round 26) and the path Nav2 follows
const layers = {
  costmap: { url: '/api/costmap.png', chk: '#chk-costmap', box: '#costmap-toggle' },
  prox: { url: '/api/proxemics.png', chk: '#chk-prox', box: '#prox-toggle' },
  plan: { chk: '#chk-plan', box: '#plan-toggle' },
};
for (const [name, l] of Object.entries(layers)) {
  l.on = true;
  try { l.on = localStorage.getItem(`tb4-${name}`) !== 'off'; } catch (e) { /* private mode */ }
}

/* ---------- helpers ---------- */

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') node.className = v;
    else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined && v !== false) node.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) {
    if (c !== null && c !== undefined && c !== false) node.append(c.nodeType ? c : String(c));
  }
  return node;
}

async function api(method, path, body, signal) {
  const res = await fetch(path, {
    method, credentials: 'same-origin', signal,
    headers: { 'X-TB4': '1', ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401 && path !== '/api/login') { showLogin(); throw new Error('Chưa đăng nhập'); }
  const data = res.headers.get('content-type')?.includes('json') ? await res.json() : null;
  if (!res.ok) throw new Error(data?.detail || `Lỗi ${res.status}`);
  return data;
}

// recipient check: the order's QR (drawn by the server, no CDN) and PIN; at the drop-off
// the recipient holds the QR in front of the robot camera, or types / says the PIN
let verifyShown = null;
function renderVerify(o) {
  const box = $('#verify-box');
  box.hidden = !o.verify_required;
  if (!o.verify_required) return;
  if (verifyShown !== o.delivery_id) {
    verifyShown = o.delivery_id;
    $('#verify-qr').src = `/api/order/${encodeURIComponent(o.delivery_id)}/qr.svg`;
  }
  $('#verify-pin').textContent = o.pin || '';
  const waiting = o.state === 'WAIT_UNLOADING' && !o.verified;
  $('#verify-text').textContent = o.verified ? 'Đã xác thực người nhận ✓'
    : waiting ? 'Chờ người nhận: đưa mã QR này trước camera robot, hoặc nhập PIN, hoặc nói "mã" rồi đọc 4 số'
      : 'Gửi mã QR / PIN này cho người nhận; robot chỉ giao khi có mã';
  $('#verify-form').hidden = !waiting;
}

// goods check at the pickup (inspect_item): button 3 on the robot, or this button
function renderInspect(o) {
  const box = $('#inspect-box');
  const show = !!o.inspect_required && (o.state === 'WAIT_LOADING' || o.inspected);
  box.hidden = !show;
  if (!show) return;
  const last = snap.inspection_last;
  const mine = last && last.order === o.delivery_id;
  let text = 'Chưa kiểm tra hàng: bấm nút 3 (hoặc nút dưới) rồi đưa hàng trước camera';
  let kind = '';
  if (o.inspected) { text = 'Hàng hợp lệ ✓'; kind = 'ok'; }
  else if (snap.inspecting && snap.inspect_prepare_left > 0)
    text = `Đưa hàng trước camera, chụp sau ${Math.ceil(snap.inspect_prepare_left)}${NBSP}s…`;
  else if (snap.inspecting) text = 'Đang kiểm tra hàng, giữ yên trước camera…';
  else if (mine && last.found && last.found.length) {
    text = 'KHÔNG ĐƯỢC GIAO: ' + last.found.map(f => f.name).join(', ') + '. Đổi hàng rồi kiểm tra lại.';
    kind = 'bad';
  } else if (mine && last.seen === false)
    text = 'Chưa thấy hàng: đưa lại gần camera, lắc nhẹ, rồi kiểm tra lại.';
  else if (mine && !last.ok) text = `Không kiểm tra được: ${last.text}. Thử lại.`;
  box.className = `inspect ${kind}`;
  const img = $('#inspect-img');
  img.hidden = kind !== 'bad';
  if (kind === 'bad' && img.dataset.t !== String(last.t)) {
    img.dataset.t = String(last.t);
    img.src = `/api/item_check.jpg?t=${last.t}`;
  }
  $('#inspect-text').textContent = text;
  $('#btn-inspect').hidden = !isOperator() || o.inspected || o.state !== 'WAIT_LOADING';
  $('#btn-inspect').disabled = !!snap.inspecting;
}

// teaching banned items (admin): background, samples, test, delete
function renderBanned() {
  const b = snap.banned;
  $('#banned-off').hidden = !!b;
  $('#banned-on').hidden = !b;
  if (!b) return;
  // YOLO labels + our own detector (banned_yolo.pt); a thing both know is named once
  $('#banned-coco').textContent =
    [...new Set([...Object.values(b.coco || {}), ...(b.own || [])])].join(', ') || '(không)';
  const t = snap.item_teach;
  let msg = t ? (t.text || '') : '';
  if (t && t.action === 'test' && !t.pending)
    msg = t.ok ? 'Thử: không thấy vật cấm' : `Thử: ${t.text}`;
  $('#banned-msg').replaceChildren(msg);
  if (t && t.action === 'export' && t.ok && !t.pending) {
    $('#banned-msg').append(' ', el('a', { href: `/api/banned/pack.npz?t=${t.t}`,
      download: 'banned_items.npz' }, 'Tải banned_items.npz'),
    ' → chép vào voice_person_perception/config/ rồi git add');
  }
  $('#banned-pack').textContent = b.pack_error ? `⚠ ${b.pack_error}`
    : b.pack ? `Gói repo: ${b.pack}` : 'Chưa có gói repo (config/banned_items.npz)';
  const key = JSON.stringify(b.taught || []);
  if ($('#banned-list').dataset.key === key) return;
  $('#banned-list').dataset.key = key;
  $('#banned-list').replaceChildren(...(b.taught || []).map(it => {
    const del = el('button', { class: 'btn small ghost', type: 'button' }, 'Xóa');
    del.addEventListener('click', () => teach('delete', it.name));
    const from = { pack: 'gói repo', local: 'máy này', 'pack+local': 'gói repo + máy này' };
    const label = `${it.name} (${it.samples} mẫu · ${from[it.source] || 'máy này'})`;
    if (it.source === 'pack') return el('li', {}, el('span', {}, label));   // read only here
    return el('li', {}, el('span', {}, label), del);
  }));
  if (!(b.taught || []).length)
    $('#banned-list').replaceChildren(el('li', { class: 'muted' }, 'Chưa dạy vật nào'));
}

async function teach(action, name = '') {
  try {
    await api('POST', `/api/banned/${action}`, { name });
    poll();
  } catch (e) { toast(e.message, 'err'); }
}

function toast(text, kind = '') {
  const t = el('div', { class: `toast ${kind}` }, text);
  $('#toasts').append(t);
  setTimeout(() => t.remove(), 5000);
}

function showDecision(r) {
  const kind = { ACCEPTED: 'ok', REJECTED: 'warn' }[r.decision] || 'err';
  toast(r.reason || r.decision, kind);
}

async function send(req) {
  try {
    const r = await api('POST', '/api/request', req);
    showDecision(r);
    poll();
    return r;
  } catch (e) { toast(e.message, 'err'); }
}

const hhmmss = t => new Date(t * 1000).toLocaleTimeString('vi-VN', { hour12: false });
const pad2 = n => String(n).padStart(2, '0');
// one style everywhere: today "18:35:49", another day "09/12 13:42", another year "09/12/2025 13:42"
const when = t => {
  const d = new Date(t * 1000); const now = new Date();
  if (d.toDateString() === now.toDateString()) return hhmmss(t);
  const day = `${pad2(d.getDate())}/${pad2(d.getMonth() + 1)}` +
    (d.getFullYear() !== now.getFullYear() ? `/${d.getFullYear()}` : '');
  return `${day} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
};
const NBSP = '\u00a0';                    // number and unit stay on one line
const isOperator = () => me && (me.role === 'admin' || me.role === 'operator');

function stationList() {
  if (!snap) return [];
  if (snap.station_info?.length) return snap.station_info;
  return Object.entries(snap.stations).map(([id, ok]) => ({ id, name: `trạm ${id}`, pose: ok ? {} : null }));
}

function fillStations(select, { blank = null, except = null, keep = true } = {}) {
  const old = select.value;
  select.replaceChildren();
  if (blank) select.append(el('option', { value: '' }, blank));
  for (const s of stationList()) {
    if (s.id === except) continue;
    const label = s.name && s.name.toLowerCase() !== `trạm ${s.id}`.toLowerCase() ? `${s.id} · ${s.name}` : `Trạm ${s.id}`;
    select.append(el('option', { value: s.id, disabled: !s.pose }, s.pose ? label : `${label} (chưa đánh dấu)`));
  }
  if (keep && [...select.options].some(o => o.value === old && !o.disabled)) select.value = old;
}

/* ---------- login ---------- */

function showLogin() {
  clearInterval(pollTimer); pollTimer = null;
  if (camTimer) { clearInterval(camTimer); camTimer = null; }   // no camera polling after logout
  setOffline(false);
  me = null;
  $('#app-view').hidden = true;
  $('#login-view').hidden = false;
}

async function showApp(user) {
  me = user;
  lastOk = Date.now();                   // the time spent on the login page is not "offline"
  $('#login-view').hidden = true;
  $('#app-view').hidden = false;
  $('#me-name').textContent = me.login === false ? '' : me.username;
  $('#me-role').textContent = me.login === false ? '' : me.role_name;
  $('#me-role').hidden = me.login === false;
  document.body.classList.toggle('is-viewer', !isOperator());
  $$('.operator-only').forEach(n => { n.hidden = !isOperator(); });
  $$('.admin-only').forEach(n => { n.hidden = me.role !== 'admin'; });
  if (me.login === false) $$('.login-only').forEach(n => { n.hidden = true; });
  Object.keys(keys).forEach(k => delete keys[k]);
  openTab('control');
  await poll();
  clearInterval(pollTimer);
  pollTimer = setInterval(poll, 1000);
}

$('#login-form').addEventListener('submit', async ev => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  $('#login-error').textContent = '';
  try {
    const user = await api('POST', '/api/login', { username: f.get('username'), password: f.get('password') });
    ev.target.reset();
    showApp(user);
  } catch (e) { $('#login-error').textContent = e.message; }
});

$('#btn-logout').addEventListener('click', async () => {
  try { await api('POST', '/api/logout'); } catch (e) { /* already out */ }
  showLogin();
});

$('#btn-password').addEventListener('click', () => $('#pw-dialog').showModal());
$('#pw-form').addEventListener('submit', async ev => {
  if (ev.submitter?.value !== 'ok') return;
  ev.preventDefault();
  const f = new FormData(ev.target);
  try {
    await api('POST', '/api/me/password', { old: f.get('old'), new: f.get('new') });
    toast('Đã đổi mật khẩu', 'ok');
    ev.target.reset();
    $('#pw-dialog').close();
  } catch (e) { toast(e.message, 'err'); }
});

/* ---------- tabs ---------- */

function openTab(name) {
  $$('.tab').forEach(t => t.classList.toggle('active', t.dataset.tab === name));
  $$('.tab-page').forEach(p => { p.hidden = p.id !== `tab-${name}`; });
  if (name === 'history') loadHistory();
  if (name === 'users') loadUsers();
  if (name === 'audit') loadAudit();
  if (name === 'stats') loadStats();
  if (name === 'control') requestAnimationFrame(drawMap);
}
$$('.tab').forEach(t => t.addEventListener('click', () => openTab(t.dataset.tab)));

/* ---------- polling & rendering ---------- */

let lastOk = Date.now();

function setOffline(on, seconds) {
  const b = $('#offline-banner');
  if (!b) return;
  b.hidden = !on;
  $('#app-view').classList.toggle('stale', !!on);     // grey out what is now old
  lockCommands(!!on);
  if (on && snap && snap.time) $('#map-note').textContent = `dữ liệu lúc ${hhmmss(snap.time)}`;
  if (on) $('#offline-text').textContent =
    `Không nhận được dữ liệu ${seconds} s. Kiểm tra wifi và máy đang chạy demo.launch.py; ` +
    'số liệu trên trang có thể đã cũ.';
}

// lost the robot: no command buttons (they would fail or act on old numbers) and no
// station pickers next to them, except the emergency stop, the tabs and the account buttons
function lockCommands(on) {
  const keep = b => b.id === 'btn-estop' || b.classList.contains('tab') || b.closest('.who');
  for (const b of $$('#app-view button, #tab-control select, #tab-control input')) {
    if (keep(b)) continue;
    if (on && !b.disabled) { b.disabled = true; b.dataset.stale = '1'; b.dataset.oldTitle = b.title; b.title = 'Mất kết nối với robot'; }
    else if (!on && b.dataset.stale) { b.disabled = false; b.title = b.dataset.oldTitle || ''; delete b.dataset.stale; }
  }
}

let polling = false;

async function poll() {
  if (!me || polling) return;            // never pile requests up on a stuck network
  polling = true;
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 2500);   // half-open wifi: give up quickly
  try {
    snap = await api('GET', '/api/state', undefined, ctl.signal);
  } catch (e) {
    const s = Math.round((Date.now() - lastOk) / 1000);
    if (s >= 3) setOffline(true, s);       // say so instead of showing stale numbers
    return;
  } finally {
    clearTimeout(timer);
    polling = false;
  }
  lastOk = Date.now();
  setOffline(false);
  render();
}

// a button / hand gesture at the robot just worked: say so on every open page
const ACK_TEXT = { OK: '👍 Cử chỉ tay: đồng ý', CHO: '✋ Cử chỉ tay: chờ',
                   'NUT 3': 'Nút 3 trên robot', 'NUT 4': 'Nút 4 trên robot' };
let lastAck;                                             // undefined: page not rendered yet
function renderAck() {
  const ack = snap.hmi_ack;
  const key = ack ? `${ack[0]}@${ack[1]}` : '';
  if (lastAck === undefined) { lastAck = key; return; }  // page just opened: old news only
  if (!ack || key === lastAck) return;
  lastAck = key;
  toast(`Robot đã nhận: ${ACK_TEXT[ack[0]] || ack[0]}`, 'ok');
}

function render() {
  renderHealth();
  renderUrl();
  renderRobotIp();
  renderAck();
  renderPower();
  renderInterrupted();
  renderLocalize();
  renderVoiceRobot();
  renderActive();
  renderCreate();
  renderVoice();
  renderCloudOrders();
  renderQueue();
  renderEvents();
  renderCamera();
  renderBanned();
  drawMap();
}

function renderHealth() {
  const a = snap.ages || {};
  const items = [
    ['nav', 'Navigation Client', a.nav !== undefined && a.nav < 3],
    ['tf', 'Vị trí robot (TF)', a.tf !== undefined && a.tf < 3],
    ['person', 'Nhận diện người', a.person !== undefined && a.person < 3],
    ['map', 'Bản đồ', !!snap.map],
  ];
  const h = $('#health');
  const SHORT = { nav: 'Nav client', tf: 'TF', person: 'Camera', map: 'Map' };
  const lost = items.filter(([, , ok]) => !ok).map(([k]) => SHORT[k]);
  h.replaceChildren(...items.map(([, , ok]) => el('i', { class: ok ? 'ok' : 'bad' })),
    ...(lost.length ? [el('span', { class: 'health-text' }, `Mất: ${lost.join(', ')}`)] : []));
  h.title = items.map(([, name, ok]) => `${ok ? '●' : '○'} ${name}${ok ? '' : ': chưa có'}`).join('\n');
}

function renderActive() {
  const o = snap.active;
  $('#active-empty').hidden = !!o;
  $('#active-empty').textContent = snap.estop
    ? 'Robot đang dừng khẩn. Bỏ dừng khẩn trước khi tạo đơn.'
    : 'Robot đang rảnh. Tạo đơn mới ở bên dưới.';
  $('#active-body').hidden = !o;
  $('#active-id').textContent = o ? o.delivery_id : '';
  // voice only: the robot asked something back and waits for "đúng / không"
  const q = snap.voice_question;
  $('#voice-question').hidden = !q;
  $('#voice-question').textContent = q ? `Robot đang hỏi: “${q}” — trả lời “đúng” hoặc “không”` : '';
  if (!o) return;
  const rec = $('#active-recipient');
  rec.hidden = !o.recipient;
  if (o.recipient) rec.textContent = `Người nhận: ${o.recipient}`;
  renderVerify(o);
  renderInspect(o);
  const st = $('#active-state');
  st.className = `state ${STATE_CLASS[o.state] || ''}`;
  st.textContent = STATE_TEXT[o.state] || o.state;
  $('#active-route').replaceChildren(routeTag(o.source_station, o.destination_station));

  const effective = ['PAUSED', 'BLOCKED'].includes(o.state) ? o.resume_state : o.state;
  const idx = STEPS.findIndex(s => s[0] === effective);
  // the route with its stops: "Bỏ hàng lên" at the source, "Nhận hàng" at the destination
  // are station labels; the two legs between are small dots
  const stationOf = i => i <= 1 ? o.source_station : o.destination_station;
  const halt = { BLOCKED: ' is-stop', PAUSED: ' is-wait' }[o.state] || '';
  $('#active-steps').replaceChildren(...STEPS.map(([, text], i) =>
    el('li', { class: i < idx ? 'done' : i === idx ? `now${halt}` : '' },
      el('span', { class: 'node', 'aria-hidden': 'true' }, i % 2 === 0 ? '' : stationOf(i)),
      el('span', { class: 'step-text' }, text))));

  const nav = snap.nav || {};
  let line = '';
  if (['TO_PICKUP', 'TO_DROPOFF'].includes(o.state)) {
    line = `Đang đi tới trạm ${nav.station_id || '?'}`;
    if (nav.distance_remaining_m != null) line += ` · còn ${nav.distance_remaining_m.toFixed(1)} m`;
    if (nav.eta_s != null) line += ` · khoảng ${Math.round(nav.eta_s)} s`;
  } else if (snap.auto_confirm_s > 0 && ['WAIT_LOADING', 'WAIT_UNLOADING'].includes(o.state) && o.wait_since) {
    const left = Math.max(0, Math.ceil(snap.auto_confirm_s - (snap.time - o.wait_since)));
    line = `Tự đi tiếp sau ${left} s`;
  } else if (o.loaded) line = 'Hàng đang ở trên robot';
  $('#active-nav').textContent = line;

  const p = snap.person || {};
  const warn = $('#person-warn');
  warn.hidden = !p.blocked;
  if (p.blocked) {
    warn.textContent = p.nearest
      ? `Có người cách ${p.nearest.distance_m.toFixed(1)} m phía trước, robot dừng chờ`
      : 'Có người ở gần, robot dừng chờ';
  }
  $('#active-event').textContent = o.last_event;

  if (!isOperator()) return;
  const main = $('#btn-main');
  const confirm = { WAIT_LOADING: ['Đã bỏ hàng lên', 'CONFIRM_LOADED'],
                    WAIT_UNLOADING: ['Đã nhận hàng', 'CONFIRM_UNLOADED'] }[o.state];
  main.hidden = !confirm;
  if (confirm) { main.textContent = confirm[0]; main.dataset.intent = confirm[1]; }
  const pause = $('#btn-pause');
  pause.textContent = o.state === 'PAUSED' ? 'Tiếp tục' : 'Tạm dừng';
  pause.dataset.intent = o.state === 'PAUSED' ? 'RESUME' : 'PAUSE';
  const key = `${stationList().map(s => s.id + !!s.pose).join()}|${o.destination_station}`;
  if (keys.change !== key) {
    keys.change = key;
    fillStations($('#sel-change'), { except: o.destination_station, keep: false });
  }
}

$('#btn-main').addEventListener('click', ev => send({ intent: ev.target.dataset.intent, delivery_id: snap.active?.delivery_id }));
$('#btn-pause').addEventListener('click', ev => send({ intent: ev.target.dataset.intent, delivery_id: snap.active?.delivery_id }));
$('#btn-change').addEventListener('click', () => send({
  intent: 'CHANGE_DESTINATION', delivery_id: snap.active?.delivery_id,
  destination_station: $('#sel-change').value,
}));
armButton($('#btn-cancel'), 'Bấm lần nữa để hủy', () => send({ intent: 'CANCEL', delivery_id: snap.active?.delivery_id }));

function armButton(btn, armedText, action) {
  const label = btn.textContent;
  let timer = null;
  btn.addEventListener('click', () => {
    if (!btn.classList.contains('armed')) {
      btn.classList.add('armed');
      btn.textContent = armedText;
      timer = setTimeout(() => { btn.classList.remove('armed'); btn.textContent = label; }, 3000);
      return;
    }
    clearTimeout(timer);
    btn.classList.remove('armed');
    btn.textContent = label;
    action();
  });
}

function renderCreate() {
  if (!isOperator()) return;
  const submit = $('#create-form button[type=submit]');
  submit.disabled = !!snap.estop;                  // the server would refuse it anyway
  submit.title = snap.estop ? 'Đang dừng khẩn' : '';
  const key = stationList().map(s => s.id + !!s.pose).join();
  if (keys.create === key) return;
  keys.create = key;
  fillStations($('#sel-src'), { blank: 'chọn trạm…' });
  fillStations($('#sel-dst'), { blank: 'chọn trạm…' });
  fillStations($('#sel-pose'), { blank: 'chọn trạm…' });
  // walls that look alike: search only around the station the robot was put near
  fillStations($('#sel-near'), { blank: 'cả map' });
  for (const o of $('#sel-near').options) if (o.value && !o.disabled) o.textContent = `quanh trạm ${o.value}`;
}

$('#pose-form').addEventListener('submit', async ev => {
  ev.preventDefault();
  const sid = $('#sel-pose').value;
  if (!sid) return;
  // one click overwrote a good fix (laser on the walls) with an old station pose: ask first
  const m = snap.match;
  const good = typeof m === 'number' && m >= 0.5;
  const warn = good ? `\n\nĐang khớp tường ${Math.round(m * 100)}%: vị trí hiện tại có vẻ ĐÚNG, ` +
    'đặt lại sẽ ghi đè nó.' : '';
  if (!window.confirm(`Báo robot đang đứng ĐÚNG ở trạm ${sid}, đúng hướng như lúc lưu trạm?` +
                      warn)) return;
  try {
    const r = await api('POST', '/api/robot/initial_pose', { station: $('#sel-pose').value });
    toast(r.reason, 'ok');
  } catch (e) { toast(e.message, 'err'); }
});

$('#create-form').addEventListener('submit', async ev => {
  ev.preventDefault();
  const r = await send({ intent: 'CREATE_DELIVERY', source_station: $('#sel-src').value,
                         destination_station: $('#sel-dst').value });
  if (r?.decision === 'ACCEPTED') { $('#sel-src').value = ''; $('#sel-dst').value = ''; }
});

function renderVoice() {
  const items = snap.voice_requests || [];
  $('#card-voice').hidden = !items.length;
  $('#voice-count').textContent = items.length || '';
  const key = items.map(v => v.request_id).join() + stationList().length;
  if (keys.voice !== key) {               // rebuild only when the list changes (keeps picks)
    keys.voice = key;
    buildVoiceList(items);
  }
  // emergency stop can start / end while the list stays: update the approve buttons here
  for (const b of $$('#voice-list .approve')) {
    if (b.dataset.stale) continue;                        // locked while offline
    b.disabled = !!snap.estop;
    b.title = snap.estop ? 'Đang dừng khẩn' : '';
  }
}

function buildVoiceList(items) {
  $('#voice-list').replaceChildren(...items.map(v => {
    const li = el('li', {},
      el('div', { class: 'grow' },
        el('div', { class: 'title' }, `“${v.text || INTENT_TEXT[v.intent]}”`),
        el('div', { class: 'muted small' }, `${INTENT_TEXT[v.intent] || v.intent} · ${hhmmss(v.received_at)}`)));
    const fields = {};
    if (v.intent === 'CREATE_DELIVERY') fields.source_station = 'Từ';
    if (['CREATE_DELIVERY', 'CHANGE_DESTINATION'].includes(v.intent)) fields.destination_station = 'Đến';
    for (const [field, label] of Object.entries(fields)) {
      const sel = el('select', { 'aria-label': label, 'data-field': field });
      fillStations(sel, { blank: `${label}…`, keep: false });
      sel.value = v[field] || '';
      li.append(el('label', { class: 'small' }, label, sel));
    }
    if (isOperator()) {
      const pick = () => Object.fromEntries($$('select', li).map(s => [s.dataset.field, s.value]));
      li.append(
        el('button', { class: 'btn primary small approve',
          onclick: () => decideVoice(v.request_id, 'approve', pick()) }, 'Duyệt'),
        el('button', { class: 'btn small', onclick: () => decideVoice(v.request_id, 'reject', {}) }, 'Bỏ'));
    }
    return li;
  }));
}

// cloud orders (web khách) wait here for a staff decision; the cloud web has no staff page
function renderCloudOrders() {
  const items = snap.cloud?.pending || [];
  $('#card-cloud').hidden = !items.length;
  $('#cloud-count').textContent = items.length || '';
  const key = items.map(o => o.id).join() + (isOperator() ? 'op' : '');
  if (keys.cloud === key) return;            // rebuild only on change (keeps a typed reason)
  keys.cloud = key;
  $('#cloud-list').replaceChildren(...items.map(o => {
    const name = id => stationList().find(s => s.id === id)?.name || `Trạm ${id}`;
    const li = el('li', {},
      el('div', { class: 'grow' },
        el('div', { class: 'title' }, `${name(o.tram_lay)} → ${name(o.tram_giao)}`),
        el('div', { class: 'muted small' },
          `#${o.id} · ${o.ten_nguoi_gui || 'khách'} gửi cho ${o.ten_nguoi_nhan || '—'}` +
          (o.tao_luc ? ` · ${new Date(o.tao_luc).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' })}` : '')),
        o.ghi_chu ? el('div', { class: 'small' }, `Ghi chú: ${o.ghi_chu}`) : null));
    if (isOperator()) {
      const reason = el('input', { maxlength: 150, placeholder: 'Lý do nếu từ chối', 'aria-label': 'Lý do từ chối' });
      li.append(el('div', { class: 'cloud-actions' }, reason,
        el('button', { class: 'btn primary small', onclick: () => decideCloud(o.id, 'approve', '') }, 'Duyệt'),
        el('button', { class: 'btn small', onclick: () => decideCloud(o.id, 'reject', reason.value) }, 'Từ chối')));
    }
    return li;
  }));
}

async function decideCloud(id, decision, reason) {
  try {
    const r = await api('POST', `/api/cloud/${id}/${decision}`, { reason });
    toast(r.reason, r.ok ? 'ok' : 'warn');
    keys.cloud = null;
    poll();
  } catch (e) { toast(e.message, 'err'); }
}

async function decideVoice(id, decision, overrides) {
  try {
    showDecision(await api('POST', `/api/voice/${encodeURIComponent(id)}/${decision}`, overrides));
    poll();
  } catch (e) { toast(e.message, 'err'); }
}

function renderQueue() {
  const q = snap.queue || [];
  $('#queue-count').textContent = q.length || '';
  $('#queue-empty').hidden = q.length > 0;
  const key = q.map(o => o.delivery_id + o.destination_station).join();
  if (keys.queue === key) return;
  keys.queue = key;
  $('#queue-list').replaceChildren(...q.map((o, i) => el('li', {},
    el('span', { class: 'badge' }, i + 1),
    el('div', { class: 'grow' },
      el('div', { class: 'title' }, routeTag(o.source_station, o.destination_station)),
      el('div', { class: 'muted small' }, `${o.delivery_id} · ${o.created_by} · ${hhmmss(o.created_at)}`)),
    isOperator() ? el('button', { class: 'btn danger small',
      onclick: () => send({ intent: 'CANCEL', delivery_id: o.delivery_id }) }, 'Hủy') : null)));
}

function renderEvents() {
  const ev = (snap.events || []).slice(-25).reverse();
  const key = ev.length ? ev[0].t + ev.length : '';
  if (keys.events === key) return;
  keys.events = key;
  $('#events').replaceChildren(...ev.map(e => el('li', {}, el('time', {}, hhmmss(e.t)), el('span', {}, e.text))));
  if (!ev.length) $('#events').append(el('li', { class: 'muted' }, 'Chưa có gì.'));
}

/* ---------- emergency stop, battery, dock ---------- */

function renderUrl() {
  const lan = snap.web_urls?.lan;
  const box = $('#lan-url');
  const show = !!lan && !lan.includes('127.0.0.1');
  box.hidden = !show;
  if (show && box.dataset.url !== lan) {
    box.dataset.url = lan;
    box.replaceChildren('Điện thoại: ', el('b', {}, lan.replace(/^https?:\/\//, '')));
  }
}

function renderRobotIp() {
  // the IP the robot shows on its screen (TurtleBot 4 publishes it on <ns>/ip)
  const ip = snap.robot_ip;
  const box = $('#robot-ip');
  box.hidden = !ip;
  if (ip && box.dataset.ip !== ip) {
    box.dataset.ip = ip;
    box.replaceChildren('Robot: ', el('b', {}, ip));
  }
}

function renderLocalize() {
  // Nav2 that takes no goal: say so, not "the station is blocked"
  $('#wheels-banner').hidden = snap.wheels !== false;
  $('#moved-banner').hidden = !snap.moved;
  renderDockLocalize();
  const cl = snap.cloud || {};
  $('#cloud-chip').hidden = !cl.on;
  if (cl.on) {
    $('#cloud-chip').textContent = !cl.online ? 'Cloud: mất kết nối'
      : cl.warning ? 'Cloud: đang giữ đơn' : 'Cloud: đã kết nối';
    $('#cloud-chip').title = cl.error || cl.warning || `Robot ${cl.robot_id || ''} nhận đơn từ web khách`;
  }
  const bad = snap.nav2 && snap.nav2 !== 'active';
  $('#nav2-banner').hidden = !bad;
  if (bad) {
    $('#nav2-text').textContent = `bt_navigator: ${snap.nav2}. Robot không nhận lệnh đi (đơn sẽ thất bại). ` +
      'Tắt lệnh demo / Nav2 rồi chạy lại, kiểm tra không có 2 Nav2 cùng chạy.';
  }
  const m = snap.match;
  // low match: the robot is probably not where the map says, an order would go wrong
  const lost = typeof m === 'number' && m < 0.35;
  $('#match-warn').hidden = !lost;
  if (lost) {
    $('#match-warn').textContent = `Khớp tường chỉ ${Math.round(m * 100)}%: robot có thể đang lệch ` +
      'map. Đặt lại vị trí (dưới bản đồ) trước khi tạo đơn.';
  }
  const chip = $('#match-chip');
  chip.hidden = m === null || m === undefined;
  if (!chip.hidden) {
    chip.textContent = `Khớp tường ${Math.round(m * 100)}%`;
    chip.className = 'chip ' + (m >= 0.5 ? 'ok' : 'wait');
    chip.title = m >= 0.5 ? 'Tia laser trùng tường trên map: vị trí robot đúng'
      : 'Tia laser lệch tường: vị trí robot trên map có thể sai (tự dò hoặc chọn "Robot đang đứng ở")';
  }
  $('#localize-row').hidden = !snap.localize_available || !isOperator();
  const L = snap.localize;
  const running = !!(L && L.state === 'running');
  $('#localize-row').classList.toggle('running', running);
  $('#btn-localize').textContent = running ? 'Dừng dò' : 'Tự dò vị trí';
  $('#btn-localize').classList.toggle('danger', running);
  const p = snap.power || {};
  const why = running ? '' : bad ? 'Nav2 chưa hoạt động'
    : snap.wheels === false ? 'Bánh xe Create 3 đang bị khóa'
    : snap.estop ? 'Đang dừng khẩn' : snap.active ? 'Robot đang giao đơn'
    : p.task ? 'Robot đang về / rời dock' : p.docked ? 'Robot đang trên dock: bấm "Rời dock" trước'
    : (snap.person && snap.person.nearest) ? 'Có người ở gần phía trước robot' : '';
  $('#btn-localize').disabled = !!why;
  $('#sel-near').disabled = running || !!why;
  $('#btn-localize').title = why;
  if (L) {
    const fresh = running || snap.time - L.t < 60;
    $('#localize-text').textContent = fresh ? L.message
      : 'Robot lạc trên map: xoay chậm tại chỗ để tự tìm lại vị trí';
  }
}

$('#btn-localize').addEventListener('click', async () => {
  const running = snap && snap.localize && snap.localize.state === 'running';
  const near = $('#sel-near').value;
  const where = near ? `trong khoảng 1,6 m quanh trạm ${near}` : 'trên cả map';
  if (!running && !window.confirm(`Robot sẽ tự XOAY tại chỗ (tối đa 2 vòng) để tìm lại vị trí ${where}.\n` +
                                  'Cho người đứng cách robot ít nhất 0,5 m. Tiếp tục?')) return;
  try {
    const r = await api('POST', '/api/robot/localize', running ? { on: false } : { on: true, near });
    toast(r.reason, 'ok'); poll();
  } catch (e) { toast(e.message, 'err'); }
});

function renderInterrupted() {
  // orders left running when mission_manager stopped (closed as FAILED on restart)
  const list = snap.interrupted || [];
  $('#interrupted-banner').hidden = !list.length;
  if (!list.length) return;
  const parts = list.map(o => `${o.delivery_id} (${o.source} → ${o.destination}` +
    (o.loaded ? ', hàng có thể còn trên khay' : '') + ')');
  $('#interrupted-text').textContent =
    `Chương trình khởi động lại khi đang chạy: ${parts.join('; ')}. Đã đóng là thất bại.`;
}

// round 26: dock_localize again (laser fit around the dock pose) from the web
function renderDockLocalize() {
  const d = snap.dock_localize || {};
  const docked = !!(snap.power && snap.power.docked);
  const show = !!d.available && docked && isOperator();
  $('#dock-loc-row').hidden = !show;
  $('#btn-dock-loc-banner').hidden = !show;
  for (const b of [$('#btn-dock-loc'), $('#btn-dock-loc-banner')]) {
    b.disabled = !!d.running;
    b.textContent = d.running ? 'Đang định vị…' : 'Định vị lại trên dock';
  }
  const last = d.last;
  $('#dock-loc-text').textContent = d.running ? 'Đang khớp laser với tường quanh dock…'
    : last ? (last.ok ? `Đã lấy lại vị trí trên dock (${fmtTime(last.t)})`
      : `Không định vị được: ${last.text || 'xem terminal'}`)
    : 'Robot nằm trên dock: lấy lại vị trí từ laser (~2 s)';
}

async function dockLocalize() {
  try { await api('POST', '/api/localize/dock'); poll(); } catch (e) { toast(e.message, 'err'); }
}
$('#btn-dock-loc').addEventListener('click', dockLocalize);
$('#btn-dock-loc-banner').addEventListener('click', dockLocalize);

$('#btn-moved').addEventListener('click', async () => {
  try { await api('POST', '/api/robot/moved/clear'); poll(); } catch (e) { toast(e.message, 'err'); }
});

$('#btn-interrupted').addEventListener('click', async () => {
  try { await api('POST', '/api/interrupted/clear'); poll(); } catch (e) { toast(e.message, 'err'); }
});

function renderPower() {
  const on = !!snap.estop;
  $('#estop-banner').hidden = !on;
  const b = $('#btn-estop');
  b.classList.toggle('on', on);
  b.textContent = on ? 'ĐANG DỪNG KHẨN' : 'DỪNG KHẨN';
  const p = snap.power || {};
  const bat = $('#battery');
  bat.hidden = p.percent == null && p.docked == null;
  let text = p.percent == null ? 'Pin ?' : `Pin ${Math.round(p.percent)}%`;
  if (p.charging) text += ' · đang sạc';
  else if (p.docked && !p.no_charge) text += ' · trên dock';
  if (snap.power_text) text += ` · ${snap.power_text}`;
  bat.textContent = text;
  const low = p.no_charge || p.waiting_charge || (p.percent != null && p.percent < 20);
  bat.className = `battery ${low ? 'low' : p.charging ? 'charging' : ''}`;
  bat.title = p.no_charge ? 'Robot trên dock nhưng không sạc: kiểm tra dock đã cắm điện, robot nằm đúng chỗ'
    : p.waiting_charge ? 'Pin yếu: robot không nhận đơn mới tới khi sạc đủ' : '';
  const turning = !!(snap.localize && snap.localize.state === 'running');
  const stop = !!snap.estop;
  $('#btn-dock').disabled = !!snap.active || !!p.task || p.docked === true || turning || stop;
  $('#btn-undock').disabled = !!p.task || p.docked === false || turning || stop;
  for (const b of [$('#btn-dock'), $('#btn-undock')]) b.title = stop ? 'Đang dừng khẩn' : '';
}

$('#btn-estop').addEventListener('click', () => send({ intent: 'EMERGENCY_STOP' }));
$('#btn-release').addEventListener('click', () => send({ intent: 'RELEASE_STOP' }));
$('#btn-dock').addEventListener('click', () => send({ intent: 'GO_DOCK' }));
$('#btn-undock').addEventListener('click', () => send({ intent: 'UNDOCK' }));

/* ---------- robot microphone and speech ---------- */

// round 25B: USB microphone / speaker on the robot, robot <-> laptop in one click
function renderRobotAudio() {
  const r = snap.robot_audio || {};
  const parts = [];
  if (!r.running) parts.push('Loa/mic robot: robot_audio chưa chạy trên Pi');
  else if (!r.mic && !r.speaker) parts.push('Loa/mic robot: Chưa cắm');
  else parts.push(`Loa/mic robot: Đã cắm (mic ${r.mic ? '✓' : '✗'}, loa ${r.speaker ? '✓' : '✗'})`);
  parts.push(`· đang nghe bằng ${r.mic_on_robot ? 'robot' : 'laptop'}, nói bằng ` +
    `${r.speaker_on_robot ? 'robot' : 'laptop'}`);
  $('#robot-audio-text').textContent = parts.join(' ');
  const sel = $('#audio-use');
  if (document.activeElement !== sel) sel.value = r.use || 'auto';
  sel.disabled = !r.available;
  $('#btn-audio-test').disabled = !r.available || !r.speaker || r.volume === 0;
  $('#volume').hidden = r.volume == null;
  $('#volume-text').textContent = r.volume === 0 ? 'Tắt' : `${r.volume}%`;
  $('#volume-off').hidden = r.volume !== 0;
  $('#btn-vol-down').disabled = r.volume <= r.volume_min;
  $('#btn-vol-up').disabled = r.volume >= r.volume_max;
}

function renderVoiceRobot() {
  const a = snap.asr;
  const fresh = a && snap.ages?.asr !== undefined && snap.ages.asr < 3;
  $('#asr-missing').hidden = !!fresh;
  $('#asr-body').hidden = !fresh;
  const pill = $('#asr-state');
  if (fresh) {
    const [text, cls] = ASR_TEXT[a.state] || [a.state, ''];
    pill.textContent = text;
    pill.className = `pill ${cls}`;
    // off / waiting for the button: no level bar jumping with the noise of the room
    const micOff = (a.mic_off ?? a.state === 'muted') || !!a.mic_driving;
    if (a.state === 'muted' && !a.mic_off && a.mic_driving) pill.textContent = 'Robot đang chạy, mic tắt';
    else if (a.state === 'muted' && !micOff) pill.textContent = 'Robot đang nói';
    $('#asr-meter').hidden = ['muted', 'idle'].includes(a.state);
    const top = Math.max(a.threshold * 3, 1);
    $('#asr-level').style.width = `${Math.min(100, (a.level / top) * 100)}%`;
    $('#asr-threshold').style.left = `${Math.min(100, (a.threshold / top) * 100)}%`;
    const btn = $('#btn-listen');
    if (a.push_to_talk) {
      const talking = ['speech', 'recognizing'].includes(a.state);
      const armed = ['listening', 'speech', 'calibrating'].includes(a.state);
      btn.textContent = talking ? 'Nói xong' : armed ? 'Đang nghe… (bấm để hủy)' : 'Bấm để robot nghe';
      btn.dataset.on = armed || talking ? 'false' : 'true';
    } else {
      btn.textContent = micOff ? 'Bật mic' : 'Tắt mic';
      btn.dataset.on = micOff ? 'true' : 'false';
    }
    btn.disabled = !snap.listen_available || a.state === 'recognizing';
    // backup engine: ready / still loading (Whisper downloads ~500 MB once) / failed
    const backup = !a.fallback || a.fallback === 'none' ? ''
      : a.backup_failed ? ` (dự phòng ${a.fallback} lỗi)`
        : a.backup_ready === false ? ` (đang nạp ${a.fallback})` : ` (dự phòng ${a.fallback})`;
    $('#asr-info').textContent = `${a.backend}${backup}` +
      `${a.push_to_talk ? ' · bấm-để-nói' : a.mic_off ? '' : a.mic_driving ? ' · tới trạm tự mở' : ' · đang mở'}`;
  } else {
    pill.textContent = 'Không có micro';
    pill.className = 'pill';
  }

  renderRobotAudio();

  const said = (snap.spoken || []).slice(-1)[0];
  $('#robot-said').hidden = !said;
  if (said) $('#robot-said').textContent = said.text;

  const log = (snap.voice_log || []).slice(0, 6);
  const key = log.map(v => v.request_id + v.decision + (v.reason || '')).join();
  if (keys.vlog === key) return;
  keys.vlog = key;
  $('#voice-log').replaceChildren(...log.map(v => {
    let what = INTENT_TEXT[v.intent] || v.intent;
    if (v.intent === 'CREATE_DELIVERY') what += ` ${v.source_station || '?'} → ${v.destination_station || '?'}`;
    if (v.intent === 'CHANGE_DESTINATION') what += ` sang ${v.destination_station || '?'}`;
    const [label, cls] = v.pending ? ['Chờ duyệt', 'wait']
      : v.intent === 'UNKNOWN' ? ['Không hiểu', 'bad']
      : v.decision === 'ACCEPTED' ? ['Đã làm', 'ok'] : ['Không làm', 'bad'];
    return el('li', {},
      el('time', {}, hhmmss(v.t)),
      el('span', { class: 'heard' }, `“${v.text || '…'}”`),
      el('span', { class: `chip ${cls}` }, label),
      el('span', { class: 'what' }, v.intent === 'UNKNOWN' ? 'Không phải lệnh' : `${what} · ${v.reason || ''}`));
  }));
  if (!log.length) $('#voice-log').append(el('li', { class: 'muted small' }, el('span', {}, 'Chưa nghe lệnh nào.')));
}

$('#btn-listen').addEventListener('click', async ev => {
  try {
    await api('POST', '/api/voice/listen', { on: ev.currentTarget.dataset.on === 'true' });
    poll();
  } catch (e) { toast(e.message, 'err'); }
});

/* ---------- camera ---------- */

function renderCamera() {
  $('#card-camera').hidden = !snap.camera;
  const on = snap.camera && $('#cam-on').checked && !document.hidden;
  $('#cam').hidden = !on;
  if (on && !camTimer) {
    const load = () => { $('#cam').src = `/api/camera.jpg?t=${Date.now()}`; };
    load();
    // ~4 fps: the picture comes from the person detector, which runs at infer_rate_hz (5)
    camTimer = setInterval(load, 250);
  } else if (!on && camTimer) { clearInterval(camTimer); camTimer = null; }
}
$('#cam-on').addEventListener('change', () => snap && renderCamera());

/* ---------- map ---------- */

function mapBounds() {
  const m = snap.map;
  if (m) {
    return { x0: m.origin_x, y0: m.origin_y,
             x1: m.origin_x + m.width * m.resolution, y1: m.origin_y + m.height * m.resolution };
  }
  const pts = stationList().filter(s => s.pose && s.pose.x !== undefined).map(s => [s.pose.x, s.pose.y]);
  if (snap.robot) pts.push([snap.robot.x, snap.robot.y]);
  if (!pts.length) pts.push([0, 0]);
  const xs = pts.map(p => p[0]); const ys = pts.map(p => p[1]);
  let b = { x0: Math.min(...xs) - 1, y0: Math.min(...ys) - 1, x1: Math.max(...xs) + 1, y1: Math.max(...ys) + 1 };
  const cx = (b.x0 + b.x1) / 2; const cy = (b.y0 + b.y1) / 2;
  const w = Math.max(b.x1 - b.x0, 4); const h = Math.max(b.y1 - b.y0, 3);
  return { x0: cx - w / 2, x1: cx + w / 2, y0: cy - h / 2, y1: cy + h / 2 };
}

const DARK = window.matchMedia('(prefers-color-scheme: dark)');

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  if (ctx.roundRect) { ctx.roundRect(x, y, w, h, r); return; }
  ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
}

// 1 m grid; inside: only within the map frame (b), else across the whole canvas (W x H)
function drawGrid(ctx, P, b, color, inside, W, H) {
  const [left, top] = P(b.x0, b.y1); const [right, bottom] = P(b.x1, b.y0);
  const y0 = inside ? top : 0; const y1 = inside ? bottom : H;
  const x0 = inside ? left : 0; const x1 = inside ? right : W;
  ctx.save(); ctx.strokeStyle = color; ctx.lineWidth = 1;
  for (let x = Math.ceil(b.x0); x <= b.x1; x++) {
    const [px] = P(x, 0); ctx.beginPath(); ctx.moveTo(px, y0); ctx.lineTo(px, y1); ctx.stroke();
  }
  for (let y = Math.ceil(b.y0); y <= b.y1; y++) {
    const [, py] = P(0, y); ctx.beginPath(); ctx.moveTo(x0, py); ctx.lineTo(x1, py); ctx.stroke();
  }
  ctx.restore();
}

// a bar exactly 1 m long, bottom-left of the map frame
function drawScaleBar(ctx, P, b, scale, theme) {
  const [left] = P(b.x0, 0); const [, bottom] = P(0, b.y0);
  const x = left + 12; const y = bottom - 12;
  ctx.save();
  ctx.lineWidth = 4; ctx.strokeStyle = theme.halo;              // halo under the bar
  const bar = () => { ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x + scale, y);
    ctx.moveTo(x, y - 3); ctx.lineTo(x, y + 3); ctx.moveTo(x + scale, y - 3); ctx.lineTo(x + scale, y + 3); ctx.stroke(); };
  bar(); ctx.lineWidth = 1.5; ctx.strokeStyle = theme.ink; bar();
  ctx.font = '600 11px system-ui, sans-serif';
  const label = `1${NBSP}m`;
  ctx.lineWidth = 3; ctx.strokeStyle = theme.halo; ctx.strokeText(label, x + scale + 6, y + 4);
  ctx.fillStyle = theme.ink; ctx.fillText(label, x + scale + 6, y + 4);
  ctx.restore();
}

// a person: head + shoulders, white outline so it reads over walls and the cost layer
function drawPerson(ctx, x, y) {
  ctx.fillStyle = '#d92d20'; ctx.strokeStyle = '#fff'; ctx.lineWidth = 2;
  ctx.beginPath(); ctx.arc(x, y - 5, 4, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(x - 7, y + 9); ctx.quadraticCurveTo(x - 7, y, x, y);
  ctx.quadraticCurveTo(x + 7, y, x + 7, y + 9); ctx.closePath();
  ctx.fill(); ctx.stroke();
}

function drawArrow(ctx, x0, y0, x1, y1, color) {
  const a = Math.atan2(y1 - y0, x1 - x0);
  ctx.strokeStyle = color; ctx.fillStyle = color; ctx.lineWidth = 2.5; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(x1, y1);
  ctx.lineTo(x1 - 8 * Math.cos(a - 0.45), y1 - 8 * Math.sin(a - 0.45));
  ctx.lineTo(x1 - 8 * Math.cos(a + 0.45), y1 - 8 * Math.sin(a + 0.45));
  ctx.closePath(); ctx.fill(); ctx.lineCap = 'butt';
}

// a cost layer as an image placed on its map box (only the part with costs)
function drawCosts(ctx, P, scale, l, st) {
  $(l.box).hidden = !(st && st.on);
  if (!st || !st.on || !l.on || !st.box) return;
  if (l.version !== st.v) {
    l.version = st.v;
    const img = new Image(); const box = st.box;
    img.onload = () => { l.img = img; l.at = box; drawMap(); };
    img.src = `${l.url}?v=${st.v}`;
  }
  if (!l.img) return;
  const [x0, y0, x1, y1] = l.at;
  const [sx, sy] = P(x0, y1);
  ctx.imageSmoothingEnabled = true;
  ctx.drawImage(l.img, sx, sy, (x1 - x0) * scale, (y1 - y0) * scale);
}

// the path Nav2 follows now; answers false when there is none to draw
function drawPlan(ctx, P, theme) {
  const path = snap.plan;
  if (path) $('#plan-toggle').hidden = false;       // stays once seen: no jumping legend
  if (!path || !layers.plan.on) return false;
  ctx.save();
  ctx.lineCap = 'round'; ctx.lineJoin = 'round';
  ctx.beginPath();
  path.forEach(([x, y], i) => (i ? ctx.lineTo(...P(x, y)) : ctx.moveTo(...P(x, y))));
  ctx.strokeStyle = theme.halo; ctx.lineWidth = 6; ctx.stroke();
  ctx.strokeStyle = '#18a058'; ctx.lineWidth = 3; ctx.stroke();
  ctx.restore();
  return true;
}

function drawMap() {
  const canvas = $('#map');
  if (!snap || !canvas.offsetParent) return;
  const dpr = window.devicePixelRatio || 1;
  const W = canvas.clientWidth; const H = canvas.clientHeight;
  if (canvas.width !== Math.round(W * dpr)) { canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr); }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);

  // labels follow the page theme (dark mode); on a real map the image is light, keep dark ink
  const css = getComputedStyle(document.documentElement);
  const theme = snap.map && !DARK.matches ? { ink: '#18202b', halo: 'rgba(255,255,255,.9)' }
    : { ink: css.getPropertyValue('--ink').trim() || '#18202b', halo: css.getPropertyValue('--card').trim() || '#fff' };
  const b = mapBounds();
  const scale = Math.min(W / (b.x1 - b.x0), H / (b.y1 - b.y0)) * 0.96;
  const ox = (W - (b.x1 - b.x0) * scale) / 2; const oy = (H - (b.y1 - b.y0) * scale) / 2;
  const P = (x, y) => [ox + (x - b.x0) * scale, oy + (b.y1 - y) * scale];

  const m = snap.map;
  $('#map-note').textContent = $('#app-view').classList.contains('stale') && snap.time
    ? `dữ liệu lúc ${hhmmss(snap.time)}`                   // offline: say how old it is
    : m ? `${(m.width * m.resolution).toFixed(1)} × ${(m.height * m.resolution).toFixed(1)} m`
      : 'Chưa có /map: lưới 1 m';
  if (m) {
    if (mapImg.version !== m.version) {
      mapImg.version = m.version;
      const img = new Image();
      img.onload = () => { mapImg.img = img; drawMap(); };
      img.src = `/api/map.png?v=${m.version}`;
    }
    if (mapImg.img) {
      ctx.imageSmoothingEnabled = false;
      const [x, y] = P(b.x0, b.y1);
      if (DARK.matches) ctx.filter = 'invert(1) brightness(.85)';   // dark mode: no white glare
      ctx.drawImage(mapImg.img, x, y, (b.x1 - b.x0) * scale, (b.y1 - b.y0) * scale);
      ctx.filter = 'none';
    }
    // floor plan: 1 m grid over the map, kept inside the map frame
    drawGrid(ctx, P, b, DARK.matches ? 'rgba(200,210,230,.10)' : 'rgba(120,130,150,.14)', true);
  } else {
    drawGrid(ctx, P, b, 'rgba(120,130,150,.25)', false, W, H);
  }
  drawScaleBar(ctx, P, b, scale, theme);
  drawCosts(ctx, P, scale, layers.costmap, snap.costmap);
  $('#no-costmap').hidden = !!snap.costmap?.on;
  drawCosts(ctx, P, scale, layers.prox, snap.proxemics);

  const a = snap.active;
  // paused / blocked on the way to the pickup: still heading for the source station
  const leg = a && ['PAUSED', 'BLOCKED'].includes(a.state) ? a.resume_state : a && a.state;
  const target = a && ['TO_PICKUP', 'WAIT_LOADING'].includes(leg) ? a.source_station
    : a ? a.destination_station : null;
  const stations = stationList().filter(s => s.pose && s.pose.x !== undefined);

  // the route of the order: grey dashed source -> destination (the signature line);
  // once the goods are picked up, the part already driven is a thin solid line
  if (a) {
    const src = stations.find(s => s.id === a.source_station);
    const dst = stations.find(s => s.id === a.destination_station);
    if (src && dst) {
      ctx.save();
      ctx.globalAlpha = 0.55; ctx.strokeStyle = '#6b7b93'; ctx.lineCap = 'round';
      const picked = ['TO_DROPOFF', 'WAIT_UNLOADING'].includes(leg);
      const from = picked && snap.robot ? [snap.robot.x, snap.robot.y] : [src.pose.x, src.pose.y];
      if (picked && snap.robot) {
        ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.moveTo(...P(src.pose.x, src.pose.y)); ctx.lineTo(...P(...from)); ctx.stroke();
      }
      // robot -> destination is drawn green below once the goods are on board: no grey under it
      const greenToDst = picked && snap.robot && target === dst.id &&
        ['TO_DROPOFF', 'PAUSED', 'BLOCKED'].includes(a.state);
      if (!greenToDst) {
        ctx.setLineDash([2, 6]); ctx.lineWidth = 2.5;
        ctx.beginPath(); ctx.moveTo(...P(...from)); ctx.lineTo(...P(dst.pose.x, dst.pose.y)); ctx.stroke();
      }
      ctx.restore();
    }
  }

  // Nav2's own path; without one, a straight dashed line to the station
  const planned = drawPlan(ctx, P, theme);
  if (!planned && snap.robot && a && ['TO_PICKUP', 'TO_DROPOFF', 'PAUSED', 'BLOCKED'].includes(a.state)) {
    const t = stations.find(s => s.id === target);
    if (t) {
      ctx.save();
      ctx.setLineDash([6, 5]); ctx.strokeStyle = '#18a058'; ctx.lineWidth = 2.5; ctx.lineCap = 'round';
      ctx.beginPath(); ctx.moveTo(...P(snap.robot.x, snap.robot.y)); ctx.lineTo(...P(t.pose.x, t.pose.y)); ctx.stroke();
      ctx.restore();
    }
  }

  // stations as floor labels: a small dot where the station is, the label above it (so a
  // robot parked on the station is not hidden), a short heading tick if the pose has one
  for (const s of stations) {
    const isTarget = s.id === target;
    const color = isTarget ? '#18a058' : '#6b7b93';
    const [x, y] = P(s.pose.x, s.pose.y);
    ctx.fillStyle = color; ctx.beginPath(); ctx.arc(x, y, 3, 0, Math.PI * 2); ctx.fill();
    if (typeof s.pose.yaw === 'number') {
      ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.lineCap = 'round';
      ctx.beginPath(); ctx.moveTo(x, y);
      ctx.lineTo(x + Math.cos(s.pose.yaw) * 8, y - Math.sin(s.pose.yaw) * 8); ctx.stroke();
      ctx.lineCap = 'butt';
    }
    ctx.font = '600 12px system-ui, sans-serif';
    const w = Math.max(20, ctx.measureText(s.id).width + 10); const h = 18;
    const lx = x - w / 2; const ly = y - h - 8;
    ctx.fillStyle = isTarget ? color : theme.halo;        // target: solid green
    ctx.strokeStyle = color; ctx.lineWidth = 2;
    roundRect(ctx, lx, ly, w, h, 4); ctx.fill(); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(x, ly + h); ctx.lineTo(x, y - 3); ctx.stroke();   // label foot
    // dark text on the green: white on #18a058 is only 3.4:1, #0b1220 is 5.5:1
    ctx.fillStyle = isTarget ? '#0b1220' : theme.ink;
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillText(s.id, x, ly + h / 2 + 0.5);
    ctx.textAlign = 'start'; ctx.textBaseline = 'alphabetic';
  }

  if (snap.scan) {                       // laser points where the robot thinks it is
    ctx.fillStyle = '#c11574';            // not the people's red
    for (const [sx, sy] of snap.scan) { const [x, y] = P(sx, sy); ctx.fillRect(x - 1, y - 1, 2, 2); }
  }

  // walking direction from proxemics_node's tracks (people standing still: no arrow)
  for (const q of (snap.proxemics && snap.proxemics.people) || []) {
    const speed = Math.hypot(q.vx, q.vy);
    if (speed < 0.15) continue;
    const [x, y] = P(q.x, q.y);
    const len = Math.min(34, 12 + speed * 30);
    const ang = Math.atan2(-q.vy, q.vx);                 // canvas y points down
    drawArrow(ctx, x, y, x + Math.cos(ang) * len, y + Math.sin(ang) * len, '#d92d20');
  }

  for (const p of snap.persons || []) {
    if (!p.world) continue;
    const [x, y] = P(p.world.x, p.world.y);
    drawPerson(ctx, x, y);
    ctx.font = '600 12px system-ui, sans-serif';
    const label = `${p.distance_m.toFixed(1)}${NBSP}m`;
    // a solid tag instead of a text outline, so the distance stays readable over walls
    const w = ctx.measureText(label).width;
    ctx.fillStyle = theme.halo; roundRect(ctx, x + 10, y - 7, w + 6, 15, 4); ctx.fill();
    // dark mode: light red text on the dark tag (6.9:1); the icon itself stays #d92d20
    ctx.fillStyle = DARK.matches ? '#f28b82' : '#d92d20'; ctx.fillText(label, x + 13, y + 4);
  }

  if (snap.robot) {
    const [x, y] = P(snap.robot.x, snap.robot.y);
    const yaw = snap.robot.yaw;
    // TurtleBot 4 footprint (radius 0.17 m), to judge the room to walls and people
    const r = Math.max(12, 0.17 * scale);
    ctx.fillStyle = 'rgba(31,95,191,.12)'; ctx.strokeStyle = 'rgba(31,95,191,.45)'; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    ctx.fillStyle = '#1f5fbf';
    ctx.beginPath(); ctx.arc(x, y, 10, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = '#fff'; ctx.lineWidth = 2.5;
    ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x + Math.cos(yaw) * 16, y - Math.sin(yaw) * 16); ctx.stroke();
  }
}
window.addEventListener('resize', drawMap);
DARK.addEventListener?.('change', drawMap);

/* ---------- speech & typed commands ---------- */

const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
let recognizer = null;
(function setupMic() {
  const btn = $('#btn-mic');
  if (!Speech || !window.isSecureContext) {
    btn.disabled = true;
    btn.title = !Speech ? 'Trình duyệt này không có nhận dạng giọng nói (dùng Chrome hoặc Edge)'
                        : 'Micro trên trình duyệt cần HTTPS hoặc localhost';
    return;
  }
  btn.addEventListener('click', () => {
    if (recognizer) { recognizer.stop(); return; }
    recognizer = new Speech();
    recognizer.lang = 'vi-VN';
    recognizer.interimResults = false;
    recognizer.maxAlternatives = 1;
    recognizer.onresult = ev => understand(ev.results[0][0].transcript);
    recognizer.onerror = ev => toast(`Micro: ${ev.error}`, 'err');
    recognizer.onend = () => { recognizer = null; btn.classList.remove('listening'); $('#mic-label').textContent = 'Nói lệnh'; };
    btn.classList.add('listening');
    $('#mic-label').textContent = 'Đang nghe… (bấm để dừng)';
    recognizer.start();
  });
})();

$('#text-form').addEventListener('submit', ev => {
  ev.preventDefault();
  const text = $('#text-cmd').value.trim();
  if (text) understand(text);
});

async function understand(text) {
  const box = $('#parsed');
  try {
    const r = await api('POST', '/api/parse', { text });
    showParsed(r);
  } catch (e) {
    box.hidden = false;
    box.replaceChildren(el('span', {}, e.message));
  }
}

function showParsed(r) {
  const box = $('#parsed');
  box.hidden = false;
  const heard = el('div', { class: 'heard' }, `Nghe: “${r.text}”`);
  if (r.intent === 'UNKNOWN') {
    box.replaceChildren(heard, el('span', {}, 'Không hiểu lệnh. Thử: “mang từ trạm A đến trạm B”.'));
    return;
  }
  if (r.intent === 'VERIFY_PIN') {       // a code: check it at once, nothing to approve
    box.replaceChildren(heard);
    checkCode(r.pin).then(ok => { if (ok) { box.hidden = true; $('#text-cmd').value = ''; } });
    return;
  }
  if (r.intent === 'YES' || r.intent === 'NO') {
    // "xác nhận" / "xong rồi" means the step the robot is waiting for at the station
    const step = { WAIT_LOADING: 'CONFIRM_LOADED', WAIT_UNLOADING: 'CONFIRM_UNLOADED' }[snap?.active?.state];
    if (r.intent === 'NO' || !step) {
      box.replaceChildren(heard, el('span', {}, r.intent === 'NO' ? 'Không gửi lệnh nào.'
        : 'Robot chưa chờ xác nhận gì ở trạm.'));
      return;
    }
    r = { ...r, intent: step };
  }
  let what = INTENT_TEXT[r.intent] || r.intent;
  if (r.intent === 'CREATE_DELIVERY') what += ` ${r.source_station || '?'} → ${r.destination_station || '?'}`;
  if (r.intent === 'CHANGE_DESTINATION') what += ` sang ${r.destination_station || '?'}`;
  const req = { intent: r.intent, delivery_id: snap?.active?.delivery_id };
  if (r.source_station) req.source_station = r.source_station;
  if (r.destination_station) req.destination_station = r.destination_station;

  if (r.intent === 'CREATE_DELIVERY') {
    if (r.source_station) $('#sel-src').value = r.source_station;
    if (r.destination_station) $('#sel-dst').value = r.destination_station;
    if (!r.source_station || !r.destination_station) {
      box.replaceChildren(heard, el('span', {}, `Hiểu là: ${what}. Chọn nốt trạm còn thiếu rồi bấm Tạo đơn.`));
      return;
    }
  }
  const sendBtn = el('button', { class: 'btn primary small', onclick: async () => {
    box.hidden = true;
    $('#text-cmd').value = '';
    await send(req);
  } }, 'Gửi lệnh');
  box.replaceChildren(heard, el('strong', {}, `Hiểu là: ${what}`),
    ...(r.needs_confirm ? [el('span', { class: 'muted small' }, '(chưa chắc, kiểm tra lại)')] : []),
    sendBtn, el('button', { class: 'btn ghost small', onclick: () => { box.hidden = true; } }, 'Bỏ'));
}

/* ---------- statistics ---------- */

const fmtDur = s => s == null ? '–' : s < 60 ? `${Math.round(s)}${NBSP}s`
  : `${Math.floor(s / 60)}${NBSP}ph ${Math.round(s % 60)}${NBSP}s`;

async function loadStats() {
  try {
    const st = await api('GET', `/api/stats?period=${$('#stats-period').value}`);
    const voice = st.channels?.VOICE || 0;
    const tiles = [
      ['Tổng số đơn', st.total, `${st.finished} đã kết thúc`],
      ['Giao thành công', st.completed, `${st.failed} thất bại · ${st.cancelled} hủy`],
      ['Tỉ lệ thành công', st.success_rate == null ? '–' : `${st.success_rate}%`, 'trên số đơn đã kết thúc'],
      ['Thời gian trung bình', fmtDur(st.avg_duration_s),
        st.min_duration_s == null ? 'chưa có đơn xong' : `nhanh nhất ${fmtDur(st.min_duration_s)} · lâu nhất ${fmtDur(st.max_duration_s)}`],
      ['Đơn từ giọng nói', voice, st.total ? `${Math.round(100 * voice / st.total)}% số đơn` : ''],
    ];
    $('#kpis').replaceChildren(...tiles.map(([label, value, sub]) => el('div', { class: 'kpi' },
      el('div', { class: 'label' }, label), el('div', { class: 'value' }, value), el('div', { class: 'sub' }, sub))));
    $('#stats-routes').replaceChildren(...st.routes.map(r => el('tr', {},
      el('td', {}, routeTagFromText(r.route)), el('td', { class: 'num' }, r.total), el('td', { class: 'num' }, r.completed),
      el('td', { class: 'num' }, fmtDur(r.avg_s)))));
    if (!st.routes.length) $('#stats-routes').append(el('tr', {}, el('td', { colspan: 4, class: 'muted' }, 'Chưa có đơn kết thúc.')));
    $('#stats-reasons').replaceChildren(...st.fail_reasons.map(r => el('tr', {},
      el('td', { title: r.reason }, REASON_TEXT[r.reason] || r.reason), el('td', { class: 'num' }, r.count))));
    if (!st.fail_reasons.length) $('#stats-reasons').append(el('tr', {}, el('td', { colspan: 2, class: 'muted' }, 'Không có.')));
    renderCharging(st.charging || {});
  } catch (e) { toast(e.message, 'err'); }
}
$('#stats-period').addEventListener('change', loadStats);

const fmtPct = v => v == null ? '–' : `${Math.round(v)}%`;
const fmtTime = when;

function renderCharging(c) {
  const tiles = [
    ['Số lần sạc', c.count ?? 0, c.total_s ? `tổng ${fmtDur(c.total_s)} trên dock` : ''],
    ['Thời gian TB mỗi lần', fmtDur(c.avg_s), ''],
    ['Pin TB lúc về sạc', fmtPct(c.avg_start_pct), ''],
    ['Pin tăng TB mỗi lần', c.avg_gained_pct == null ? '–' : `${c.avg_gained_pct > 0 ? '+' : ''}${c.avg_gained_pct}%`,
      c.pct_per_hour == null ? '' : `≈ ${c.pct_per_hour}% mỗi giờ`],
  ];
  $('#charge-kpis').replaceChildren(...tiles.map(([label, value, sub]) => el('div', { class: 'kpi' },
    el('div', { class: 'label' }, label), el('div', { class: 'value' }, value), el('div', { class: 'sub' }, sub))));
  const cur = c.current;
  $('#charge-now').textContent = cur ? `Đang trên dock ${fmtDur(cur.duration_s)} · ${fmtPct(cur.start_pct)} → ${fmtPct(cur.percent)}` : '';
  const rows = (c.sessions || []).map(r => el('tr', {},
    el('td', { class: 'time-cell' }, fmtTime(r.started_at)), el('td', { class: 'num' }, fmtDur(r.duration_s)),
    el('td', { class: 'num' }, fmtPct(r.start_pct)), el('td', { class: 'num' }, fmtPct(r.end_pct)),
    el('td', { class: 'num' }, r.gained_pct == null ? '–' : `${r.gained_pct > 0 ? '+' : ''}${r.gained_pct}%`)));
  $('#charge-rows').replaceChildren(...rows);
  if (!rows.length) $('#charge-rows').append(el('tr', {}, el('td', { colspan: 5, class: 'muted' }, 'Chưa có lần sạc nào.')));
}

/* ---------- history, users, audit ---------- */

async function loadHistory() {
  try {
    const rows = await api('GET', '/api/history?limit=100');
    $('#history-body').replaceChildren(...rows.map(o => el('tr', {},
      el('td', { class: 'mono' }, o.delivery_id),
      el('td', {}, routeTag(o.source_station, o.destination_station)),
      el('td', {}, el('span', { class: `state ${STATE_CLASS[o.state] || ''}` }, STATE_TEXT[o.state] || o.state)),
      el('td', {}, o.created_by || ''),
      el('td', { title: o.input_channel || '' }, CHANNEL_TEXT[o.input_channel] || o.input_channel || ''),
      el('td', {}, o.last_event || ''), el('td', { class: 'time-cell' }, o.updated_at ? when(o.updated_at) : ''))));
    if (!rows.length) $('#history-body').append(el('tr', {}, el('td', { colspan: 7, class: 'muted' }, 'Chưa có đơn nào.')));
  } catch (e) { toast(e.message, 'err'); }
}
$('#btn-history').addEventListener('click', loadHistory);

let roles = [];
async function loadUsers() {
  try {
    roles = roles.length ? roles : await api('GET', '/api/roles');
    const roleSel = $('#user-form select[name=role]');
    if (!roleSel.options.length) roles.forEach(r => roleSel.append(el('option', { value: r.role }, r.name)));
    roleSel.value = 'operator';
    const users = await api('GET', '/api/users');
    $('#users-body').replaceChildren(...users.map(u => {
      const sel = el('select', { 'aria-label': `Vai trò của ${u.username}`, onchange: async ev => {
        try { await api('PATCH', `/api/users/${encodeURIComponent(u.username)}`, { role: ev.target.value }); toast('Đã đổi vai trò', 'ok'); }
        catch (e) { toast(e.message, 'err'); loadUsers(); }
      } }, ...roles.map(r => el('option', { value: r.role, selected: r.role === u.role }, r.name)));
      const pw = el('input', { type: 'password', placeholder: 'mật khẩu mới', size: 12 });
      const del = el('button', { class: 'btn danger small' }, 'Xóa');
      armButton(del, 'Chắc chắn?', async () => {
        try { await api('DELETE', `/api/users/${encodeURIComponent(u.username)}`); toast(`Đã xóa ${u.username}`, 'ok'); loadUsers(); }
        catch (e) { toast(e.message, 'err'); }
      });
      return el('tr', {}, el('td', {}, el('strong', {}, u.username)), el('td', {}, sel),
        el('td', { class: 'time-cell' }, when(u.created_at)),
        el('td', {}, el('span', { class: 'inline' }, pw, el('button', { class: 'btn small', onclick: async () => {
          try { await api('PATCH', `/api/users/${encodeURIComponent(u.username)}`, { password: pw.value }); pw.value = ''; toast('Đã đặt mật khẩu mới', 'ok'); }
          catch (e) { toast(e.message, 'err'); }
        } }, 'Đặt')), ' ', u.username === me.username ? null : del));
    }));
  } catch (e) { toast(e.message, 'err'); }
}

$('#user-form').addEventListener('submit', async ev => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  try {
    await api('POST', '/api/users', Object.fromEntries(f));
    toast(`Đã thêm ${f.get('username')}`, 'ok');
    ev.target.reset();
    loadUsers();
  } catch (e) { toast(e.message, 'err'); }
});

async function loadAudit() {
  try {
    const rows = await api('GET', '/api/audit?limit=200');
    $('#audit-body').replaceChildren(...rows.map(a => el('tr', {},
      el('td', { class: 'time-cell' }, when(a.t)), el('td', {}, a.username || ''),
      el('td', { title: a.channel || '' }, CHANNEL_TEXT[a.channel] || a.channel || ''),
      el('td', {}, intentText(a.intent)),
      el('td', {}, el('span', { class: `state ${{ ACCEPTED: 's-done', REJECTED: 's-wait' }[a.decision] || 's-stop'}`,
                             title: a.decision }, DECISION_TEXT[a.decision] || a.decision)),
      el('td', {}, a.reason || ''), el('td', { class: 'mono' }, a.delivery_id || ''))));
  } catch (e) { toast(e.message, 'err'); }
}
$('#btn-audit').addEventListener('click', loadAudit);

document.addEventListener('visibilitychange', () => snap && renderCamera());

/* ---------- start ---------- */

api('GET', '/api/me').then(showApp).catch(() => showLogin());


async function checkCode(pin) {
  const o = snap && snap.active;
  if (!o) { toast('Không có đơn nào đang chờ mã nhận hàng', 'warn'); return false; }
  try {
    await api('POST', `/api/order/${encodeURIComponent(o.delivery_id)}/verify`, { pin });
    toast('Đúng mã: đã xác nhận người nhận', 'ok');
    poll();
    return true;
  } catch (e) {
    toast(e.message, 'warn');
    return false;
  }
}

$('#verify-form')?.addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const input = $('#verify-input');
  if (await checkCode(input.value)) input.value = '';
});
// the 4th digit sends the code: no button to press
$('#verify-input')?.addEventListener('input', ev => {
  if (/^\d{4}$/.test(ev.target.value)) $('#verify-form').requestSubmit();
});

$('#btn-inspect')?.addEventListener('click', () => {
  const o = snap && snap.active;
  if (o) send({ intent: 'INSPECT_ITEM', delivery_id: o.delivery_id });
});
$('#btn-bg')?.addEventListener('click', () => teach('background'));
$('#btn-banned-test')?.addEventListener('click', () => teach('test'));
$('#btn-banned-export')?.addEventListener('click', () => teach('export'));
$('#banned-form')?.addEventListener('submit', (ev) => {
  ev.preventDefault();
  const name = $('#banned-name').value.trim();
  if (!name) { toast('Nhập tên vật trước', 'warn'); return; }
  teach('sample', name);
});

$('#audio-use')?.addEventListener('change', async (ev) => {
  try {
    await api('POST', '/api/audio/use', { use: ev.target.value });
    toast(`Đã chuyển: ${ev.target.selectedOptions[0].textContent}`, 'ok');
    poll();
  } catch (e) { toast(e.message, 'err'); }
});
for (const [id, up] of [['#btn-vol-down', false], ['#btn-vol-up', true]]) {
  $(id)?.addEventListener('click', async () => {
    try {
      const { volume } = await api('POST', '/api/audio/volume', { up });
      if (volume === 0) toast('Đã tắt loa: robot không nói từ câu sau', 'warn');
      else toast(`Âm lượng ${volume}%, áp dụng từ câu nói sau` +
        (volume > 100 ? '. Trên 100% có thể bị rè' : ''), 'ok');
      poll();
    } catch (e) { toast(e.message, 'err'); }
  });
}
$('#btn-audio-test')?.addEventListener('click', async () => {
  try {
    await api('POST', '/api/audio/test');
    toast('Đã gửi câu thử xuống loa robot', 'ok');
  } catch (e) { toast(e.message, 'err'); }
});

for (const [name, l] of Object.entries(layers)) {
  $(l.chk).checked = l.on;
  $(l.chk).addEventListener('change', (ev) => {
    l.on = ev.target.checked;
    try { localStorage.setItem(`tb4-${name}`, l.on ? 'on' : 'off'); } catch (e) { /* private mode */ }
    drawMap();
  });
}

// round 26: QR that opens the phone page /m (people scan it at the station)
$('#btn-mobile').addEventListener('click', () => {
  const url = (snap && snap.mobile_url) || `${location.origin}/m`;
  $('#mobile-qr').src = `/api/mobile_qr.svg?t=${Date.now()}`;
  $('#mobile-link').href = url;
  $('#mobile-link').textContent = url;
  $('#dlg-mobile').showModal();
});
