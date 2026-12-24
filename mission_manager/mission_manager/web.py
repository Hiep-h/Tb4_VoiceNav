"""Web server: login, roles, delivery requests, live state (FastAPI, no ROS).

`bridge` is the ROS side (mission_manager_node.Bridge) or a fake in tests. It must
provide: request(req, actor), decide_voice(voice_id, approve, actor, overrides),
snapshot(), map_png(), camera_jpeg(), parse_text(text), initial_pose(station, actor).

Security:
  - the user and role come from the server-side session, never from the request body;
  - session cookie: HttpOnly, SameSite=Strict (+ Secure with HTTPS);
  - every POST/PATCH/DELETE needs the header X-TB4: 1, which another site cannot set;
  - wrong passwords are rate limited per user name.
"""

from __future__ import annotations

import csv
import io
import os
import time

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from mission_manager.auth import AuthError, LoginLimiter, Sessions
from mission_manager.core import ADMIN, OPERATOR, ROLE_NAMES, ROLES, Actor

COOKIE = 'tb4_session'
CSRF_HEADER = 'x-tb4'
# fields a browser may send in a delivery request; user/role are never taken from it
REQUEST_FIELDS = ('request_id', 'intent', 'delivery_id', 'source_station',
                  'destination_station', 'recipient')


def mobile_url(bridge, request=None):
    """The phone page address: the LAN one the node printed, else what this browser used."""
    lan = (getattr(bridge, 'web_urls', None) or {}).get('lan')
    if lan and '127.0.0.1' not in lan:
        return lan.rstrip('/') + '/m'
    if request is not None:
        return str(request.base_url).rstrip('/') + '/m'
    return '/m'


class FreshStatic(StaticFiles):
    """The browser asks again each time (304 when unchanged): after an update the new page
    never runs with the old app.js, which hid the costmap and path layers."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers['Cache-Control'] = 'no-cache'
        return response


def create_app(bridge, store, static_dir, sessions=None, limiter=None, secure_cookie=False,
               require_login=True):
    """require_login=False: no accounts, everyone on the page may do everything (team demo)."""
    sessions = sessions or Sessions()
    limiter = limiter or LoginLimiter()
    ip_limiter = LoginLimiter(attempts=20, window_s=300, clock=limiter.clock)
    app = FastAPI(title='TB4 Mission', docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware('http')
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers.setdefault('X-Frame-Options', 'DENY')
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('Referrer-Policy', 'no-referrer')
        response.headers.setdefault(
            'Content-Security-Policy',
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "frame-ancestors 'none'")
        return response

    # ----- helpers -----

    def current(request: Request):
        if request.method in ('POST', 'PATCH', 'DELETE', 'PUT') and \
                request.headers.get(CSRF_HEADER) != '1':
            raise HTTPException(403, 'Thiếu header X-TB4')
        if not require_login:
            return Actor('Web', ADMIN, 'WEB')
        user = sessions.get(request.cookies.get(COOKIE))
        if user is None:
            raise HTTPException(401, 'Chưa đăng nhập')
        return Actor(user[0], user[1], 'WEB')

    def operator(actor: Actor = Depends(current)):
        if actor.role not in (ADMIN, OPERATOR):
            raise HTTPException(403, f'{ROLE_NAMES[actor.role]} chỉ được xem')
        return actor

    def admin(actor: Actor = Depends(current)):
        if actor.role != ADMIN:
            raise HTTPException(403, 'Chỉ quản trị được làm việc này')
        return actor

    def accounts(actor: Actor = Depends(admin)):
        # without login every visitor on the wifi is "admin": they may drive the robot,
        # but must not create accounts that keep working once login is switched on
        if not require_login:
            raise HTTPException(403, 'Đang tắt đăng nhập: quản lý tài khoản bằng lệnh '
                                     '"ros2 run mission_manager mission_users"')
        return actor

    async def body(request: Request):
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(400, 'Cần JSON') from None
        if not isinstance(data, dict):
            raise HTTPException(400, 'Cần một object JSON')
        return data

    @app.exception_handler(AuthError)
    async def _auth_error(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=400)

    # ----- pages -----

    @app.get('/')
    def index():
        return FileResponse(os.path.join(static_dir, 'index.html'),
                            headers={'Cache-Control': 'no-cache'})

    @app.get('/m')
    def mobile():
        """Phone page for senders / recipients (round 26): order, follow, QR + PIN."""
        return FileResponse(os.path.join(static_dir, 'm.html'),
                            headers={'Cache-Control': 'no-cache'})

    @app.get('/api/mobile_qr.svg')
    def mobile_qr(request: Request):
        """QR of http://<laptop LAN address>:<port>/m, for phones to open the page."""
        from mission_manager import qrcode_svg
        return Response(qrcode_svg.svg(mobile_url(bridge, request), scale=5),
                        media_type='image/svg+xml', headers={'Cache-Control': 'no-store'})

    app.mount('/static', FreshStatic(directory=static_dir), name='static')

    # ----- login -----

    @app.post('/api/login')
    async def login(request: Request, response: Response):
        if request.headers.get(CSRF_HEADER) != '1':
            raise HTTPException(403, 'Thiếu header X-TB4')
        data = await body(request)
        name = str(data.get('username', '')).strip().lower()
        ip = request.client.host if request.client else '?'
        # per (address, name): someone else guessing cannot lock the real admin out;
        # per address: one machine cannot try every name
        keys = ((ip, name), ('ip', ip))
        wait = max(limiter.blocked_for(keys[0]), ip_limiter.blocked_for(keys[1]))
        if wait:
            raise HTTPException(429, f'Sai mật khẩu nhiều lần, thử lại sau {wait} s')
        role = await run_in_threadpool(store.check_login, name,   # PBKDF2: ~0.1 s
                                       str(data.get('password', '')))
        if role is None:
            limiter.failed(keys[0])
            ip_limiter.failed(keys[1])
            raise HTTPException(401, 'Sai tên đăng nhập hoặc mật khẩu')
        limiter.ok(keys[0])
        token = sessions.create(name, role)
        response.set_cookie(COOKIE, token, httponly=True, samesite='strict',
                            secure=secure_cookie, max_age=sessions.ttl_s, path='/')
        return {'username': name, 'role': role, 'role_name': ROLE_NAMES[role]}

    @app.post('/api/logout')
    def logout(request: Request, response: Response, actor: Actor = Depends(current)):
        sessions.drop(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path='/')
        return {'ok': True}

    @app.get('/api/me')
    def me(actor: Actor = Depends(current)):
        return {'username': actor.user, 'role': actor.role, 'role_name': ROLE_NAMES[actor.role],
                'login': require_login}

    @app.post('/api/me/password')
    async def my_password(request: Request, actor: Actor = Depends(current)):
        if not require_login:
            raise HTTPException(403, 'Đang tắt đăng nhập')
        data = await body(request)
        key = ('pw', actor.user)
        wait = limiter.blocked_for(key)
        if wait:
            raise HTTPException(429, f'Sai mật khẩu nhiều lần, thử lại sau {wait} s')
        if await run_in_threadpool(store.check_login, actor.user,
                                   str(data.get('old', ''))) is None:
            limiter.failed(key)
            raise HTTPException(400, 'Mật khẩu cũ không đúng')
        limiter.ok(key)
        await run_in_threadpool(store.set_password, actor.user, str(data.get('new', '')))
        sessions.drop_user(actor.user, keep=request.cookies.get(COOKIE))
        return {'ok': True}

    # ----- robot -----

    @app.get('/api/state')
    def state(actor: Actor = Depends(current)):
        return bridge.snapshot()

    @app.post('/api/request')
    async def delivery_request(request: Request, actor: Actor = Depends(current)):
        data = await body(request)
        req = {k: data[k] for k in REQUEST_FIELDS if data.get(k) not in (None, '')}
        if 'recipient' in req:
            req['recipient'] = ' '.join(str(req['recipient']).split())[:40]
        req['input_channel'] = 'WEB'
        return bridge.request(req, actor)

    @app.post('/api/voice/{voice_id}/{decision}')
    async def voice_decision(voice_id: str, decision: str, request: Request,
                             actor: Actor = Depends(operator)):
        if decision not in ('approve', 'reject'):
            raise HTTPException(404, 'approve hoặc reject')
        data = await body(request)
        overrides = {k: data.get(k) for k in ('source_station', 'destination_station')}
        return bridge.decide_voice(voice_id, decision == 'approve', actor, overrides)

    @app.post('/api/cloud/{order_id}/{decision}')
    async def cloud_decision(order_id: int, decision: str, request: Request,
                             actor: Actor = Depends(operator)):
        """A cloud (web khách) order waiting for approval: approve / reject (+ reason)."""
        if decision not in ('approve', 'reject'):
            raise HTTPException(404, 'approve hoặc reject')
        decide = getattr(bridge, 'cloud_decide', None)
        if decide is None:
            return {'ok': False, 'reason': 'Chưa bật nhận đơn cloud (cloud_env)'}
        data = await body(request)
        out = decide(order_id, decision == 'approve', actor, str(data.get('reason') or ''))
        if out.get('ok') and hasattr(bridge, 'store'):
            bridge.store.audit(actor, {'intent': f'CLOUD #{order_id} ' +
                                       ('(duyệt)' if decision == 'approve' else '(từ chối)')},
                               {'decision': 'ACCEPTED', 'reason': out['reason']})
        return out

    @app.post('/api/order/{delivery_id}/verify')
    async def verify_pin(delivery_id: str, request: Request, actor: Actor = Depends(current)):
        """The recipient types the order's 4-digit PIN (when the QR cannot be read)."""
        data = await body(request)
        out = bridge.verify_pin(delivery_id, str(data.get('pin', ''))[:12], actor)
        if out['decision'] != 'ACCEPTED':
            raise HTTPException(400, out['reason'])
        return out

    @app.get('/api/order/{delivery_id}/qr.svg')
    def order_qr(delivery_id: str, actor: Actor = Depends(current)):
        """The order's QR code, drawn here (no Internet needed on the phone)."""
        from fastapi.responses import Response

        from mission_manager import qrcode_svg
        text = bridge.order_qr(delivery_id)
        if not text:
            raise HTTPException(404, 'Đơn này không có mã xác thực')
        return Response(qrcode_svg.svg(text), media_type='image/svg+xml',
                        headers={'Cache-Control': 'no-store'})

    @app.post('/api/parse')
    async def parse(request: Request, actor: Actor = Depends(current)):
        """Text heard by the browser (Web Speech API) -> intent, shown before sending."""
        data = await body(request)
        result = bridge.parse_text(str(data.get('text', ''))[:300])
        if result is None:
            raise HTTPException(503, 'Không có bộ hiểu lệnh (voice_person_perception)')
        return result

    @app.post('/api/robot/initial_pose')
    async def initial_pose(request: Request, actor: Actor = Depends(operator)):
        data = await body(request)
        out = bridge.initial_pose(data.get('station'), actor)
        if not out['ok']:
            raise HTTPException(400, out['reason'])
        return out

    @app.post('/api/robot/localize')
    async def localize(request: Request, actor: Actor = Depends(operator)):
        """{"on": true}: the robot turns slowly on the spot until AMCL finds it on the
        map; {"on": true, "near": "B"}: search only around station B; {"on": false}: stop."""
        data = await body(request)
        out = (bridge.start_localize(actor, data.get('near')) if data.get('on', True)
               else bridge.stop_localize(actor))
        if not out['ok']:
            raise HTTPException(400, out['reason'])
        return out

    @app.post('/api/localize/dock')
    def localize_dock(actor: Actor = Depends(operator)):
        """Find the pose again from the laser while on the dock (round 26)."""
        out = bridge.dock_localize(actor)
        if not out['ok']:
            raise HTTPException(409, out['reason'])
        return out

    @app.post('/api/interrupted/clear')
    def interrupted_clear(actor: Actor = Depends(operator)):
        """An operator checked the tray after a restart: hide the warning."""
        bridge.clear_interrupted()
        store.audit(actor, {'intent': 'CLEAR_INTERRUPTED'}, {'decision': 'ACCEPTED',
                                                             'reason': ''})
        return {'ok': True}

    @app.post('/api/robot/moved/clear')
    def moved_clear(actor: Actor = Depends(operator)):
        """An operator says the robot's pose is fine after it was lifted."""
        if not bridge.clear_moved():
            raise HTTPException(409, 'Robot vẫn đang bị nhấc khỏi sàn: đặt robot xuống trước')
        store.audit(actor, {'intent': 'CLEAR_MOVED'}, {'decision': 'ACCEPTED', 'reason': ''})
        return {'ok': True}

    @app.post('/api/voice/listen')
    async def voice_listen(request: Request, actor: Actor = Depends(operator)):
        """Push-to-talk on the robot's microphone: on=true listen, on=false send/cancel."""
        data = await body(request)
        if not bridge.listen(bool(data.get('on', True))):
            raise HTTPException(503, 'Không gửi được /asr_listen')
        return {'ok': True}

    @app.post('/api/audio/use')
    async def audio_use(request: Request, actor: Actor = Depends(operator)):
        """Robot or laptop microphone / speaker, without restarting (round 25B)."""
        data = await body(request)
        if not bridge.set_audio_use(str(data.get('use', '')), actor):
            raise HTTPException(400, 'Chọn auto, robot hoặc laptop')
        return {'ok': True}

    @app.post('/api/audio/volume')
    async def audio_volume(request: Request, actor: Actor = Depends(operator)):
        """Robot's voice one step louder / quieter: {"up": true | false}."""
        up = (await body(request)).get('up')
        if not isinstance(up, bool):
            raise HTTPException(400, 'Chọn tăng hoặc giảm')
        volume = bridge.step_volume(up, actor)
        if volume is None:
            raise HTTPException(503, 'Không gửi được /audio/volume')
        return {'ok': True, 'volume': volume}

    @app.post('/api/audio/test')
    def audio_test(actor: Actor = Depends(operator)):
        if not bridge.test_robot_speaker():
            raise HTTPException(503, 'Không gửi được /tts/say_robot')
        return {'ok': True}

    @app.get('/api/stats')
    def stats(period: str = 'all', actor: Actor = Depends(current)):
        since = None
        if period == 'today':
            t = time.localtime()
            since = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
        return bridge.stats(since)

    @app.get('/api/history.csv')
    def history_csv(actor: Actor = Depends(current)):
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(['delivery_id', 'source', 'destination', 'state', 'created_by', 'channel',
                    'created_at', 'finished_at', 'duration_s', 'last_event'])
        for o in reversed(store.orders(5000)):
            created, updated = o.get('created_at'), o.get('updated_at')
            final = o['state'] in ('COMPLETED', 'FAILED', 'CANCELLED')
            w.writerow([_csv_cell(v) for v in (
                o['delivery_id'], o['source_station'], o['destination_station'],
                o['state'], o.get('created_by', ''), o.get('input_channel', ''),
                _iso(created), _iso(updated) if final else '',
                round(updated - created, 1) if final and created and updated else '',
                o.get('last_event', ''))])
        return Response('\ufeff' + buf.getvalue(), media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition': 'attachment; filename="don_giao.csv"'})

    @app.get('/api/charges.csv')
    def charges_csv(actor: Actor = Depends(current)):
        """Each stay on the dock: when, how long, battery before/after (for the report)."""
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(['started_at', 'ended_at', 'duration_min', 'start_pct', 'end_pct',
                    'gained_pct', 'pct_per_hour'])
        for c in reversed(store.charges(limit=5000)):
            start, end = c['started_at'], c['ended_at']
            a, b = c.get('start_pct'), c.get('end_pct')
            gained = round(b - a, 1) if a is not None and b is not None else ''
            hours = (end - start) / 3600.0
            rate = round(gained / hours, 1) if gained != '' and hours > 0 else ''
            w.writerow([_iso(start), _iso(end), round((end - start) / 60.0, 1),
                        '' if a is None else round(a, 1), '' if b is None else round(b, 1),
                        gained, rate])
        return Response('\ufeff' + buf.getvalue(), media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition': 'attachment; filename="sac_pin.csv"'})

    @app.get('/api/map.png')
    def map_png(actor: Actor = Depends(current)):
        png = bridge.map_png()
        if png is None:
            raise HTTPException(404, 'Chưa có map')
        return Response(png, media_type='image/png', headers={'Cache-Control': 'no-cache'})

    @app.get('/api/proxemics.png')
    def proxemics_png(actor: Actor = Depends(current)):
        """Nav2's keep-away-from-people costs (proxemics_node), the non-zero part."""
        png = bridge.proxemics_png()
        if png is None:
            raise HTTPException(404, 'Chưa có vùng tránh người')
        return Response(png, media_type='image/png', headers={'Cache-Control': 'no-store'})

    @app.get('/api/costmap.png')
    def costmap_png(actor: Actor = Depends(current)):
        """Nav2's global costmap: walls, boxes the laser sees, and the margin around them."""
        png = bridge.costmap_png()
        if png is None:
            raise HTTPException(404, 'Chưa có costmap')
        return Response(png, media_type='image/png', headers={'Cache-Control': 'no-store'})

    @app.get('/api/camera.jpg')
    def camera(actor: Actor = Depends(current)):
        jpg = bridge.camera_jpeg()
        if jpg is None:
            raise HTTPException(404, 'Chưa có ảnh camera')
        return Response(jpg, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})

    @app.get('/api/item_check.jpg')
    def item_check_image(actor: Actor = Depends(current)):
        """The picture of the last check that found something (item_check_node)."""
        path = os.path.expanduser('~/.tb4_mission/item_check_last.jpg')
        if not os.path.isfile(path):
            raise HTTPException(404, 'Chưa có ảnh')
        with open(path, 'rb') as f:
            return Response(f.read(), media_type='image/jpeg',
                            headers={'Cache-Control': 'no-store'})

    @app.get('/api/banned/pack.npz')
    def banned_pack(actor: Actor = Depends(admin)):
        """The pack item_check_node exported (round 27): put it in the repo as
        voice_person_perception/config/banned_items.npz."""
        path = (bridge.banned or {}).get('export_file')
        if not path or not os.path.isfile(path):
            raise HTTPException(404, 'Chưa xuất gói: bấm "Xuất gói" trước')
        with open(path, 'rb') as f:
            return Response(f.read(), media_type='application/octet-stream', headers={
                'Content-Disposition': 'attachment; filename="banned_items.npz"',
                'Cache-Control': 'no-store'})

    @app.post('/api/banned/{action}')
    async def banned_item(action: str, request: Request, actor: Actor = Depends(admin)):
        """Teach / delete / test banned items (item_check_node). Admin only."""
        data = await body(request)
        out = bridge.item_request(action, str(data.get('name', ''))[:40], actor)
        if not out['ok']:
            raise HTTPException(400, out['reason'])
        return out

    @app.get('/api/history')
    def history(limit: int = 50, actor: Actor = Depends(current)):
        return store.orders(min(max(limit, 1), 500))

    @app.get('/api/audit')
    def audit(limit: int = 100, actor: Actor = Depends(admin)):
        return store.audit_log(min(max(limit, 1), 1000))

    # ----- accounts (admin) -----

    @app.get('/api/users')
    def users(actor: Actor = Depends(accounts)):
        return store.list_users()

    @app.post('/api/users')
    async def add_user(request: Request, actor: Actor = Depends(accounts)):
        data = await body(request)
        name = await run_in_threadpool(
            store.add_user, str(data.get('username', '')), str(data.get('password', '')),
            str(data.get('role', '')))
        return store.get_user(name)

    @app.patch('/api/users/{username}')
    async def edit_user(username: str, request: Request,
                        actor: Actor = Depends(accounts)):
        username = username.strip().lower()   # /api/users/Admin is the admin account
        data = await body(request)
        if store.get_user(username) is None:
            raise HTTPException(404, f'Không có tài khoản {username}')
        if data.get('role'):
            store.set_role(username, str(data['role']))
            sessions.drop_user(username)        # log in again with the new role
        if 'password' in data and not str(data.get('password') or '').strip():
            raise HTTPException(400, 'Mật khẩu mới không được để trống')
        if data.get('password'):
            await run_in_threadpool(store.set_password, username, str(data['password']))
            sessions.drop_user(username)
        return store.get_user(username)

    @app.delete('/api/users/{username}')
    def delete_user(username: str, actor: Actor = Depends(accounts)):
        username = username.strip().lower()
        if username == actor.user:
            raise HTTPException(400, 'Không tự xóa tài khoản đang dùng')
        store.delete_user(username)
        sessions.drop_user(username)
        return {'ok': True}

    @app.get('/api/roles')
    def roles(actor: Actor = Depends(current)):
        return [{'role': r, 'name': ROLE_NAMES[r]} for r in ROLES]

    return app


def _iso(t):
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t)) if t else ''


def _csv_cell(value):
    """Excel runs a cell starting with = + - @ as a formula (CSV injection): quote it."""
    if isinstance(value, str) and value[:1] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + value
    return value
