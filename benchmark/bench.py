#!/usr/bin/env python3
"""Benchmark: no instructions vs all instructions vs ICM routing. See PROTOCOL.md.

    bench.py validate                     leakage and validity checks on the tasks
    bench.py freeze                       write FROZEN.json (hashes of library, tasks, protocol)
    bench.py routing [--split test]       deterministic measures -> results/routing-<split>.json
    bench.py model --llama-server BIN --gguf FILE [--split test]
                                          local model answers -> results/model-<split>.json
    bench.py summarize [--split test]     results/summary-<split>.json and .md from raw results
    bench.py verify                       freeze, completeness, recomputed summary, hygiene

Standard library only (plus ICM Core from ../src). The E5 condition runs when the
optional extra and model are available (ICM_MODEL_DIR); otherwise it is recorded as
not run. No network call except to the local llama-server on 127.0.0.1.
"""

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parent
sys.path.insert(0, str(CORE / "src"))
sys.path.insert(0, str(CORE / "scripts"))

from icm_core import backends  # noqa: E402
from icm_core.app import Session  # noqa: E402
from icm_core.frontmatter import split as split_front  # noqa: E402
from icm_core.library import scan  # noqa: E402
from icm_core.text import words  # noqa: E402

LIBRARY = HERE / "library"
TASKS = HERE / "tasks"
RESULTS = HERE / "results"
FROZEN = HERE / "FROZEN.json"
CONDITIONS = ["none", "all", "icm-lexical", "icm-e5", "oracle"]
SYSTEM = "You are a coding assistant for the Larkspur Robotics engineering team. Answer in at most five sentences."
RULES = "\n\nTeam rules for this request:\n<rules>\n{context}\n</rules>"
DECODING = {"temperature": 0, "seed": 42, "max_tokens": 300, "cache_prompt": False,
            "chat_template_kwargs": {"enable_thinking": False}}
WARM_REPEATS = 5


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    return sha256_bytes(Path(path).read_bytes())


def frozen_files():
    files = sorted(p for p in LIBRARY.rglob("*") if p.is_file())
    files += [TASKS / "test.json", TASKS / "dev.json", HERE / "PROTOCOL.md", HERE / "make_library.py"]
    return {p.relative_to(HERE).as_posix(): sha256_file(p) for p in files}


def combined(files):
    return sha256_bytes(json.dumps(files, sort_keys=True).encode())


def harness_hash():
    return sha256_file(Path(__file__))


def load_tasks(split):
    return json.loads((TASKS / f"{split}.json").read_text(encoding="utf-8"))["tasks"]


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# -- validity -------------------------------------------------------------------

def validate():
    records, _ = scan(LIBRARY, words)
    problems = []
    for split in ("test", "dev"):
        seen = set()
        for task in load_tasks(split):
            tid = task["id"]
            if tid in seen:
                problems.append(f"{split}/{tid}: duplicate id")
            seen.add(tid)
            for key in task["gold"] + task["distractors"]:
                if key not in records:
                    problems.append(f"{split}/{tid}: unknown section {key}")
            for pattern in task["must"]:
                if re.search(pattern, task["request"], re.I):
                    problems.append(f"{split}/{tid}: the request already contains the answer /{pattern}/")
            if task["category"] in ("none", "outside") and task["gold"]:
                problems.append(f"{split}/{tid}: a task needing no rule has gold sections")
            if task["category"] not in ("none", "outside") and not task["gold"]:
                problems.append(f"{split}/{tid}: no gold section")
            if not task["must"]:
                problems.append(f"{split}/{tid}: no success pattern")
    test_requests = {t["request"] for t in load_tasks("test")}
    if test_requests & {t["request"] for t in load_tasks("dev")}:
        problems.append("dev and test share a request")
    return problems


# -- contexts ---------------------------------------------------------------------

def all_text():
    """Every CONTEXT.md and card, in path order, front matter removed."""
    parts = []

    def visit(folder):
        rel = folder.relative_to(LIBRARY).as_posix()
        prefix = "" if rel == "." else rel + "/"
        parts.append(f"### {prefix}CONTEXT.md\n" + split_front((folder / "CONTEXT.md").read_text(encoding="utf-8"))[1].strip())
        for p in sorted(folder.iterdir()):
            if p.is_dir():
                visit(p)
            elif p.suffix == ".md" and p.name != "CONTEXT.md":
                parts.append(f"### {prefix}{p.name}\n" + split_front(p.read_text(encoding="utf-8"))[1].strip())

    visit(LIBRARY)
    return "\n\n".join(parts)


def oracle_text(records, gold):
    blocks = {}
    for key in gold:
        for path, rules in records[key]["parents"]:
            blocks.setdefault(path, f"### {path}\n{rules}")
    for key in gold:
        r = records[key]
        blocks[key] = f"### {r['path']} · {r['title']}\n{r['body']}"
    return "\n\n".join(blocks.values())


def e5_ready():
    return backends.e5_available()


def routing(split):
    tasks = load_tasks(split)
    records, _ = scan(LIBRARY, words)
    count, counter_name = backends.counter()
    out = {"split": split, "created_utc": now(), "harness": harness_hash(), "frozen": frozen_hash_or_none(),
           "token_counter": counter_name, "conditions": {}, "not_run": {}}
    start = time.perf_counter()
    full = all_text()
    all_cold = (time.perf_counter() - start) * 1000
    with tempfile.TemporaryDirectory() as tmp:
        lib = Path(tmp) / "library"
        shutil.copytree(LIBRARY, lib)
        sessions = {}
        for backend in ("lexical", "e5"):
            name = f"icm-{backend}"
            if backend == "e5" and not e5_ready():
                out["not_run"][name] = "E5 extra or pinned model unavailable"
                continue
            state = Path(tmp) / f"state-{backend}"
            Session(lib, state, backend).index()
            sessions[name] = (lib, state)
        for condition in CONDITIONS:
            if condition in out["not_run"]:
                continue
            rows = []
            for task in tasks:
                q = task["request"]
                if condition == "none":
                    ctx, cold, warm, selected = "", 0.0, 0.0, []
                elif condition == "all":
                    ctx, cold = full, all_cold
                    times = []
                    for _ in range(WARM_REPEATS):
                        t0 = time.perf_counter()
                        all_text()
                        times.append((time.perf_counter() - t0) * 1000)
                    warm, selected = statistics.median(times), []
                elif condition == "oracle":
                    ctx, cold, warm, selected = oracle_text(records, task["gold"]), 0.0, 0.0, list(task["gold"])
                else:
                    lib_path, state = sessions[condition]
                    t0 = time.perf_counter()
                    session = Session(lib_path, state)
                    result = session.route(q)
                    cold = (time.perf_counter() - t0) * 1000
                    times = []
                    for _ in range(WARM_REPEATS):
                        t0 = time.perf_counter()
                        session.route(q)
                        times.append((time.perf_counter() - t0) * 1000)
                    warm = statistics.median(times)
                    ctx = result["contexte"]
                    selected = [s for item in result["selection"] for s in item["sections"]]
                present = [k for k, r in records.items() if r["body"] in ctx]
                gold_present = [k for k in task["gold"] if records[k]["body"] in ctx]
                rows.append({
                    "id": task["id"], "category": task["category"], "tokens": count(ctx) if ctx else 0,
                    "sections": len(present), "gold": len(task["gold"]), "gold_present": len(gold_present),
                    "omitted": sorted(set(task["gold"]) - set(gold_present)),
                    "distractors_present": sorted(k for k in task["distractors"] if records[k]["body"] in ctx),
                    "selected": selected, "cold_ms": round(cold, 3), "warm_ms": round(warm, 3),
                    "context_sha256": sha256_bytes(ctx.encode()),
                })
            out["conditions"][condition] = rows
    return out


def build_contexts(split):
    """Recompute every context exactly as the routing step does (for the model step)."""
    tasks = load_tasks(split)
    records, _ = scan(LIBRARY, words)
    full = all_text()
    contexts = {c: {} for c in CONDITIONS}
    with tempfile.TemporaryDirectory() as tmp:
        lib = Path(tmp) / "library"
        shutil.copytree(LIBRARY, lib)
        for backend in ("lexical", "e5"):
            if backend == "e5" and not e5_ready():
                contexts.pop("icm-e5")
                continue
            state = Path(tmp) / f"state-{backend}"
            Session(lib, state, backend).index()
            session = Session(lib, state)
            for task in tasks:
                contexts[f"icm-{backend}"][task["id"]] = session.route(task["request"])["contexte"]
    for task in tasks:
        contexts["none"][task["id"]] = ""
        contexts["all"][task["id"]] = full
        contexts["oracle"][task["id"]] = oracle_text(records, task["gold"])
    return tasks, contexts


# -- model ------------------------------------------------------------------------

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def post(url, payload, timeout=600):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - 127.0.0.1 only
        return json.loads(resp.read())


def grade(task, answer):
    text = re.sub(r"[`*]", "", answer)
    hits = [bool(re.search(p, text, re.I)) for p in task["must"]]
    bad = [bool(re.search(p, text, re.I)) for p in task["must_not"]]
    return all(hits) and not any(bad), hits, bad


def model(split, server_bin, gguf):
    tasks, contexts = build_contexts(split)
    port = free_port()
    version = subprocess.run([server_bin, "--version"], capture_output=True, text=True).stderr.strip().splitlines()
    proc = subprocess.Popen([server_bin, "-m", gguf, "--host", "127.0.0.1", "--port", str(port), "-c", "16384",
                             "-ngl", "99", "--jinja", "--no-webui", "-np", "1"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(240):
            try:
                with urllib.request.urlopen(base + "/health", timeout=2) as r:  # noqa: S310
                    if json.loads(r.read()).get("status") == "ok":
                        break
            except OSError:
                pass
            time.sleep(0.5)
        else:
            raise RuntimeError("llama-server did not become healthy")
        out = {"split": split, "created_utc": now(), "harness": harness_hash(), "frozen": frozen_hash_or_none(),
               "model": {"file": Path(gguf).name, "sha256": sha256_file(gguf), "server": version[:2]},
               "decoding": DECODING, "system": SYSTEM, "rules_template": RULES, "conditions": {}}
        for condition, by_task in contexts.items():
            rows = []
            for task in tasks:
                ctx = by_task[task["id"]]
                system = SYSTEM + (RULES.format(context=ctx) if ctx else "")
                payload = {"messages": [{"role": "system", "content": system},
                                        {"role": "user", "content": task["request"]}], **DECODING}
                t0 = time.perf_counter()
                reply = post(base + "/v1/chat/completions", payload)
                wall = (time.perf_counter() - t0) * 1000
                answer = reply["choices"][0]["message"].get("content") or ""
                answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.S).strip()
                ok, hits, bad = grade(task, answer)
                usage, timings = reply.get("usage", {}), reply.get("timings", {})
                rows.append({
                    "id": task["id"], "category": task["category"], "success": ok, "must_hits": hits, "must_not_hits": bad,
                    "answer": answer, "prompt_tokens": usage.get("prompt_tokens"),
                    "completion_tokens": usage.get("completion_tokens"), "wall_ms": round(wall, 1),
                    "prompt_ms": timings.get("prompt_ms"), "predicted_ms": timings.get("predicted_ms"),
                    "context_sha256": sha256_bytes(ctx.encode()),
                })
                print(f"{condition:<12} {task['id']} {'ok ' if ok else 'KO '} {wall:7.0f} ms", flush=True)
            out["conditions"][condition] = rows
        if "icm-e5" not in contexts:
            out["not_run"] = {"icm-e5": "E5 extra or pinned model unavailable"}
        return out
    finally:
        proc.terminate()
        proc.wait(timeout=30)


# -- summary ----------------------------------------------------------------------

def wilson(k, n, z=1.96):
    if n == 0:
        return [0.0, 0.0]
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return [round((c - m) / d, 3), round((c + m) / d, 3)]


def mcnemar(a_rows, b_rows):
    a = {r["id"]: r["success"] for r in a_rows}
    b = {r["id"]: r["success"] for r in b_rows}
    only_a = sum(a[i] and not b[i] for i in a)
    only_b = sum(b[i] and not a[i] for i in a)
    n = only_a + only_b
    k = min(only_a, only_b)
    p = min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n) if n else 1.0
    return {"only_first": only_a, "only_second": only_b, "p_exact": round(p, 4)}


def summarize(split):
    routing_raw = json.loads((RESULTS / f"routing-{split}.json").read_text(encoding="utf-8"))
    model_path = RESULTS / f"model-{split}.json"
    model_raw = json.loads(model_path.read_text(encoding="utf-8")) if model_path.exists() else None
    summary = {"split": split, "token_counter": routing_raw["token_counter"], "routing": {}, "model": {},
               "comparisons": {}, "guessable": [], "not_run": routing_raw.get("not_run", {})}
    for condition, rows in routing_raw["conditions"].items():
        needs = [r for r in rows if r["gold"]]
        noneed = [r for r in rows if not r["gold"]]
        summary["routing"][condition] = {
            "tasks": len(rows),
            "tokens_median": statistics.median(r["tokens"] for r in rows),
            "tokens_total": sum(r["tokens"] for r in rows),
            "gold_recall": round(sum(r["gold_present"] for r in needs) / max(1, sum(r["gold"] for r in needs)), 3),
            "omissions": sum(len(r["omitted"]) for r in needs),
            "tasks_with_omission": sorted(r["id"] for r in needs if r["omitted"]),
            "precision": round(statistics.mean(
                (r["gold_present"] / r["sections"]) if r["sections"] else (1.0 if not r["gold"] else 0.0) for r in needs), 3),
            "distractors_present": sum(len(r["distractors_present"]) for r in rows),
            "false_injection_tokens": sum(r["tokens"] for r in noneed),
            "cold_ms_median": round(statistics.median(r["cold_ms"] for r in rows), 3),
            "warm_ms_median": round(statistics.median(r["warm_ms"] for r in rows), 3),
        }
    if model_raw:
        conds = model_raw["conditions"]
        for condition, rows in conds.items():
            k, n = sum(r["success"] for r in rows), len(rows)
            by_cat = {}
            for r in rows:
                c = by_cat.setdefault(r["category"], [0, 0])
                c[0] += r["success"]
                c[1] += 1
            prompt = sum(r["prompt_tokens"] or 0 for r in rows)
            completion = sum(r["completion_tokens"] or 0 for r in rows)
            summary["model"][condition] = {
                "successes": k, "tasks": n, "rate": round(k / n, 3), "wilson95": wilson(k, n),
                "by_category": {c: f"{v[0]}/{v[1]}" for c, v in sorted(by_cat.items())},
                "prompt_tokens_total": prompt, "completion_tokens_total": completion,
                "tokens_per_success": round((prompt + completion) / k, 1) if k else None,
                "wall_ms_median": round(statistics.median(r["wall_ms"] for r in rows), 1),
                "prompt_ms_median": round(statistics.median(r["prompt_ms"] or 0 for r in rows), 1),
                "failed": sorted(r["id"] for r in rows if not r["success"]),
            }
        if "none" in conds:
            summary["guessable"] = sorted(r["id"] for r in conds["none"] if r["success"]
                                          and r["category"] not in ("none", "outside"))
        for first, second in (("icm-lexical", "all"), ("icm-e5", "all"), ("icm-lexical", "none"),
                              ("icm-e5", "none"), ("all", "none"), ("icm-lexical", "oracle"), ("icm-e5", "icm-lexical")):
            if first in conds and second in conds:
                summary["comparisons"][f"{first} vs {second}"] = mcnemar(conds[first], conds[second])
    return summary


def summary_markdown(s):
    lines = [f"# Summary ({s['split']} split)", "", f"Token counter: `{s['token_counter']}`. Generated by `bench.py summarize`.", ""]
    lines += ["## Context (deterministic)", "",
              "| Condition | Median tokens | Total tokens | Gold recall | Omissions | Precision | Distractors | False-injection tokens | Warm ms |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for c, r in s["routing"].items():
        lines.append(f"| {c} | {r['tokens_median']} | {r['tokens_total']} | {r['gold_recall']} | {r['omissions']} | "
                     f"{r['precision']} | {r['distractors_present']} | {r['false_injection_tokens']} | {r['warm_ms_median']} |")
    if s["model"]:
        lines += ["", "## Local model (Qwen3 1.7B Q4_K_M)", "",
                  "| Condition | Success | 95 % CI | By category | Prompt tokens | Tokens / success | Median wall ms |",
                  "|---|---:|---|---|---:|---:|---:|"]
        for c, r in s["model"].items():
            cats = ", ".join(f"{k} {v}" for k, v in r["by_category"].items())
            lines.append(f"| {c} | {r['successes']}/{r['tasks']} | {r['wilson95'][0]}–{r['wilson95'][1]} | {cats} | "
                         f"{r['prompt_tokens_total']} | {r['tokens_per_success']} | {r['wall_ms_median']} |")
        lines += ["", "## Paired comparisons (exact McNemar)", "", "| Pair | Only first | Only second | p |", "|---|---:|---:|---:|"]
        for pair, r in s["comparisons"].items():
            lines.append(f"| {pair} | {r['only_first']} | {r['only_second']} | {r['p_exact']} |")
        lines += ["", f"Guessable without rules: {', '.join(s['guessable']) or 'none'}."]
    if s["not_run"]:
        lines += ["", "Not run: " + "; ".join(f"{k} ({v})" for k, v in s["not_run"].items()) + "."]
    return "\n".join(lines) + "\n"


# -- freeze and verify ------------------------------------------------------------

def frozen_hash_or_none():
    if not FROZEN.exists():
        return None
    return json.loads(FROZEN.read_text(encoding="utf-8"))["combined"]


def freeze():
    if FROZEN.exists():
        raise SystemExit("FROZEN.json exists: the material is already frozen")
    if problems := validate():
        raise SystemExit("validation failed:\n" + "\n".join(problems))
    files = frozen_files()
    FROZEN.write_text(json.dumps({"created_utc": now(), "files": files, "combined": combined(files)}, indent=1) + "\n",
                      encoding="utf-8")
    print(f"frozen {len(files)} files")


def verify():
    import check_hygiene

    problems = []
    if not FROZEN.exists():
        print("benchmark not frozen")
        return 1
    frozen = json.loads(FROZEN.read_text(encoding="utf-8"))
    files = frozen_files()
    changed = sorted(set(files) ^ set(frozen["files"])) + sorted(k for k in files if frozen["files"].get(k) not in (None, files[k]))
    if changed or combined(files) != frozen["combined"]:
        problems.append(f"material changed after freeze: {changed}")
    problems += validate()
    test_ids = {t["id"] for t in load_tasks("test")}
    for kind in ("routing", "model"):
        path = RESULTS / f"{kind}-test.json"
        if not path.exists():
            problems.append(f"missing {path.name}")
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw["frozen"] != frozen["combined"]:
            problems.append(f"{path.name}: produced on non-frozen material")
        if raw["created_utc"] < frozen["created_utc"]:
            problems.append(f"{path.name}: produced before the freeze")
        if raw["harness"] != harness_hash():
            problems.append(f"{path.name}: produced by another harness version; re-run it")
        expected = set(CONDITIONS) - set(raw.get("not_run", {}))
        if set(raw["conditions"]) != expected:
            problems.append(f"{path.name}: conditions {sorted(raw['conditions'])} instead of {sorted(expected)}")
        for condition, rows in raw["conditions"].items():
            if {r["id"] for r in rows} != test_ids:
                problems.append(f"{path.name}/{condition}: incomplete task set")
    routing_raw = RESULTS / "routing-test.json"
    model_raw = RESULTS / "model-test.json"
    if routing_raw.exists() and model_raw.exists():
        r, m = (json.loads(p.read_text(encoding="utf-8")) for p in (routing_raw, model_raw))
        for condition, rows in m["conditions"].items():
            by_id = {x["id"]: x["context_sha256"] for x in r["conditions"].get(condition, [])}
            if any(by_id.get(x["id"]) != x["context_sha256"] for x in rows):
                problems.append(f"{condition}: the model saw a different context than the routing step measured")
            tasks = {t["id"]: t for t in load_tasks("test")}
            if any(grade(tasks[x["id"]], x["answer"])[0] != x["success"] for x in rows):
                problems.append(f"{condition}: stored grades differ from the grader")
        stored = RESULTS / "summary-test.json"
        if not stored.exists() or json.loads(stored.read_text(encoding="utf-8")) != json.loads(json.dumps(summarize("test"))):
            problems.append("summary-test.json differs from the summary recomputed from raw results")
        md = RESULTS / "summary-test.md"
        if not md.exists() or md.read_text(encoding="utf-8") != summary_markdown(summarize("test")):
            problems.append("summary-test.md differs from the recomputed summary")
    problems += [f"hygiene: {p}" for p in check_hygiene.scan(HERE)]
    for p in problems:
        print(p)
    if problems:
        print(f"benchmark non conforme ({len(problems)} problem(s))")
        return 1
    print("benchmark conforme: frozen material, complete raw results, summary recomputed identically, no private data")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate")
    sub.add_parser("freeze")
    sub.add_parser("verify")
    for name in ("routing", "summarize", "model"):
        s = sub.add_parser(name)
        s.add_argument("--split", default="test", choices=["test", "dev"])
        if name == "model":
            s.add_argument("--llama-server", default=shutil.which("llama-server"))
            s.add_argument("--gguf", required=True)
    args = parser.parse_args()
    if args.cmd == "validate":
        problems = validate()
        print("\n".join(problems) or "tasks valid")
        return 1 if problems else 0
    if args.cmd == "freeze":
        freeze()
        return 0
    if args.cmd == "verify":
        return verify()
    RESULTS.mkdir(exist_ok=True)
    if args.cmd == "routing":
        data = routing(args.split)
    elif args.cmd == "model":
        data = model(args.split, args.llama_server, args.gguf)
    else:
        s = summarize(args.split)
        (RESULTS / f"summary-{args.split}.json").write_text(json.dumps(s, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        (RESULTS / f"summary-{args.split}.md").write_text(summary_markdown(s), encoding="utf-8")
        print(summary_markdown(s))
        return 0
    path = RESULTS / f"{args.cmd}-{args.split}.json"
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"written {path.relative_to(HERE)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
