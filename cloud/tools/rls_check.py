#!/usr/bin/env python3
"""Check the permissions of the REAL Supabase project over its REST API (kế hoạch mục 7).

Needs 4 accounts: 2 customers (A, B), 1 operator (vai_tro van_hanh), 1 robot. Put them in
an env file (never commit it), e.g. ~/.tb4_mission/rls_check.env:

    SUPABASE_URL=https://<project>.supabase.co
    SUPABASE_KEY=sb_publishable_...
    A_EMAIL=...   A_PASSWORD=...
    B_EMAIL=...   B_PASSWORD=...
    OP_EMAIL=...  OP_PASSWORD=...
    ROBOT_EMAIL=robot1@nhom.local  ROBOT_PASSWORD=...  ROBOT_ID=r1

    python3 cloud/tools/rls_check.py --env ~/.tb4_mission/rls_check.env

Creates 2 test stations (TEST_A, TEST_B, hidden again at the end) and a few test orders
(cancelled at the end). Run it when the robot queue is empty: one check takes the next
approved order as the robot.
"""

from __future__ import annotations

import argparse
import os
import sys

import requests


def load_env(path):
    out = {}
    with open(os.path.expanduser(path), encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                out[k.strip()] = v.strip()
    return out


class Who:
    """One logged-in account talking to PostgREST."""

    def __init__(self, url, key, email, password):
        self.url, self.key = url.rstrip('/'), key
        r = requests.post(f'{self.url}/auth/v1/token?grant_type=password',
                          json={'email': email, 'password': password},
                          headers={'apikey': key}, timeout=15)
        if r.status_code != 200:
            raise SystemExit(f'Không đăng nhập được {email}: {r.text[:200]}')
        self.uid = r.json()['user']['id']
        self.h = {'apikey': key, 'Authorization': f"Bearer {r.json()['access_token']}",
                  'Content-Type': 'application/json'}

    def get(self, table, query=''):
        r = requests.get(f'{self.url}/rest/v1/{table}?{query}', headers=self.h, timeout=15)
        return r.status_code, (r.json() if r.content else None)

    def post(self, table, body, upsert=None):
        h = dict(self.h, Prefer='return=representation')
        if upsert:
            h['Prefer'] += ',resolution=merge-duplicates'
        q = f'?on_conflict={upsert}' if upsert else ''
        r = requests.post(f'{self.url}/rest/v1/{table}{q}', json=body, headers=h, timeout=15)
        return r.status_code, (r.json() if r.content else None)

    def patch(self, table, query, body):
        h = dict(self.h, Prefer='return=representation')
        r = requests.patch(f'{self.url}/rest/v1/{table}?{query}', json=body, headers=h,
                           timeout=15)
        return r.status_code, (r.json() if r.content else None)

    def rpc(self, name, args):
        r = requests.post(f'{self.url}/rest/v1/rpc/{name}', json=args, headers=self.h,
                          timeout=15)
        return r.status_code, (r.json() if r.content else None)


RESULTS = []


def check(name, ok):
    RESULTS.append((name, bool(ok)))
    print(('  ĐẠT   ' if ok else '  TRƯỢT ') + name)


def denied(res):
    """A write that RLS / grants / triggers refused: an error, or nothing changed."""
    code, body = res
    return code >= 400 or body in ([], None)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--env', required=True)
    env = load_env(ap.parse_args(argv).env)
    url, key, rid = env['SUPABASE_URL'], env['SUPABASE_KEY'], env.get('ROBOT_ID', 'r1')
    a = Who(url, key, env['A_EMAIL'], env['A_PASSWORD'])
    b = Who(url, key, env['B_EMAIL'], env['B_PASSWORD'])
    op = Who(url, key, env['OP_EMAIL'], env['OP_PASSWORD'])
    robot = Who(url, key, env['ROBOT_EMAIL'], env['ROBOT_PASSWORD'])
    made = []
    print('== Chuẩn bị: robot đẩy 2 trạm thử')
    code, _ = robot.post('stations', [
        {'id': 'TEST_A', 'ten': 'Trạm thử A', 'x': 0, 'y': 0, 'yaw': 0, 'robot_id': rid,
         'an': False},
        {'id': 'TEST_B', 'ten': 'Trạm thử B', 'x': 1, 'y': 0, 'yaw': 0, 'robot_id': rid,
         'an': False}], upsert='id')
    check('robot đẩy được trạm', code < 300)
    try:
        print('== Khách')
        code, rows = a.post('orders', {'ten_nguoi_nhan': 'Thử', 'tram_lay': 'TEST_A',
                                       'tram_giao': 'TEST_B', 'ghi_chu': 'rls_check'})
        check('A đặt được đơn', code < 300 and rows)
        oid = rows[0]['id'] if code < 300 and rows else None
        if oid:
            made.append(oid)
        check('B không thấy đơn của A', b.get('orders', f'id=eq.{oid}')[1] == [])
        check('A không tự đổi trạng thái đơn',
              denied(a.patch('orders', f'id=eq.{oid}', {'trang_thai': 'da_giao'})))
        check('A không đặt được lệnh dừng robot',
              denied(a.patch('robots', f'id=eq.{rid}', {'lenh': 'dung_khan'}))
              or robot.get('robots', f'id=eq.{rid}&select=lenh')[1][0]['lenh'] is None)
        check('A không thêm được trạm', denied(a.post(
            'stations', {'id': 'TEST_Z', 'ten': 'z', 'x': 0, 'y': 0, 'robot_id': rid})))
        code2, rows2 = a.post('orders', {'ten_nguoi_nhan': 'Thử', 'tram_lay': 'TEST_B',
                                         'tram_giao': 'TEST_A'})
        if code2 < 300 and rows2:
            made.append(rows2[0]['id'])
        code3, rows3 = a.post('orders', {'ten_nguoi_nhan': 'Thử', 'tram_lay': 'TEST_A',
                                         'tram_giao': 'TEST_B'})
        if code3 < 300 and rows3:
            made.append(rows3[0]['id'])
        check('A không đặt quá 2 đơn đang chạy', code3 >= 400)
        print('== Robot')
        check('robot không đặt được đơn', denied(robot.post(
            'orders', {'ten_nguoi_nhan': 'x', 'tram_lay': 'TEST_A', 'tram_giao': 'TEST_B'})))
        check('robot không tự đặt lệnh', denied(robot.patch(
            'robots', f'id=eq.{rid}', {'lenh': 'tiep_tuc'})))
        # tu_duyet = true (seed.sql): the test orders are da_xep already; only orders made by
        # someone else block the robot part (R28.4). Run this with mission_manager OFF, or its
        # cloud bridge takes the test orders first.
        waiting = op.get('orders', 'trang_thai=eq.da_xep&robot_id=is.null&select=id')[1] or []
        others = [o for o in waiting if o['id'] not in made]
        if oid and not others:
            st = (op.get('orders', f'id=eq.{oid}&select=trang_thai')[1] or [{}])[0]
            if st.get('trang_thai') == 'cho_duyet':
                check('vận hành duyệt được', op.rpc('duyet_don', {'p_id': oid,
                                                                  'p_dong_y': True})[0] < 300)
            code, got = robot.rpc('nhan_don_tiep', {'p_robot': rid})
            check('robot nhận đúng đơn đã duyệt', code < 300 and got and got[0]['id'] == oid)
            check('robot ghi được PIN', robot.post('order_secrets', {
                'order_id': oid, 'pin': '1234', 'qr_text': 'TB4:test:1234'})[0] < 300)
            check('A đọc được PIN đơn của mình',
                  (a.get('order_secrets', f'order_id=eq.{oid}')[1] or [{}])[0].get('pin')
                  == '1234')
            check('B không đọc được PIN đơn của A',
                  b.get('order_secrets', f'order_id=eq.{oid}')[1] == [])
            check('vận hành không đọc được PIN (chỉ người gửi)',
                  op.get('order_secrets', f'order_id=eq.{oid}')[1] == [])
            check('robot không đi lùi trạng thái', robot.patch(
                'orders', f'id=eq.{oid}', {'trang_thai': 'dang_giao'})[0] < 300 and denied(
                robot.patch('orders', f'id=eq.{oid}', {'trang_thai': 'cho_bo_hang'})))
            check('robot báo xong đơn', robot.patch(
                'orders', f'id=eq.{oid}', {'trang_thai': 'da_giao'})[0] < 300)
            check('đơn đã giao không đổi được nữa', denied(op.patch(
                'orders', f'id=eq.{oid}', {'trang_thai': 'loi'})))
            made.remove(oid)
        else:
            print('  (bỏ qua phần robot nhận đơn: đang có đơn khác chờ robot)')
    finally:
        print('== Dọn dẹp')
        for oid in made:
            op.patch('orders', f'id=eq.{oid}', {'trang_thai': 'huy', 'ly_do': 'rls_check'})
        robot.patch('stations', 'id=in.(TEST_A,TEST_B)', {'an': True})
    bad = [n for n, ok in RESULTS if not ok]
    print(f'\n{len(RESULTS) - len(bad)}/{len(RESULTS)} ĐẠT'
          + (': ' + '; '.join(bad) if bad else ''))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
