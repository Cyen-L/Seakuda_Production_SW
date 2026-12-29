"""Flash the LCD's bootloader with the stm32cubeprog package.

A SCRIPTING step names this file in its Command column, with the bin and optionally
the start address:

    "STM32Prog,DTG_custom_bootloader_V4.bin"
    "STM32Prog,DTG_custom_bootloader_V4.bin,0x08000000"

A relative bin name is taken against the station's own folder - the one holding
scripts\\ - so the same line works from source and from the release build. Exit 0 is
PASS; any other exit code is FAIL, and what the script printed becomes the step's
response on the Run page.

This one needs the python package in the station's environment:

    env\\Scripts\\python -m pip install stm32cubeprog

script\\STM32Prog_subprocess.py does the same job through ST's own CLI and needs
nothing installed - use whichever answers on the bench.
"""
import sys
from pathlib import Path

DEFAULT_ADDRESS = 0x08000000
DEFAULT_PORT = "SWD"
DEFAULT_FREQ = 4000


def _resolve(path_text):
    """A relative bin is beside the station, not in whatever the cwd happens to be."""
    path = Path(path_text).expanduser()
    if path.is_absolute():
        return path
    return Path(__file__).resolve().parent.parent / path


def main(argv):
    """Flash a bin at the given (or default) address through stm32cubeprog; returns the exit code."""
    if not argv:
        print("usage: STM32Prog,<bin>[,<address>]")
        return 2

    bin_path = _resolve(argv[0])
    if not bin_path.is_file():
        print(f"bin not found: {bin_path}")
        return 2

    try:
        address = int(argv[1], 0) if len(argv) > 1 else DEFAULT_ADDRESS
    except ValueError:
        print(f"address is not a number: '{argv[1]}'")
        return 2

    try:
        from stm32cubeprog import CubeProgCLI
    except ImportError:
        print("the stm32cubeprog package is not installed in this environment "
              "(env\\Scripts\\python -m pip install stm32cubeprog)")
        return 2

    print(f"flashing {bin_path} at 0x{address:08X} over {DEFAULT_PORT} "
          f"@ {DEFAULT_FREQ}kHz")
    prog = CubeProgCLI()
    prog.flash_firmware(
        str(bin_path),
        address=address,     # start of the bootloader's flash
        verify=True,
        reset=True,
        port=DEFAULT_PORT,
        freq=DEFAULT_FREQ,
    )
    print("flash and verify finished")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
