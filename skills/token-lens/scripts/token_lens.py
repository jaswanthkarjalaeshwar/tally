#!/usr/bin/env python3
"""TokenLens command line entry point.

Run with: python3 -I <skill-dir>/scripts/token_lens.py <command> [options]
Standard library only; Python 3.10 or newer.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

if sys.version_info < (3, 10):
    sys.stderr.write("token-lens requires Python 3.10 or newer\n")
    sys.exit(3)

from token_lens_lib.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
