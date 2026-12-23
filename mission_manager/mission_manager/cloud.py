"""Cloud orders (Supabase) <-> this robot's mission_manager (docs/KE_HOACH_WEB_CLOUD.md mục 5).

Customers order on the cloud web (Cloudflare Pages + Supabase). This module runs in a thread
of mission_manager_node, logs in as the robot's own Supabase account (publishable key +
email/password, never a service_role key) and, once a second (CloudSync.step):

  * pushes the stations and the map picture (the robot is the source of truth for them);
  * every 2 s: robots row = state, battery, pose;
  * obeys robots.lenh (dung_khan / tiep_tuc) from the operator, then clears it;
  * takes new orders (rpc nhan_don_tiep) into a list that a staff member approves or rejects
    on the LAPTOP web (the cloud web is for customers only, Hiệp 19/12); an approved order is
    created in the mission core with bridge.request(CREATE_DELIVERY) - exactly like the laptop
    web, Nav2 is never touched here;
  * mirrors each order's state back (only when it changed), writes the PIN / QR text once,
    and cancels in the core what was cancelled on the cloud.

No rclpy here: tested with a fake HTTP and a fake bridge (test/test_cloud.py).
"""

from __future__ import annotations

import threading
import time

from mission_manager import core as c

STATE_MAP = {            # core state -> orders.trang_thai (mục 4.3)
    c.PENDING: 'da_xep', c.TO_PICKUP: 'dang_toi_lay', c.WAIT_LOADING: 'cho_bo_hang',
    c.TO_DROPOFF: 'dang_giao', c.WAIT_UNLOADING: 'cho_nhan', c.COMPLETED: 'da_giao',
    c.CANCELLED: 'huy', c.FAILED: 'loi',
}
FINAL = ('da_giao', 'huy', 'loi')
CORE_FINAL = (c.COMPLETED, c.CANCELLED, c.FAILED)
PENDING_MAX = 10         # cloud orders waiting for approval on the laptop web at most
WAIT_TEXT = 'Chờ nhân viên duyệt'
STAFF = (c.ADMIN, c.OPERATOR, c.SYSTEM)
HEARTBEAT_S = 2.0
BACKOFF_S = (5.0, 10.0, 30.0)
SETTINGS_S = 30.0        # look at settings.tu_duyet this often
HELD_TEXT = ('Cloud đang giữ đơn mới lại (settings.tu_duyet = false), web này không thấy. '
             'Chạy trong SQL Editor: update public.settings set tu_duyet = true where id = 1;')
DOCK_ID = 'S'


class CloudError(Exception):
    pass


def load_env(path):
    """KEY=VALUE lines -> dict (comments and blank lines ignored)."""
    out = {}
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                out[k.strip()] = v.strip()
    for k in ('SUPABASE_URL', 'SUPABASE_KEY', 'ROBOT_EMAIL', 'ROBOT_PASSWORD', 'ROBOT_ID'):
        if not out.get(k):
            raise CloudError(f'Thiếu {k} trong {path}')
    if 'service_role' in out['SUPABASE_KEY'] or out['SUPABASE_KEY'].startswith('sb_secret'):
        raise CloudError('Không dùng secret / service_role key: dùng publishable key')
    return out


class SupaRest:
    """Supabase REST (PostgREST + Auth + Storage) as one account; `http` is requests."""

    def __init__(self, url, key, email, password, http=None, clock=time.time):
        if http is None:
            import requests as http
        self.url, self.key = url.rstrip('/'), key
        self.email, self.password = email, password
        self.http, self.clock = http, clock
        self.token = self.refresh = None
        self.expires = 0.0

    def _auth(self, body, grant):
        try:
            r = self.http.post(f'{self.url}/auth/v1/token?grant_type={grant}', json=body,
                               headers={'apikey': self.key}, timeout=10)
        except Exception as exc:  # noqa: BLE001 - any network failure
            raise CloudError(f'mạng: {exc}') from exc
        if r.status_code != 200:
            self.token = None
            raise CloudError(f'đăng nhập {r.status_code}: {r.text[:120]}')
        j = r.json()
        self.token, self.refresh = j['access_token'], j.get('refresh_token')
        self.expires = self.clock() + float(j.get('expires_in', 3600))

    def login(self):
        if self.token and self.refresh and self.clock() > self.expires - 60:
            try:
                return self._auth({'refresh_token': self.refresh}, 'refresh_token')
            except CloudError:
                self.token = None
        if not self.token:
            self._auth({'email': self.email, 'password': self.password}, 'password')

    def _headers(self, extra=None):
        self.login()
        h = {'apikey': self.key, 'Authorization': f'Bearer {self.token}',
             'Content-Type': 'application/json'}
        h.update(extra or {})
        return h

    def _call(self, method, path, **kw):
        try:
            r = getattr(self.http, method)(f'{self.url}{path}', timeout=10, **kw)
        except Exception as exc:  # noqa: BLE001
            raise CloudError(f'mạng: {exc}') from exc
        if r.status_code == 401:
            self.token = None
        if r.status_code >= 400:
            raise CloudError(f'{method.upper()} {path.split("?")[0]} {r.status_code}: '
                             f'{r.text[:160]}')
        return r.json() if r.content else None

    def get(self, table, query=''):
        return self._call('get', f'/rest/v1/{table}?{query}', headers=self._headers())

    def patch(self, table, query, data):
        return self._call('patch', f'/rest/v1/{table}?{query}', json=data,
                          headers=self._headers({'Prefer': 'return=minimal'}))

    def upsert(self, table, rows, on_conflict):
        return self._call('post', f'/rest/v1/{table}?on_conflict={on_conflict}', json=rows,
                          headers=self._headers(
                              {'Prefer': 'resolution=merge-duplicates,return=minimal'}))

    def rpc(self, name, args):
        return self._call('post', f'/rest/v1/rpc/{name}', json=args, headers=self._headers())

    def upload(self, bucket, path, data, content_type='image/png'):
        h = self._headers({'Content-Type': content_type, 'x-upsert': 'true'})
        return self._call('post', f'/storage/v1/object/{bucket}/{path}', data=data, headers=h)


def cloud_state(order):
    """Core order (status dict) -> (trang_thai or None = keep, chi_tiet)."""
    state = order['state']
    if state in (c.PAUSED, c.BLOCKED):
        base = STATE_MAP.get(order.get('resume_state'))
        detail = 'Đang bị chặn đường, chờ người tránh' if state == c.BLOCKED else \
            'Tạm dừng' + (f": {order['last_event']}" if order.get('last_event') else '')
        return base, detail[:120]
    detail = None
    if state == c.WAIT_LOADING and order.get('inspect_required') and not order.get('inspected'):
        detail = 'Chờ kiểm tra hàng (nút 3)'
    elif state == c.WAIT_UNLOADING and order.get('verify_required') and not order.get('verified'):
        detail = 'Chờ quét mã QR hoặc nhập PIN'
    return STATE_MAP.get(state), detail


def robot_state(snap):
    if snap.get('estop'):
        return 'dung_khan'
    if snap.get('active'):
        return 'dang_chay'
    if (snap.get('power') or {}).get('charging'):
        return 'sac_pin'
    return 'roi'


class CloudSync:
    """All the syncing, one step() a second; `bridge` is mission_manager's Bridge (or a fake)."""

    def __init__(self, supa, bridge, robot_id, clock=time.monotonic, log=print):
        self.supa, self.bridge, self.robot_id = supa, bridge, robot_id
        self.clock, self.log = clock, log
        self.online = False
        self.error = None
        self.last_ok = None
        self._retry_at = 0.0
        self._fails = 0
        self._stations_key = None
        self._map_version = None
        self._beat_at = -1e9
        self._sent = {}          # cloud order id -> (trang_thai, chi_tiet, ly_do) last written
        self._pins = set()       # cloud order ids whose PIN is written
        self._recovered = False
        self._links = {}         # cloud order id -> delivery_id the core runs, not yet written
        # pending and _decisions are shared with the web thread (status / decide): every read
        # and write holds _dlock, only around the dict / list itself, never around supa / bridge
        # calls (Bridge.snapshot holds bridge.lock and calls status()) (R28.1)
        self.pending = {}        # cloud order id -> row, waiting for approval on the laptop web
        self._decisions = []     # (cloud id, approve, reason, approver label) from the web thread
        self.held = False        # settings.tu_duyet is off: new orders never get here
        self._settings_at = None
        self._dlock = threading.Lock()
        self.actor_op = c.Actor('web cloud (vận hành)', c.OPERATOR, 'CLOUD')

    # ----- status for the laptop web -----

    def status(self):
        with self._dlock:
            decided = {d[0] for d in self._decisions}
            rows = list(self.pending.items())
        keys = ('id', 'tram_lay', 'tram_giao', 'ten_nguoi_gui', 'ten_nguoi_nhan', 'ghi_chu',
                'tao_luc')
        pending = [{k: row.get(k) for k in keys}
                   for oid, row in rows if oid not in decided]
        return {'on': True, 'online': self.online, 'error': self.error,
                'warning': HELD_TEXT if self.held else None,
                'robot_id': self.robot_id, 'pending': pending,
                'last_ok_s': None if self.last_ok is None else
                round(self.clock() - self.last_ok, 1)}

    def decide(self, order_id, approve, actor, reason=''):
        """Laptop web (any thread): approve / reject a cloud order; done at the next step()."""
        if actor.role not in STAFF:
            return {'ok': False, 'reason': 'Chỉ nhân viên hoặc quản trị được duyệt đơn'}
        try:
            oid = int(order_id)
        except (TypeError, ValueError):
            return {'ok': False, 'reason': 'Mã đơn không hợp lệ'}
        with self._dlock:
            if oid not in self.pending:
                return {'ok': False, 'reason': f'Đơn web #{oid} không còn chờ duyệt'}
            if any(d[0] == oid for d in self._decisions):
                return {'ok': False, 'reason': f'Đơn web #{oid} đang được xử lý'}
            self._decisions.append((oid, bool(approve), str(reason or '').strip()[:150],
                                    actor.label))
        return {'ok': True, 'reason': ('Đã duyệt' if approve else 'Đã từ chối') +
                f' đơn web #{oid}'}

    # ----- one step -----

    def step(self):
        now = self.clock()
        if now < self._retry_at:
            return False
        try:
            self.supa.login()
            snap = self.bridge.snapshot()
            self._push_stations(snap)
            self._push_map(snap)
            if now - self._beat_at >= HEARTBEAT_S:
                self._heartbeat(snap)
                self._beat_at = now
            self._command(snap)
            mine = self._my_orders()
            self._write_links(mine)
            if not self._recovered:
                self._recover(mine)
                self._recovered = True
            self._sync_pending(mine)
            self._apply_decisions()
            self._push_states(mine)
            self._cancel_from_cloud(mine)
            self._take_new()
            self._check_held(now)
        except CloudError as exc:
            self._fails += 1
            self._retry_at = now + BACKOFF_S[min(self._fails, len(BACKOFF_S)) - 1]
            if self.online or self.error is None:
                self.log(f'Cloud: mất kết nối ({exc})')
            self.online, self.error = False, str(exc)[:200]
            return False
        if not self.online:
            self.log('Cloud: đã kết nối')
        self.online, self.error, self._fails = True, None, 0
        self.last_ok = now
        return True

    # ----- stations, map, heartbeat, command -----

    def _push_stations(self, snap):
        items = [s for s in (snap.get('station_info') or [])
                 if s.get('pose') and s.get('id') != DOCK_ID]
        key = tuple((s['id'], s.get('name'), s['pose'].get('x'), s['pose'].get('y'),
                     s['pose'].get('yaw')) for s in items)
        if key == self._stations_key:
            return
        rows = [{'id': s['id'], 'ten': str(s.get('name') or f"Trạm {s['id']}")[:60],
                 'x': float(s['pose']['x']), 'y': float(s['pose']['y']),
                 'yaw': float(s['pose'].get('yaw') or 0.0), 'robot_id': self.robot_id,
                 'an': False} for s in items]
        known = self.supa.get('stations', f'robot_id=eq.{self.robot_id}&select=id,an') or []
        ids = {r['id'] for r in rows}
        gone = [k['id'] for k in known if k['id'] not in ids and not k.get('an')]
        if rows:
            self.supa.upsert('stations', rows, 'id')
        if gone:
            self.supa.patch('stations', f"id=in.({','.join(gone)})", {'an': True})
        self._stations_key = key

    def _push_map(self, snap):
        meta = snap.get('map')
        if not meta or meta.get('version') == self._map_version:
            return
        png = self.bridge.map_png()
        if not png:
            return
        path = f"{self.robot_id}/map-{meta['version']}.png"
        self.supa.upload('maps', path, png)
        self.supa.upsert('maps', [{
            'robot_id': self.robot_id, 'resolution': meta['resolution'],
            'origin_x': meta['origin_x'], 'origin_y': meta['origin_y'],
            'width': meta['width'], 'height': meta['height'],
            'version': meta['version'], 'png_path': path}], 'robot_id')
        self._map_version = meta.get('version')

    def _heartbeat(self, snap):
        pose = snap.get('robot') or {}
        power = snap.get('power') or {}
        active = snap.get('active')
        detail = None
        if active:
            detail = f"{active.get('source_station')} → {active.get('destination_station')}: " \
                     f"{active.get('state_text') or active.get('state')}"
        data = {'trang_thai': robot_state(snap), 'pin': power.get('percent'),
                'x': pose.get('x'), 'y': pose.get('y'), 'yaw': pose.get('yaw'),
                'chi_tiet': detail[:120] if detail else None}
        if data['pin'] is not None:
            data['pin'] = int(max(0, min(100, round(data['pin']))))
        self.supa.patch('robots', f'id=eq.{self.robot_id}', data)

    def _command(self, snap):
        rows = self.supa.get('robots', f'id=eq.{self.robot_id}&select=lenh') or []
        cmd = rows[0].get('lenh') if rows else None
        if not cmd:
            return
        if cmd == 'dung_khan' and not snap.get('estop'):
            self.bridge.request({'intent': c.EMERGENCY_STOP}, self.actor_op)
            self.log('Cloud: vận hành bấm Dừng khẩn trên web')
        elif cmd == 'tiep_tuc' and snap.get('estop'):
            self.bridge.request({'intent': c.RELEASE_STOP}, self.actor_op)
            self.log('Cloud: vận hành cho chạy tiếp trên web')
        self.supa.patch('robots', f'id=eq.{self.robot_id}', {'lenh': None})

    # ----- orders -----

    def _my_orders(self):
        return self.supa.get(
            'orders', f'robot_id=eq.{self.robot_id}&trang_thai=not.in.(da_giao,huy,loi)'
                      '&select=id,trang_thai,chi_tiet,ly_do,delivery_id,tram_lay,tram_giao,'
                      'ten_nguoi_gui,ten_nguoi_nhan,ghi_chu,tao_luc&order=tao_luc') or []

    def _core_orders(self):
        with self.bridge.lock:
            return {k: o.status() for k, o in self.bridge.core.orders.items()}, \
                {k: (o.pin, o.qr_text) for k, o in self.bridge.core.orders.items()
                 if o.verify_required}

    @staticmethod
    def customer(row):
        """The core actor of a cloud order: the same label creates and cancels it."""
        who = str(row.get('ten_nguoi_gui') or 'khách')[:30]
        return c.Actor(f'web: {who}', c.OPERATOR, 'CLOUD')

    def _create(self, row):
        req = {'intent': c.CREATE_DELIVERY, 'source_station': row['tram_lay'],
               'destination_station': row['tram_giao']}
        if row.get('ten_nguoi_nhan'):
            req['recipient'] = str(row['ten_nguoi_nhan'])[:40]
        out = self.bridge.request(req, self.customer(row))
        if out.get('decision') == c.ACCEPTED and out.get('delivery_id'):
            # the core runs it now: remember the link first, so a failed write is retried
            # next step instead of leaving the cloud order stuck at da_xep (found 19/12)
            self._links[row['id']] = out['delivery_id']
            self.log(f"Cloud: nhận đơn {row['id']} → {out['delivery_id']}")
            self._write_links([row])
            return True
        reason = str(out.get('reason') or 'Robot từ chối đơn')[:200]
        self.supa.patch('orders', f"id=eq.{row['id']}", {'trang_thai': 'loi', 'ly_do': reason})
        self._sent[row['id']] = ('loi', None, reason)
        self.log(f"Cloud: robot từ chối đơn {row['id']}: {reason}")
        return False

    def _write_links(self, mine):
        for row in mine:
            did = self._links.get(row['id'])
            if did is None:
                continue
            if row.get('delivery_id') != did:
                self.supa.patch('orders', f"id=eq.{row['id']}", {'delivery_id': did})
            row['delivery_id'] = did
            del self._links[row['id']]

    def _recover(self, mine):
        """After a restart: orders the core no longer knows fail (taken but not approved
        yet ones go back to the approval list in _sync_pending)."""
        core, _ = self._core_orders()
        for row in mine:
            if row.get('delivery_id') and row['delivery_id'] not in core:
                reason = 'Robot khởi động lại giữa đơn'
                self.supa.patch('orders', f"id=eq.{row['id']}",
                                {'trang_thai': 'loi', 'ly_do': reason})
                row['trang_thai'] = 'loi'
                self._sent[row['id']] = ('loi', None, reason)

    def _sync_pending(self, mine, prune=True):
        """Taken orders without a core delivery = waiting for approval on the laptop web."""
        live = {r['id']: r for r in mine}
        with self._dlock:
            gone = [o for o in self.pending if prune and o not in live]   # cancelled on cloud
            for oid in gone:
                del self.pending[oid]
        for oid in gone:
            self.log(f'Cloud: đơn web #{oid} không còn chờ duyệt (khách huỷ?)')
        for row in mine:
            if row.get('delivery_id') or row['id'] in self._links or row['trang_thai'] != 'da_xep':
                continue
            with self._dlock:
                new = row['id'] not in self.pending
                if new:
                    self.pending[row['id']] = row
            if new:
                self.log(f"Cloud: đơn web #{row['id']} {row['tram_lay']} → {row['tram_giao']} "
                         'chờ duyệt trên web laptop')
            if row.get('chi_tiet') != WAIT_TEXT:
                self.supa.patch('orders', f"id=eq.{row['id']}", {'chi_tiet': WAIT_TEXT})
                row['chi_tiet'] = WAIT_TEXT
                self._sent[row['id']] = ('da_xep', WAIT_TEXT, row.get('ly_do'))

    def _pending_count(self):
        with self._dlock:
            return len(self.pending)

    def _apply_decisions(self):
        with self._dlock:
            todo, self._decisions = self._decisions, []
        for i, (oid, approve, reason, who) in enumerate(todo):
            with self._dlock:
                row = self.pending.get(oid)
            if row is None:
                continue
            try:
                if approve:
                    self.log(f'Cloud: {who} duyệt đơn web #{oid}')
                    self._create(row)
                else:
                    why = f'Nhân viên không duyệt{": " + reason if reason else ""}'[:200]
                    self.supa.patch('orders', f'id=eq.{oid}', {'trang_thai': 'huy', 'ly_do': why,
                                                               'chi_tiet': None})
                    self._sent[oid] = ('huy', None, why)
                    self.log(f'Cloud: {who} từ chối đơn web #{oid}')
            except CloudError:
                # not written: retry next step. An approved order the core already runs is
                # done (only its link write failed, _links retries that): never create twice
                done = approve and oid in self._links
                with self._dlock:
                    if done:
                        self.pending.pop(oid, None)
                    self._decisions[:0] = todo[i + 1:] if done else todo[i:]
                raise
            with self._dlock:
                self.pending.pop(oid, None)

    def _push_states(self, mine):
        core, secrets = self._core_orders()
        for row in mine:
            did = row.get('delivery_id')
            if not did or did not in core or row['trang_thai'] in FINAL:
                continue
            o = core[did]
            # PIN first: the web reloads it on the orders change event, so it must exist by
            # then (else the sender sees the code only at the next state change) (R28.3)
            if did in secrets and row['id'] not in self._pins:
                pin, qr = secrets[did]
                self.supa.upsert('order_secrets', [{'order_id': row['id'], 'pin': pin,
                                                    'qr_text': qr}], 'order_id')
                self._pins.add(row['id'])
            state, detail = cloud_state(o)
            reason = None
            if o['state'] in (c.CANCELLED, c.FAILED):
                reason = str(o.get('last_event') or '')[:200] or None
            state = state or row['trang_thai']
            want = (state, detail, reason)
            have = self._sent.get(row['id'], (row['trang_thai'], row.get('chi_tiet'),
                                              row.get('ly_do')))
            if want != have:
                data = {'trang_thai': state, 'chi_tiet': detail}
                if reason:
                    data['ly_do'] = reason
                if state == row['trang_thai']:
                    data.pop('trang_thai')
                self.supa.patch('orders', f"id=eq.{row['id']}", data)
                self._sent[row['id']] = want

    def _cancel_from_cloud(self, mine):
        """Cloud orders of this robot cancelled on the web while the core still runs them."""
        live = {r['id'] for r in mine}
        known = [oid for oid in self._sent if oid not in live]
        ids = [r for r in known if self._sent[r][0] not in FINAL]
        if not ids:
            return
        rows = self.supa.get('orders', f"id=in.({','.join(str(i) for i in ids)})"
                                       '&select=id,trang_thai,delivery_id,ten_nguoi_gui') or []
        core, _ = self._core_orders()
        for row in rows:
            # the link may be unwritten yet (write failed, then the customer cancelled): the
            # core still runs it under the id kept in _links (R28.3)
            did = row.get('delivery_id') or self._links.pop(row['id'], None)
            if row['trang_thai'] in FINAL:
                self._links.pop(row['id'], None)
            if row['trang_thai'] == 'huy' and did in core \
                    and core[did]['state'] not in CORE_FINAL:
                self.bridge.request({'intent': c.CANCEL, 'delivery_id': did},
                                    self.customer(row))
                self.log(f"Cloud: đơn {row['id']} bị huỷ trên web")
            self._sent[row['id']] = (row['trang_thai'], None, None)

    def _check_held(self, now):
        """tu_duyet off = orders stay at cho_duyet, which nhan_don_tiep never hands out."""
        if self._settings_at is not None and now - self._settings_at < SETTINGS_S:
            return
        rows = self.supa.get('settings', 'id=eq.1&select=tu_duyet') or []
        self._settings_at = now
        held = bool(rows) and rows[0].get('tu_duyet') is False
        if held and not self.held:
            self.log(f'Cloud: {HELD_TEXT}')
        self.held = held

    def _take_new(self):
        """New cloud orders join the approval list (the core is not touched until approved)."""
        while self._pending_count() < PENDING_MAX:
            got = self.supa.rpc('nhan_don_tiep', {'p_robot': self.robot_id}) or []
            if not got:
                return
            row = got[0]
            self._sent[row['id']] = (row['trang_thai'], row.get('chi_tiet'), row.get('ly_do'))
            self._sync_pending([row], prune=False)


def run_forever(sync, stop, period=1.0):
    """Thread body: step() every `period` s until stop (a threading.Event) is set."""
    while not stop.is_set():
        try:
            sync.step()
        except Exception as exc:  # noqa: BLE001 - never kill the thread
            sync.online, sync.error = False, f'Lỗi: {exc}'[:200]     # not hidden on the web
            sync.log(f'Cloud: lỗi không lường trước: {exc}')
        stop.wait(period)
