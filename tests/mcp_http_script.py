"""The scripted MCP server behind an HTTP listener on 127.0.0.1 (`test_mcp_client_http.Harness`), as a program of its
own: for a person to try Tureen's client over HTTP by hand against a daemon of the tests' own (step 6's Stop and look).
It starts no real server and reaches no network.

    python3 tests/mcp_http_script.py SCRIPT

SCRIPT is what `mcp_server_script.py` takes (with the harness's own keys, `token` and the like). It prints its address
on one line, serves until the script's `life` (`LIFE` seconds by default), and ends.
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

from mcp_server_script import load  # noqa: E402
from test_mcp_client_http import Harness  # noqa: E402

LIFE = 300.0


def main(text: str) -> int:
    script = load(text)
    life = float(script.pop('life', LIFE))
    harness = Harness(script, life=life)
    print(json.dumps({'url': harness.url}), flush=True)
    end = time.monotonic() + life
    while time.monotonic() < end:
        time.sleep(0.2)
    harness.stop()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
