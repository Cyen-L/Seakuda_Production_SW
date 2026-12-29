"""Flash the DTG board's main application into internal flash with ST's CLI.

A SCRIPTING step names this file in its Command column. The build to flash is set
below in DEFAULT_APP, so a station that always ships one build needs nothing in
the table:

    "fw_loader"                DEFAULT_APP beside this script
    "fw_loader,other.bin"      a particular build instead

The file is checked before anything is written: it must be a .bin no larger than
the 128 KB the STM32H7B0 has, its first word (the initial stack pointer) must be
in SRAM, and its reset vector must point inside the image. It is then written at
0x08000000, verified (-v), and the board is hardware-reset; only the sectors the
file covers are erased. The external flash image and the serial number block are
not touched - image_loader.py does the first, and nothing here writes an SN.

A relative name is looked for in scripts\\ first, then beside the station (the
folder holding scripts\\), so the same line works from source and from the
release build. Exit 0 is PASS; any other exit code is FAIL, and the CLI's whole
output becomes the step's response.

Board-level settings are fixed here, as on the bench tool: SWD at 1800 kHz,
mode=UR, and a hardware reset after programming.

Requirements: STM32CubeProgrammer installed; no python package is needed.
"""
import os
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

# ---- settings: the build this station flashes, and where it goes
DEFAULT_APP = "DTG_App_v_01_15 1.bin"
APP_ADDR = 0x08000000
APP_MAX = 128 * 1024          # STM32H7B0VB internal flash
SRAM_MIN = 0x20000000
SRAM_MAX = 0x24100000
SWD_FREQ_KHZ = "1800"
MIN_VOLTAGE = 2.9

# A 128 KB image takes seconds; a CLI that has not finished in ten minutes is
# talking to a probe that is not answering, and the run should say so instead of
# waiting on the runner thread where nothing can interrupt it.
TIMEOUT_SEC = 600

# 0x08000000 is CREATE_NO_WINDOW: a SCRIPTING step must not flash a console.
CREATE_NO_WINDOW = 0x08000000

CLI_CANDIDATES = [
    r"C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe",
    r"C:\Program Files (x86)\STMicroelectronics\STM32Cube\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe",
    r"C:\ST\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe",
    os.path.expanduser(r"~\STMicroelectronics\STM32Cube\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe"),
    "/opt/st/stm32cubeprogrammer/bin/STM32_Programmer_CLI",
    os.path.expanduser("~/STMicroelectronics/STM32Cube/STM32CubeProgrammer/bin/STM32_Programmer_CLI"),
]

# The CLI sometimes prints an error and still exits 0, so the text is checked too.
ERROR_RE = re.compile(r"^\s*(\d\d:\d\d:\d\d\s*:\s*)?Error", re.M | re.I)
VOLTAGE_RE = re.compile(r"Voltage\s*:\s*([\d.]+)\s*V")


def find_cli():
    """The STM32_Programmer_CLI path installed on this PC, or '' when there is none."""
    for path in CLI_CANDIDATES:
        if os.path.isfile(path):
            return path
    return ""


def _resolve(path_text):
    """A relative name is beside this script, then beside the station holding scripts\\."""
    path = Path(path_text).expanduser()
    if path.is_absolute():
        return path
    here = Path(__file__).resolve().parent
    for base in (here, here.parent):
        candidate = base / path
        if candidate.is_file():
            return candidate
    return here / path


def check_app(path):
    """What is wrong with this image, or None when it can run from 0x08000000."""
    if path.suffix.lower() != ".bin":
        return f"app must be a .bin file (loaded at 0x08000000): {path}"
    size = path.stat().st_size
    if size < 8 or size > APP_MAX:
        return f"app size {size} bytes is invalid (max {APP_MAX}): {path}"
    try:
        with open(path, "rb") as handle:
            initial_sp, reset_vector = struct.unpack("<II", handle.read(8))
    except OSError as exc:
        return f"app could not be read: {exc}"
    if not (SRAM_MIN <= initial_sp <= SRAM_MAX):
        return (f"app stack pointer 0x{initial_sp:08X} is not in SRAM "
                f"(0x{SRAM_MIN:08X}..0x{SRAM_MAX:08X}): {path}")
    if not (APP_ADDR <= (reset_vector & ~1) < APP_ADDR + size):
        return (f"app reset vector 0x{reset_vector:08X} is not inside "
                f"0x{APP_ADDR:08X}..0x{APP_ADDR + size:08X}: {path}")
    return None


def _warn_low_voltage(text):
    """Print a warning when the CLI reported a target voltage below MIN_VOLTAGE."""
    for match in VOLTAGE_RE.finditer(text):
        volts = float(match.group(1))
        if volts < MIN_VOLTAGE:
            print(f"WARNING: target voltage {volts:.2f} V < {MIN_VOLTAGE} V - "
                  "check VDD/TVCC wiring")
            return


def main(argv):
    """Check the image, flash it at 0x08000000 and verify; returns the step's exit code."""
    app = _resolve(argv[0].strip() if argv and argv[0].strip() else DEFAULT_APP)
    if not app.is_file():
        print(f"app not found: {app}")
        return 2

    problem = check_app(app)
    if problem:
        print(problem)
        return 2

    cli = find_cli()
    if not cli:
        print("STM32_Programmer_CLI not found; install STM32CubeProgrammer")
        return 2

    command = [cli,
               "-c", "port=SWD", f"freq={SWD_FREQ_KHZ}", "mode=UR", "reset=HWrst",
               "-d", str(app), f"0x{APP_ADDR:08X}",
               "-v", "-hardRst"]
    print("running: " + " ".join(f'"{part}"' if " " in part else part
                                 for part in command))

    started = time.time()
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=TIMEOUT_SEC,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        print(f"STM32_Programmer_CLI did not finish within {TIMEOUT_SEC}s")
        return 2
    except OSError as exc:
        print(f"cannot run STM32_Programmer_CLI: {exc}")
        return 2

    # Both streams go to the response: the CLI reports progress on stdout and its
    # failures - no probe, protected sectors - on stderr, and the operator needs either.
    text = (completed.stdout or "") + (completed.stderr or "")
    for line in text.splitlines():
        print(line)
    _warn_low_voltage(text)

    ok = completed.returncode == 0 and not ERROR_RE.search(text)
    if ok:
        print(f"app programmed and verified in {time.time() - started:.1f}s")
        return 0
    print(f"STM32_Programmer_CLI failed (exit {completed.returncode})")
    return completed.returncode or 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
