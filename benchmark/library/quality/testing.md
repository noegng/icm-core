---
description: "Unit and integration test conventions."
tags: ["tests", "unit test", "integration test", "coverage", "pytest"]
---
# Testing conventions

## Files

Unit test files end in `_spec.py` and live next to the code they test. Tests that touch the network or disk are marked `@pytest.mark.slow_io`.

## Coverage

Changed lines need at least 85 % coverage; the CI comment shows the figure.
