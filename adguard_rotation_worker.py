from __future__ import annotations

import argparse
import json
import logging
import sys

from adguard_rotator import rotate_adguard_windows_vpn


def main() -> int:
    parser = argparse.ArgumentParser(description="Isolated AdGuard VPN UI rotation worker.")
    parser.add_argument("--reason", default="scheduled rotation")
    args = parser.parse_args()

    # Keep diagnostic logs on stderr; stdout carries one machine-readable result.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        stream=sys.stderr,
    )
    try:
        server = rotate_adguard_windows_vpn(args.reason)
        result = {
            "ok": bool(server),
            "rotated": bool(server),
            "provider": "adguard",
            "server": str(server or ""),
            "message": (
                f"AdGuard VPN selected {server!r}."
                if server else
                "AdGuard VPN did not confirm a working new IP/server."
            ),
        }
        code = 0 if server else 2
    except Exception as exc:
        logging.exception("[AdGuard Worker] Unhandled rotation error")
        result = {
            "ok": False,
            "rotated": False,
            "provider": "adguard",
            "message": f"{type(exc).__name__}: {exc}",
        }
        code = 1

    print("FLOW_ADGUARD_RESULT=" + json.dumps(result, ensure_ascii=False), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
