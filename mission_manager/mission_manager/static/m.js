// Phone page (/m, round 26): send an order, follow it, show the QR + PIN.
// Same server and session as the admin page; nothing technical is shown here.
'use strict';

const $ = s => document.querySelector(s);
let snap = null;
let mine = null;                       // the delivery_id this phone follows
try { mine = localStorage.getItem('tb4-m-order'); } catch (e) { /* private mode */ }

function remember(id) {
  mine = id;
  try { id ? localStorage.setItem('tb4-m-order', id) : localStorage.removeItem('tb4-m-order'); }
  catch (e) { /* private mode */ }
}

async function api(method, path, body) {
  const res = await fetch(path, {
    method, credentials: 'same-origin',
    headers: { 'X-TB4': '1', ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401 && path !== '/api/login') { showLogin(); throw new Error('Chưa đăng nhập'); }
  const data = res.headers.get('content-type')?.includes('json') ? await res.json() : null;
  if (!res.ok) throw new Error(data?.detail || `Lỗi ${res.status}`);
  return data;
}

function showLogin() { $('#login-view').hidden = false; $('#app-view').hidden = true; }

$('#login-form').addEventListener('submit', async ev => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  try {
    await api('POST', '/api/login', { username: f.get('username'), password: f.get('password') });
    $('#login-view').hidden = true;
    poll();
  } catch (e) { $('#login-error').textContent = e.message; }
});

/* ---------- stations ---------- */

function stations() {
  if (!snap) return [];
  if (snap.station_info?.length) return snap.station_info;
  return Object.keys(snap.stations || {}).map(id => ({ id, name: `trạm ${id}` }));
}

let stationKey = '';
function fillStations() {
  const list = stations();
  const key = JSON.stringify(list.map(s => [s.id, s.name]));
  if (key === stationKey) return;
  stationKey = key;
  for (const sel of [$('#src'), $('#dst')]) {
    const old = sel.value;
    sel.replaceChildren(new Option('chọn trạm…', ''));
    for (const s of list) {
      const named = s.name && s.name.toLowerCase() !== `trạm ${s.id}`.toLowerCase();
      sel.append(new Option(named ? `${s.name} (${s.id})` : `Trạm ${s.id}`, s.id));
    }
    sel.value = old;
  }
}

/* ---------- following an order ---------- */

const STEP = { PENDING: 0, TO_PICKUP: 0, WAIT_LOADING: 1, TO_DROPOFF: 2, WAIT_UNLOADING: 3, COMPLETED: 3 };

function findOrder() {
  if (!snap) return null;
  const all = [snap.active, ...(snap.queue || []), ...(snap.finished || [])].filter(Boolean);
  if (mine) return all.find(o => o.delivery_id === mine) || null;
  return snap.active || null;          // a recipient who did not send it: the current one
}

function textFor(o) {
  const st = o.state;
  if (st === 'PENDING') return ['Đơn đang chờ robot', 'Robot sẽ tới khi xong đơn trước'];
  if (st === 'TO_PICKUP') return [`Robot đang tới trạm ${o.source_station}`, eta()];
  if (st === 'WAIT_LOADING') {
    const sub = o.inspect_required && !o.inspected
      ? 'Bấm nút 3 trên robot rồi đưa hàng trước camera để kiểm tra'
      : 'Bỏ hàng lên khay rồi bấm nút xác nhận trên robot';
    return [`Robot đã tới trạm ${o.source_station}: mời bỏ hàng`, sub];
  }
  if (st === 'TO_DROPOFF') return [`Robot đang giao tới trạm ${o.destination_station}`, eta()];
  if (st === 'WAIT_UNLOADING') {
    return [`Robot đã tới trạm ${o.destination_station}`,
      o.verify_required && !o.verified ? 'Đưa mã QR bên dưới trước camera robot, hoặc nhập PIN' : 'Mời nhận hàng'];
  }
  if (st === 'COMPLETED') return ['Đã giao xong ✓', ''];
  if (st === 'PAUSED') return ['Robot đang tạm dừng', o.last_event || ''];
  if (st === 'BLOCKED') return ['Robot đang bị chặn đường', 'Robot chờ người tránh rồi đi tiếp'];
  if (st === 'CANCELLED') return ['Đơn đã hủy', o.last_event || ''];
  if (st === 'FAILED') return ['Đơn không giao được', o.last_event || ''];
  return [st, ''];
}

function eta() {
  const n = snap?.nav || {};
  if (n.eta_s != null) return `Còn khoảng ${Math.max(1, Math.round(n.eta_s / 60))} phút`;
  if (n.distance_remaining_m != null) return `Còn ${n.distance_remaining_m.toFixed(0)} m`;
  return '';
}

let lastStep = 0;
let qrFor = null;
function renderTrack() {
  const o = findOrder();
  $('#track').hidden = !o;
  $('#verify').hidden = true;
  if (!o) return;
  $('#track-title').textContent = `Đơn ${o.delivery_id}: ${o.source_station} → ${o.destination_station}`;
  const step = STEP[o.state] ?? lastStep;     // PAUSED / BLOCKED keep the last step shown
  lastStep = step;
  const final = ['COMPLETED', 'CANCELLED', 'FAILED'].includes(o.state);
  [...$('#steps').children].forEach((li, i) => {
    li.className = (o.state === 'COMPLETED' || i < step) ? 'done' : (i === step && !final ? 'now' : '');
  });
  const [main, sub] = textFor(o);
  $('#track-text').textContent = main;
  $('#track-text').className = 'big-text' + (o.state === 'COMPLETED' ? ' ok'
    : ['CANCELLED', 'FAILED', 'BLOCKED'].includes(o.state) ? ' bad' : '');
  $('#track-sub').textContent = sub;

  if (o.verify_required && !final) {
    $('#verify').hidden = false;
    if (qrFor !== o.delivery_id) {
      qrFor = o.delivery_id;
      $('#qr').src = `/api/order/${encodeURIComponent(o.delivery_id)}/qr.svg`;
    }
    $('#pin').textContent = o.pin || '';
    const waiting = o.state === 'WAIT_UNLOADING' && !o.verified;
    $('#pin-form').hidden = !waiting;
    $('#verify-ok').hidden = !o.verified;
    $('#verify-hint').textContent = snap.camera_on_demand
      ? 'Ở trạm giao: bấm nút 4 trên robot rồi đưa mã này trước camera.'
      : 'Ở trạm giao: đưa mã này trước camera robot.';
  }
}

$('#pin-form').addEventListener('submit', async ev => {
  ev.preventDefault();
  const o = findOrder();
  const pin = $('#pin-input').value.trim();
  if (!o || !/^\d{4}$/.test(pin)) return;
  try {
    await api('POST', `/api/order/${encodeURIComponent(o.delivery_id)}/verify`, { pin });
    $('#pin-input').value = '';
    poll();
  } catch (e) { $('#track-sub').textContent = e.message; }
});

$('#btn-forget').addEventListener('click', () => {
  remember(null);
  $('#track').hidden = true; $('#verify').hidden = true;
  $('#create').scrollIntoView({ behavior: 'smooth' });
});

/* ---------- new order ---------- */

$('#create-form').addEventListener('submit', async ev => {
  ev.preventDefault();
  const req = { intent: 'CREATE_DELIVERY', source_station: $('#src').value,
                destination_station: $('#dst').value };
  const who = $('#recipient').value.trim();
  if (who) req.recipient = who;
  if (req.source_station === req.destination_station) {
    $('#create-msg').textContent = 'Trạm lấy và trạm giao phải khác nhau'; return;
  }
  try {
    const r = await api('POST', '/api/request', req);
    if (r.decision === 'ACCEPTED' || r.decision === 'QUEUED') {
      remember(r.delivery_id);
      $('#create-msg').textContent = `Đã gửi đơn ${r.delivery_id}`;
      $('#recipient').value = '';
      poll();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } else {
      $('#create-msg').textContent = r.reason || 'Không gửi được';
    }
  } catch (e) { $('#create-msg').textContent = e.message; }
});

// browser speech (Chrome on Android, Safari): heard text -> the robot's own parser -> form
const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
if (Rec) {
  $('#btn-voice').hidden = false;
  $('#btn-voice').addEventListener('click', () => {
    const rec = new Rec();
    rec.lang = 'vi-VN'; rec.interimResults = false; rec.maxAlternatives = 1;
    $('#create-msg').textContent = 'Đang nghe…';
    rec.onresult = async e => {
      const text = e.results[0][0].transcript;
      try {
        const r = await api('POST', '/api/parse', { text });
        if (r.source_station) $('#src').value = r.source_station;
        if (r.destination_station) $('#dst').value = r.destination_station;
        if (r.recipient) $('#recipient').value = r.recipient;           // R26.2
        $('#create-msg').textContent = r.intent === 'CREATE_DELIVERY'
          ? `Nghe: “${text}”. Kiểm tra rồi bấm Gửi đơn.` : `Nghe: “${text}” (chưa hiểu, chọn tay)`;
      } catch (err) { $('#create-msg').textContent = err.message; }
    };
    rec.onerror = e => { $('#create-msg').textContent = `Không nghe được (${e.error})`; };
    rec.start();
  });
}

/* ---------- polling ---------- */

let timer = null;
async function poll() {
  clearTimeout(timer);
  try {
    snap = await api('GET', '/api/state');
    $('#app-view').hidden = false;
    $('#conn').textContent = snap.estop ? 'Đang dừng khẩn' : 'Đã kết nối';
    $('#conn').className = 'pill' + (snap.estop ? ' bad' : '');
    fillStations();
    renderTrack();
  } catch (e) {
    $('#conn').textContent = 'Mất kết nối';
    $('#conn').className = 'pill bad';
  }
  timer = setTimeout(poll, 1500);
}
poll();
