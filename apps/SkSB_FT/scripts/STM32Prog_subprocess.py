"""Flash the LCD's bootloader with STM32CubeProgrammer's own command line.

Same arguments and the same contract as scripts\\STM32Prog.py:

    "STM32Prog_subprocess,DTG_custom_bootloader_V4.bin"
    "STM32Prog_subprocess,DTG_custom_bootloader_V4.bin,0x08000000"

It needs no python package, only the STM32CubeProgrammer install, and it runs the
CLI as a child process so a wedged probe cannot hold the run for ever. Exit 0 is
PASS; any other exit code is FAIL, with the CLI's own output as the response.

The bin is resolved against the station's own folder, the one holding scripts\\.
"""
import subprocess
import sys
from pathlib import Path

CLI_PATH = Path(r"C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeProgrammer"
                r"\bin\STM32_Programmer_CLI.exe")
DEFAULT_ADDRESS = 0x08000000
DEFAULT_PORT = "SWD"

# A flash of this size takes seconds; a CLI that has not finished in three minutes is
# talking to a probe that is not answering, and the run should say so instead of
# waiting on the runner thread where nothing can interrupt it.
TIMEOUT_SEC = 180


def _resolve(path_text):
    """A relative bin is beside the station, not in whatever the cwd happens to be."""
    path = Path(path_text).expanduser()
    if path.is_absolute():
        return path
    return Path(__file__).resolve().parent.parent / path


def main(argv):
    """Flash a bin at the given (or default) address with ST's CLI; returns the exit code."""
    if not argv:
        print("usage: STM32Prog_subprocess,<bin>[,<address>]")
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

    if not CLI_PATH.is_file():
        print(f"STM32_Programmer_CLI not found: {CLI_PATH}")
        return 2

    command = [str(CLI_PATH),
               "-c", f"port={DEFAULT_PORT}",
               "-w", str(bin_path), f"0x{address:08X}",
               "-v", "-hardRst"]
    print(f"running: {' '.join(command)}")

    try:
        completed = subprocess.run(command, capture_output=True, text=True,
                                   timeout=TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        print(f"STM32_Programmer_CLI did not finish within {TIMEOUT_SEC}s")
        return 2

    # Both streams go to the response: the CLI reports progress on stdout and its
    # failures - no probe, wrong address - on stderr, and the operator needs either.
    for line in (completed.stdout or "").strip().splitlines():
        print(line)
    for line in (completed.stderr or "").strip().splitlines():
        print(line)

    if completed.returncode != 0:
        print(f"STM32_Programmer_CLI failed (exit {completed.returncode})")
    return completed.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
