"""Compare runs recorded by hri_metrics: mean ± std of every metric per label, as a
markdown table (for the report).

    ros2 run robot_bringup hri_eval                     # ~/hri_runs/summary.csv
    ros2 run robot_bringup hri_eval runs/summary.csv --out bang_so_sanh.md
"""

import argparse
import csv
import math
import os
import sys

METRICS = [('min_person_m', 'Gần người nhất (m)', 'max'),
           ('time_intimate_s', 'Thời gian < 0,45 m (s)', 'min'),
           ('time_personal_s', 'Thời gian < 1,2 m (s)', 'min'),
           ('stops', 'Số lần dừng', 'min'),
           ('blocked_events', 'Số lần BLOCKED', 'min'),
           ('path_m', 'Quãng đường (m)', None),
           ('delivery_s_mean', 'Thời gian 1 đơn (s)', 'min'),
           ('orders_done', 'Đơn xong', 'max'),
           ('orders_failed', 'Đơn lỗi', 'min')]


def read(path):
    with open(os.path.expanduser(path), newline='', encoding='utf-8') as f:
        return list(csv.DictReader(f))


def stats(values):
    vals = [float(v) for v in values if v not in (None, '', 'None')]
    if not vals:
        return None
    mean = sum(vals) / len(vals)
    std = math.sqrt(sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)) if len(vals) > 1 else 0.0
    return mean, std, len(vals)


def table(rows):
    labels = []
    for r in rows:
        if r['label'] not in labels:
            labels.append(r['label'])
    by = {lb: [r for r in rows if r['label'] == lb] for lb in labels}
    head = '| Chỉ số | ' + ' | '.join(f'{lb} (n={len(by[lb])})' for lb in labels) + ' |'
    lines = [head, '|' + '---|' * (len(labels) + 1)]
    for key, name, better in METRICS:
        cells = []
        got = {lb: stats(r.get(key) for r in by[lb]) for lb in labels}
        means = [g[0] for g in got.values() if g]
        best = None
        if better and len(means) > 1 and len(set(means)) > 1:
            best = max(means) if better == 'max' else min(means)
        for lb in labels:
            g = got[lb]
            if not g:
                cells.append('–')
                continue
            text = f'{g[0]:.2f} ± {g[1]:.2f}'
            cells.append(f'**{text}**' if best is not None and g[0] == best else text)
        lines.append(f'| {name} | ' + ' | '.join(cells) + ' |')
    return '\n'.join(lines) + '\n'


def main(argv=None):
    ap = argparse.ArgumentParser(description='Bảng so sánh các lần chạy hri_metrics')
    ap.add_argument('summary', nargs='?', default='~/hri_runs/summary.csv')
    ap.add_argument('--out', help='ghi bảng markdown ra file')
    args = ap.parse_args(argv)
    rows = read(args.summary)
    if not rows:
        print('Chưa có lần chạy nào trong', args.summary)
        return 1
    text = table(rows)
    print(text)
    if args.out:
        with open(os.path.expanduser(args.out), 'w', encoding='utf-8') as f:
            f.write(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
