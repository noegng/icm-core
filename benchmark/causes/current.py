"""Check the local candidate against a separately recorded engine replay."""
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = "5f75a74972b76f409d9c75904b84e0fc0d2e52de"


def changes(old, new, path=()):
    if type(old) is not type(new):
        yield path, old, new
    elif isinstance(old, (dict, list)):
        if isinstance(old, list):
            old, new = dict(enumerate(old)), dict(enumerate(new))
        for key in sorted(old.keys() | new.keys()):
            if key not in old or key not in new:
                yield path + (key,), old.get(key, "ABSENT"), new.get(key, "ABSENT")
            else:
                yield from changes(old[key], new[key], path + (key,))
    elif old != new:
        yield path, old, new


def check(expected, actual):
    encoded = json.dumps(actual, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"), allow_nan=False).encode()
    if hashlib.sha256(encoded).hexdigest() != expected:
        raise ValueError("unexpected replay digest")


def main():
    ref = json.loads((HERE / "current-0.3.1.json").read_bytes())
    if ref["base"] != BASE:
        raise ValueError("unknown baseline")
    for name, digest in ref["files"].items():
        if hashlib.sha256((HERE / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"input changed: {name}")
    sys.path.insert(0, str(HERE))
    import study as s
    if s.sources() != ref["engine"]:
        raise ValueError("candidate engine changed")
    frozen = s.read(s.FROZEN)
    raw = s.read(s.RAW)
    if frozen["files"] != s.hashes() or raw["freeze"] != s.digest(s.FROZEN.read_bytes()):
        raise ValueError("historical inputs changed")
    books, *tasks = s.material("test")
    old = raw["results"]
    replay = s.run_all(books, tasks)
    delta = list(changes(old, replay))
    for path, before, after in delta:
        print(path, before, "->", after)
    results = {
        "replay": replay, "delta": delta, "new": s.summarize(tasks, replay),
        "newV": {arm: {t["id"]: s.verdict(t, rows[t["id"]]) for t in tasks[1]}
                 for arm, rows in replay["negation"].items()},
        "newC": s.score_choices(tasks[0], replay["implicit"], s.read(s.CHOICES)["rows"]),
    }
    for name, value in results.items():
        check(ref["expected"][name], value)
    print("Current replay matches 0.3.0 (9 historical differences, 24 fields)")


if __name__ == "__main__":
    main()
