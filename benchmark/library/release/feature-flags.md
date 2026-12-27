---
description: "Name, roll out and remove feature flags."
tags: ["feature flag", "flag", "toggle", "rollout"]
weak: ["rollout"]
---
# Feature flags

## Naming

Flags are named `ff_<team>_<feature>` in snake case, for example `ff_billing_new_invoice`.

## Removal

Remove a flag and its dead code within 30 days after it reaches 100 %.
