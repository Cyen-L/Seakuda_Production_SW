"""Example script for the SCRIPTING action.

A SCRIPTING step runs this file in the station's own process, with the step table
naming it in the Command column:

    "example,arg1,arg2"        quoted, because its commas are CSV separators

The runner puts these names in the script's globals before it runs:

    args            the arguments from the Command column, as a list of strings
    metadata        the run's own dict (ProductSerial, WorkOrder, ...)
    device_manager  the connected adapters, for example
                    device_manager.get_adapter("PSU1")
    log("...")      one line on the Log page

Whatever the script prints becomes the step's response in ft_detail. Exit 0 (via
sys.exit(0)) means PASS; any other exit code means FAIL.

A one-line use of the globals looks like this, outside the function so this file
still reads as ordinary Python:

    log(f"unit: {metadata.get('ProductSerial')}")
"""

import sys


def main():
    """Print the arguments the step table passed; exit 0 so the step passes."""
    print(f"example ran with args: {sys.argv[1:]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
