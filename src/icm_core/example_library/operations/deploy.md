---
description: "Ship a release and keep a way back."
tags: [deploy, release, rollback, migration, production]
weak: [release]
---
# Deploy

## Before shipping

Identify the previous stable revision and check that database migrations can be rolled back.

## After shipping

Replay one representative user journey on the public URL. A 200 status can come from a cache.
