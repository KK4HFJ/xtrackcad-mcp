"""Close a gap between two open endpoints with stock pieces only.

The search lays up to `reach` pieces out from each side, then looks for pairs of results
that a straight run of stock pieces joins within the snap tolerance.
"""
from __future__ import annotations

import bisect
import math
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from .geometry import Point, dist, heading, norm, rotate, transform, turn
from .layout import (ROLES, SNAP, SNAP_ANGLE, Endpoint, Layout, LayoutError, Part, Track,
                     role_key)

SPECIAL = ("terminal", "rerailer", "reverse", "reversing", "bumper", "buffer", "crossing", "feeder",
           "uncoupler", "adjustable", "conv.", "signal", "pit track")
LONGEST_RUN = 240.0         # inches of straight track in the middle
KEEP = 400                  # solutions kept, best first
BEND_COST = 5.0             # degrees of curve that count as much as one more piece
FIT = SNAP * 0.95           # leaves room for rounding when the pieces are laid


@dataclass(frozen=True)
class Move:
    """A part gone through from endpoint `leg` to endpoint `out` (counted from 1)."""
    part: Part
    leg: int
    out: int
    step: Point             # where it ends, having set off north from 0,0
    bend: float             # change of heading
    radius: float | None
    length: float

    def __hash__(self):
        return hash((self.part.title, self.leg, self.out))

    @property
    def straight(self):
        return len(self.part.ends) == 2 and self.radius is None


def moves(parts, turnouts=False) -> list[Move]:
    """Every way through the parts, leaving out repeats and special-purpose pieces."""
    out, seen = [], set()
    for p in parts:
        if p.doubt or any(w in p.description.lower() for w in SPECIAL):
            continue
        if len(p.ends) != 2 and not (turnouts and len(p.ends) == 3):
            continue
        t = Track.build(f'TURNOUT 1 0 0 0 0 X 2 0 0 0 0 "{p.description}"',
                        [Endpoint(e.pos, e.angle) for e in p.ends], p.body)
        for r in (*t.routes, *(r.reversed() for r in t.routes)):
            a, b = p.ends[r.a], p.ends[r.b]
            spin = norm(180 - a.angle)
            step = rotate((b.pos[0] - a.pos[0], b.pos[1] - a.pos[1]), spin)
            m = Move(p, r.a + 1, r.b + 1, step, turn(b.angle + spin, 0), r.min_radius, r.length)
            key = (round(step[0], 3), round(step[1], 3), round(m.bend, 2),
                   len(p.ends) if len(p.ends) > 2 else 2)
            if key not in seen:
                seen.add(key)
                out.append(m)
    return out


@lru_cache(maxsize=8)
def _runs(straights: tuple[Move, ...]) -> tuple[list[float], list[tuple[Move, ...]]]:
    """Every length that stock straights can add up to, with the fewest pieces for each."""
    best: dict[int, tuple[Move, ...]] = {0: ()}
    edge = {0: ()}
    while edge:
        nxt = {}
        for key, run in edge.items():
            for m in straights:
                k = key + round(m.length * 1000)
                if k <= LONGEST_RUN * 1000 and k not in best and k not in nxt:
                    nxt[k] = (*run, m)
        best.update(nxt)
        edge = nxt
    keys = sorted(best)
    return [sum(m.length for m in best[k]) for k in keys], [best[k] for k in keys]


def straight_run(parts, length: float) -> tuple[Move, ...] | None:
    """The fewest stock straights that add up to length, or None."""
    lengths, runs = _runs(tuple(m for m in moves(parts) if m.straight))
    lo, hi = bisect.bisect_left(lengths, length - FIT), bisect.bisect_right(lengths, length + FIT)
    return min((runs[i] for i in range(lo, hi)), key=len, default=None)


def cut_length(parts, gap: float) -> float:
    """What is left of a straight gap to cut a piece for, after whole 9 in (or so) straights."""
    usual = max((m.length for m in moves(parts) if m.straight and m.length <= 9 + FIT),
                default=None)
    return gap % usual if usual else gap


def span(a: Endpoint, b: Endpoint) -> float:
    return dist(a.pos, b.pos)


def facing(a: Endpoint, b: Endpoint) -> float | None:
    """The length of a straight gap between two endpoints, if they are in line."""
    if abs(turn(a.angle, b.angle + 180)) > SNAP_ANGLE:
        return None
    ux, uy = heading(a.angle)
    vx, vy = b.pos[0] - a.pos[0], b.pos[1] - a.pos[1]
    ahead, aside = vx * ux + vy * uy, vx * uy - vy * ux
    return ahead if ahead > SNAP and abs(aside) <= SNAP else None


def _grow(start: Endpoint, steps: list[Move], reach: int):
    """Chains of up to `reach` pieces that don't end in a straight: {(x, y, heading): chain}."""
    done = {(*start.pos, norm(start.angle)): ()}
    edge, seen = [(start.pos, norm(start.angle), ())], set()
    for _ in range(reach):
        nxt = []
        for pos, ang, chain in edge:
            for i, m in enumerate(steps):
                if m.straight and chain and steps[chain[-1]].straight and i < chain[-1]:
                    continue        # straights in a row in one order only
                p, a = transform(m.step, pos, ang), norm(ang + m.bend)
                key = (round(p[0], 4), round(p[1], 4), round(a, 3) % 360, m.straight)
                if key in seen:
                    continue
                seen.add(key)
                nxt.append((p, a, (*chain, i)))
                if not m.straight:
                    done[(*p, a)] = (*chain, i)
        edge = nxt
    return done


@dataclass
class Solution:
    first: list[Move]           # laid from the first endpoint
    last: list[Move]            # laid from the second endpoint
    error: float
    kink: float

    @property
    def pieces(self):
        return len(self.first) + len(self.last)

    def names(self) -> list[str]:
        return [m.part.description for m in (*self.first, *reversed(self.last))]


def search(a: Endpoint, b: Endpoint, parts, min_radius=0.0, turnouts=False,
           reach=3) -> list[Solution]:
    """Ways to join a to b: fewest pieces and least bending first."""
    steps = [m for m in moves(parts, turnouts)
             if m.radius is None or m.radius >= min_radius - 1e-3]
    if not steps:
        raise LayoutError("the layout has no parts library to choose from")
    lengths, runs = _runs(tuple(m for m in steps if m.straight))

    def by_heading(states):
        groups = defaultdict(list)
        for (x, y, ang), chain in states.items():
            groups[round(ang, 3) % 360].append(((x, y), ang, chain))
        return groups
    ours, theirs = by_heading(_grow(a, steps, reach)), by_heading(_grow(b, steps, reach))
    found = []
    for h, group in ours.items():
        ux, uy = heading(h)
        rows = []           # (sideways position, forward position, kink, chain)
        for k, others in theirs.items():
            kink = abs(turn(h, k + 180))
            if kink <= SNAP_ANGLE - 1e-3:
                rows += [(p[0] * uy - p[1] * ux, p[0] * ux + p[1] * uy, kink, c)
                         for p, _, c in others]
        rows.sort(key=lambda r: r[0])
        sides = [r[0] for r in rows]
        for p, _, chain in group:
            side, along = p[0] * uy - p[1] * ux, p[0] * ux + p[1] * uy
            for i in range(bisect.bisect_left(sides, side - FIT),
                           bisect.bisect_right(sides, side + FIT)):
                off, gap = sides[i] - side, rows[i][1] - along
                if gap < -FIT:
                    continue
                for j in range(bisect.bisect_left(lengths, gap - FIT),
                               bisect.bisect_right(lengths, gap + FIT)):
                    error = math.hypot(off, lengths[j] - gap)
                    if error <= FIT:
                        tail = rows[i][3]
                        n = len(chain) + len(tail) + len(runs[j])
                        if not n:
                            continue
                        bend = sum(abs(steps[i].bend) for i in (*chain, *tail))
                        found.append((round(n + bend / BEND_COST, 3), round(error + rows[i][2] / 100, 6), len(found), error,
                                      rows[i][2], chain, runs[j], tail))
    found.sort()
    return [Solution([*(steps[i] for i in chain), *run], [steps[i] for i in tail], error, kink)
            for _, _, _, error, kink, chain, run, tail in found[:KEEP]]


def lay_solution(layout: Layout, s: Solution, a: tuple[int, int], b: tuple[int, int],
                 role: str) -> list[int]:
    """Add the pieces. a and b are (track, endpoint from 1). Returns the new track ids."""
    ids: list[int] = []
    for at, chain in ((b, s.last), (a, s.first)):
        for m in chain:
            r = layout.add_part(m.part, m.leg, role, *at)
            ids.append(r["track"])
            at = (r["track"], m.out)
    return ids


def close_gap(layout: Layout, a: tuple[int, int], b: tuple[int, int], role="main",
              rules: dict | None = None, turnouts=False, add=True, tries=40) -> dict:
    """Join two open endpoints with stock pieces, choosing the way that breaks fewest rules.

    If there is none, nothing is added and the fault is returned.
    """
    from .checks import check, stock_fault
    layout._editable()
    if role_key(role) not in ROLES:
        raise LayoutError(f"unknown role {role!r}; use one of {', '.join(ROLES)}")
    p, q = layout.end(*a), layout.end(*b)
    if p is q:
        raise LayoutError("the two endpoints must be different")
    for (tid, n), e in ((a, p), (b, q)):
        if e.joined is not None:
            raise LayoutError(f"endpoint {n} of track {tid} is already joined")
    limit = rules["min_radius"][role_key(role)] if rules else 0.0
    found = search(p, q, layout.parts, limit, turnouts)
    if not found:
        return {"closed": False, "fault": stock_fault(layout, a, b)}
    ranked, before = [], list(layout.doc.records)
    for i, s in enumerate(found[:tries]):
        ids = lay_solution(layout, s, a, b, role)
        joined = p.joined is not None and q.joined is not None and all(
            e.joined is not None for t in ids for e in layout.tracks[t].ends
            if len(layout.tracks[t].ends) == 2)
        faults = check(layout, rules)["faults"] if rules else []
        for t in reversed(ids):
            layout.remove_track(t)
        if joined:
            ranked.append((len(faults), i, s, faults))
    layout.doc.records = before
    if not ranked:
        return {"closed": False, "fault": stock_fault(layout, a, b)}
    ranked.sort(key=lambda r: r[:2])
    _, _, best, faults = ranked[0]
    out = {"closed": add, "pieces": best.names(), "final_gap": round(best.error, 4),
           "final_kink": round(best.kink, 3), "faults_after": faults,
           "other_ways": [r[2].names() for r in ranked[1:4]]}
    if add:
        out["tracks"] = lay_solution(layout, best, a, b, role)
    return out
