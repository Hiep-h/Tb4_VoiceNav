// Web khách: gửi hàng, theo dõi đơn, mã nhận hàng, vận hành (docs/KE_HOACH_WEB_CLOUD.md mục 6).
'use strict';

const db = window.TB4_DB;
const CFG = window.TB4_CONFIG || {};
const ROBOT_ID = CFG.ROBOT_ID || 'r1';
const OFFLINE_S = 15;                 // robot coi như mất kết nối khi im quá lâu

const $ = s => document.querySelector(s);
const S = {                           // trạng thái của trang
  user: null, me: null, stations: [], robots: [], orders: [], settings: null,
  map: null, mapImg: null, detail: null, events: [], secret: null, online: true,
};

function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') n.className = v;
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) n.setAttribute(k, v === true ? '' : v);
  }
  for (const k of kids.flat()) if (k != null) n.append(k.nodeType ? k : String(k));
  return n;
}

let toastTimer = null;
function toast(text, kind = '') {
  const t = $('#toast');
  t.textContent = text; t.className = `toast ${kind}`; t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 3500);
}

async function busy(btn, fn) {
  btn.disabled = true;
  try { return await fn(); } finally { btn.disabled = false; }
}

/* ---------- chữ hiện cho người dùng ---------- */

const STATE = {
  cho_duyet: 'Chờ duyệt', da_xep: 'Chờ robot', dang_toi_lay: 'Robot đang tới lấy',
  cho_bo_hang: 'Chờ bỏ hàng', dang_giao: 'Đang giao', cho_nhan: 'Chờ nhận hàng',
  da_giao: 'Đã giao', huy: 'Đã huỷ', loi: 'Không giao được',
};
const STEP = { cho_duyet: 0, da_xep: 0, dang_toi_lay: 0, cho_bo_hang: 1, dang_giao: 2,
  cho_nhan: 3, da_giao: 3 };
const FINAL = ['da_giao', 'huy', 'loi'];
const CANCELLABLE = ['cho_duyet', 'da_xep', 'dang_toi_lay'];

const stationName = id => (S.stations.find(s => s.id === id) || {}).ten || `Trạm ${id}`;

function explain(o) {
  const src = stationName(o.tram_lay), dst = stationName(o.tram_giao);
  switch (o.trang_thai) {
    case 'cho_duyet': return ['Đơn đang chờ duyệt', 'Người vận hành sẽ duyệt đơn trong ít phút.'];
    case 'da_xep': return ['Đã duyệt, chờ robot', 'Robot sẽ tới khi xong việc đang làm.'];
    case 'dang_toi_lay': return [`Robot đang tới ${src}`, 'Chuẩn bị hàng ở trạm lấy.'];
    case 'cho_bo_hang': return [`Robot đã tới ${src}`,
      o.chi_tiet || 'Bỏ hàng lên khay rồi bấm nút xác nhận trên robot.'];
    case 'dang_giao': return [`Đang giao tới ${dst}`, 'Robot đi chậm, tránh người trên đường.'];
    case 'cho_nhan': return [`Robot đã tới ${dst}`,
      o.chi_tiet || 'Người nhận lấy hàng rồi xác nhận trên robot.'];
    case 'da_giao': return ['Đã giao xong', `Hàng đã tới ${dst}.`];
    case 'huy': return ['Đơn đã huỷ', o.ly_do || ''];
    case 'loi': return ['Không giao được', o.ly_do || 'Robot gặp lỗi khi chạy đơn.'];
    default: return [o.trang_thai, ''];
  }
}

const when = iso => {
  const d = new Date(iso);
  const today = new Date().toDateString() === d.toDateString();
  return d.toLocaleString('vi-VN', today ? { hour: '2-digit', minute: '2-digit' }
    : { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
};

function robotInfo() {
  const r = S.robots.find(x => x.id === ROBOT_ID) || S.robots[0];
  if (!r) return { text: 'Chưa có robot', kind: 'off', r: null };
  const age = (Date.now() - Date.parse(r.cap_nhat)) / 1000;
  if (r.trang_thai === 'offline' || age > OFFLINE_S) return { text: 'Robot ngoại tuyến', kind: 'off', r };
  const pin = r.pin != null ? ` · pin ${r.pin}%` : '';
  const text = { roi: 'Robot sẵn sàng', dang_chay: 'Robot đang chạy', sac_pin: 'Robot đang sạc',
    loi: 'Robot báo lỗi', dung_khan: 'Robot dừng khẩn' }[r.trang_thai] || r.trang_thai;
  const kind = { dung_khan: 'bad', loi: 'bad', dang_chay: 'busy' }[r.trang_thai] || 'ok';
  return { text: text + pin, kind, r };
}

/* ---------- đăng nhập ---------- */

let signup = false;
function setAuthMode(isSignup) {
  signup = isSignup;
  $('#tab-login').setAttribute('aria-selected', String(!isSignup));
  $('#tab-signup').setAttribute('aria-selected', String(isSignup));
  $('#row-name').hidden = !isSignup;
  $('#auth-submit').textContent = isSignup ? 'Tạo tài khoản' : 'Đăng nhập';
  $('#auth-pass').autocomplete = isSignup ? 'new-password' : 'current-password';
  $('#btn-forgot').hidden = isSignup;
  $('#auth-msg').textContent = '';
}
$('#tab-login').addEventListener('click', () => setAuthMode(false));
$('#tab-signup').addEventListener('click', () => setAuthMode(true));

$('#auth-form').addEventListener('submit', async ev => {
  ev.preventDefault();
  const email = $('#auth-email').value.trim(), pass = $('#auth-pass').value;
  const msg = $('#auth-msg');
  msg.className = 'form-msg';
  if (!/^\S+@\S+\.\S+$/.test(email)) { msg.textContent = 'Nhập email hợp lệ'; return; }
  if (pass.length < 6) { msg.textContent = 'Mật khẩu cần ít nhất 6 ký tự'; return; }
  await busy($('#auth-submit'), async () => {
    try {
      if (signup) {
        const name = $('#auth-name').value.trim();
        if (!name) { msg.textContent = 'Nhập tên hiển thị'; return; }
        const out = await db.signUp(email, pass, name);
        if (!out.session) {
          msg.className = 'form-msg ok';
          msg.textContent = 'Đã tạo tài khoản. Mở email để xác nhận rồi đăng nhập.';
          setTimeout(() => setAuthMode(false), 50);
        }
      } else {
        await db.signIn(email, pass);
      }
    } catch (e) { msg.textContent = e.message; }
  });
});

$('#btn-google').addEventListener('click', async () => {
  const msg = $('#auth-msg');
  msg.textContent = '';
  try { await db.signInGoogle(); } catch (e) { msg.textContent = e.message; }
});
$('#btn-forgot').addEventListener('click', async () => {
  const email = $('#auth-email').value.trim();
  const msg = $('#auth-msg');
  if (!/^\S+@\S+\.\S+$/.test(email)) { msg.textContent = 'Nhập email trước rồi bấm Quên mật khẩu'; return; }
  try {
    await db.resetPassword(email);
    msg.className = 'form-msg ok';
    msg.textContent = 'Đã gửi thư đặt lại mật khẩu (nếu email có tài khoản).';
  } catch (e) { msg.textContent = e.message; }
});

/* ---------- tài khoản ---------- */

$('#btn-account').addEventListener('click', () => {
  const m = $('#account-menu'), open = m.hidden;
  m.hidden = !open;
  $('#btn-account').setAttribute('aria-expanded', String(open));
  if (open) $('#me-name').value = S.me?.ten || '';
});
$('#name-form').addEventListener('submit', async ev => {
  ev.preventDefault();
  const ten = $('#me-name').value.trim();
  if (!ten) return;
  try {
    await db.updateName(S.user.id, ten);
    S.me.ten = ten; renderTop(); toast('Đã lưu tên', 'ok');
    $('#account-menu').hidden = true;
  } catch (e) { toast(e.message, 'err'); }
});
$('#btn-logout').addEventListener('click', async () => {
  try { await db.signOut(); } catch (e) { toast(e.message, 'err'); }
});

/* ---------- gửi hàng ---------- */

function fillStations() {
  const opts = S.stations.map(s => [s.id, `${s.ten} (${s.id})`]);
  for (const sel of [$('#f-src'), $('#f-dst')]) {
    const keep = sel.value;
    sel.replaceChildren(el('option', { value: '' }, 'Chọn trạm…'),
      ...opts.map(([v, t]) => el('option', { value: v }, t)));
    sel.value = opts.some(o => o[0] === keep) ? keep : '';
  }
  $('#order-form').hidden = !S.stations.length;
  $('#no-stations').hidden = !!S.stations.length;
}

$('#order-form').addEventListener('submit', async ev => {
  ev.preventDefault();
  const msg = $('#order-msg');
  const row = {
    tram_lay: $('#f-src').value, tram_giao: $('#f-dst').value,
    ten_nguoi_nhan: $('#f-to').value.trim(),
    email_nguoi_nhan: $('#f-email').value.trim() || null,
    ghi_chu: $('#f-note').value.trim() || null,
  };
  if (!row.tram_lay || !row.tram_giao) { msg.textContent = 'Chọn trạm lấy và trạm giao'; return; }
  if (row.tram_lay === row.tram_giao) { msg.textContent = 'Trạm lấy và trạm giao phải khác nhau'; return; }
  if (!row.ten_nguoi_nhan) { msg.textContent = 'Nhập tên người nhận'; $('#f-to').focus(); return; }
  if (row.email_nguoi_nhan && !/^\S+@\S+\.\S+$/.test(row.email_nguoi_nhan)) {
    msg.textContent = 'Email người nhận không hợp lệ'; return;
  }
  msg.textContent = '';
  await busy($('#btn-order'), async () => {
    try {
      const o = await db.createOrder(row);
      upsertOrder(o);
      $('#order-form').reset();
      toast(o.trang_thai === 'cho_duyet' ? 'Đã gửi đơn, chờ duyệt' : 'Đã gửi đơn', 'ok');
      location.hash = `#don/${o.id}`;
    } catch (e) { msg.textContent = e.message; }
  });
});

/* ---------- danh sách đơn ---------- */

// tuyến đường vẽ như tuyến xe: chấm trạm lấy, vạch, chấm trạm giao (CSS .route)
const routeEl = o => el('span', { class: 'route' },
  el('span', { class: 'stop from' }, stationName(o.tram_lay)),
  el('span', { class: 'sr' }, ' tới '),
  el('span', { class: 'stop to' }, stationName(o.tram_giao)));

const mine = o => o.nguoi_gui === S.user.id || o.nguoi_nhan === S.user.id;

function orderItem(o, { href = `#don/${o.id}`, extra = null } = {}) {
  const role = o.nguoi_gui === S.user.id ? 'Bạn gửi' : o.nguoi_nhan === S.user.id
    ? `Gửi cho bạn · từ ${o.ten_nguoi_gui || 'khách'}` : (o.ten_nguoi_gui || 'khách');
  return el('li', {},
    el('a', { href, class: 'row' },
      el('span', { class: 'main' },
        routeEl(o),
        el('span', { class: 'meta' }, `${role} · cho ${o.ten_nguoi_nhan} · ${when(o.tao_luc)}`)),
      el('span', { class: `state s-${o.trang_thai}` }, STATE[o.trang_thai] || o.trang_thai)),
    extra);
}

function renderMine() {
  const list = S.orders.filter(mine);
  $('#my-orders').replaceChildren(...list.map(o => orderItem(o)));
  $('#my-empty').hidden = list.length > 0;
  const active = list.filter(o => !FINAL.includes(o.trang_thai)).length;
  $('#badge-active').hidden = !active;
  $('#badge-active').textContent = active;
}

/* ---------- chi tiết đơn ---------- */

async function openDetail(id) {
  S.detail = id; S.events = []; S.secret = null;
  let o = S.orders.find(x => x.id === id);
  try {
    if (!o) { o = await db.order(id); if (o) upsertOrder(o, false); }
    if (!o) { toast('Không thấy đơn này', 'err'); location.hash = '#don'; return; }
    renderDetail();
    S.events = await db.events(id);
    await loadSecret(o);
    renderDetail();
  } catch (e) { toast(e.message, 'err'); }
}

async function loadSecret(o) {
  if (S.secret || !['cho_nhan', 'dang_giao', 'cho_bo_hang', 'dang_toi_lay', 'da_xep'].includes(o.trang_thai)) return;
  try { S.secret = await db.secret(o.id); } catch { S.secret = null; }
}

function renderDetail() {
  const o = S.orders.find(x => x.id === S.detail);
  if (!o) return;
  $('#d-title').replaceChildren(routeEl(o));
  $('#d-role').textContent = `Đơn #${o.id} · ${when(o.tao_luc)}`;
  const step = STEP[o.trang_thai];
  [...$('#d-steps').children].forEach((li, i) => {
    li.className = o.trang_thai === 'da_giao' || (step != null && i < step) ? 'done'
      : step === i && !FINAL.includes(o.trang_thai) && o.trang_thai !== 'cho_duyet' ? 'now' : '';
  });
  $('#d-steps').classList.toggle('stopped', ['huy', 'loi'].includes(o.trang_thai));
  const [main, sub] = explain(o);
  $('#d-main').textContent = main;
  $('#d-main').className = 'big' + (o.trang_thai === 'da_giao' ? ' ok'
    : ['huy', 'loi'].includes(o.trang_thai) ? ' bad' : '');
  $('#d-sub').textContent = sub;
  $('#d-from').textContent = o.nguoi_gui === S.user.id ? 'Bạn' : (o.ten_nguoi_gui || 'khách');
  $('#d-to').textContent = o.ten_nguoi_nhan + (o.nguoi_nhan === S.user.id ? ' (bạn)' : '');
  $('#d-note').textContent = o.ghi_chu || '—';
  const canCancel = o.nguoi_gui === S.user.id && CANCELLABLE.includes(o.trang_thai);
  $('#btn-cancel').hidden = !canCancel || !$('#cancel-confirm').hidden;
  if (!canCancel) $('#cancel-confirm').hidden = true;

  const showCode = S.secret && !FINAL.includes(o.trang_thai);
  // the recipient does not see the code (only the sender does): tell them whom to ask
  const askSender = !S.secret && o.nguoi_nhan === S.user.id && o.nguoi_gui !== S.user.id &&
    !FINAL.includes(o.trang_thai);
  $('#d-verify').hidden = !showCode && !askSender;
  $('#d-code').hidden = !showCode;
  $('#d-verify-hint').textContent = showCode
    ? 'Chỉ bạn thấy mã này. Gửi cho người nhận (chụp màn hình mã QR hoặc báo PIN). Ở trạm giao, người nhận đưa mã QR trước camera robot (bấm nút 4 nếu robot yêu cầu) hoặc đọc PIN.'
    : `Hỏi ${o.ten_nguoi_gui || 'người gửi'} mã QR hoặc PIN. Ở trạm giao, đưa mã QR trước camera robot hoặc đọc PIN.`;
  if (showCode) {
    $('#d-pin').textContent = S.secret.pin;
    const box = $('#d-qr');
    if (box.dataset.text !== S.secret.qr_text && window.qrcode) {
      const q = window.qrcode(0, 'M');
      q.addData(S.secret.qr_text); q.make();
      box.innerHTML = q.createSvgTag({ cellSize: 8, margin: 2, scalable: true });
      box.dataset.text = S.secret.qr_text;
    }
    $('#d-verify').classList.toggle('now', o.trang_thai === 'cho_nhan');
  }

  $('#d-events').replaceChildren(...S.events.map(e =>
    el('li', {}, el('time', {}, when(e.luc)), ' ',
      el('span', {}, STATE[e.trang_thai] || e.trang_thai),
      e.ghi_chu ? el('span', { class: 'muted' }, ` · ${e.ghi_chu}`) : null)));
  drawMap(o);
}

$('#btn-cancel').addEventListener('click', () => {
  $('#btn-cancel').hidden = true; $('#cancel-confirm').hidden = false;
  $('#btn-cancel-no').focus();
});
$('#btn-cancel-no').addEventListener('click', () => {
  $('#cancel-confirm').hidden = true; $('#btn-cancel').hidden = false;
});
$('#btn-cancel-yes').addEventListener('click', async ev => {
  await busy(ev.currentTarget, async () => {
    try {
      await db.cancel(S.detail);
      const o = S.orders.find(x => x.id === S.detail);
      if (o) { o.trang_thai = 'huy'; o.ly_do = 'Người gửi huỷ'; }
      $('#cancel-confirm').hidden = true;
      render(); toast('Đã huỷ đơn', 'ok');
    } catch (e) { toast(e.message, 'err'); }
  });
});

/* ---------- bản đồ ---------- */

async function loadMap() {
  try {
    S.map = await db.mapOf(ROBOT_ID);
    if (!S.map) return;
    const img = new Image();
    img.onload = () => { S.mapImg = img; if (S.detail) renderDetail(); };
    img.src = S.map.url;
  } catch { S.map = null; }
}

function drawMap(o) {
  const cv = $('#d-map'), msg = $('#d-map-msg');
  if (!S.map || !S.mapImg) {
    cv.hidden = true;
    msg.textContent = S.map ? 'Đang tải bản đồ…' : 'Robot chưa gửi bản đồ.';
    return;
  }
  cv.hidden = false;
  const m = S.map, img = S.mapImg;
  const w = cv.parentElement.clientWidth || 320;
  const scale = w / img.width, h = Math.round(img.height * scale);
  const dpr = window.devicePixelRatio || 1;
  cv.width = w * dpr; cv.height = h * dpr; cv.style.height = `${h}px`;
  const ctx = cv.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(img, 0, 0, w, h);
  const P = (x, y) => [((x - m.origin_x) / m.resolution) * scale,
    (img.height - (y - m.origin_y) / m.resolution) * scale];
  const dark = matchMedia('(prefers-color-scheme: dark)').matches;
  ctx.font = '600 13px system-ui, sans-serif';
  for (const s of S.stations) {
    const [x, y] = P(s.x, s.y);
    const on = s.id === o.tram_lay || s.id === o.tram_giao;
    ctx.fillStyle = on ? (dark ? '#e9edf2' : '#121821') : '#8a94a6';
    ctx.beginPath(); ctx.arc(x, y, on ? 7 : 5, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = '#fff'; ctx.lineWidth = 2; ctx.stroke();
    if (on) {
      const label = s.id === o.tram_lay ? `Lấy: ${s.id}` : `Giao: ${s.id}`;
      const tw = ctx.measureText(label).width;
      ctx.fillStyle = dark ? 'rgba(15,19,24,.88)' : 'rgba(255,255,255,.92)';
      ctx.fillRect(x + 9, y - 9, tw + 8, 18);
      ctx.fillStyle = dark ? '#e9edf2' : '#121821';
      ctx.fillText(label, x + 13, y + 5);
    }
  }
  const { r } = robotInfo();
  if (r && r.x != null) {
    const [x, y] = P(r.x, r.y), a = -(r.yaw || 0);
    ctx.save(); ctx.translate(x, y); ctx.rotate(a);
    ctx.fillStyle = '#e2560f'; ctx.strokeStyle = '#fff'; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(11, 0); ctx.lineTo(-7, -7); ctx.lineTo(-4, 0); ctx.lineTo(-7, 7);
    ctx.closePath(); ctx.fill(); ctx.stroke(); ctx.restore();
  }
  const info = robotInfo();
  msg.textContent = info.r ? `${info.text}. Cập nhật ${when(info.r.cap_nhat)}.` : info.text;
}

/* ---------- vận hành ---------- */

function renderOp() {
  const isOp = S.me?.vai_tro === 'van_hanh';
  $('#tab-op').hidden = !isOp;
  if (!isOp) return;
  $('#op-auto').checked = !!S.settings?.tu_duyet;
  $('#op-robots').replaceChildren(...S.robots.map(r => {
    const age = (Date.now() - Date.parse(r.cap_nhat)) / 1000;
    const off = r.trang_thai === 'offline' || age > OFFLINE_S;
    const stopped = r.trang_thai === 'dung_khan';
    const pending = r.lenh ? ` · đang gửi lệnh ${r.lenh === 'dung_khan' ? 'dừng' : 'chạy tiếp'}…` : '';
    return el('li', { class: 'robot' },
      el('div', {},
        el('b', {}, r.ten), ' ',
        el('span', { class: `pill ${off ? 'off' : stopped ? 'bad' : 'ok'}` },
          off ? 'Ngoại tuyến' : ({ roi: 'Sẵn sàng', dang_chay: 'Đang chạy', sac_pin: 'Đang sạc',
            loi: 'Lỗi', dung_khan: 'Dừng khẩn' }[r.trang_thai] || r.trang_thai)),
        el('div', { class: 'meta' }, `${r.pin != null ? `Pin ${r.pin}% · ` : ''}${r.chi_tiet || 'Không có đơn'}`
          + ` · ${when(r.cap_nhat)}${pending}`)),
      stopped
        ? el('button', { class: 'btn small', type: 'button', onclick: e => command(e, r.id, 'tiep_tuc') },
          'Cho chạy tiếp')
        : el('button', { class: 'btn small danger', type: 'button', onclick: e => command(e, r.id, 'dung_khan') },
          'Dừng khẩn'));
  }));
  const pend = S.orders.filter(o => o.trang_thai === 'cho_duyet');
  $('#op-pending').replaceChildren(...pend.map(o => orderItem(o, { extra: approveBox(o) })));
  $('#op-pending-empty').hidden = pend.length > 0;
  $('#badge-pending').hidden = !pend.length;
  $('#badge-pending').textContent = pend.length;
  $('#op-orders').replaceChildren(...S.orders.slice(0, 40).map(o => orderItem(o)));
}

function approveBox(o) {
  const reason = el('input', { maxlength: 200, placeholder: 'Lý do từ chối (không bắt buộc)',
    'aria-label': 'Lý do từ chối' });
  const act = yes => async e => {
    await busy(e.currentTarget, async () => {
      try { await db.approve(o.id, yes, reason.value.trim()); toast(yes ? 'Đã duyệt' : 'Đã từ chối', 'ok'); refresh(); }
      catch (err) { toast(err.message, 'err'); }
    });
  };
  return el('div', { class: 'approve' },
    el('button', { class: 'btn small primary', type: 'button', onclick: act(true) }, 'Duyệt'),
    reason,
    el('button', { class: 'btn small', type: 'button', onclick: act(false) }, 'Từ chối'));
}

async function command(ev, id, lenh) {
  await busy(ev.currentTarget, async () => {
    try {
      await db.robotCommand(id, lenh);
      toast(lenh === 'dung_khan' ? 'Đã gửi lệnh dừng khẩn' : 'Đã gửi lệnh chạy tiếp', 'ok');
      const r = S.robots.find(x => x.id === id); if (r) r.lenh = lenh;
      renderOp();
    } catch (e) { toast(e.message, 'err'); }
  });
}

$('#op-auto').addEventListener('change', async ev => {
  try {
    await db.setAutoApprove(ev.target.checked);
    S.settings = { tu_duyet: ev.target.checked };
    toast(ev.target.checked ? 'Đơn mới vào thẳng hàng đợi robot' : 'Đơn mới cần duyệt', 'ok');
  } catch (e) { ev.target.checked = !ev.target.checked; toast(e.message, 'err'); }
});

/* ---------- dữ liệu và thời gian thực ---------- */

function upsertOrder(o, rerender = true) {
  const i = S.orders.findIndex(x => x.id === o.id);
  if (i >= 0) S.orders[i] = { ...S.orders[i], ...o };
  else S.orders.unshift(o);
  S.orders.sort((a, b) => Date.parse(b.tao_luc) - Date.parse(a.tao_luc));
  if (rerender) render();
}

async function refresh() {
  try {
    const [stations, robots, orders, settings] = await Promise.all([
      db.stations(), db.robots(), db.orders(), db.settings()]);
    Object.assign(S, { stations, robots, orders, settings });
    fillStations(); render();
  } catch (e) { toast(e.message, 'err'); }
}

let unsubscribe = null;
function live() {
  if (unsubscribe) unsubscribe();
  unsubscribe = db.subscribe((table, type, row) => {
    if (table === 'orders' && row?.id != null) {
      if (type === 'DELETE') S.orders = S.orders.filter(x => x.id !== row.id);
      else upsertOrder(row, false);
      if (S.detail === row.id) loadSecret(row).then(renderDetail);
      render();
    } else if (table === 'robots' && row?.id) {
      const i = S.robots.findIndex(x => x.id === row.id);
      if (i >= 0) S.robots[i] = row; else S.robots.push(row);
      renderTop(); if (S.detail) drawMap(S.orders.find(x => x.id === S.detail) || {}); renderOp();
    } else if (table === 'order_events' && row?.order_id === S.detail) {
      if (!S.events.some(e => e.id === row.id)) S.events.push(row);
      renderDetail();
    }
  }, ok => {
    const was = S.online; S.online = ok;
    $('#net-bar').hidden = ok;
    if (ok && !was) refresh();              // nối lại: lấy lại mọi thứ đã lỡ
  });
}

/* ---------- khung trang ---------- */

function renderTop() {
  const info = robotInfo();
  const pill = $('#robot-pill');
  pill.textContent = info.text; pill.className = `pill ${info.kind}`;
  const name = S.me?.ten || S.user?.email || '';
  const words = name.replace(/\(.*?\)|@.*/g, '').match(/\p{L}+/gu) || [];
  const initials = words.slice(-2).map(w => w[0]).join('').toUpperCase();
  $('#btn-account').textContent = initials || '?';
  $('#btn-account').setAttribute('aria-label', `Tài khoản: ${name}`);
  $('#menu-name').textContent = `${name}${S.me?.vai_tro === 'van_hanh' ? ' · vận hành' : ''}`;
}

function route() {
  const [page, arg] = (location.hash.slice(1) || 'gui').split('/');
  const detail = page === 'don' && arg;
  const name = detail ? 'chi-tiet' : (['gui', 'don', 'van-hanh'].includes(page) ? page : 'gui');
  for (const p of ['gui', 'don', 'chi-tiet', 'van-hanh']) $(`#page-${p}`).hidden = p !== name;
  document.querySelectorAll('.tabs a').forEach(a =>
    a.setAttribute('aria-current', a.dataset.tab === (detail ? 'don' : name) ? 'page' : 'false'));
  if (detail) openDetail(Number(arg));
  else S.detail = null;
  render();
}
window.addEventListener('hashchange', () => { $('#account-menu').hidden = true; route(); });

function render() {
  if (!S.user) return;
  renderTop(); renderMine(); renderOp();
  if (S.detail) renderDetail();
}

async function enter(session) {
  S.user = session?.user || null;
  $('#view-auth').hidden = !!S.user;
  $('#view-app').hidden = !S.user;
  if (!S.user) { if (unsubscribe) unsubscribe(); unsubscribe = null; S.orders = []; return; }
  try { S.me = await db.profile(S.user.id); } catch { S.me = { ten: S.user.email, vai_tro: 'nguoi_dung' }; }
  await refresh();
  loadMap();
  live();
  route();
}

// robot "ngoại tuyến" tự hiện khi im lâu, không cần sự kiện
setInterval(() => { if (S.user) { renderTop(); if (S.me?.vai_tro === 'van_hanh') renderOp(); } }, 5000);

// bản web mới (Cloudflare Pages ghi version.json khi build)
let version = null;
async function checkVersion() {
  try {
    const v = (await (await fetch('version.json', { cache: 'no-store' })).json()).v;
    if (version && v && v !== version) $('#update-bar').hidden = false;
    version = version || v;
  } catch { /* không sao: lần sau thử lại */ }
}
$('#btn-reload').addEventListener('click', () => location.reload());

(async function start() {
  if (!db) { $('#view-setup').hidden = false; return; }
  checkVersion(); setInterval(checkVersion, 60000);
  db.onAuth(s => { if ((s?.user?.id || null) !== (S.user?.id || null)) enter(s); });
  try { await enter(await db.session()); } catch (e) { $('#view-auth').hidden = false; toast(e.message, 'err'); }
})();
