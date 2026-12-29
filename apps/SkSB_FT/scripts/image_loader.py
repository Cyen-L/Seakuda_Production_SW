"""Flash the DTG board's LittleFS image into external flash with ST's CLI.

A SCRIPTING step names this file in its Command column. The image and the loader
are set below in DEFAULT_IMAGE and DEFAULT_LOADER, so the step needs nothing in
the table:

    "image_loader"                          DEFAULT_IMAGE + DEFAULT_LOADER
    "image_loader,img_lfs.bin"              a different image
    "image_loader,,other.stldr"             only the loader overridden

The image is written through the external loader at 0x90000000, verified (-v),
then the board is hardware-reset so the application runs. Internal flash - the
application and the 64-byte SN block at 0x0801E000 - is not touched.

A relative name is looked for in scripts\\ first, then beside the station (the
folder holding scripts\\), so the image can sit with the script or with the exe
and the same line works from source and from the release build. Exit 0 is PASS;
any other exit code is FAIL, and the CLI's whole output becomes the step's
response.

Board-level settings are fixed here, as on the bench tool: SWD at 1800 kHz,
mode=UR, and a hardware reset after programming. A .hex carries its own
addresses; a .bin is loaded at 0x90000000.

Requirements: STM32CubeProgrammer installed; no python package is needed.
"""
import os
import re
import subprocess
import sys
import time
from pathlib import Path

EXT_BASE = 0x90000000
SWD_FREQ_KHZ = "1800"
# ---- settings: the files this station flashes, both beside this script
DEFAULT_IMAGE = "img_lfs.hex"
DEFAULT_LOADER = "BY25Q128_DTG.stldr"
MIN_VOLTAGE = 2.9

# A LittleFS image takes seconds; a CLI that has not finished in ten minutes is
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


def _warn_low_voltage(text):
    """Print a warning when the CLI reported a target voltage below MIN_VOLTAGE."""
    for match in VOLTAGE_RE.finditer(text):
        volts = float(match.group(1))
        if volts < MIN_VOLTAGE:
            print(f"WARNING: target voltage {volts:.2f} V < {MIN_VOLTAGE} V - "
                  "check VDD/TVCC wiring")
            return


def main(argv):
    """Flash the image through the external loader at 0x90000000 and verify; returns the exit code."""
    image = _resolve((argv[0].strip() if argv else "") or DEFAULT_IMAGE)
    if not image.is_file():
        print(f"image not found: {image}")
        return 2
    suffix = image.suffix.lower()
    if suffix not in (".hex", ".bin"):
        print(f"image must be .hex or .bin: {image}")
        return 2

    loader = _resolve((argv[1].strip() if len(argv) > 1 else "") or DEFAULT_LOADER)
    if not loader.is_file():
        print(f"external loader not found: {loader}")
        return 2

    cli = find_cli()
    if not cli:
        print("STM32_Programmer_CLI not found; install STM32CubeProgrammer")
        return 2

    command = [cli,
               "-c", "port=SWD", f"freq={SWD_FREQ_KHZ}", "mode=UR", "reset=HWrst",
               "-el", str(loader),
               "-d", str(image)]
    if suffix == ".bin":
        command.append(f"0x{EXT_BASE:08X}")
    command += ["-v", "-hardRst"]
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
    # failures - no probe, unknown loader - on stderr, and the operator needs either.
    text = (completed.stdout or "") + (completed.stderr or "")
    for line in text.splitlines():
        print(line)
    _warn_low_voltage(text)

    ok = completed.returncode == 0 and not ERROR_RE.search(text)
    if ok:
        print(f"image programmed and verified in {time.time() - started:.1f}s")
        return 0
    print(f"STM32_Programmer_CLI failed (exit {completed.returncode})")
    return completed.returncode or 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
