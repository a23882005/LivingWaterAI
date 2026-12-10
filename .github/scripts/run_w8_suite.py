"""Run one required W8 unittest discovery pattern from the repository root."""
import sys
import unittest
from pathlib import Path


if __name__ == "__main__":
    pattern, = sys.argv[1:]
    tests = Path("系統工程/Family/W8/tests")
    if not any(tests.glob(pattern)):
        sys.exit(f"Required W8 suite missing: {tests}/{pattern}")
    sys.path.insert(0, str(Path.cwd()))
    suite = unittest.defaultTestLoader.discover(str(tests), pattern=pattern)
    if not suite.countTestCases():
        sys.exit(f"No tests collected for required W8 suite: {pattern}")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun else 1)
