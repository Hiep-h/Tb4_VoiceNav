"""How long people waited to hand over / take the goods, per confirmation channel
(web, robot button, hand gesture, voice): data for the user study.

    ros2 run mission_manager hri_report                       # ~/.tb4_mission/mission.db
    ros2 run mission_manager hri_report --db mission.db --since 2026-12-11 --csv xac_nhan.csv

For every accepted CONFIRM_LOADED / CONFIRM_UNLOADED in the audit table it finds when
the robot arrived at that station (the order's history line "Đã tới trạm ...") and
reports confirm time - arrival time. Channels: WEB, HMI (button 3 on the robot), GESTURE
(👍 in front of the camera), VOICE, SYSTEM (auto-confirm by the tray sensor/timer).
"""

import argparse
import csv
import json
import os
import sqlite3
import sys
import time

CONFIRMS = {'CONFIRM_LOADED': 'chờ bỏ hàng lên', 'CONFIRM_UNLOADED': 'chờ nhận hàng'}
DEFAULT_DB = '~/.tb4_mission/mission.db'


def arrivals(order):
    """{intent: arrival time} from an order's history."""
    out = {}
    for item in order.get('history') or []:
        text = item.get('text', '')
        if not text.startswith('Đã tới trạm'):
            continue
        for intent, tail in CONFIRMS.items():
            if tail in text:
                out[intent] = item['t']
    return out


def waits(orders, audit_rows):
    """-> [{'delivery_id', 'step', 'channel', 'user', 'wait_s'}]."""
    by_id = {o['delivery_id']: arrivals(o) for o in orders if o.get('delivery_id')}
    out = []
    for row in audit_rows:
        intent = (row.get('intent') or '').split(' ')[0]
        if intent not in CONFIRMS or row.get('decision') != 'ACCEPTED':
            continue
        arrived = by_id.get(row.get('delivery_id'), {}).get(intent)
        if arrived is None or row['t'] < arrived:
            continue
        out.append({'delivery_id': row['delivery_id'], 'step': intent,
                    'channel': row.get('channel') or '?', 'user': row.get('username'),
                    'wait_s': round(row['t'] - arrived, 1)})
    return out


def summary(items):
    """{channel: (n, mean, median, min, max)}."""
    out = {}
    for ch in sorted({i['channel'] for i in items}):
        vals = sorted(i['wait_s'] for i in items if i['channel'] == ch)
        n = len(vals)
        med = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2
        out[ch] = (n, sum(vals) / n, med, vals[0], vals[-1])
    return out


def load(db_path, since=0.0):
    db = sqlite3.connect(os.path.expanduser(db_path))
    db.row_factory = sqlite3.Row
    orders = [json.loads(r['data']) for r in db.execute(
        'SELECT data FROM orders WHERE updated_at >= ?', (since,))]
    audit = [dict(r) for r in db.execute(
        'SELECT * FROM audit WHERE t >= ? ORDER BY t', (since,))]
    db.close()
    return orders, audit


def main(argv=None):
    ap = argparse.ArgumentParser(description='Thời gian chờ xác nhận theo kênh')
    ap.add_argument('--db', default=DEFAULT_DB)
    ap.add_argument('--since', help='chỉ tính từ ngày này (YYYY-MM-DD)')
    ap.add_argument('--csv', help='ghi từng lần xác nhận ra file CSV')
    args = ap.parse_args(argv)
    if not os.path.isfile(os.path.expanduser(args.db)):
        print('Không thấy CSDL', args.db, '(mission_manager ghi ở ~/.tb4_mission/ '
              'hoặc theo tham số db_path)')
        return 1
    since = time.mktime(time.strptime(args.since, '%Y-%m-%d')) if args.since else 0.0
    items = waits(*load(args.db, since))
    if not items:
        print('Chưa có lần xác nhận nào khớp với lúc robot tới trạm.')
        return 1
    print('| Kênh | Số lần | TB (s) | Trung vị (s) | Nhanh nhất | Chậm nhất |')
    print('|---|---|---|---|---|---|')
    for ch, (n, mean, med, lo, hi) in summary(items).items():
        print(f'| {ch} | {n} | {mean:.1f} | {med:.1f} | {lo:.1f} | {hi:.1f} |')
    if args.csv:
        with open(os.path.expanduser(args.csv), 'w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=list(items[0]))
            w.writeheader()
            w.writerows(items)
        print('Đã ghi', args.csv)
    return 0


if __name__ == '__main__':
    sys.exit(main())
