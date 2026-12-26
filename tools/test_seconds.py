"""Record how long each test file took in CI, by which its parts are balanced (`tests/suite_parts.py`).

Download the logs of one green run's five x86_64 parts, each into a folder of its own, and name the folders:

    for part in 1 2 3 4 5; do gh run download RUN -n validation-ubuntu-26.04-part$part -D /tmp/seconds/$part; done
    python3 tools/test_seconds.py /tmp/seconds

It reads each `testlog.txt` under them, which ends with the seconds by test file, and writes `tests/seconds.json`. A file
with no time in the logs is left out, and counts as a new one."""
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
LINE = re.compile(r'^ +([0-9]+\.[0-9])  (test_\w+)$', re.M)


def read(folders) -> dict:
    """The seconds by test file of every `testlog.txt` under the folders."""
    found = {}
    for folder in folders:
        for path in sorted(Path(folder).rglob('testlog.txt')):
            for seconds, name in LINE.findall(path.read_text(encoding='utf-8', errors='replace')):
                found[name] = float(seconds)
    return dict(sorted(found.items()))


def main(folders) -> int:
    made = read(folders)
    if not made:
        print('No seconds by test file were found under: ' + ' '.join(folders), file=sys.stderr)
        return 1
    (ROOT / 'tests' / 'seconds.json').write_text(json.dumps(made, indent=1) + '\n', encoding='utf-8')
    print(f'{len(made)} test files, {sum(made.values()):.0f} seconds')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
