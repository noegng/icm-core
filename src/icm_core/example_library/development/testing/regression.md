---
description: "Fix a regression with a failing test first."
tags: [regression, bug, failing test, reproduce, fix]
---
# Fix a regression

## Reproduce first

Write the smallest test that fails for the reported reason before touching the code. Check the failure message, not only the exit code.

## Lesson: pin the clock (2026-03-14)

A date-dependent test passed locally and failed in CI after midnight UTC. Inject the clock instead of reading the system time.
