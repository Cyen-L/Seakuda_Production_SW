"""Battery test limits, shipped with the software instead of stored in the database.

One entry per battery model: how many cells it has, and the voltage / resistance
window a cell has to fall in. BS judges a battery against these; PC only needs the
cell count (its vision pattern is built for a fixed number of cells).

They live here, not in a table, because they are *how the station tests* rather than
*what the line produced*: a limit change is a release, and a release is a revision.
Every result row names its revision, so the limits behind an old row stay answerable
even though no database row describes them - `revision.settings_text` snapshots this
file at release time (db/docs/revision_policy.md).

The database still owns the catalogue: which model ids exist, what they are called and
what is built from what (model / bom_line / model_battery). This file only says what to
do with a battery once the catalogue says it exists, so the two have to be checked
against each other - see problems().
"""

import hashlib
import json
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent / "data" / "battery_spec.json"

# The columns a spec carries, in the order the database table used to list them. Kept
# as a list so a missing key is a hard error rather than a silent 0.0 limit.
FIELDS = (
    "cell_count",
    "voltage_upper_limit",
    "voltage_lower_limit",
    "resistance_upper_limit",
    "resistance_lower_limit",
    "holding_duration",
    "voltage_range_threshold",
    "resistance_range_threshold",
)

# Fields that must be whole numbers; the rest are floats.
INT_FIELDS = ("cell_count",)

# Parsed specs, kept after the first successful load so the file is read once per process.
_cache = None


class BatterySpecProblem(Exception):
    """A battery model with no usable spec, or a spec that contradicts the catalogue."""


def _load():
    """Read and validate the file once; every later call is a dict lookup."""
    global _cache
    if _cache is not None:
        return _cache
    try:
        raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except OSError as exc:
        raise BatterySpecProblem(f"cannot read {DATA_FILE.name}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise BatterySpecProblem(f"{DATA_FILE.name} is not valid JSON: {exc}") from exc

    batteries = raw.get("batteries")
    if not isinstance(batteries, dict) or not batteries:
        raise BatterySpecProblem(f"{DATA_FILE.name} has no 'batteries' entries")

    specs = {}
    for model_id, values in batteries.items():
        if not isinstance(values, dict):
            raise BatterySpecProblem(f"{model_id}: spec is not an object")
        missing = [name for name in FIELDS if name not in values]
        if missing:
            raise BatterySpecProblem(f"{model_id}: missing {', '.join(missing)}")
        spec = {}
        for name in FIELDS:
            try:
                spec[name] = int(values[name]) if name in INT_FIELDS else float(values[name])
            except (TypeError, ValueError):
                raise BatterySpecProblem(
                    f"{model_id}.{name}: {values[name]!r} is not a number") from None
        if spec["cell_count"] <= 0:
            raise BatterySpecProblem(f"{model_id}: cell_count must be positive")
        if spec["voltage_upper_limit"] <= spec["voltage_lower_limit"]:
            raise BatterySpecProblem(f"{model_id}: voltage limits are inverted")
        if spec["resistance_upper_limit"] <= spec["resistance_lower_limit"]:
            raise BatterySpecProblem(f"{model_id}: resistance limits are inverted")
        specs[str(model_id)] = spec

    _cache = specs
    return _cache


def all_specs():
    """{model_id: spec} for every battery model this build can test."""
    return dict(_load())


def spec_for(model_id):
    """The spec for one battery model, or None when this build does not know it."""
    return _load().get(str(model_id or "").strip())


def require(model_id):
    """The spec for one battery model; raises when it is missing."""
    spec = spec_for(model_id)
    if spec is None:
        raise BatterySpecProblem(
            f"battery model {model_id!r} has no spec in {DATA_FILE.name} - this station "
            f"cannot test it until a build that carries one is released")
    return spec


def source_sha256():
    """sha256 of the file as shipped, for the revision fingerprint."""
    return hashlib.sha256(DATA_FILE.read_bytes()).hexdigest()


def problems(known_battery_models):
    """Disagreements between this file and the catalogue, as operator-readable lines.

    known_battery_models: the model ids the database says are kind='battery'. Both
    directions matter - a battery the line has and this build cannot test is a stopped
    station at the moment someone scans it, which is far too late to find out.
    """
    specs = _load()
    known = {str(m) for m in known_battery_models}
    out = [f"battery model {model_id} exists in the database but has no spec in "
           f"{DATA_FILE.name}" for model_id in sorted(known - set(specs))]
    out += [f"{DATA_FILE.name} has a spec for {model_id}, which is not a battery model "
            f"in the database" for model_id in sorted(set(specs) - known)]
    return out
