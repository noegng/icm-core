---
description: "Conventions for service-to-service APIs inside the cluster."
tags: ["internal api", "grpc", "service to service", "internal service"]
---
# Internal service APIs

## Transport

Internal services talk gRPC with deadlines set by the caller. Internal list calls may return up to 1000 items per page.

## Latency

The p95 latency budget for internal calls is 800 ms. Internal APIs may change with a two-week notice in the #platform channel.
