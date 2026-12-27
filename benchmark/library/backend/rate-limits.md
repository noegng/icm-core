---
description: "Rate limiting of public endpoints."
tags: ["rate limit", "throttling", "429", "quota"]
---
# Rate limits

## Responses

When a client exceeds its quota, answer 429 with a `Retry-After` header expressed in seconds. Default quota: 600 requests per minute per API key.
