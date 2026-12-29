"""Check power conversion efficiency against a minimum threshold.

Usage:
    python check_efficiency.py <input_power> <output_power> <min_efficiency>

Example:
    python check_efficiency.py 100 85 80
    -> "Efficiency = 85.00 / 100.00 * 100 = 85.00% (min 80%)"

Exit code 0 means PASS (efficiency >= min), 1 means FAIL, 2 means usage/input error.
"""

import sys


def main():
    """Compute efficiency from CLI arguments and return the process exit code (0 PASS, 1 FAIL, 2 usage)."""
    if len(sys.argv) != 4:
        print(f"Usage: {sys.argv[0]} <input_power> <output_power> <min_efficiency>", file=sys.stderr)
        return 2

    try:
        pin = float(sys.argv[1])
        pout = float(sys.argv[2])
        min_eff = float(sys.argv[3])
    except ValueError:
        print("Arguments must be numbers", file=sys.stderr)
        return 2

    if pin <= 0:
        print("Input power must be > 0", file=sys.stderr)
        return 2

    efficiency = pout / pin * 100
    print(f"Efficiency = {pout:.2f} / {pin:.2f} * 100 = {efficiency:.2f}% (min {min_eff}%)")

    if efficiency >= min_eff:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
