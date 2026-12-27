#!/usr/bin/env python3
"""Cold routing latency in a fresh process, as PROTOCOL.md defines it.

Post-test amendment (see AMENDMENTS.md): `bench.py routing` timed its "cold" call in
the process that had already imported icm_core and the E5 runtime, so it missed
import and model-load time. This script keeps the frozen harness untouched and, for
every test task and ICM backend, starts a new interpreter that imports ICM Core,
opens the prebuilt index and routes the request once. It records two times:

* ``route_ms``: from before ``import icm_core`` to the returned context (in-process
  clock; imports, index and model load included, interpreter start excluded);
* ``process_ms``: wall time of the whole child process, interpreter start included
  (what a hook launched per prompt costs).

Usage: python3 benchmark/cold_latency.py [--split test]  → results/cold-<split>.json
"""

import argparse
import json
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parent
sys.path.insert(0, str(CORE / "src"))
sys.path.insert(0, str(HERE))

from bench import LIBRARY, load_tasks, now
from icm_core import backends
from icm_core.app import Session

CHILD = r"""
import json, sys, time
t0 = time.perf_counter()
sys.path.insert(0, sys.argv[1])
from icm_core.app import Session
result = Session(sys.argv[2], sys.argv[3], sys.argv[4]).route(sys.argv[5])
print(json.dumps({"route_ms": (time.perf_counter() - t0) * 1000, "backend": result["backend"],
                  "selection": [s for i in result["selection"] for s in i["sections"]]}))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", default="test")
    args = parser.parse_args()
    tasks = load_tasks(args.split)
    out = {"split": args.split, "created_utc": now(), "python": platform.python_version(),
           "machine": platform.machine(), "conditions": {}, "not_run": {}}
    with tempfile.TemporaryDirectory() as tmp:
        lib = Path(tmp) / "library"
        shutil.copytree(LIBRARY, lib)
        for backend in ("lexical", "e5"):
            name = f"icm-{backend}"
            if backend == "e5" and not backends.e5_available():
                out["not_run"][name] = "E5 extra or pinned model unavailable"
                continue
            state = Path(tmp) / f"state-{backend}"
            Session(lib, state, backend).index()
            rows = []
            for task in tasks:
                start = time.perf_counter()
                proc = subprocess.run([sys.executable, "-I", "-c", CHILD, str(CORE / "src"), str(lib), str(state),
                                       backend, task["request"]], capture_output=True, text=True, check=True)
                wall = (time.perf_counter() - start) * 1000
                child = json.loads(proc.stdout)
                if child["backend"] != backend:
                    raise SystemExit(f"{task['id']}: backend {child['backend']} instead of {backend}")
                rows.append({"id": task["id"], "route_ms": round(child["route_ms"], 1), "process_ms": round(wall, 1),
                             "selected": child["selection"]})
            out["conditions"][name] = {
                "route_ms_median": round(statistics.median(r["route_ms"] for r in rows), 1),
                "process_ms_median": round(statistics.median(r["process_ms"] for r in rows), 1),
                "rows": rows,
            }
            print(name, out["conditions"][name]["route_ms_median"], out["conditions"][name]["process_ms_median"])
    target = HERE / "results" / f"cold-{args.split}.json"
    target.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("written", target.relative_to(CORE))


if __name__ == "__main__":
    main()
