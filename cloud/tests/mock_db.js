// Bản giả của TB4_DB để xem giao diện không cần Supabase (cloud/tests/preview.html).
// ?as=none (chưa đăng nhập) | khach (mặc định) | op (vận hành); &live=1: robot chạy, đơn đổi bước.
'use strict';
(function () {
  const q = new URLSearchParams(location.search);
  const as = q.get('as') || 'khach';
  const ME = as === 'op' ? { id: 'u-op', email: 'hiep@uet.vn' } : { id: 'u-an', email: 'an@uet.vn' };
  const profile = as === 'op' ? { id: 'u-op', ten: 'Hiệp (vận hành)', vai_tro: 'van_hanh' }
    : { id: 'u-an', ten: 'Nguyễn An', vai_tro: 'nguoi_dung' };
  let session = as === 'none' ? null : { user: ME };
  const now = Date.now(), iso = ms => new Date(now - ms).toISOString();
  const stations = [
    { id: 'A', ten: 'Phòng thí nghiệm robot', x: 1.0, y: 1.0, an: false },
    { id: 'B', ten: 'Phòng học 301', x: 6.0, y: 4.0, an: false },
    { id: 'C', ten: 'Thư viện tầng 2', x: 8.5, y: 1.2, an: false },
  ];
  const robots = [{ id: 'r1', ten: 'Robot 1', trang_thai: 'dang_chay', lenh: null, pin: 78,
    x: 3.2, y: 2.4, yaw: 0.6, chi_tiet: 'A → B: Đang giao', cap_nhat: iso(500) }];
  const orders = [
    { id: 12, nguoi_gui: 'u-an', ten_nguoi_gui: 'Nguyễn An', ten_nguoi_nhan: 'thầy Nam',
      nguoi_nhan: null, tram_lay: 'A', tram_giao: 'B', ghi_chu: '2 bộ tài liệu đồ án, để trên khay',
      trang_thai: 'dang_giao', chi_tiet: null, ly_do: null, robot_id: 'r1', tao_luc: iso(6 * 60e3) },
    { id: 13, nguoi_gui: 'u-binh', ten_nguoi_gui: 'Trần Bình', ten_nguoi_nhan: 'Nguyễn An',
      nguoi_nhan: 'u-an', tram_lay: 'C', tram_giao: 'A', ghi_chu: null,
      trang_thai: 'da_xep', chi_tiet: 'Chờ nhân viên duyệt', ly_do: null, robot_id: 'r1', tao_luc: iso(60e3) },
    { id: 9, nguoi_gui: 'u-an', ten_nguoi_gui: 'Nguyễn An', ten_nguoi_nhan: 'chị Hoa (văn phòng khoa)',
      nguoi_nhan: null, tram_lay: 'B', tram_giao: 'C', ghi_chu: null,
      trang_thai: 'da_giao', chi_tiet: null, ly_do: null, robot_id: 'r1', tao_luc: iso(26 * 3600e3) },
    { id: 7, nguoi_gui: 'u-an', ten_nguoi_gui: 'Nguyễn An', ten_nguoi_nhan: 'Lan',
      nguoi_nhan: null, tram_lay: 'A', tram_giao: 'C', ghi_chu: null,
      trang_thai: 'loi', chi_tiet: null, ly_do: 'Robot không tới được trạm C (đường bị chặn)',
      robot_id: 'r1', tao_luc: iso(50 * 3600e3) },
  ];
  const events = {
    12: [['cho_duyet', 6 * 60e3], ['da_xep', 5 * 60e3], ['dang_toi_lay', 4 * 60e3],
      ['cho_bo_hang', 2.5 * 60e3, 'Chờ kiểm tra hàng (nút 3)'], ['dang_giao', 60e3]],
  };
  const secrets = { 12: { pin: '4829', qr_text: 'TB4:order-a1b2-012:4829' } };
  let settings = { tu_duyet: true };
  let nextId = 20, listener = null;
  const wait = (v, ms = 120) => new Promise(r => setTimeout(() => r(v), ms));
  const clone = v => JSON.parse(JSON.stringify(v));

  function mapUrl() {                     // phòng 10 m x 5.5 m vẽ như ảnh map của Nav2
    const res = 0.05, w = 200, h = 110, c = document.createElement('canvas');
    c.width = w; c.height = h;
    const g = c.getContext('2d');
    g.fillStyle = '#cdcdcd'; g.fillRect(0, 0, w, h);
    g.fillStyle = '#fefefe'; g.fillRect(2, 2, w - 4, h - 4);
    g.fillStyle = '#000'; g.fillRect(120, 2, 2, 28); g.fillRect(120, 52, 2, h - 54);
    g.fillRect(40, 70, 30, 12); g.fillRect(150, 20, 18, 8);
    return { url: c.toDataURL(), res, w, h };
  }

  window.TB4_DB = {
    async session() { return wait(session); },
    onAuth(cb) { this._auth = cb; },
    async signInGoogle() { throw new Error('Google chưa bật trong bản thử'); },
    async signIn(email, pw) {
      if (pw !== 'matkhau1') throw new Error('Sai email hoặc mật khẩu');
      session = { user: ME }; setTimeout(() => this._auth && this._auth(session)); return wait({ session });
    },
    async signUp() { return wait({ session: null }); },
    async signOut() { session = null; setTimeout(() => this._auth && this._auth(null)); },
    async resetPassword() { return wait(null); },
    async profile() { return wait(clone(profile)); },
    async updateName(id, ten) { profile.ten = ten; return wait(null); },
    async stations() { return wait(clone(stations)); },
    async settings() { return wait(clone(settings)); },
    async setAutoApprove(on) { settings.tu_duyet = on; return wait(null); },
    async robots() { return wait(clone(robots)); },
    async orders() {
      const vis = as === 'op' ? orders : orders.filter(o => o.nguoi_gui === ME.id || o.nguoi_nhan === ME.id);
      return wait(clone(vis));
    },
    async order(id) { return wait(clone(orders.find(o => o.id === id) || null)); },
    async events(id) {
      return wait((events[id] || []).map(([s, ago, note], i) => ({ id: id * 100 + i, order_id: id,
        trang_thai: s, ghi_chu: note || null, luc: iso(ago) })));
    },
    async secret(id) { return wait(clone(secrets[id] || null)); },
    async createOrder(row) {
      if (orders.filter(o => o.nguoi_gui === ME.id && !['da_giao', 'huy', 'loi'].includes(o.trang_thai)).length >= 2)
        throw new Error('Bạn đang có 2 đơn chưa xong, chờ xong rồi đặt tiếp');
      const o = { ...row, id: nextId++, nguoi_gui: ME.id, ten_nguoi_gui: profile.ten, nguoi_nhan: null,
        trang_thai: settings.tu_duyet ? 'da_xep' : 'cho_duyet', chi_tiet: null, ly_do: null,
        robot_id: null, tao_luc: new Date().toISOString() };
      orders.unshift(o); events[o.id] = [[o.trang_thai, 0]];
      return wait(clone(o));
    },
    async cancel(id) {
      const o = orders.find(x => x.id === id);
      if (!o || !['cho_duyet', 'da_xep', 'dang_toi_lay'].includes(o.trang_thai))
        throw new Error('Không huỷ được đơn này (đã quá bước huỷ hoặc không phải đơn của bạn)');
      o.trang_thai = 'huy'; o.ly_do = 'Người gửi huỷ'; return wait(null);
    },
    async approve(id, yes, reason) {
      const o = orders.find(x => x.id === id);
      o.trang_thai = yes ? 'da_xep' : 'huy'; o.ly_do = yes ? null : (reason || 'Vận hành từ chối');
      return wait(null);
    },
    async robotCommand(id, lenh) {
      const r = robots.find(x => x.id === id); r.lenh = lenh;
      setTimeout(() => {
        r.lenh = null; r.trang_thai = lenh === 'dung_khan' ? 'dung_khan' : 'dang_chay';
        r.cap_nhat = new Date().toISOString(); listener && listener('robots', 'UPDATE', clone(r));
      }, 1500);
      return wait(null);
    },
    async mapOf() {
      const m = mapUrl();
      return wait({ robot_id: 'r1', resolution: m.res, origin_x: 0, origin_y: 0, width: m.w,
        height: m.h, version: 1, url: m.url });
    },
    subscribe(cb, onState) {
      listener = cb;
      setTimeout(() => onState(true), 200);
      if (q.get('live') === '1') {
        let t = 0;
        setInterval(() => {
          const r = robots[0]; t += 1;
          r.x = Math.min(6.0, r.x + 0.25); r.y = Math.min(4.0, r.y + 0.15);
          r.cap_nhat = new Date().toISOString(); cb('robots', 'UPDATE', clone(r));
          if (t === 6) {
            const o = orders[0]; o.trang_thai = 'cho_nhan'; o.chi_tiet = 'Chờ quét mã QR hoặc nhập PIN';
            cb('orders', 'UPDATE', clone(o));
            cb('order_events', 'INSERT', { id: 9999, order_id: o.id, trang_thai: 'cho_nhan',
              ghi_chu: o.chi_tiet, luc: new Date().toISOString() });
          }
        }, 1000);
      }
      return () => { listener = null; };
    },
  };
})();
