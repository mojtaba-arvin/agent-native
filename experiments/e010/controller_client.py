"""Small operator-side client for the protected M4 Unix socket."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from controller_runtime import send_request, strict_loads


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True)
    parser.add_argument("--request-file", required=True)
    args = parser.parse_args()
    request = strict_loads(Path(args.request_file).read_bytes())
    response = send_request(args.socket, request)
    print(json.dumps(response, sort_keys=True))
    return 0 if response.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
