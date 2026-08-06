"""Historical multi-source backfill entrypoint (org-brain sources removed)."""

from __future__ import annotations

import sys


def main() -> int:
    print(
        "Org-brain multi-source backfill has been removed "
        "(teams/outlook/circleback/figma). GitHub product paths use webhooks.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
