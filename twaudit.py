#!/usr/bin/env python3
"""One command for a local audit, any public PR, or a report rebuild.

  python -I twaudit.py pr owner/repo 123
  python -I twaudit.py diff --base origin/main --head HEAD --fail-on high
  python -I twaudit.py files before.py after.py
  python -I twaudit.py rebuild [data/study_dataset.json]
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__.strip())
        return 2
    cmd = sys.argv[1]
    root = Path(__file__).resolve().parent
    if cmd == "rebuild":
        dataset = sys.argv[2] if len(sys.argv) > 2 else str(root / "data" / "study_dataset.json")
        sys.argv = ["analyze_and_build.py", dataset]
        from analyze_and_build import main as rebuild
        return rebuild()
    sys.argv = ["audit_ast.py", *sys.argv[1:]]
    from audit_ast import main as audit_main
    return audit_main()


if __name__ == "__main__":
    raise SystemExit(main())
