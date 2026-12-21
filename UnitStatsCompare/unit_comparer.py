"""Compare one selected OpenBK2 shell against one stationary unit on level ground."""

import math

from probability_calculation import (
    IDENTITY,
    applied_damage,
    armor_probability,
    crack_probability,
    damage_rolls,
    float32,
    modified,
    modified_piercing,
    piercing_probability,
    shots_and_bursts,
)
from shot_geometry import ShotGeometry, bearing_code, dispersion_ratio


WORLD_UNITS_PER_METER = 32
ARMOR_SIDES = ("Front", "Left", "Back", "Right", "Top", "Bottom")
TRAJECTORIES = (
    "LINE",
    "HOWITZER",
    "BOMB",
    "CANNON",
    "ROCKET",
    "GRENADE",
    "TORPEDO",
    "AA_ROCKET",
    "FLAME_THROWER",
    "ATGM_LINE",
    "ATGM_TOP_ATTACK",
    "SAM",
)


def _fraction(value):
    return min(1.0, max(0.0, value))


def trajectory_name(value):
    value = str(value).upper()
    if value.isdigit() and int(value) < len(TRAJECTORIES):
        return TRAJECTORIES[int(value)]
    return value.removeprefix("TRAJECTORY_")


def firing_range(attacker, shell_stats, rules, defender=None):
    """Open-ground firing envelope in the same meters displayed by the editor."""
    minimum = shell_stats.get("RangeMin", 0.0)
    maximum = shell_stats.get("RangeMax", 0.0)
    line = trajectory_name(shell_stats.get("trajectory", "LINE")) in ("LINE", "ATGM_LINE", "ATGM_TOP_ATTACK", "SAM")
    airborne = any(u and str(u.stats.get("DBtype", "")).startswith("DB_RPG_TYPE_AVIA_") for u in (attacker, defender))
    if line and not airborne:
        maximum = min(maximum, rules.get("CommonMaxFireRangeToShootByLine", 1536) / WORLD_UNITS_PER_METER)
    return minimum, maximum


def _armor_side(side, angle, trajectory, burst):
    if str(side).upper() != "AUTO":
        if isinstance(side, int) and 0 <= side < len(ARMOR_SIDES):
            return side
        return ARMOR_SIDES.index(str(side).capitalize())
    if trajectory == "SAM":
        return 5
    if trajectory == "ATGM_TOP_ATTACK" or (burst and trajectory not in ("LINE", "ATGM_LINE")):
        return 4
    # SRect::GetSide assigns exact 45-degree boundaries to the preceding side.
    angle = bearing_code(angle)
    return ((angle + 8191) // 16384) % 4


def is_chemical_piercing(piercing_type):
    return piercing_type == 1 or str(piercing_type).strip().lower() in ("chemical", "1")


def uses_chemical_armor(defender, side, piercing_type):
    """Whether this resolved impact side has an active anti-chemical armor override."""
    if not is_chemical_piercing(piercing_type) or defender.stats.get("Infantry", False):
        return False
    if isinstance(side, str):
        side = ARMOR_SIDES.index(side.capitalize())
    return 0 <= side < len(getattr(defender, "anti_chemical_armors", ()))


def _armor_range(defender, side, piercing_type="Kinetic"):
    if defender.stats.get("Infantry", False):
        return 0, 0
    # GetArmorForSide falls back per side when a mechanical unit has a partial override.
    armors = defender.anti_chemical_armors if uses_chemical_armor(defender, side, piercing_type) else defender.armors
    if side >= len(armors):
        raise ValueError(f"Missing {ARMOR_SIDES[side].lower()} armor on defender")
    # SMechUnitRPGStats::SArmor converts both profiles from binary32 to integer.
    return tuple(int(float32(value)) for value in armors[side])


def _crack(shell, target, attack_name, defense_name, attack_default, defense_default):
    return crack_probability(
        shell.get(attack_name + "Base", attack_default[0]),
        shell.get(attack_name + "Random", attack_default[1]),
        target.get(defense_name + "Min", defense_default[0]),
        target.get(defense_name + "Max", defense_default[1]),
    )


def _quadratic_roots(a, b, c):
    if a == 0:
        return [-c / b] if b else []
    d = b * b - 4 * a * c
    if d < 0:
        return []
    return [(-b - math.sqrt(d)) / (2 * a), (-b + math.sqrt(d)) / (2 * a)]


def _falloff_bands(geometry, scales, radius, profile, rolls, durability, hp, point_impact):
    """Each annulus carries its actual probability and conditional mean damage coefficient."""
    a, b, c = (float(profile.get(key, default)) for key, default in (("a", -1), ("b", 0), ("c", 1)))

    def coefficient(x):
        return _fraction((a * x + b) * x + c)

    # Split at vertices, clamps and one-shot thresholds as well as regular distance bands.
    # This preserves the sharp lethal boundary of a fixed-damage shell.
    cuts = {i / 24 for i in range(25)}
    if a and 0 < -b / (2 * a) < 1:
        cuts.add(-b / (2 * a))
    thresholds = {0, 1}
    add, mult, zeros = durability
    if mult and not zeros:
        for _, lo, hi in rolls:
            for value in (lo, hi):
                if value:
                    thresholds.add((hp / mult - add) / value)
    for threshold in thresholds:
        if 0 <= threshold <= 1:
            cuts.update(x for x in _quadratic_roots(a, b, c - threshold) if 0 < x < 1)

    for scale, weight in scales.items():
        total = geometry.splash(radius, scale)
        if total == 0:
            continue
        if point_impact or radius == 0:
            dx = max(0.0, abs(geometry.cx) - geometry.width * scale)
            dy = max(0.0, abs(geometry.cy) - geometry.length * scale)
            value = coefficient(_fraction(math.hypot(dx, dy) / radius) if radius else 1.0)
            yield weight * total, value, value, value
            continue
        if not a and not b:
            value = coefficient(0)
            yield weight * total, value, value, value
            continue
        previous, first, second = geometry.splash_moments(0, scale, first=b != 0)
        if previous:
            value = coefficient(0)
            yield weight * previous, value, value, value
        left = 0.0
        for right in sorted(cuts - {0}):
            current, m1, m2 = geometry.splash_moments(radius * right, scale, first=b != 0)
            if current > previous:
                lo, hi = sorted((coefficient(left), coefficient(right)))
                mass = current - previous
                # The clamp has no transition inside this annulus. Its first two distance
                # moments give the conditional mean of the authored polynomial directly.
                mean = a * (m2 - second) / radius**2 + b * (m1 - first) / radius
                mean = min(hi, max(lo, c + mean / mass))
                yield weight * mass, mean, lo, hi
            left = right
            if current > previous:
                previous, first, second = current, m1, m2
            if current >= total:
                break
        if previous < total:
            # A collapsed SRect accepts its small point tolerance even beyond the
            # authored radius. The engine clamps those accepted distances to x=1.
            value = coefficient(1)
            yield weight * (total - previous), value, value, value


def compare(
    attacker, weapon_index, defender, attack_range, angle_degrees, armor_side, attacker_bonuses, defender_bonuses, rules
):
    """Per-projectile chances and damage, followed by stationary single-weapon firing estimates."""
    if not 0 <= weapon_index < len(attacker.weapons):
        raise ValueError("Select an attacker weapon and shell")
    shell = attacker.weapons[weapon_index].stats
    if str(shell.get("DamageType", "")).upper() in ("DAMAGE_FOG", "2"):
        return {"Smoke shell HP damage": 0.0, "One-shot per projectile (%)": 0.0}
    target = defender.stats
    hp = target.get("MaxHP", 100.0)
    if hp <= 0 or not math.isfinite(hp):
        raise ValueError("Defender MaxHP must be positive and finite")
    if not math.isfinite(attack_range) or not math.isfinite(angle_degrees):
        raise ValueError("Range and bearing must be finite")
    trajectory = trajectory_name(shell.get("trajectory", "LINE"))
    burst = shell.get("Area2", 0) != 0 or trajectory in ("ROCKET", "BOMB", "TORPEDO", "FLAME_THROWER")
    side = _armor_side(armor_side, angle_degrees, trajectory, burst)
    infantry = bool(target.get("Infantry", False))
    tank = str(target.get("DBtype", "")).startswith(("DB_RPG_TYPE_ARM_", "DB_RPG_TYPE_SPG_"))
    targeting_track = rules.get("TrackTargeting", False)
    armor_min, armor_max = _armor_range(defender, side, shell.get("piercingType", "Kinetic"))
    piercing = shell.get("Piercing", 0)
    variation = shell.get("PiercingRandom", 100)
    piercing_mod = attacker_bonuses.get("WeaponPiercing", IDENTITY)
    penetration = piercing_probability(armor_min, armor_max, piercing, variation, piercing_mod)
    aabb_crack = _crack(shell, target, "AABBCrack", "AABBStrength", (0, 0), (1, 1))
    cover_crack = _crack(shell, target, "CoverCrack", "CoverStrength", (0, 0), (1, 1))
    resist_crack = _crack(shell, target, "AreaCracking", "AreaDmgResistance", (0.5, 0.5), (0, 1))
    cover = _fraction(modified(1.0, defender_bonuses.get("Cover", IDENTITY)))
    cover_pass = cover_crack + (1 - cover_crack) * cover
    rolls = damage_rolls(
        shell.get("DamagePower", 50),
        int(shell.get("DamageRandom", 100)),
        attacker_bonuses.get("WeaponDamage", IDENTITY),
    )
    durability = defender_bonuses.get("Durability", IDENTITY)
    tank_coeff = rules.get("TrackDamageCoeff", 0.5) if tank and targeting_track else 1.0
    direct_rolls = applied_damage(rolls, 1, tank_coeff, durability)
    min_pierce, max_pierce = sorted(
        modified_piercing(p, piercing_mod) for p in (piercing - variation, piercing + variation)
    )
    result = {
        f"{ARMOR_SIDES[side]} armor minimum": float(armor_min),
        f"{ARMOR_SIDES[side]} armor maximum": float(max(armor_min, armor_max)),
        "Piercing minimum": float(min_pierce),
        "Piercing maximum": float(max_pierce),
        "Penetration given combat-box hit (%)": penetration * 100,
        "AABB crack (%)": aabb_crack * 100,
        "Cover crack (%)": cover_crack * 100,
        "Pass cover given hit (%)": cover_pass * 100,
        "Area resistance crack (%)": resist_crack * 100,
        "Direct damage minimum": min(b.low for b in direct_rolls),
        "Direct damage maximum": max(b.high for b in direct_rolls),
        "One-shot given direct damage (%)": math.fsum(b.at_least(hp) for b in direct_rolls) * 100,
    }
    # These use live guidance, a flight path or a chain of explosions. Their impact-gate
    # and damage rolls still have well-defined distributions for the selected facing.
    if trajectory not in ("LINE", "HOWITZER", "CANNON", "GRENADE", "AA_ROCKET", "ROCKET", "BOMB"):
        return result
    if trajectory == "BOMB" and rules.get("BombReleaseHeight") is None:
        return result
    range_min, range_max = shell.get("RangeMin", 0.0), shell.get("RangeMax", 0.0)
    _, max_distance = firing_range(attacker, shell, rules, defender)
    if range_max <= 0 or not range_min <= attack_range <= max_distance:
        raise ValueError(f"Range must be within this weapon's firing range ({range_min:g} to {max_distance:g} m)")
    dispersion = modified(
        shell.get("Dispersion", 0) * WORLD_UNITS_PER_METER, attacker_bonuses.get("WeaponDispersion", IDENTITY)
    )
    prop = "ArtilleryDispersionRatio" + {"HOWITZER": "Howitser", "AA_ROCKET": "AARocket"}.get(
        trajectory, trajectory.title()
    )
    # The engine binds the property named Max to the minimum-range end of the interpolation.
    ratio = dispersion_ratio(
        "TRAJECTORY_" + trajectory,
        attack_range,
        range_min,
        range_max,
        rules.get(prop + "Max"),
        rules.get(prop + "Min", 1.0),
    )
    if trajectory == "BOMB":
        # On level ground, the random lateral acceleration displaces the endpoint by
        # 0.5 * accel * flight_time^2. The nominal landing point is centered on the target.
        height = rules["BombReleaseHeight"]
        if not math.isfinite(height) or height < 0:
            raise ValueError("Bomb release height must be finite and nonnegative")
        dispersion *= height / range_max
        ratio = 1.0
    else:
        dispersion *= attack_range / range_max
    size = (target.get("AABBHalfSizeX", 0), target.get("AABBHalfSizeY", 0))
    center = (target.get("AABBCenterX", 0), target.get("AABBCenterY", 0))
    bearing = bearing_code(-angle_degrees)
    geometry = ShotGeometry(size, center, bearing, dispersion, ratio)
    scale = modified(target.get("SmallAABBCoeff", 0), defender_bonuses.get("SmallAABBCoeff", IDENTITY))
    if scale < 0:
        raise ValueError("The modified SmallAABBCoeff must be nonnegative")
    scales = {1.0: 1.0} if side == 5 or scale == 1 else {1.0: aabb_crack, scale: 1 - aabb_crack}
    scales = {s: p for s, p in scales.items() if p}
    full = geometry.direct()
    combat = full if rules.get("IgnoreAABBCoeff") else sum(p * geometry.direct(s) for s, p in scales.items())
    direct = full if targeting_track else combat * penetration * cover_pass
    bands = applied_damage(rolls, direct, tank_coeff, durability)
    area = 0.0
    falloff_kill_error = 0.0
    if burst and full < 1:
        radius = modified(shell.get("Area", 0) * WORLD_UNITS_PER_METER, attacker_bonuses.get("WeaponArea", IDENTITY))
        outer = modified(shell.get("Area2", 0) * WORLD_UNITS_PER_METER, attacker_bonuses.get("WeaponArea2", IDENTITY))
        if min(radius, outer) < 0:
            raise ValueError("Modified splash radii must be nonnegative")
        resistance_mode = str(rules.get("AreaDamageSystem", "Legacy")).lower() in ("resistancebased", "1")
        if resistance_mode:
            profile = rules.get("AreaDamageFalloff", {})
            if cover_pass * resist_crack:
                area_rolls = applied_damage(rolls, 1, tank_coeff, IDENTITY)
                cells = _falloff_bands(
                    geometry,
                    scales,
                    outer if infantry else radius,
                    profile,
                    area_rolls,
                    durability,
                    hp,
                    dispersion == 0,
                )
                for mass, coefficient, low, high in cells:
                    chance = mass * cover_pass * resist_crack
                    bands.extend(applied_damage(area_rolls, chance, coefficient, durability))
                    area += chance
                    if low != high:
                        # The first moment is exact. The endpoint tails enclose the one-shot chance
                        # when replacing a continuously varying coefficient by its conditional mean.
                        limits = [applied_damage(area_rolls, chance, k, durability) for k in (low, high)]
                        tails = [sum(b.at_least(hp) for b in values) for values in limits]
                        falloff_kill_error += abs(tails[0] - tails[1])
        else:
            # ProcessAreaDamage explicitly requests kinetic armor for every legacy splash roll.
            armor_gate = armor_probability(rules.get("ArmorForAreaDamage", 300), *_armor_range(defender, side))
            gate = cover_pass * armor_gate
            area = gate * sum(p * geometry.splash(radius, s) for s, p in scales.items())
            if infantry and not rules.get("InfantryProne"):
                # Standing free soldiers get the Area2 center fallback only when regular splash failed.
                overlap = gate * sum(p * geometry.splash(radius, s, outer) for s, p in scales.items())
                area += max(0.0, geometry.fallback(outer) - overlap)
            bands.extend(applied_damage(rolls, area, tank_coeff * rules.get("AreaDamageCoeff", 0.3), durability))

    kill = math.fsum(b.at_least(hp) for b in bands)
    mean = math.fsum(b.weight * (b.low + b.high) * 0.5 for b in bands)
    result.update(
        {
            "Dispersion radius (m)": dispersion / WORLD_UNITS_PER_METER,
            "Visual footprint hit (%)": full * 100,
            "Combat footprint hit (%)": combat * 100,
            "Reflected direct impact (%)": combat * (1 - penetration * cover_pass) * 100,
            "Direct damage roll per projectile (%)": direct * 100,
            "Splash damage roll per projectile (%)": area * 100,
            "No damage roll per projectile (%)": _fraction(1 - area - direct) * 100,
            "One-shot per projectile (%)": _fraction(kill) * 100,
            "Mean damage per projectile": mean,
        }
    )
    if falloff_kill_error:
        result["Falloff one-shot error bound (percentage points)"] = falloff_kill_error * 100
    if tank:
        track = 1.0 if targeting_track else _fraction(shell.get("BrokeTrackProbability", 0) * 0.01)
        result["Break track per projectile (%)"] = _fraction((direct + area - kill) * track) * 100
    burst_size = int(shell.get("AmmoPerBurst", 0))
    if not (tank and targeting_track) and burst_size > 0 and trajectory != "BOMB":
        shots, bursts = shots_and_bursts(bands, hp, burst_size)
        aim_ticks = int(shell.get("AimingTime", 0) * 1000)
        aim = modified(aim_ticks, attacker_bonuses.get("WeaponAimTime", IDENTITY)) / 1000
        relax = (
            modified(int(shell.get("RelaxTime", 0) * 1000), attacker_bonuses.get("WeaponRelaxTime", IDENTITY)) / 1000
        )
        if rules.get("AttackerEntrenched") and not rules.get("DisableEntrenchmentReloadSlowdown"):
            relax = max(aim, relax + aim_ticks / 1000)
        interval = int(60000 / max(0.0001, shell.get("FireRate", 0))) / 1000
        time = aim + (shots - bursts) * interval + (bursts - 1) * relax if math.isfinite(shots) else shots
        result["Estimated shots to kill"] = shots
        result["Estimated firing time to kill (s)"] = time
    return result
