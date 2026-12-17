"""Vertical easements: where the grade changes, the track bends over a length, not at a joint.

Heights are set at joints, so in the file the grade changes at one joint. As on a surveyor's
profile, that joint is the middle of the vertical curve. The curve is marked by a line drawn
along the track on the layer "Vertical easement", which XTrackCAD shows and saves.
"""
from __future__ import annotations

from dataclasses import dataclass

from .benchwork import draw_line, drawn_lines, to_line
from .geometry import Line, Point, dist
from .layout import Layout, Route, Track

LAYER = "Vertical easement"
COLOR = 0xC71585
NEAR = 0.1              # how closely a mark must follow the track, inches


@dataclass
class Change:
    """A joint where the grade changes."""
    ends: tuple[tuple[int, int], tuple[int, int]]       # (track, endpoint from 0), both sides
    at: Point
    change: float                                       # percent


def _slope(z, r: Route) -> float:
    return 100 * (z[r.track.id, r.b] - z[r.track.id, r.a]) / r.length if r.length else 0.0


def _from(t: Track, i: int) -> list[Route]:
    """Routes that leave by going into t at endpoint i."""
    if t.turntable:             # level, even where no exit is opposite this one
        return [Route(t, i, i, [Line(t.ends[i].pos, t.turntable[0])])]
    return [r for j in range(len(t.ends)) if j != i and (r := t.route(i, j))]


def changes(layout: Layout, z, tolerance: float, skip=()) -> list[Change]:
    """Joints where the grade changes by more than tolerance, leaving out roles in skip."""
    out = []
    for t in layout.tracks.values():
        for i, e in enumerate(t.ends):
            m = layout.mate(t, i)
            if not m or (m[0].id, m[1]) < (t.id, i):
                continue
            worst = 0.0
            for a in _from(t, i):
                for b in _from(*m):
                    sloped = [x for x, r in ((t, a), (m[0], b)) if abs(_slope(z, r)) > 0.05]
                    if any(layout.role(x) in skip for x in sloped):
                        continue                # already a fault: that track must be level
                    worst = max(worst, abs(_slope(z, a) + _slope(z, b)))
            if worst > tolerance:
                out.append(Change(((t.id, i), (m[0].id, m[1])), e.pos, worst))
    return out


def room(layout: Layout, change: Change, side: int, need: float, level, others):
    """(free track on one side of a change, what ends it). Stops once there is enough."""
    tid, i = change.ends[side]
    t, d = layout.tracks[tid], 0.0
    while d < need:
        if t.turntable or len(t.ends) > 2:
            return d, f"the {'turntable' if t.turntable else 'turnout'}, track {t.id}"
        role = layout.role(t)
        if role in level:
            return d, f"the {role}, track {t.id}, which must stay level"
        r = t.route(i, 1 - i) if len(t.ends) == 2 else None
        if not r:
            break
        d += r.length
        if (t.id, 1 - i) in others:             # that change needs its own half as well
            return d - need, "the easement of the next change of grade"
        m = layout.mate(t, 1 - i)
        if not m:
            break
        t, i = m
    return need, ""


def _along(layout: Layout, change: Change, side: int, length: float) -> list[Point]:
    """Points every inch or so along the track from a change, for a length."""
    tid, i = change.ends[side]
    t, left, out = layout.tracks[tid], length, [change.at]
    while left > 1e-6:
        r = t.route(i, 1 - i) if len(t.ends) == 2 else None
        if not r:
            break
        pts = r.points(0.5)
        for a, b in zip(pts, pts[1:]):
            d = dist(a, b)
            if d >= left:
                f = left / d
                out.append((a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])))
                return out
            out.append(b)
            left -= d
        m = layout.mate(t, 1 - i)
        if not m:
            break
        t, i = m
    return out


def joints(found: list[Change]) -> set[tuple[int, int]]:
    return {e for c in found for e in c.ends}


def mark(layout: Layout, rules: dict, length: float) -> list[dict]:
    """Mark an easement at every change of grade that has room for it. Replaces old marks."""
    layout._editable()
    layers = {i for i, n in layout.layers.items() if n == LAYER}
    layout.doc.records = [r for r in layout.doc.records
                          if r.kind != "DRAW" or int(r.head[2]) not in layers]
    level = rules["level_roles"]
    found = changes(layout, layout.elevations(), rules["grade_change_tolerance"], level)
    others, out = joints(found), []
    for c in found:
        half = length / 2
        ends = [room(layout, c, s, half, level, others) for s in (0, 1)]
        tight = next((why for d, why in ends if d < half - 1e-3), None)
        if not tight:
            line = [*reversed(_along(layout, c, 0, half)), *_along(layout, c, 1, half)[1:]]
            draw_line(layout, LAYER, COLOR, line)
        out.append({"at": [round(v, 2) for v in c.at], "grade_change": round(c.change, 2),
                    "length": 0 if tight else length, **({"no_room": tight} if tight else {})})
    return out


def marked(layout: Layout, change: Change) -> float:
    """Length of the easement marked at a change: twice its shorter side, or 0."""
    best = 0.0
    for layer, name in layout.layers.items():
        if name != LAYER:
            continue
        for line in drawn_lines(layout, layer):
            at = min(range(len(line)), key=lambda i: dist(line[i], change.at))
            if dist(line[at], change.at) > NEAR:
                continue
            sides = [sum(map(dist, part, part[1:])) for part in (line[:at + 1], line[at:])]
            half = min(sides)
            # It has to lie on this track, not on one that crosses here.
            track = [*reversed(_along(layout, change, 0, half)),
                     *_along(layout, change, 1, half)[1:]]
            if half and all(to_line(p, track) < NEAR for p in (line[0], line[-1])):
                best = max(best, 2 * half)
    return best
