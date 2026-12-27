#!/usr/bin/env python3
"""Run the ICM Core test suite. Standard library only; no network.

Exit 0 only when tests were found and all passed. Optional suites that need
extras (E5) run when the extra is usable and are reported either way.
"""

import sys
import unittest
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE / "src"))
sys.path.insert(0, str(CORE / "tests"))


def main():
    from icm_core import backends

    suite = unittest.defaultTestLoader.discover(str(CORE / "tests"), pattern="test_*.py", top_level_dir=str(CORE / "tests"))
    optional = []
    if backends.e5_available():
        suite.addTests(unittest.defaultTestLoader.discover(str(CORE / "tests"), pattern="optional_e5_*.py",
                                                           top_level_dir=str(CORE / "tests")))
        optional.append("E5 suite run")
    else:
        optional.append("E5 suite not applicable (extra or model absent)")
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    print(f"Python {sys.version.split()[0]} · " + " · ".join(optional))
    if result.testsRun == 0 or not result.wasSuccessful() or result.skipped:
        print("Core tests KO")
        return 1
    print(f"Core tests OK ({result.testsRun})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
