---
description: "Change database schemas without downtime."
tags: ["migration", "database", "schema", "column", "postgres"]
---
# Database migrations

## Expand and contract

Split every breaking schema change into an expand migration and a contract migration, shipped in two separate deploys. Never drop or rename a column in the same deploy that stops using it.

## Locks

Create indexes with `CREATE INDEX CONCURRENTLY`. A migration must not hold a table lock for more than 2 seconds.
