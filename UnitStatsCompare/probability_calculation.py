"""Probability distributions for the OpenBK2 game rules used by the comparison."""

import math
import struct
from typing import NamedTuple

import numpy as np


IDENTITY = (0.0, 1.0, 0)


def modified(value, modifier):
    add, mult, zeros = modifier
    return 0.0 if zeros else (value + add) * mult


def float32(value):
    return struct.unpack("f", struct.pack("f", value))[0]


def modified_piercing(roll, modifier):
    """The engine evaluates SParameterModifier::Get in binary32 before converting to int."""
    add, mult, zeros = modifier
    if zeros:
        return 0
    base = float32(float32(max(0, roll)) + float32(add))
    return int(float32(base * float32(mult)))


def crack_probability(base, random, strength_min, strength_max):
    """HitProtection.cpp draws both rolls independently and awards equal rolls to the shell."""
    # XDB stores these values as floats. A fixed roll equal after conversion
    # must pass even if the authored decimal strings have different precision.
    base, random, strength_min, strength_max = map(float32, (base, random, strength_min, strength_max))
    width = max(0.0, random)
    lo, hi = float32(base - width), float32(base + width)
    strength_max = max(strength_min, strength_max)
    if lo >= strength_max:
        return 1.0
    if hi < strength_min:
        return 0.0
    if hi == lo:
        return (lo - strength_min) / (strength_max - strength_min)
    if strength_min == strength_max:
        return (hi - strength_min) / (hi - lo)
    # In the overlapping interval the successful fraction grows linearly.
    left, right = max(lo, strength_min), min(hi, strength_max)
    overlap = (right - left) * ((left - strength_min) + (right - strength_min)) / (2 * (strength_max - strength_min))
    return (max(0.0, hi - strength_max) + overlap) / (hi - lo)


def armor_probability(value, minimum, maximum):
    """Fraction of the inclusive integer armor range at or below value."""
    maximum = max(minimum, maximum)
    return max(0, min(math.floor(value), maximum) - minimum + 1) / (maximum - minimum + 1)


def piercing_probability(armor_min, armor_max, piercing, variation, modifier=IDENTITY):
    """Integer shell and armor rolls, including the probability mass of negative rolls clamped to zero."""
    armor_min = int(armor_min)
    armor_max = max(armor_min, int(armor_max))
    variation = int(variation)
    if variation < 0:
        raise ValueError("PiercingRandom must be nonnegative")
    lo, hi = int(piercing) - variation, int(piercing) + variation
    add, mult, zeros = modifier
    total = hi - lo + 1
    if zeros or mult == 0:
        return armor_probability(0, armor_min, armor_max)
    if lo == hi:
        return armor_probability(modified_piercing(lo, modifier), armor_min, armor_max)

    # Unit slope gives an arithmetic series on the overlap, even for very wide integer ranges.
    if mult == 1 and int(add) == add and max(abs(lo), abs(hi), abs(add), abs(max(0, hi) + add)) <= 2**24:
        total_armor = armor_max - armor_min + 1
        count = max(0, min(hi, 0) - lo + 1) * max(0, min(int(add), armor_max) - armor_min + 1)
        first, last = max(1, lo) + int(add), hi + int(add)
        middle_lo, middle_hi = max(first, armor_min), min(last, armor_max - 1)
        if middle_hi >= middle_lo:
            count += (middle_hi - middle_lo + 1) * (middle_lo + middle_hi - 2 * armor_min + 2) // 2
        count += max(0, last - max(first, armor_max) + 1) * total_armor
        return count / (total * total_armor)

    # For a modified roll, aggregate whole stretches of equal outcomes by binary search when
    # the armor range is narrower. int() matches the explosion's truncation after modifiers.
    def shell_value(roll):
        return modified_piercing(roll, modifier)

    if armor_max - armor_min + 1 < total:
        successes = 0
        for armor in range(armor_min, armor_max + 1):
            left, right = lo, hi + 1
            while left < right:
                mid = (left + right) // 2
                if (shell_value(mid) < armor) == (mult > 0):
                    left = mid + 1
                else:
                    right = mid
            successes += hi + 1 - left if mult > 0 else left - lo
        return successes / (total * (armor_max - armor_min + 1))
    successes = sum(max(0, min(shell_value(p), armor_max) - armor_min + 1) for p in range(lo, hi + 1))
    return successes / (total * (armor_max - armor_min + 1))


class DamageBand(NamedTuple):
    """A point mass or uniform interval, with its unconditional probability."""

    weight: float
    low: float
    high: float

    def at_least(self, hp):
        if self.low >= hp:
            return self.weight
        if self.high <= hp:
            return 0.0
        return self.weight * (self.high - hp) / (self.high - self.low)


def damage_rolls(power, variation, weapon_modifier):
    """SShell::GetRandomDamage clamps *after* drawing, then the shooter modifies the result."""
    if variation < 0:
        raise ValueError("DamageRandom must be nonnegative")
    lo, hi = power - variation, power + variation
    if hi <= 0 or hi == lo:
        fixed = modified(max(0.0, hi), weapon_modifier)
        return [DamageBand(1.0, fixed, fixed)]
    zero_mass = max(0.0, -lo / (hi - lo))
    a, b = sorted(modified(value, weapon_modifier) for value in (max(0.0, lo), hi))
    rolls = [DamageBand(1 - zero_mass, a, b)]
    if zero_mass:
        value = modified(0, weapon_modifier)
        rolls.append(DamageBand(zero_mass, value, value))
    return rolls


def applied_damage(rolls, probability, coefficient, durability):
    # ProcessAreaDamage scales the shell first. CAIUnit::TakeDamage applies durability last.
    result = []
    for weight, lo, hi in rolls:
        a, b = sorted(modified(value * coefficient, durability) for value in (lo, hi))
        result.append(DamageBand(probability * weight, a, b))
    return result


def _damage_grid(bands, hp, size):
    """Project the distribution onto HP bins, preserving each interval's mean until the lethal cutoff."""
    grid = np.zeros(size + 1)
    grid[0] = max(0.0, 1.0 - math.fsum(b.weight for b in bands))
    for weight, low, high in bands:
        lo, hi = size * low / hp, size * high / hp
        if lo >= size:
            grid[size] += weight
        elif lo == hi:
            index = int(lo)
            fraction = lo - index
            grid[index] += weight * (1 - fraction)
            grid[index + 1] += weight * fraction
        else:
            grid[size] += weight * max(0.0, hi - size) / (hi - lo)
            indices = np.arange(int(lo), min(size, math.ceil(hi)))
            left, right = np.maximum(indices, lo), np.minimum(indices + 1, hi)
            mass = weight * (right - left) / (hi - lo)
            upper = (left + right) * 0.5 - indices
            grid[indices] += mass * (1 - upper)
            grid[indices + 1] += mass * upper
    return grid


def _expected_trials(distribution, success):
    # E[h] = (1 + sum(p[d] * E[h-d], 0 < d < h)) / (1 - p[0]).
    expected = np.zeros(len(distribution) + 1)
    for hp in range(1, len(expected)):
        expected[hp] = (1 + np.dot(distribution[1:hp], expected[hp - 1 : 0 : -1])) / success
    return float(expected[-1])


def shots_and_bursts(bands, hp, burst_size):
    """Use exact counts whenever all damaging sequences need the same number of hits."""
    bands = [b for b in bands if b.weight > 0]
    positive = [b for b in bands if b.high > 0]
    if not positive:
        return math.inf, math.inf
    if any(b.low < 0 for b in bands):
        # Damage that heals the target can increase remaining HP beyond its initial value.
        return math.nan, math.nan
    if hp <= 0:
        return 0.0, 0.0
    least = min(b.low for b in positive)
    most = max(b.high for b in positive)
    hits = math.ceil(hp / most)
    # A continuous roll has zero probability at its upper endpoint. For example,
    # two rolls in [49, 50] cannot kill a 100 HP target with positive probability.
    if hits * most == hp and not any(b.low == b.high == most for b in positive):
        hits += 1
    fixed_count = least > 0 and math.ceil(hp / least) == hits
    if fixed_count:
        chance = min(1.0, math.fsum(b.weight for b in positive))
        shots = hits / chance
        if burst_size == 1 or chance == 1:
            return shots, math.ceil(hits / burst_size) if chance == 1 else shots
        if hits <= 1024:
            grid = np.zeros(hits + 1)
            grid[0], grid[1] = 1 - chance, chance
        else:
            # The final partial burst has less than one burst's effect on the time estimate.
            return shots, shots / burst_size + (burst_size - 1) / (2 * burst_size)
    else:
        grid = _damage_grid(bands, hp, 256)
    success = float(grid[1:].sum())
    if success <= 0:
        return math.inf, math.inf
    shot_distribution = grid[:-1]
    shots = shots if fixed_count else _expected_trials(shot_distribution, success)
    if burst_size == 1:
        return shots, shots

    # A burst is a convolution of its shots. Truncate lethal bins and exponentiate by
    # squaring, then apply the same renewal equation to count inter-burst reloads.
    burst = np.array([1.0])
    power = shot_distribution
    count = burst_size
    while count:
        if count & 1:
            burst = np.convolve(burst, power)[: len(shot_distribution)]
        count //= 2
        if count:
            power = np.convolve(power, power)[: len(shot_distribution)]
    burst_success = -math.expm1(burst_size * math.log1p(-success)) if success < 1 else 1.0
    return shots, _expected_trials(burst, burst_success)
