"""Plan geometry. Angles are XTrackCAD's: degrees clockwise from north (+y)."""
from __future__ import annotations

import math
from dataclasses import dataclass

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
