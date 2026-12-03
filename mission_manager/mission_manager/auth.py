"""Accounts, passwords, login sessions and order history (SQLite, no ROS).

Passwords are stored as PBKDF2-SHA256 hashes with a random salt. A login gives a
random session token kept only in memory (restart = log in again). The role always
comes from this database, never from what the browser sends (interfaces.md 3).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time

from mission_manager.core import ROLES

ITERATIONS = 200_000
USERNAME_RE = re.compile(r'^[a-z0-9_.-]{2,32}$')
MIN_PASSWORD = 6


def hash_password(password, iterations=ITERATIONS):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, iterations)
    return f'pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}'


def verify_password(password, stored):
    try:
        algo, iterations, salt, digest = stored.split('$')
        if algo != 'pbkdf2_sha256':
            return False
        test = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), bytes.fromhex(salt),
                                   int(iterations))
        return hmac.compare_digest(test.hex(), digest)
    except (ValueError, AttributeError):
        return False


class AuthError(ValueError):
    pass


def check_username(name):
    name = (name or '').strip().lower()
    if not USERNAME_RE.match(name):
        raise AuthError('Tên đăng nhập 2-32 ký tự: chữ thường không dấu, số, . _ -')
    return name


def check_password(password):
    if not password or len(password) < MIN_PASSWORD:
        raise AuthError(f'Mật khẩu tối thiểu {MIN_PASSWORD} ký tự')
    return password


def check_role(role):
    if role not in ROLES:
        raise AuthError(f'Vai trò phải là {", ".join(ROLES)}')
    return role


class Store:
    """users, orders (last status of each order) and audit (every request + decision)."""

    def __init__(self, path):
        path = os.path.expanduser(path)
        if path != ':memory:':
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._db:
            self._db.executescript('''
                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY, password TEXT NOT NULL, role TEXT NOT NULL,
                    created_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS orders (
                    delivery_id TEXT PRIMARY KEY, state TEXT, created_by TEXT,
                    updated_at REAL, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, t REAL NOT NULL, username TEXT,
                    role TEXT, channel TEXT, request_id TEXT, intent TEXT, decision TEXT,
                    reason TEXT, delivery_id TEXT);
            ''')

    # ----- users -----

    def count_users(self):
        with self._lock:
            return self._db.execute('SELECT COUNT(*) FROM users').fetchone()[0]

    def add_user(self, username, password, role):
        username = check_username(username)
        check_password(password)
        check_role(role)
        with self._lock, self._db:
            try:
                self._db.execute('INSERT INTO users VALUES (?, ?, ?, ?)',
                                 (username, hash_password(password), role, time.time()))
            except sqlite3.IntegrityError:
                raise AuthError(f'Tài khoản {username} đã có') from None
        return username

    def get_user(self, username):
        with self._lock:
            row = self._db.execute('SELECT username, role, created_at FROM users '
                                   'WHERE username = ?', ((username or '').lower(),)).fetchone()
        return dict(row) if row else None

    def list_users(self):
        with self._lock:
            rows = self._db.execute('SELECT username, role, created_at FROM users '
                                    'ORDER BY username').fetchall()
        return [dict(r) for r in rows]

    def check_login(self, username, password):
        """Role of the user, or None."""
        with self._lock:
            row = self._db.execute('SELECT password, role FROM users WHERE username = ?',
                                   ((username or '').strip().lower(),)).fetchone()
        if row is None:
            verify_password(password or '', hash_password('x', 1000))  # similar timing
            return None
        return row['role'] if verify_password(password or '', row['password']) else None

    def set_password(self, username, password):
        check_password(password)
        self._update(username, 'password', hash_password(password))

    def set_role(self, username, role):
        check_role(role)
        if role != 'admin' and self._is_last_admin(username):
            raise AuthError('Phải còn ít nhất một quản trị')
        self._update(username, 'role', role)

    def delete_user(self, username):
        if self._is_last_admin(username):
            raise AuthError('Không xóa được quản trị cuối cùng')
        with self._lock, self._db:
            cur = self._db.execute('DELETE FROM users WHERE username = ?', (username,))
        if cur.rowcount == 0:
            raise AuthError(f'Không có tài khoản {username}')

    def _update(self, username, column, value):
        with self._lock, self._db:
            cur = self._db.execute(f'UPDATE users SET {column} = ? WHERE username = ?',
                                   (value, username))
        if cur.rowcount == 0:
            raise AuthError(f'Không có tài khoản {username}')

    def _is_last_admin(self, username):
        user = self.get_user(username)
        if not user or user['role'] != 'admin':
            return False
        with self._lock:
            admins = self._db.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'"
                                      ).fetchone()[0]
        return admins <= 1

    def ensure_admin(self, password=None):
        """Create 'admin' when there is no account yet. Returns the password used, or None."""
        if self.count_users():
            return None
        password = password or secrets.token_urlsafe(9)
        self.add_user('admin', password, 'admin')
        return password

    # ----- history -----

    def save_order(self, status):
        with self._lock, self._db:
            self._db.execute(
                'INSERT OR REPLACE INTO orders VALUES (?, ?, ?, ?, ?)',
                (status['delivery_id'], status['state'], status.get('created_by'),
                 status.get('updated_at', time.time()), json.dumps(status, ensure_ascii=False)))

    def orders(self, limit=50):
        with self._lock:
            rows = self._db.execute('SELECT data FROM orders ORDER BY updated_at DESC LIMIT ?',
                                    (int(limit),)).fetchall()
        return [json.loads(r['data']) for r in rows]

    def audit(self, actor, request, response):
        with self._lock, self._db:
            self._db.execute(
                'INSERT INTO audit (t, username, role, channel, request_id, intent, decision, '
                'reason, delivery_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (time.time(), actor.user, actor.role, actor.channel,
                 response.get('request_id'), str((request or {}).get('intent', '')),
                 response.get('decision'), response.get('reason'), response.get('delivery_id')))

    def audit_log(self, limit=100):
        with self._lock:
            rows = self._db.execute('SELECT * FROM audit ORDER BY id DESC LIMIT ?',
                                    (int(limit),)).fetchall()
        return [dict(r) for r in rows]


class Sessions:
    """Login sessions in memory: token -> (username, role, expires)."""

    def __init__(self, ttl_s=12 * 3600, clock=time.time):
        self.ttl_s = ttl_s
        self.clock = clock
        self._items = {}
        self._lock = threading.Lock()

    def create(self, username, role):
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._items[token] = [username, role, self.clock() + self.ttl_s]
        return token

    def get(self, token):
        """(username, role) and extend the session, or None."""
        if not token:
            return None
        with self._lock:
            item = self._items.get(token)
            if item is None:
                return None
            if item[2] < self.clock():
                del self._items[token]
                return None
            item[2] = self.clock() + self.ttl_s
            return item[0], item[1]

    def drop(self, token):
        with self._lock:
            self._items.pop(token, None)

    def drop_user(self, username, keep=None):
        """Log a user out everywhere (after deleting them or changing their role)."""
        with self._lock:
            for token in [t for t, v in self._items.items() if v[0] == username and t != keep]:
                del self._items[token]


class LoginLimiter:
    """At most `attempts` wrong passwords per name per `window_s`, then wait."""

    def __init__(self, attempts=5, window_s=300, clock=time.time):
        self.attempts = attempts
        self.window_s = window_s
        self.clock = clock
        self._fails = {}
        self._lock = threading.Lock()

    def blocked_for(self, key):
        with self._lock:
            now = self.clock()
            fails = [t for t in self._fails.get(key, []) if now - t < self.window_s]
            self._fails[key] = fails
            if len(fails) < self.attempts:
                return 0
            return int(self.window_s - (now - fails[0])) + 1

    def failed(self, key):
        with self._lock:
            self._fails.setdefault(key, []).append(self.clock())

    def ok(self, key):
        with self._lock:
            self._fails.pop(key, None)
