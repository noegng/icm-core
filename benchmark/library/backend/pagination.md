---
description: "Paginate list endpoints of the public API."
tags: ["pagination", "list endpoint", "page", "cursor", "public api"]
---
# Public API pagination

## Tokens

Public list endpoints use opaque `page_token` cursors, never page numbers. The response carries `next_page_token`, empty on the last page.

## Page size

The maximum `page_size` on the public API is 200; the default is 50. Larger requests are clamped, not rejected.
