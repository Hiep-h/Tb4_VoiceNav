"""vòng 18, F1: rclpy fixes the severity of a logging call site the first time it runs and
raises ValueError ("Logger severity cannot be changed between calls") if the same line
later logs at another level. `log = info if x else warn; log(...)` killed mission_manager
when bt_navigator went from inactive to active. No package may pick the level that way."""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
LEVEL = r'get_logger\(\)\.(info|warn|warning|error|debug)\b(?!\s*\()'
# a level chosen by a condition: `x = <logger>.info if ok else <logger>.warn`
PICKED = re.compile(LEVEL + r'\s+if\b|\belse\s+[\w.]*' + LEVEL)


def test_no_logger_method_is_picked_at_run_time():
    bad = []
    for path in ROOT.glob('*/*/*.py'):
        for n, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            if PICKED.search(line):
                bad.append(f'{path.relative_to(ROOT)}:{n}: {line.strip()}')
    assert not bad, bad
