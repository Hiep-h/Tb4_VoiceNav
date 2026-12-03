"""Manage web accounts from the terminal (e.g. when the admin password is lost).

    ros2 run mission_manager mission_users list
    ros2 run mission_manager mission_users add an operator      # asks for the password
    ros2 run mission_manager mission_users passwd admin
    ros2 run mission_manager mission_users role an viewer
    ros2 run mission_manager mission_users del an

Roles: admin (everything), operator (orders), viewer (look only). Run it while
mission_manager is stopped, or log the user out by restarting it.
"""

import argparse
import getpass
import sys
import time

from mission_manager.auth import AuthError, Store
from mission_manager.core import ROLE_NAMES, ROLES


def ask_password():
    first = getpass.getpass('Mật khẩu: ')
    if getpass.getpass('Nhập lại: ') != first:
        raise AuthError('Hai lần nhập không khớp')
    return first


def main(argv=None):
    ap = argparse.ArgumentParser(description='Tài khoản web của mission_manager')
    ap.add_argument('--db', default='~/.tb4_mission/mission.db')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('list')
    a = sub.add_parser('add')
    a.add_argument('username')
    a.add_argument('role', choices=ROLES)
    a = sub.add_parser('passwd')
    a.add_argument('username')
    a = sub.add_parser('role')
    a.add_argument('username')
    a.add_argument('role', choices=ROLES)
    a = sub.add_parser('del')
    a.add_argument('username')
    args = ap.parse_args(argv)

    store = Store(args.db)
    try:
        if args.cmd == 'list':
            for u in store.list_users():
                created = time.strftime('%Y-%m-%d %H:%M', time.localtime(u['created_at']))
                print(f"{u['username']:<20} {ROLE_NAMES[u['role']]:<10} {created}")
            if not store.count_users():
                print('Chưa có tài khoản (mission_manager tự tạo admin lần chạy đầu).')
        elif args.cmd == 'add':
            store.add_user(args.username, ask_password(), args.role)
            print(f'Đã thêm {args.username.lower()} ({ROLE_NAMES[args.role]})')
        elif args.cmd == 'passwd':
            if store.get_user(args.username) is None:
                raise AuthError(f'Không có tài khoản {args.username}')
            store.set_password(args.username, ask_password())
            print('Đã đổi mật khẩu')
        elif args.cmd == 'role':
            store.set_role(args.username, args.role)
            print(f'{args.username}: {ROLE_NAMES[args.role]}')
        elif args.cmd == 'del':
            store.delete_user(args.username)
            print(f'Đã xóa {args.username}')
    except AuthError as exc:
        print(f'Lỗi: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
