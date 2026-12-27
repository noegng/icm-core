#!/usr/bin/env python3
"""Recompute success counts with the manual audit applied (see results/audit-test.json).

The audit only covers automatic failures in the 'none' and 'outside' categories, where the
dev split showed that the frozen patterns can be wrong. Automatic grades stay the primary result.
"""

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    model = json.loads((HERE / "results/model-test.json").read_text(encoding="utf-8"))
    audit = json.loads((HERE / "results/audit-test.json").read_text(encoding="utf-8"))
    rows = {(c, r["id"]): r for c, rs in model["conditions"].items() for r in rs}
    for e in audit["entries"]:
        row = rows.get((e["condition"], e["id"]))
        if row is None or hashlib.sha256(row["answer"].encode()).hexdigest() != e["answer_sha256"]:
            print(f"audit entry {e['condition']}/{e['id']} does not match the stored answer")
            return 1
    flips = {(e["condition"], e["id"]): e["audited"] for e in audit["entries"]}
    print("| Condition | Automatic | Audited |\n|---|---:|---:|")
    for c, rs in model["conditions"].items():
        auto = sum(r["success"] for r in rs)
        audited = sum(flips.get((c, r["id"]), r["success"]) for r in rs)
        print(f"| {c} | {auto}/{len(rs)} | {audited}/{len(rs)} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
