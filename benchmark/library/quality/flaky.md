---
description: "Handle tests that fail intermittently."
tags: ["flaky", "intermittent", "unstable test", "quarantine"]
---
# Flaky tests

## Quarantine

Label a flaky test `quarantine:flaky`; the quarantine expires automatically after 14 days and the test fails the build again. Never add retries to hide it.
