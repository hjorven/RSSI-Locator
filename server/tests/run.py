"""Run every test without pytest, e.g. on the Pi during deployment.

    python3 server/tests/run.py

Collects each `test_*` function from the `test_*.py` modules in this folder.
Modules whose dependencies are missing (httpx for the API tests) are skipped
and reported.
"""

from __future__ import annotations

import importlib
import os
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))


def main() -> int:
    passed = failed = 0
    for path in sorted(HERE.glob("test_*.py")):
        try:
            module = importlib.import_module(path.stem)
        except ImportError as exc:
            print(f"SKIP {path.name}: {exc}")
            continue
        for name in sorted(dir(module)):
            func = getattr(module, name)
            if not (name.startswith("test_") and callable(func)):
                continue
            try:
                func()
            except Exception:
                failed += 1
                print(f"FAIL {path.stem}.{name}")
                traceback.print_exc()
            else:
                passed += 1
                if os.environ.get("VERBOSE"):
                    print(f"ok   {path.stem}.{name}")
    print(f"{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
