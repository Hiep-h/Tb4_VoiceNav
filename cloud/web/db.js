// Lớp dữ liệu: mọi lệnh gọi Supabase nằm ở đây, app.js chỉ gọi window.TB4_DB.
// Khi thử giao diện (cloud/tests/preview.html) một bản giả đặt TB4_DB trước file này.
'use strict';

(function () {
  if (window.TB4_DB) return;                                   // bản giả khi thử
  const cfg = window.TB4_CONFIG || {};
  if (!cfg.SUPABASE_URL || cfg.SUPABASE_URL.includes('<project>') || !window.supabase) {
    window.TB4_DB = null;                                      // app.js hiện "Chưa cấu hình"
    return;
  }
  const sb = window.supabase.createClient(cfg.SUPABASE_URL, cfg.SUPABASE_KEY, {
    auth: { persistSession: true, autoRefreshToken: true },
  });

  // lỗi Postgres (raise exception) -> câu tiếng Việt cho người dùng
  function fail(error) {
    if (!error) return;
    let msg = error.message || String(error);
    if (/Invalid login credentials/i.test(msg)) msg = 'Sai email hoặc mật khẩu';
    else if (/Email not confirmed/i.test(msg)) msg = 'Email chưa xác nhận: mở thư Supabase gửi để xác nhận';
    else if (/User already registered/i.test(msg)) msg = 'Email này đã có tài khoản: chọn Đăng nhập';
    else if (/Password should be/i.test(msg)) msg = 'Mật khẩu cần ít nhất 6 ký tự';
    else if (/Failed to fetch|NetworkError/i.test(msg)) msg = 'Không kết nối được máy chủ, kiểm tra mạng';
    throw new Error(msg);
  }
  const data = ({ data, error }) => { fail(error); return data; };

  window.TB4_DB = {
    async session() { return data(await sb.auth.getSession()).session; },
    onAuth(cb) { sb.auth.onAuthStateChange((_e, s) => cb(s)); },
    async signIn(email, password) { return data(await sb.auth.signInWithPassword({ email, password })); },
    async signUp(email, password, ten) {
      return data(await sb.auth.signUp({ email, password, options: { data: { ten } } }));
    },
    async signInGoogle() {
      fail((await sb.auth.signInWithOAuth({
        provider: 'google',
        options: { redirectTo: location.origin + location.pathname },
      })).error);
    },
    async signOut() { fail((await sb.auth.signOut()).error); },
    async resetPassword(email) {
      fail((await sb.auth.resetPasswordForEmail(email, { redirectTo: location.origin })).error);
    },
    async profile(id) { return data(await sb.from('profiles').select('id,ten,vai_tro').eq('id', id).single()); },
    async updateName(id, ten) { fail((await sb.from('profiles').update({ ten }).eq('id', id)).error); },
    async stations() {
      return data(await sb.from('stations').select('id,ten,x,y,an').eq('an', false).order('id'));
    },
    async settings() { return data(await sb.from('settings').select('tu_duyet').eq('id', 1).single()); },
    async setAutoApprove(on) { fail((await sb.from('settings').update({ tu_duyet: on }).eq('id', 1)).error); },
    async robots() { return data(await sb.from('robots').select('*').order('id')); },
    async orders(limit = 60) {
      return data(await sb.from('orders').select('*').order('tao_luc', { ascending: false }).limit(limit));
    },
    async order(id) { return data(await sb.from('orders').select('*').eq('id', id).maybeSingle()); },
    async events(id) {
      return data(await sb.from('order_events').select('*').eq('order_id', id).order('luc'));
    },
    async secret(id) {
      return data(await sb.from('order_secrets').select('pin,qr_text').eq('order_id', id).maybeSingle());
    },
    async createOrder(row) { return data(await sb.from('orders').insert(row).select().single()); },
    async cancel(id) { fail((await sb.rpc('huy_don', { p_id: id })).error); },
    async approve(id, yes, reason) {
      fail((await sb.rpc('duyet_don', { p_id: id, p_dong_y: yes, p_ly_do: reason || null })).error);
    },
    async robotCommand(id, lenh) { fail((await sb.from('robots').update({ lenh }).eq('id', id)).error); },
    async mapOf(robotId) {
      const m = data(await sb.from('maps').select('*').eq('robot_id', robotId).maybeSingle());
      if (!m) return null;
      const url = data(await sb.storage.from('maps').createSignedUrl(m.png_path, 3600)).signedUrl;
      return { ...m, url };
    },
    // thời gian thực: cb(table, eventType, row); onState(true/false) khi kênh nối / rớt
    subscribe(cb, onState) {
      const ch = sb.channel('tb4-theo-doi');
      for (const table of ['orders', 'robots', 'order_events']) {
        ch.on('postgres_changes', { event: '*', schema: 'public', table },
          p => cb(table, p.eventType, p.new && Object.keys(p.new).length ? p.new : p.old));
      }
      ch.subscribe(status => onState(status === 'SUBSCRIBED'));
      return () => sb.removeChannel(ch);
    },
  };
})();
