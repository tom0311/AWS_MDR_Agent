#!/usr/bin/env python3
"""Mark a Spec task as done in tasks.md: scripts/mark_task_done.py <task id, e.g. 13.4 or 14.>"""
import re
import sys
from pathlib import Path

TASKS = Path(__file__).resolve().parents[1] / ".kiro/specs/mdr-agentcore-migration/tasks.md"

def main() -> int:
    tid = re.escape(sys.argv[1])
    text = TASKS.read_text(encoding="utf-8")
    new, n = re.subn(r"^(\s*- )\[ \](\*? " + tid + r" )", r"\1[x]\2", text, count=1, flags=re.M)
    if n != 1:
        print(f"task not found or already done: {sys.argv[1]}", file=sys.stderr)
        return 1
    TASKS.write_text(new, encoding="utf-8")
    return 0

if __name__ == "__main__":
    sys.exit(main())
