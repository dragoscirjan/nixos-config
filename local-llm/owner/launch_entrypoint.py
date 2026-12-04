"""Pinned custom-backend entrypoint; invoke by absolute path with Python -I."""

import argparse
import sys
from pathlib import Path

# Direct script execution under -I must not depend on cwd or PYTHONPATH.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from owner.process_evidence import launch_once
from owner.profiles import OwnerError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--operation", required=True)
    parser.add_argument("--port", required=True, type=int)
    arguments = parser.parse_args()
    try:
        launch_once(arguments.directory, arguments.operation, arguments.port)
    except (OwnerError, OSError, ValueError, TypeError):
        print(
            "Launch authority could not be verified; no retry is authorized.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
