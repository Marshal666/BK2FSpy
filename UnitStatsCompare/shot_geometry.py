"""Ground-shot geometry for a stationary BK2 unit, with the aim at its origin.

Randomize.h draws one of 65536 bearings, then a uniform radial distance. We
enumerate that finite bearing distribution and solve each radial interval by
intersection. The radial roll is treated as continuous (ignoring RNG/float
rounding). All coordinates, splash radii and dispersion use engine world units.
Terrain, projectile travel, height and other units are outside this model.
"""

from functools import lru_cache
import math

import numpy as np


_BEARINGS = 65536
_POINT_RADIUS = math.sqrt(0.001)  # SRect::IsPointInside for a degenerate box.


@lru_cache(maxsize=1)
def _game_directions():
    # Misc/Geom.cpp interpolates along a diamond, then normalizes. Equally
    # spaced trigonometric angles would change the distribution.
    t = np.arange(_BEARINGS // 4) / (_BEARINGS // 4)
    length = np.hypot(1 - t, t)
    a, b = (1 - t) / length, t / length
    return np.concatenate((-b, -a, b, a)), np.concatenate((a, -b, -a, b))


def bearing_code(degrees):
    """Convert the displayed geometric angle to the game's diamond-based facing."""
    quadrant, remainder = divmod(degrees % 360, 90)
    angle = math.radians(remainder)
    x, y = math.cos(angle), math.sin(angle)
    # GetDirectionByVector stores y/(x+y) within each quadrant. Round to binary32
    # before truncation, including the exact half-sector at 45 degrees.
    return int(np.float32(16384 * (quadrant + y / (x + y)))) % _BEARINGS


def dispersion_ratio(trajectory, distance, range_min, range_max, at_min=None, at_max=1.0):
    """Longitudinal stretch from CBasicGun::GetDispRatio, with AIConsts defaults."""
    if at_min is None:
        at_min = {
            "TRAJECTORY_HOWITZER": 2.0,
            "TRAJECTORY_BOMB": 3.0,
            "TRAJECTORY_CANNON": 4.0,
            "TRAJECTORY_ROCKET": 4.0,
        }.get(trajectory, 1.0)
    if range_max == range_min:
        return at_max
    return at_min + (distance - range_min) / (range_max - range_min) * (at_max - at_min)


def _axis_interval(delta, low, high, strict):
    # Clip t * delta to the slab. A parallel ray may lie on a face for its
    # whole length, which matters even for a continuous radial roll.
    parallel = delta == 0.0
    divisor = np.where(parallel, 1.0, delta)
    a, b = low / divisor, high / divisor
    contains_origin = low < 0 < high if strict else low <= 0 <= high
    enter = np.where(parallel, 0.0 if contains_origin else math.inf, np.minimum(a, b))
    leave = np.where(parallel, 1.0 if contains_origin else -math.inf, np.maximum(a, b))
    return enter, leave


def _overlap(first, second):
    return np.maximum(first[0], second[0]), np.minimum(first[1], second[1])


def _mass(interval):
    return float(np.maximum(0.0, interval[1] - interval[0]).mean())


class ShotGeometry:
    """Project the engine's shot rays into the target's local right/forward axes.

    half_size and center are the XML (x, y) pairs. Bearing is the defender's
    facing in 16-bit direction units relative to the line of fire. A bearing
    of zero puts its length along that line. Dispersion is the radius after
    range scaling. All probabilities returned are per fired projectile.
    """

    def __init__(self, half_size, center, bearing, dispersion, ratio=1.0):
        self.width, self.length = map(float, half_size)
        self.cx, self.cy = map(float, center)
        if not all(map(math.isfinite, (self.width, self.length, self.cx, self.cy, dispersion, ratio))):
            raise ValueError("Geometry inputs must be finite")
        if min(self.width, self.length, dispersion) < 0:
            raise ValueError("Footprint dimensions and dispersion must be nonnegative")
        if dispersion == 0.0:
            # One stationary ray has the full probability of the aimpoint.
            self.dx = self.dy = np.zeros(1)
        else:
            engine_x, engine_y = _game_directions()
            fx, fy = engine_x[int(bearing) % _BEARINGS], engine_y[int(bearing) % _BEARINGS]
            # The engine places its direction.x along the shot and stretches
            # only this component. Zero selects the unstretched circle.
            across = -engine_y * dispersion
            along = engine_x * dispersion * (ratio or 1.0)
            self.dx = across * fy - along * fx
            self.dy = across * fx + along * fy
        self.speed = np.hypot(self.dx, self.dy)
        self.full = self._direct_interval(1.0)
        self._full_mass = _mass(self.full)
        self._area_scale = None
        self._pieces = None

    def _box(self, width, length, strict=False):
        across = _axis_interval(self.dx, self.cx - width, self.cx + width, strict)
        along = _axis_interval(self.dy, self.cy - length, self.cy + length, strict)
        return _overlap(_overlap(across, along), (0.0, 1.0))

    def _circle(self, x, y, radius, strict=False):
        if self.speed.size == 1:
            distance = math.hypot(x, y)
            inside = distance < radius if strict else distance <= radius
            return np.array([0.0]), np.array([float(inside)])
        # Projection onto the ray gives the chord midpoint and half-length.
        midpoint = (x * self.dx + y * self.dy) / self.speed
        perpendicular = (x * self.dy - y * self.dx) / self.speed
        discriminant = radius * radius - perpendicular * perpendicular
        half_chord = np.sqrt(np.maximum(0.0, discriminant))
        enter = np.maximum(0.0, (midpoint - half_chord) / self.speed)
        leave = np.minimum(1.0, (midpoint + half_chord) / self.speed)
        return np.where(discriminant >= 0.0, enter, math.inf), leave

    def _direct_interval(self, scale):
        if min(self.width, self.length) * scale == 0.0:
            return self._circle(self.cx, self.cy, _POINT_RADIUS, strict=True)
        return self._box(self.width * scale, self.length * scale, strict=True)

    def direct(self, scale=1.0):
        """P(inside the visual footprint AND inside the selected combat box)."""
        if scale < 0 or not math.isfinite(scale):
            raise ValueError("AABB scale must be finite and nonnegative")
        if scale == 1.0:
            return self._full_mass
        return _mass(_overlap(self.full, self._direct_interval(scale)))

    def _distance_pieces(self, scale):
        """Split rays exactly where the nearest box face or corner changes."""
        width, length = self.width * scale, self.length * scale
        left, right = self.cx - width, self.cx + width
        back, front = self.cy - length, self.cy + length
        ends = [np.zeros_like(self.dx), np.ones_like(self.dx), *self.full]
        for delta, boundary in ((self.dx, left), (self.dx, right), (self.dy, back), (self.dy, front)):
            ends.append(np.divide(boundary, delta, out=np.zeros_like(delta), where=delta != 0.0))
        ends = np.sort(np.clip(ends, 0.0, 1.0), axis=0)

        pieces = []
        for lo, hi in zip(ends, ends[1:]):
            # Within each interval the same axes contribute to GetDistanceToPoint2.
            mid = (lo + hi) / 2
            keep = (hi > lo) & ((mid <= self.full[0]) | (mid >= self.full[1]))
            if not np.any(keep):
                continue
            x, y = self.dx[keep] * mid[keep], self.dy[keep] * mid[keep]
            ax = np.where((x < left) | (x > right), self.dx[keep], 0.0)
            ay = np.where((y < back) | (y > front), self.dy[keep], 0.0)
            bx = np.where(x < left, left, np.where(x > right, right, 0.0))
            by = np.where(y < back, back, np.where(y > front, front, 0.0))
            # Distance along the interval is |t*(ax, ay) - (bx, by)|.
            # Store its closest approach so new splash radii need only solve
            # a chord, including the constant-distance case on a parallel face.
            speed = np.hypot(ax, ay)
            inverse = np.divide(1.0, speed, out=np.zeros_like(speed), where=speed != 0.0)
            closest = (ax * bx + ay * by) * inverse**2
            normal2 = np.where(speed == 0.0, bx * bx + by * by, ((ax * by - ay * bx) * inverse) ** 2)
            pieces.append((lo[keep], hi[keep], closest, normal2, inverse, self.speed[keep]))
        return tuple(np.concatenate(column) for column in zip(*pieces))

    def _outside_full(self, interval):
        return max(0.0, _mass(interval) - _mass(_overlap(interval, self.full)))

    def fallback(self, radius):
        """P(outside the visual box and within the infantry's Area2 center disk)."""
        if radius < 0 or not math.isfinite(radius):
            raise ValueError("Radius must be finite and nonnegative")
        if self._full_mass == 1:
            return 0.0
        return self._outside_full(self._circle(0.0, 0.0, radius))

    def _within_distance(self, radius, scale, center_limit=None):
        if min(radius, scale) < 0 or not all(map(math.isfinite, (radius, scale))):
            raise ValueError("Radius and AABB scale must be finite and nonnegative")
        if center_limit is not None and (center_limit < 0 or not math.isfinite(center_limit)):
            raise ValueError("Center limit must be finite and nonnegative")
        if self._full_mass == 1:
            return None
        # Reuse the same distance distribution across a resistance-falloff curve.
        if self._area_scale != scale:
            self._pieces = self._distance_pieces(scale)
            self._area_scale = scale
        if not self._pieces:
            return None
        lo, hi, closest, normal2, inverse, ray_speed = self._pieces
        gap = radius * radius - normal2
        half_chord = np.where(inverse == 0.0, 1.0, np.sqrt(np.maximum(0.0, gap)) * inverse)
        enter = np.maximum(lo, closest - half_chord)
        leave = np.minimum(hi, closest + half_chord)
        if center_limit is not None:
            limit = np.divide(center_limit, ray_speed, out=np.ones_like(ray_speed), where=ray_speed != 0.0)
            leave = np.minimum(leave, limit)
        return enter, np.where(gap >= 0.0, np.maximum(0.0, leave - enter), 0.0)

    def splash(self, radius, scale=1.0, center_limit=None):
        """P(outside visual box and accepted by SRect::IsIntersectCircle).

        center_limit optionally intersects the result with a disk around the
        aimpoint. This gives the overlap with the legacy standing-infantry
        fallback, which can run after a failed area-damage gate.
        """
        intervals = self._within_distance(radius, scale, center_limit)
        if scale == 0 and 0 < min(self.width, self.length) < _POINT_RADIUS and radius < _POINT_RADIUS:
            # IsIntersectCircle first calls IsPointInside. Its point tolerance
            # can protrude past an unusually thin visual box even at radius zero.
            point = self._circle(self.cx, self.cy, _POINT_RADIUS, strict=True)
            if center_limit is not None:
                point = _overlap(point, self._circle(0.0, 0.0, center_limit))
            return self._outside_full(point)
        return float(intervals[1].sum()) / len(self.dx) if intervals is not None else 0.0

    def splash_moments(self, radius, scale=1.0, first=True):
        """Unconditional probability, first and second distance moments inside a splash radius.

        Differencing cumulative moments at two radii gives the exact mean
        quadratic falloff over that annulus. A degenerate hit accepted beyond
        the nominal radius by splash() uses the clamped outer coefficient.
        For a curve without a linear term, first=False skips the square-root
        moment and returns zero in its place.
        """
        intervals = self._within_distance(radius, scale)
        if intervals is None:
            return 0.0, 0.0, 0.0
        enter, weights = intervals
        keep = weights > 0
        if not np.any(keep):
            return 0.0, 0.0, 0.0
        weights = weights[keep]
        closest, normal2, inverse = (column[keep] for column in self._pieces[2:5])
        moving = inverse != 0
        # u is signed length from the closest approach to this face or corner;
        # the squared distance at any point in the segment is normal2 + u*u.
        u0 = np.divide(enter[keep] - closest, inverse, out=np.zeros_like(inverse), where=moving)
        u1 = u0 + np.divide(weights, inverse, out=np.zeros_like(inverse), where=moving)
        count = len(self.dx)
        second = np.dot(weights, normal2 + (u0 * u0 + u0 * u1 + u1 * u1) / 3) / count
        mean = 0.0
        if first:
            normal = np.sqrt(normal2)
            divisor = np.where(normal > 0, normal, 1.0)
            # Closed form for the area under sqrt(u*u + normal2) on a chord.
            change = (
                u1 * np.hypot(u1, normal)
                - u0 * np.hypot(u0, normal)
                + normal2 * (np.arcsinh(u1 / divisor) - np.arcsinh(u0 / divisor))
            )
            mean = np.where(moving, inverse * change / 2, weights * normal).sum() / count
        return float(weights.sum()) / count, float(mean), float(second)
