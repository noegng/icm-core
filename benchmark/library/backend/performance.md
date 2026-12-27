---
description: "Latency budgets and performance regressions."
tags: ["performance", "latency", "p95", "slow", "regression budget"]
---
# Performance budgets

## Public API budget

The p95 latency budget of public API endpoints is 300 ms, measured at the load balancer.

## Regressions

A benchmark regression above 10 % on a tracked endpoint blocks the merge until it is explained in the PR.
