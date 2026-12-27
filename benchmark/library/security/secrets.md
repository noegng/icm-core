---
description: "Store, rotate and revoke secrets."
tags: ["secret", "credential", "token", "api key", "password", "vault"]
---
# Secrets

## Storage

Secrets live in Vaultkeeper under `kv/<team>/<service>`; never in environment files committed to git.

## Leaks and rotation

If a secret leaks, revoke it first, then issue a new one, then clean the git history. Rotate every secret at least every 90 days.
