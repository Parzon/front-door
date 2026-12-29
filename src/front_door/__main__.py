"""Command line entry point."""

import argparse
import sys
from collections.abc import Sequence

from front_door import __version__


def main(argv: Sequence[str] | None = None) -> int:
    """Parse the arguments, run the command, return the exit code."""
    parser = argparse.ArgumentParser(
        prog="front_door",
        description="The login in front of a private web app, so that it can stand on the public internet",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.parse_args(argv)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
