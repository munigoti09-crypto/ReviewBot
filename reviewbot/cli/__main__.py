"""Allow running `python -m reviewbot.cli`."""

import sys

from reviewbot.cli.commands import main

if __name__ == "__main__":
    sys.exit(main())
