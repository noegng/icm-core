"""Paired, row-level analysis for the three prespecified contrasts."""

from math import comb
from statistics import median, quantiles

from experiment import ARMS

NEGATIVES = {"verb", "control", "guard", "blocked", "outside"}


def exact(wins, losses):
    n = wins + losses
    tail = sum(comb(n, k) for k in range(min(wins, losses) + 1))
    return min(1.0, 2 * tail / 2**n)


def change(task, before, after):
    """Compute changes in errors without allowing one recovery to hide another miss."""
    gold = set(task["gold"])
    x, y = set(before["cards"]), set(after["cards"])
    return {
        "lost_gold": bool((gold & x) - y),
        "new_extra": bool(y - gold - x),
        "changed_cards": x != y,
        "excess_root_cost": not gold and task["group"] != "outside" and after["tokens"] - before["tokens"] > 40,
    }


def decision(feature, tasks, results):
    group = {"R": "outside", "W": "verb", "B": "body"}[feature]
    wins, losses, violations = [], [], []
    net = {task["book"]: 0 for task in tasks}
    for task in tasks:
        key = task["id"]
        if task["group"] == group:
            def passes(arm):
                row = results[arm][key]
                if feature == "B":
                    return set(task["gold"]) <= set(row["cards"])
                return not row["cards"] and (feature == "W" or row["root"])

            diff = int(passes(feature)) - int(passes("0"))
            net[task["book"]] += diff
            if diff:
                (wins if diff == 1 else losses).append(key)
            if feature == "R" and not passes(feature):
                violations.append([key, "R", "outside_missed"])
        for arm in ARMS:
            if feature not in arm:
                continue
            base = arm.replace(feature, "") or "0"
            errors = change(task, results[base][key], results[arm][key])
            if task["group"] == "blocked" and results[arm][key]["root"] and not results[base][key]["root"]:
                violations.append([key, arm, "blocked_root"])
            gates = ["changed_cards", "excess_root_cost"] if feature == "R" else ["lost_gold", "new_extra"]
            violations.extend([key, arm, reason] for reason in gates if errors[reason])
    p = exact(len(wins), len(losses))
    return {"wins": wins, "losses": losses, "net_by_book": net, "p": p, "violations": violations,
            "eligible": len(wins) - len(losses) >= 8 and min(net.values()) > 0 and p <= .05 / 3 and not violations}


def summarize(tasks, results):
    out = {}
    for arm, rows in results.items():
        data = [(t["group"], set(t["gold"]), set(rows[t["id"]]["cards"]), rows[t["id"]]) for t in tasks]
        times = [median(row["us"]) for row in rows.values()]
        out[arm] = {
            "exact_cards": sum(g == got for _, g, got, _ in data),
            "gold": sum(len(g) for _, g, _, _ in data),
            "hits": sum(len(g & got) for _, g, got, _ in data),
            "omitted": sum(len(g - got) for _, g, got, _ in data),
            "extra": sum(len(got - g) for _, g, got, _ in data),
            "negative_with_cards": sum(bool(got) for group, _, got, _ in data if group in NEGATIVES),
            "guard_errors": sum(bool(got) or (group == "blocked" and row["root"])
                                for group, _, got, row in data if group in {"guard", "blocked"}),
            "body_complete": sum(g <= got for group, g, got, _ in data if group == "body"),
            "verb_clean": sum(not got for group, _, got, _ in data if group == "verb"),
            "outside_root_alone": sum(row["root"] and not got for group, _, got, row in data if group == "outside"),
            "unnecessary_root": sum(row["root"] for group, g, _, row in data if not g and group != "outside"),
            "unrelated_tokens": sum(row["tokens"] for group, g, _, row in data if not g and group != "outside"),
            "negative_tokens": sum(row["tokens"] for _, g, _, row in data if not g),
            "tokens": sum(row["tokens"] for _, _, _, row in data),
            "warm_us_quartiles": [round(x, 2) for x in quantiles(times, n=4, method="inclusive")],
        }
    return {"arms": out, "decisions": {f: decision(f, tasks, results) for f in "RWB"}}
