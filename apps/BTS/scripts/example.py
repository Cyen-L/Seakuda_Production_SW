"""Example script for the SCRIPTING action.

A SCRIPTING step runs this file as a subprocess:
    python example.py arg1 arg2

The script name in the Command column maps to the file name without the .py
extension (here "example"). Exit code 0 means PASS, anything else means FAIL.
"""

import sys


def main():
    """Print the received arguments and exit with status 0 (PASS)."""
    print(f"example script ran with args: {sys.argv[1:]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
