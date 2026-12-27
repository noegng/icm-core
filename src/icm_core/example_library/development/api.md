---
description: "Design and evolve HTTP APIs without breaking clients."
tags: [api, http, endpoint, versioning, pagination, rest]
weak: [http]
---
# HTTP APIs

## Versioning

Never change the meaning of an existing field. Add a new field, deprecate the old one and keep both for two releases.

## Pagination

Use cursor pagination for lists that can grow. Return `next_cursor` and stop when it is empty.
