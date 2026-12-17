"""Plan geometry. Angles are XTrackCAD's: degrees clockwise from north (+y)."""
from __future__ import annotations

import math
from bisect import bisect_left
from dataclasses import dataclass
from functools import cached_property

Point = tuple[float, float]


def heading(angle: float) -> Point:
    a = math.radians(angle)
    return math.sin(a), math.cos(a)


def norm(angle: float) -> float:
    return angle % 360.0


def turn(a: float, b: float) -> float:
    """Signed difference a - b, in -180..180."""
    return (a - b + 180.0) % 360.0 - 180.0


def rotate(p: Point, angle: float) -> Point:
    a = math.radians(angle)
    c, s = math.cos(a), math.sin(a)
    return p[0] * c + p[1] * s, -p[0] * s + p[1] * c


def transform(p: Point, origin: Point, angle: float) -> Point:
    x, y = rotate(p, angle)
    return x + origin[0], y + origin[1]


def dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def polar(center: Point, radius: float, angle: float) -> Point:
    s, c = heading(angle)
    return center[0] + radius * s, center[1] + radius * c


def bearing(a: Point, b: Point) -> float:
    return norm(math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])))


@dataclass(frozen=True)
class Line:
    a: Point
    b: Point
    radius = None

    @property
    def length(self):
        return dist(self.a, self.b)

    def at(self, s: float) -> Point:
        t = s / self.length if self.length else 0.0
        return self.a[0] + t * (self.b[0] - self.a[0]), self.a[1] + t * (self.b[1] - self.a[1])

    def reversed(self):
        return Line(self.b, self.a)

    def moved(self, origin, angle):
        return Line(transform(self.a, origin, angle), transform(self.b, origin, angle))

    def points(self, step=0.0):
        n = max(1, math.ceil(self.length / step)) if step else 1
        return [self.at(self.length * i / n) for i in range(n + 1)]


@dataclass(frozen=True)
class Arc:
    center: Point
    radius: float
    start: float        # compass angle from the center to the first point
    sweep: float        # degrees; positive is clockwise

    @property
    def a(self):
        return polar(self.center, self.radius, self.start)

    @property
    def b(self):
        return polar(self.center, self.radius, self.start + self.sweep)

    @property
    def length(self):
        return math.radians(abs(self.sweep)) * self.radius

    def at(self, s: float) -> Point:
        t = s / self.length if self.length else 0.0
        return polar(self.center, self.radius, self.start + self.sweep * t)

    def reversed(self):
        return Arc(self.center, self.radius, self.start + self.sweep, -self.sweep)

    def moved(self, origin, angle):
        return Arc(transform(self.center, origin, angle), self.radius, self.start + angle,
                   self.sweep)

    def points(self, step=0.0):
        # By default keep the chord within 0.002 in of the arc.
        step = step or math.sqrt(8 * self.radius * 0.002)
        n = max(1, math.ceil(self.length / step))
        return [self.at(self.length * i / n) for i in range(n + 1)]


STRAIGHT = 10_000.0     # inches; a bend gentler than this counts as straight


@dataclass(frozen=True)
class Bezier:
    """A cubic curve: XTrackCAD's Bezier tracks, the pieces of a Cornu easement, and, since
    y = x^3 / 6RL is a cubic too, its plain easements."""
    p0: Point
    p1: Point
    p2: Point
    p3: Point

    @classmethod
    def cubic_spiral(cls, rl: float, x0: float, x1: float) -> "Bezier":
        """y = x^3 / 6RL from x0 to x1, where the curve bends at radius RL / x."""
        third = (x1 - x0) / 3
        y = [x ** 3 / (6 * rl) for x in (x0, x1)]
        rise = [x ** 2 / (2 * rl) * third for x in (x0, x1)]
        return cls((x0, y[0]), (x0 + third, y[0] + rise[0]), (x1 - third, y[1] - rise[1]),
                   (x1, y[1]))

    @property
    def a(self):
        return self.p0

    @property
    def b(self):
        return self.p3

    def point(self, t: float) -> Point:
        u = 1 - t
        k = u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t
        return tuple(sum(w * p[i] for w, p in zip(k, (self.p0, self.p1, self.p2, self.p3)))
                     for i in (0, 1))

    def _bend(self, t: float) -> float:
        """Curvature, 1 / radius."""
        u, q = 1 - t, (self.p0, self.p1, self.p2, self.p3)
        d = [(q[i + 1][0] - q[i][0], q[i + 1][1] - q[i][1]) for i in range(3)]
        vx, vy = (3 * (u * u * d[0][i] + 2 * u * t * d[1][i] + t * t * d[2][i]) for i in (0, 1))
        ax, ay = (6 * (u * (d[1][i] - d[0][i]) + t * (d[2][i] - d[1][i])) for i in (0, 1))
        speed = math.hypot(vx, vy)
        return abs(vx * ay - vy * ax) / speed ** 3 if speed > 1e-6 else 0.0

    @cached_property
    def _table(self) -> tuple[list[float], list[Point]]:
        """Points evenly spaced in t, and the distance along the curve to each."""
        n = 256
        pts = [self.point(i / n) for i in range(n + 1)]
        far = [0.0]
        for p, q in zip(pts, pts[1:]):
            far.append(far[-1] + dist(p, q))
        return far, pts

    @property
    def length(self):
        return self._table[0][-1]

    @cached_property
    def _tightest(self) -> tuple[float, float]:
        """(curvature, t) where it bends most."""
        n = 256
        k, i = max((self._bend(i / n), i) for i in range(n + 1))
        lo, hi = max(0, i - 1) / n, min(n, i + 1) / n
        for _ in range(40):
            a, b = lo + (hi - lo) / 3, hi - (hi - lo) / 3
            if self._bend(a) < self._bend(b):
                lo = a
            else:
                hi = b
        return max((k, i / n), (self._bend(lo), lo), (self._bend(hi), hi))

    @property
    def radius(self) -> float | None:
        """The tightest radius, or None for a curve that is all but straight."""
        k = self._tightest[0]
        return 1 / k if k > 1 / STRAIGHT else None

    @property
    def tightest_at(self) -> Point:
        return self.point(self._tightest[1])

    def at(self, s: float) -> Point:
        far, pts = self._table
        i = min(max(bisect_left(far, s), 1), len(far) - 1)
        gap = far[i] - far[i - 1]
        f = min(1.0, max(0.0, (s - far[i - 1]) / gap)) if gap else 0.0
        p, q = pts[i - 1], pts[i]
        return p[0] + f * (q[0] - p[0]), p[1] + f * (q[1] - p[1])

    def reversed(self):
        return Bezier(self.p3, self.p2, self.p1, self.p0)

    def moved(self, origin, angle):
        return Bezier(*(transform(p, origin, angle) for p in (self.p0, self.p1, self.p2, self.p3)))

    def points(self, step=0.0):
        step = step or math.sqrt(8 * (self.radius or STRAIGHT) * 0.002)
        n = max(1, math.ceil(self.length / step))
        return [self.at(self.length * i / n) for i in range(n + 1)]

    def beside(self, offset: float) -> list[Point]:
        """Points along a line this far to the right of the curve."""
        pts = self.points()
        out = []
        for i, p in enumerate(pts):
            a, b = pts[max(0, i - 1)], pts[min(len(pts) - 1, i + 1)]
            d = dist(a, b) or 1.0
            out.append((p[0] + (b[1] - a[1]) / d * offset, p[1] - (b[0] - a[0]) / d * offset))
        return out


def crossing(p1: Point, p2: Point, q1: Point, q2: Point) -> tuple[float, float] | None:
    """Where two line segments cross, as fractions along each; None if they don't."""
    rx, ry, sx, sy = p2[0] - p1[0], p2[1] - p1[1], q2[0] - q1[0], q2[1] - q1[1]
    d = rx * sy - ry * sx
    if abs(d) < 1e-12:
        return None
    t = ((q1[0] - p1[0]) * sy - (q1[1] - p1[1]) * sx) / d
    u = ((q1[0] - p1[0]) * ry - (q1[1] - p1[1]) * rx) / d
    return (t, u) if 0 <= t <= 1 and 0 <= u <= 1 else None


def point_to_segment(p: Point, a: Point, b: Point) -> float:
    vx, vy = b[0] - a[0], b[1] - a[1]
    d = vx * vx + vy * vy
    t = max(0.0, min(1.0, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / d)) if d else 0.0
    return math.hypot(p[0] - a[0] - t * vx, p[1] - a[1] - t * vy)
