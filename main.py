"""Top-level entry point for ReviewBot CLI."""

import sys

from reviewbot.cli.commands import main

if __name__ == "__main__":
    sys.exit(main())
