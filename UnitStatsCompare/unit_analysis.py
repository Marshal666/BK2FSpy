"""Unit values for the selected conditions, independent of the current target."""

import math

from probability_calculation import IDENTITY, float32, modified
from unit_comparer import WORLD_UNITS_PER_METER


def _setup_time(seconds):
    # SUnitBaseRPGStats::ToAIUnits truncates the authored timer to milliseconds.
    ticks = float32(float32(seconds) * 1000)
    if not math.isfinite(ticks):
        return "Invalid time"
    return f"{int(ticks) / 1000:g} s"


def unit_metrics(unit, bonuses, rules):
    """Unobstructed forward movement, sight radius and nominal action timers."""
    stats = unit.stats
    sight = modified(stats["Sight"], bonuses.get("SightRange", IDENTITY))
    # Speed bonuses are applied to engine world units per millisecond, after conversion.
    speed_factor = WORLD_UNITS_PER_METER / 3600
    speed = modified(stats["Speed"] * speed_factor, bonuses.get("Speed", IDENTITY)) / speed_factor
    values = {
        "Sight radius": f"{sight:g} m",
        "Forward speed": f"{speed:g} km/h",
    }
    if not stats["Infantry"]:
        # SMechUnitRPGStats stores 16-bit direction steps per millisecond.
        turn_factor = 65536 / 360000
        turn_speed = modified(stats["RotateSpeed"] * turn_factor, bonuses.get("RotateSpeed", IDENTITY))
        values["Turn speed"] = f"{turn_speed / turn_factor:g} deg/s"

    # CBasePathUnit::AdjustSpeed uses the forward cap divided by the acceleration
    # time. Aircraft have their own flight model and bypass this ground path.
    if speed > 0 and not stats["DBtype"].startswith("DB_RPG_TYPE_AVIA_"):
        seconds = stats["AccelerationTime"]
        values["Acceleration"] = f"{speed / 3.6 / seconds:.4g} m/s²" if seconds > 0 else "Instant"
    if unit.has_rotating_turret:
        hold_ms = max(0, rules["RotateTurretHoldTime"])
        values["Turret order hold"] = f"{hold_ms / 1000:g} s"
    if "UninstallRotate" in stats:
        # Both deployment and packing use the same action timer. Only automatic
        # deployment after moving or turning has the additional idle delay.
        values["Move/turn setup"] = _setup_time(stats["UninstallRotate"])
        values["Towing setup"] = _setup_time(stats["UninstallTransport"])
        values["Auto-deploy wait"] = "None" if rules["CutSetupTimes"] else "1.5 to 2 s"
    return values
