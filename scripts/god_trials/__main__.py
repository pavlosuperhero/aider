"""Module entrypoint for ``python3 -m scripts.god_trials``."""

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
