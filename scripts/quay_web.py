#!/usr/bin/env python3
"""Quay trang web mission: robot tới trạm, hoặc có người tới gần lúc robot đang chạy, thì cuộn
xuống camera; robot rời trạm / người đi khỏi thì cuộn lên lại.

    python3 scripts/quay_web.py                       # quay tới khi bấm Ctrl+C
    python3 scripts/quay_web.py --mot-don             # tự dừng khi xong đơn và robot về dock
    python3 scripts/quay_web.py --gan 2               # người cách dưới 2 m là quay camera (mặc định 1.5)
    python3 scripts/quay_web.py --url http://192.168.1.20:8080    # mission ở máy khác cùng wifi

Cài một lần:
    sudo apt install ffmpeg
    pip install playwright && python3 -m playwright install chromium

The page is filmed in a hidden browser of its own, so the desktop stays free and the buttons are
pressed in the usual browser as always. This script only looks: it never sends the robot a
command. It needs no ROS, only the address of the page. The video has no sound."""
import argparse
import base64
import getpass
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

SIZE = (1600, 900)
FPS = 25
FIRST_S = 4.0        # the browser sends the first picture within this time, or never
OPEN_S = 120.0       # how long to wait for the page to answer
END_S = 5.0          # --mot-don: what stays on screen after the robot is docked
NEAR_M = 1.5         # someone closer than this while the robot drives: film the camera
AWAY_M = 0.5         # ... until they are this much farther than that
AWAY_S = 3.0         # ... for this long (the detector loses people for a moment now and then)
DRIVING = ('TO_PICKUP', 'TO_DROPOFF', 'TO_DOCK')
AT_STATION = ('WAIT_LOADING', 'WAIT_UNLOADING')

# `snap` is what app.js got from /api/state. A pause at the station is still "at the station".
STATE = '''() => {
  if (typeof snap === 'undefined' || !snap) return null;
  const a = snap.active, p = snap.power || {}, age = (snap.ages || {}).person;
  const seen = age === undefined || age > 2 ? []      // the detector stopped: old news
    : (snap.persons || []).map(q => q.distance_m).filter(d => typeof d === 'number');
  return {
    state: a ? (['PAUSED', 'BLOCKED'].includes(a.state) ? a.resume_state : a.state)
      : p.task === 'TO_DOCK' ? p.task : null,
    person: seen.length ? Math.min(...seen) : null, blocked: !!(snap.person || {}).blocked,
    station: a && (a.state === 'WAIT_LOADING' || a.resume_state === 'WAIT_LOADING'
      ? a.source_station : a.destination_station),
    camera: !!snap.camera, queue: (snap.queue || []).length, docked: !!p.docked && !p.task };
}'''

# Slow enough to follow in the video. The place is measured again on every step, because the
# camera picture loads and cards change height on the way.
SCROLL = '''down => {
  const goal = () => {
    if (!down) return 0;
    const card = document.getElementById('card-camera').getBoundingClientRect();
    const bar = document.querySelector('.topbar').getBoundingClientRect();
    const top = Math.max(bar.bottom, 0), room = innerHeight - top;
    const y = scrollY + card.top - top - Math.max((room - card.height) / 2, 8);
    return Math.min(Math.max(y, 0), document.documentElement.scrollHeight - innerHeight);
  };
  if (window.quayGoing === down || Math.abs(goal() - scrollY) < 40) return;
  window.quayGoing = down;
  const from = scrollY, t0 = performance.now();
  const step = now => {
    if (window.quayGoing !== down) return;      // turned around on the way
    const t = Math.min(Math.max((now - t0) / 1200, 0), 1);
    scrollTo(0, from + (goal() - from) * (t < .5 ? 2 * t * t : 1 - 2 * (1 - t) * (1 - t)));
    if (t < 1) requestAnimationFrame(step); else window.quayGoing = null;
  };
  requestAnimationFrame(step);
}'''

# The results of the goods check / QR code, and what the robot does about a person, are at the top of the page, out of sight while the
# camera is filmed: repeat them in a box beside it.
CAPTION = '''title => {
  let box = document.getElementById('quay-caption');
  if (!title) { box?.remove(); return; }
  if (!box) {
    box = document.createElement('div');
    box.id = 'quay-caption';
    box.style.cssText = 'position:fixed;left:24px;bottom:24px;width:min(560px,40vw);z-index:15;' +
      'padding:16px 20px;border-radius:12px;background:rgba(15,27,45,.92);color:#fff;' +
      'font-size:20px;line-height:1.45;white-space:pre-line';
    document.body.append(box);
  }
  const text = id => {
    const n = document.getElementById(id);
    return n && n.offsetParent !== null ? n.textContent.trim() : '';
  };
  const about = title.startsWith('Trạm') ? ['inspect-text', 'verify-text']
    : ['active-event', 'robot-said'];
  const lines = [[title, text('active-state')].filter(Boolean).join(': '), ...about.map(text)]
    .filter(Boolean).join('\\n');
  const found = document.getElementById('inspect-img');
  const src = found && found.offsetParent !== null ? found.src : '';
  if (box.dataset.now === lines + src) return;
  box.dataset.now = lines + src;
  box.textContent = lines;
  if (src) {
    const img = document.createElement('img');
    img.src = src;
    img.style.cssText = 'display:block;margin-top:12px;max-width:100%;max-height:45vh;border-radius:8px';
    box.append(img);
  }
}'''


def frame_list(frames, end):
    """ffmpeg concat list: every [(time, path)] frame stays until the next one."""
    lines = ['ffconcat version 1.0']
    for (t, path), after in zip(frames, [f[0] for f in frames[1:]] + [end]):
        lines += [f"file '{os.path.basename(path)}'", f'duration {max(after - t, 0.001):.4f}']
    return '\n'.join(lines + [f"file '{os.path.basename(frames[-1][1])}'"]) + '\n'


class Follower:
    """What to do with the page, from what it shows: 'down', 'up' or None, and when to stop."""

    def __init__(self, one_order=False, near_m=NEAR_M):
        self.one_order, self.near_m = one_order, near_m
        self.title = None                  # why the camera is filmed; None: top of the page
        self.near, self.away_since = False, None
        self.seen, self.idle_since, self.warned = False, None, False

    def _someone_near(self, s, now):
        if self.near_m <= 0 or s['state'] not in DRIVING:
            self.near, self.away_since = False, None
            return False
        d = s['person']
        limit = self.near_m + (AWAY_M if self.near else 0.0)
        if s['blocked'] or (d is not None and d < limit):
            self.near, self.away_since = True, None
        elif self.near:
            self.away_since = now if self.away_since is None else self.away_since
            self.near = now - self.away_since < AWAY_S
        return self.near

    def step(self, s, now):
        if s is None:                      # nothing known this second: stay
            return None
        title, why = None, ''
        near = self._someone_near(s, now)
        if s['state'] in AT_STATION:
            title = f"Trạm {s['station']}"
            why = f"Tới trạm {s['station']}"
        elif near:
            title = 'Có người ở gần' if s['person'] is None else \
                f"Có người cách {s['person']:.1f} m".replace('.', ',')
            why = 'Có người tới gần'
        if title and not s['camera']:
            if not self.warned:
                print('Chú ý: web chưa có ảnh camera (nhận diện người chưa chạy?), nên không cuộn.')
                self.warned = True
            title = None
        was, self.title = self.title, title
        if title:                          # again each time: cards above may have grown
            if not was:
                print(f'{why}: quay camera')
            return 'down'
        if was:
            print('Quay lên lại')
            return 'up'
        return None

    def finished(self, s, now):
        if not self.one_order or s is None:
            return False
        if s['queue'] or s['state'] not in (None, 'TO_DOCK'):
            self.seen, self.idle_since = True, None
        elif self.seen and s['docked']:
            self.idle_since = self.idle_since or now
            return now - self.idle_since >= END_S
        else:
            self.idle_since = None
        return False


class Film:
    """The frames of the page: the browser sends one each time the picture changes."""

    def __init__(self, page, folder):
        self.page, self.folder, self.frames, self.shooting = page, folder, [], False

    def _save(self, t, data):
        # keep the order of time, also if the browser's clock stamps two alike
        t = max(t, self.frames[-1][0] + 0.001) if self.frames else t
        path = os.path.join(self.folder, f'{len(self.frames):07d}.jpg')
        with open(path, 'wb') as f:
            f.write(data)
        self.frames.append((t, path))

    def start(self):
        self.cdp = self.page.context.new_cdp_session(self.page)
        self.cdp.on('Page.screencastFrame', self._frame)
        self.cdp.send('Page.startScreencast', {'format': 'jpeg', 'quality': 90,
                                               'maxWidth': SIZE[0], 'maxHeight': SIZE[1]})
        end = time.time() + FIRST_S
        while not self.frames and time.time() < end:
            self.page.wait_for_timeout(50)
        self.shooting = not self.frames    # some browsers never send any

    def _frame(self, f):
        self._save(f['metadata'].get('timestamp') or time.time(), base64.b64decode(f['data']))
        self.cdp.send('Page.screencastFrameAck', {'sessionId': f['sessionId']})

    def wait(self, s):
        end = time.time() + s
        while time.time() < end:
            if self.shooting:
                t = time.time()
                self._save(t, self.page.screenshot(type='jpeg', quality=90))
            self.page.wait_for_timeout(40)


def parse(argv=None):
    p = argparse.ArgumentParser(description='Quay web mission, tự cuộn tới camera khi robot ở trạm')
    p.add_argument('--url', default='http://localhost:8080')
    p.add_argument('-o', '--out', help='file mp4 (mặc định ~/Videos/web_<giờ>.mp4)')
    p.add_argument('--mot-don', action='store_true',
                   help='tự dừng khi xong đơn và robot đã về dock')
    p.add_argument('--gan', type=float, default=NEAR_M, metavar='MÉT',
                   help='lúc robot đang chạy, người cách dưới số mét này thì quay camera '
                        '(mặc định %(default)s; 0 = chỉ quay camera ở trạm)')
    p.add_argument('--user', help='tên đăng nhập, chỉ khi web bật đăng nhập (hỏi mật khẩu sau)')
    p.add_argument('--chrome', help='đường dẫn Chrome / Chromium nếu tự chọn')
    a = p.parse_args(argv)
    a.out = os.path.abspath(os.path.expanduser(
        a.out or time.strftime('~/Videos/web_%Y%m%d_%H%M%S.mp4')))
    return a


def open_browser(play, chrome):
    from playwright.sync_api import Error
    keep = {'handle_sigint': False, 'handle_sigterm': False}   # Ctrl+C must not close it first
    if chrome:
        return play.chromium.launch(executable_path=chrome, **keep)
    try:
        return play.chromium.launch(**keep)
    except Error:
        try:
            return play.chromium.launch(channel='chrome', **keep)
        except Error:
            sys.exit('Chưa có trình duyệt để quay. Chạy: python3 -m playwright install chromium')


def open_page(page, a, password, stopped):
    from playwright.sync_api import Error
    end, said = time.time() + OPEN_S, False
    while True:
        try:
            page.goto(a.url)
            break
        except Error:
            if stopped() or time.time() > end:
                sys.exit(f'Không mở được {a.url}. Mission đã chạy chưa?')
            if not said:
                print(f'Chờ {a.url} …')
                said = True
            page.wait_for_timeout(1000)
    page.wait_for_selector('#login-view:not([hidden]), #app-view:not([hidden])')
    if page.locator('#login-view').is_visible():
        if not a.user:
            sys.exit('Web đang bật đăng nhập: thêm --user <tên>.')
        page.fill('#login-form [name=username]', a.user)
        page.fill('#login-form [name=password]', password)
        page.click('#login-form button')
        try:
            page.wait_for_selector('#app-view:not([hidden])', timeout=5000)
        except Error:
            sys.exit('Đăng nhập không được: ' + page.locator('#login-error').inner_text())


def follow(page, film, follower, stopped):
    while not stopped():
        s = page.evaluate(STATE)
        move = follower.step(s, time.time())
        if move == 'down':
            page.evaluate("""() => { const c = document.getElementById('cam-on');
                                     if (!c.checked) c.click(); }""")
        if move:
            page.evaluate(SCROLL, move == 'down')
        if s:
            page.evaluate(CAPTION, follower.title)
        if follower.finished(s, time.time()):
            print('Xong đơn, robot đã về dock')
            return
        film.wait(0.4)


def main():
    a = parse()
    if not shutil.which('ffmpeg'):
        sys.exit('Thiếu ffmpeg. Chạy: sudo apt install ffmpeg')
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        sys.exit('Thiếu playwright. Chạy: pip install playwright && '
                 'python3 -m playwright install chromium')
    password = getpass.getpass(f'Mật khẩu của {a.user}: ') if a.user else ''
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    stop = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.append(1))
    folder = tempfile.mkdtemp(prefix='.quay_web_', dir=os.path.dirname(a.out))
    frames = []
    try:
        with sync_playwright() as play:
            browser = open_browser(play, a.chrome)
            page = browser.new_page(viewport={'width': SIZE[0], 'height': SIZE[1]})
            open_page(page, a, password, lambda: bool(stop))
            film = Film(page, folder)
            frames = film.frames
            try:
                film.start()
                print('Đang quay. Bấm Ctrl+C để dừng và lưu video.')
                follow(page, film, Follower(a.mot_don, a.gan), lambda: bool(stop))
            except Error as exc:           # keep what is filmed
                print(f'Trình duyệt dừng giữa chừng ({str(exc).splitlines()[0]}), lưu phần đã quay.')
            end = time.time()
            try:
                browser.close()
            except Error:
                pass
        if not frames:
            sys.exit('Không nhận được hình nào từ trang web.')
        print(f'Đang ghép video {end - frames[0][0]:.0f} giây…')
        listing = os.path.join(folder, 'list.txt')
        with open(listing, 'w', encoding='utf-8') as f:
            f.write(frame_list(frames, end))
        done = subprocess.run(
            ['ffmpeg', '-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', listing,
             '-vf', f'fps={FPS},scale={SIZE[0]}:{SIZE[1]},format=yuv420p',
             '-t', f'{max(end - frames[0][0], 0.1):.2f}', '-c:v', 'libx264', '-preset', 'veryfast',
             '-crf', '20', '-movflags', '+faststart', a.out],
            stdin=subprocess.DEVNULL, start_new_session=True)   # a second Ctrl+C does not cut it
        if done.returncode:
            kept, folder = folder, None
            sys.exit(f'Ghép video lỗi. Hình đã quay còn ở {kept}')
    finally:
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
    print('Xong:', a.out)


if __name__ == '__main__':
    main()
