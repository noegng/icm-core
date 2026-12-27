---
description: "Error responses of the public HTTP API."
tags: ["api", "errors", "error response", "status code", "validation", "http"]
weak: ["http"]
---
# API error responses

## Error body

Every error returns a JSON body `{"error": {"code": "...", "message": "...", "trace_id": "..."}}`. The `trace_id` is mandatory so support can find the request in the logs.

## Status codes

Use 422 for a request that is well-formed but fails validation, and 400 only for malformed JSON. Never return 200 with an error inside the body.
