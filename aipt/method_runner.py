"""Run the approved bounded operation in its isolated scientific interpreter."""

import json
import sys

from .methods.linear_forward import loralib_linear_forward


def main():
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise ValueError("Input exceeds the method request limit")
        result = loralib_linear_forward(**json.loads(raw))
    except (ValueError, TypeError) as exc:
        result = {
            "errors": [{"code": "invalid_arguments", "message": str(exc)}]
        }
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
