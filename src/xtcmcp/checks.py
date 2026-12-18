"""Check a layout against a rule set loaded from JSON.

A fault that runs through several joined pieces, such as a whole curve of 22 in track, is
reported once with all its pieces.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import easements
from .benchwork import KINDS, decks, to_line, within
from .geometry import Arc, Line, bearing, crossing, dist, heading, point_to_segment, turn
from .layout import Layout, Route, Track
from .stock import cut_length, facing, span, straight_run

RULES_DIR = Path(__file__).parent / "rules"
EPS = 1e-3
DECK_STEP = 0.25                      # railhead this far outside a deck's heights still counts
EASE_SLACK = 0.05                     # an easement is drawn in short straight lines
STEP = 0.05             # sampling step for fouling points, inches
LONGEST_GAP = 36.0      # two open ends in line and this close are one gap, inches
ANY_LENGTH = 0.5        # shortest side-by-side run worth reporting, inches


def rule_names() -> list[str]:
    return sorted(p.stem for p in RULES_DIR.glob("*.json"))


def default_rules(scale: str) -> str | None:
    """The included rule set for a scale, if there is one."""
    return {"On30": "cmt", "HO": "ho-default", "N": "n-default", "OO": "oo-default",
            "O": "o-us-default", "P48": "o-us-default", "O(Fine)": "o-uk-default",
            "ScaleSeven": "o-uk-default", "O(SpecialFine)": "o-uk-default"}.get(scale)


def rules_for(layout: Layout, name: str = "") -> dict:
    """The named rule set, or the one for the layout's scale."""
    name = name or default_rules(layout.scale)
    if not name:
        raise ValueError(f"there is no included rule set for {layout.scale} scale; name one of "
                         f"{', '.join(rule_names())}, or add your own")
    return load_rules(name)


def load_rules(name="cmt") -> dict:
    names = rule_names()
    if name not in names:
        raise ValueError(f"no rule set {name!r}; available: {', '.join(names)}")
    return json.loads((RULES_DIR / f"{name}.json").read_text("utf-8"))


def _fault(rule, message, tracks, at, value, limit):
    return {"rule": rule, "message": message, "tracks": sorted(set(tracks)),
            "at": [round(at[0], 2), round(at[1], 2)], "value": round(value, 3), "limit": limit}


class Checker:
    def __init__(self, layout: Layout, rules: dict):
        self.layout, self.rules = layout, rules
        self.half_gauge = rules.get("gauge", layout.gauge) / 2
        self.role = {t.id: layout.role(t) for t in layout.tracks.values()}
        self.z = layout.elevations()
        self.routes = [r for t in layout.tracks.values() for r in t.routes]
        # What has to fit between the walls and on a deck: each route, and a turntable's rim.
        self.outlines = [r for r in self.routes if not r.track.turntable]
        self.outlines += [self._rim(t) for t in layout.tracks.values() if t.turntable]
        self.decks = decks(layout)
        self.no_deck: set[int] = set()
        self.mid = {id(r): self._middle(r) for r in self.routes}

    def _rim(self, t: Track) -> Route:
        """A turntable's outer edge, where the checks add half the gauge for the far rail."""
        center, radius = t.turntable
        return Route(t, 0, 0, [Arc(center, max(radius - self.half_gauge, 0.1), 0, 360)])

    @staticmethod
    def _middle(r: Route):
        pts = r.points()
        return pts[len(pts) // 2] if len(pts) > 2 else tuple(
            (a + b) / 2 for a, b in zip(pts[0], pts[-1]))

    def run(self) -> dict:
        faults = [*self.radius(), *self.grade(), *self.easements(), *self.runarounds(), *self.side_by_side(),
                  *self.turntables(),
                  *self.overhead(), *self.walls(), *self.cut_pieces(), *self.open_ends()]
        edges = list(self.benchwork()) if self.decks else []
        faults += [f for warning, f in edges if not warning]
        warnings = [f for warning, f in edges if warning]
        rough = sorted(t.id for t in self.layout.tracks.values() if t.approximate)
        notes = []
        made_for = self.rules.get("scales")
        if made_for and self.layout.scale not in made_for:
            notes.append(f"these rules are for {' and '.join(made_for)}, but the layout is "
                         f"{self.layout.scale}")
        if rough:
            notes.append(f"{len(rough)} curved tracks could not be measured, so they were "
                         f"taken as straight and their radius was not checked: {rough}")
        if not self.decks:
            notes.append("no benchwork is drawn, so the fascia and reach were not checked, and "
                         "the walls were taken as the backdrop")
        elif self.no_deck:
            notes.append(f"{len(self.no_deck)} tracks are at a height that no deck carries, so "
                         f"their fascia, backdrop and reach were not checked: "
                         f"{sorted(self.no_deck)}")
        return {"rules": self.rules["name"], "ok": not faults, "faults": faults,
                "warnings": warnings,
                "notes": notes, "approximated_tracks": rough, **self.car_spots()}

    def car_spots(self) -> dict:
        """About how many cars each siding, run-around, spur or industry track holds."""
        size = self.rules.get("car_spot_in")
        if not size:
            return {}
        plain = [(r, r.length) for r in self.routes if len(r.track.ends) <= 2
                 and not r.track.turntable and self.role[r.track.id] in ("siding", "runaround", "spur", "industry")]
        out = []
        for run in self._grouped(plain):
            length = sum(n for _, n in run)
            out.append({"tracks": sorted(r.track.id for r, _ in run),
                        "role": self.role[run[0][0].track.id], "length": round(length, 2),
                        "cars": int(length / size + EPS)})
        return {"car_spots": out}

    # --- helpers -------------------------------------------------------------
    def _roles_met(self, r: Route) -> list[str]:
        """Roles a route serves: its own track's, and for a turnout leg, what it leads to."""
        roles = [self.role[r.track.id]]
        if len(r.track.ends) > 2:
            for i in (r.a, r.b):
                m = self.layout.mate(r.track, i)
                if m:
                    roles.append(self.role[m[0].id])
        return roles

    def _grouped(self, hits: list[tuple[Route, float]]):
        """Join hits that touch each other into runs."""
        left = list(hits)
        while left:
            run = [left.pop(0)]
            grew = True
            while grew:
                grew = False
                for h in list(left):
                    if any(self._touch(h[0], g[0]) for g in run):
                        run.append(h)
                        left.remove(h)
                        grew = True
            yield run

    def _touch(self, p: Route, q: Route) -> bool:
        if p.track is q.track:
            return True
        for i in (p.a, p.b):
            m = self.layout.mate(p.track, i)
            if m and m[0] is q.track and m[1] in (q.a, q.b):
                return True
        return False

    def _heights(self, r: Route) -> tuple[float, float]:
        # A turntable drawn in XTrackCAD can have no endpoints yet, and so no height.
        return self.z.get((r.track.id, r.a), 0.0), self.z.get((r.track.id, r.b), 0.0)

    def slope(self, r: Route) -> float:
        a, b = self._heights(r)
        return 100 * (b - a) / r.length if r.length else 0.0

    # --- rules ---------------------------------------------------------------
    def radius(self):
        limits = self.rules["min_radius"]
        hits: dict[float, list] = {}
        for r in self.routes:
            limit = min(limits[x] for x in self._roles_met(r))
            if r.min_radius is not None and r.min_radius < limit - EPS:
                hits.setdefault(limit, []).append((r, r.min_radius))
        for limit, found in hits.items():
            for run in self._grouped(found):
                r, worst = min(run, key=lambda h: h[1])
                at = r.tightest_at
                what = "curve" if at is None else (
                    "Bezier curve" if r.track.kind == "BEZIER" else "easement")
                tight = "" if at is None else ", at its tightest"
                leg = ""
                if len(r.track.ends) > 2 and "main" in self._roles_met(r):
                    leg = (". A turnout's diverging leg is held to the rule for the track it "
                           "leads to, so if that is a siding, spur or the like, give it that role")
                yield _fault("minimum radius",
                             f"{round(worst, 2):g} in {what}{tight} on "
                             f"{self.role[r.track.id]} track; the minimum is {limit:g} in{leg}",
                             [h[0].track.id for h in run], at or self.mid[id(r)], worst, limit)

    def grade(self):
        top, k = self.rules["max_effective_grade"], self.rules["curve_compensation"]
        level = self.rules["level_roles"]
        steep, tilted = [], []
        for r in self.routes:
            slope = abs(self.slope(r))
            if self.role[r.track.id] in level:
                if slope > self.rules["level_tolerance"]:
                    tilted.append((r, slope))
            elif slope > EPS:
                felt = slope + (k / r.min_radius if r.min_radius else 0)
                if felt > top + 0.005:
                    steep.append((r, felt))
        for run in self._grouped(steep):
            r, worst = max(run, key=lambda h: h[1])
            slope = abs(self.slope(r))
            curve = f" plus {worst - slope:.2f}% for the curve" if worst - slope > EPS else ""
            yield _fault("ruling grade",
                         f"{slope:.2f}% grade{curve} on {self.role[r.track.id]} track; "
                         f"the limit is {top:g}% effective",
                         [h[0].track.id for h in run], self.mid[id(r)], worst, top)
        for run in self._grouped(tilted):
            r, worst = max(run, key=lambda h: h[1])
            yield _fault("level track",
                         f"{worst:.2f}% grade on {self.role[r.track.id]} track, "
                         "which must be level",
                         [h[0].track.id for h in run], self.mid[id(r)], worst, 0)

    def runarounds(self):
        need, foul = self.rules["runaround_clear"], self.rules["fouling_distance"]
        done: set[int] = set()
        for t in self.layout.tracks.values():
            if self.role[t.id] != "runaround" or t.id in done or len(t.ends) != 2 or not t.routes:
                continue
            chain = self._chain(t)
            done |= {r.track.id for r in chain}
            ids = [r.track.id for r in chain]
            ends = []       # the turnout at each end: (track, its endpoint joined to the chain)
            for r, i in ((chain[0], chain[0].a), (chain[-1], chain[-1].b)):
                m = self.layout.mate(r.track, i)
                if m and len(m[0].ends) > 2 and not m[0].turntable:
                    ends.append(m)
            if len(ends) < 2:
                yield _fault("run-around", "run-around track does not have a turnout at both ends",
                             ids, self.mid[id(t.routes[0])], 0, need)
                continue
            (p, pi), (q, qi) = ends
            way = None
            for lead in (r for r in (*p.routes, *(x.reversed() for x in p.routes)) if r.b == pi):
                # From the points, take the other leg and look for the far turnout.
                for other in range(len(p.ends)):
                    leg = p.route(lead.a, other) if other not in (lead.a, pi) else None
                    if leg:
                        rest = self.layout.path(p.id, other, q.id, frozenset(ids))
                        if rest and (way is None or len(rest) < len(way)):
                            way = [leg, *rest]
            if way is None:
                yield _fault("run-around", "run-around track has no through track beside it",
                             ids, self.mid[id(t.routes[0])], 0, need)
                continue
            pts = [x for r in way for x in r.points()]
            walls = list(zip(pts, pts[1:]))
            clear = longest = 0.0
            for r in chain:
                line = r.points(STEP)
                for a, b in zip(line, line[1:]):
                    c = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                    free = min(point_to_segment(c, *w) for w in walls) >= foul
                    clear = clear + dist(a, b) if free else 0.0
                    longest = max(longest, clear)
            if longest < need - STEP:
                yield _fault("run-around",
                             f"run-around is {longest:.1f} in clear between fouling points; "
                             f"it needs {need:g} in", ids,
                             self.mid[id(t.routes[0])], longest, need)

    def _chain(self, t: Track) -> list[Route]:
        """The run of plain run-around track that t is part of, end to end."""
        run = [t.routes[0]]
        for front in (False, True):
            while True:
                r = run[0] if front else run[-1]
                m = self.layout.mate(r.track, r.a if front else r.b)
                if (not m or len(m[0].ends) != 2 or self.role[m[0].id] != "runaround"
                        or any(m[0] is x.track for x in run)):
                    break
                nxt = m[0].route(m[1], 1 - m[1])
                if not nxt:
                    break
                run = [nxt.reversed(), *run] if front else [*run, nxt]
        return run

    def _pairs(self, reach: float):
        """Pairs of routes on different tracks whose outlines come within reach."""
        boxes = []
        for r in (r for r in self.routes if not r.track.turntable):     # see turntables()
            xs, ys = zip(*r.points())
            boxes.append((min(xs), min(ys), max(xs), max(ys), r))
        boxes.sort(key=lambda b: b[0])
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                if b[0] > a[2] + reach:
                    break
                if a[4].track is not b[4].track and a[1] <= b[3] + reach and b[1] <= a[3] + reach:
                    yield a[4], b[4]

    def side_by_side(self):
        need = self.rules["track_centers"]
        clear = self.rules["overhead_clearance"]
        hits = []
        for p, q in self._pairs(need):
            for s in (x for x in p.segs if isinstance(x, Line)):
                for u in (x for x in q.segs if isinstance(x, Line)):
                    got = self._beside(s, u)
                    if not got or got[0] >= need - EPS or got[1] < ANY_LENGTH:
                        continue
                    if self._gap_between(p, q) >= clear + self._deck(p, q):
                        continue
                    hits.append((got[0], p, q, got[2]))
        hits.sort(key=lambda h: h[0])
        while hits:     # one fault per pair of neighboring runs
            worst, ids, at = hits[0][0], set(), hits[0][3]
            group = [hits.pop(0)]
            grew = True
            while grew:
                grew = False
                for h in list(hits):
                    if any((self._near(h[1], g[1]) and self._near(h[2], g[2]))
                           or (self._near(h[1], g[2]) and self._near(h[2], g[1])) for g in group):
                        group.append(h)
                        hits.remove(h)
                        grew = True
            for _, p, q, _ in group:
                ids |= {p.track.id, q.track.id}
            yield _fault("track centers", f"parallel straight tracks are {worst:.2f} in apart; "
                         f"they need {need:g} in", ids, at, worst, need)

    def _near(self, p: Route, q: Route) -> bool:
        return p is q or self._touch(p, q)

    @staticmethod
    def _beside(s: Line, u: Line):
        """(distance, length side by side, a point there) for two parallel lines."""
        if s.length < ANY_LENGTH or u.length < ANY_LENGTH:
            return None
        h = bearing(s.a, s.b)
        off = abs(turn(h, bearing(u.a, u.b)))
        if min(off, 180 - off) > 1:
            return None
        dx, dy = heading(h)
        along = sorted((p[0] - s.a[0]) * dx + (p[1] - s.a[1]) * dy for p in (u.a, u.b))
        lo, hi = max(0.0, along[0]), min(s.length, along[1])
        if hi - lo <= 0:
            return None
        middle = s.at((lo + hi) / 2)
        return point_to_segment(middle, u.a, u.b), hi - lo, middle

    def _gap_between(self, p: Route, q: Route) -> float:
        a, b = sorted(self._heights(p)), sorted(self._heights(q))
        return max(a[0] - b[1], b[0] - a[1], 0.0)

    def _deck(self, p: Route, q: Route) -> float:
        """Thickness of what carries the upper of two tracks: its own if set, or the rules'."""
        upper = max(p, q, key=lambda r: sum(self._heights(r)))
        own = self.layout.deck(upper.track)
        return self.rules["deck_thickness_in"] if own is None else own

    def overhead(self):
        """Clearance from the lower railhead to the underside of what carries the upper track."""
        need = self.rules["overhead_clearance"]
        seen = []
        for p, q in self._pairs(0.0):
            if self._touch(p, q) and any(self.layout.mate(p.track, i) for i in (p.a, p.b)):
                continue
            a, b = p.points(), q.points()
            da, done = 0.0, False
            for a1, a2 in zip(a, a[1:]):
                db = 0.0
                for b1, b2 in zip(b, b[1:]):
                    hit = crossing(a1, a2, b1, b2)
                    if hit:
                        at = (a1[0] + hit[0] * (a2[0] - a1[0]), a1[1] + hit[0] * (a2[1] - a1[1]))
                        za = self._height_at(p, da + hit[0] * dist(a1, a2))
                        zb = self._height_at(q, db + hit[1] * dist(b1, b2))
                        rails, deck = abs(za - zb), self._deck(p, q)
                        gap = max(0.0, rails - deck)
                        if gap < need - EPS and all(dist(at, s) > 1 for s in seen):
                            seen.append(at)
                            yield _fault("overhead clearance",
                                         f"{gap:.2f} in clear under the upper track "
                                         f"({rails:.2f} in railhead to railhead, less {deck:g} "
                                         f"in of deck); it needs {need:g} in",
                                         [p.track.id, q.track.id], at, gap, need)
                        done = True
                        break
                    db += dist(b1, b2)
                if done:
                    break
                da += dist(a1, a2)

    def _height_at(self, r: Route, s: float) -> float:
        a, b = self._heights(r)
        return a + (b - a) * (s / r.length if r.length else 0)

    @staticmethod
    def _far(r: Route, side="far") -> str:
        return "turntable's edge" if r.track.turntable else f"{side} rail"

    def turntables(self):
        """Nothing else may stand where a turntable turns, and it must be level and in use."""
        reach = self.rules["track_centers"] / 2     # half of what two tracks need between them
        clear = self.rules["overhead_clearance"]
        tables = [t for t in self.layout.tracks.values() if t.turntable]
        for n, t in enumerate(tables):
            (center, radius), rim = t.turntable, self._rim(t)
            own, edge = self._leads(t, reach), radius + reach
            for r in self.routes:
                if r.track.id in own or r.track.turntable:
                    continue
                pts = r.points(0.5)
                near, p = min((point_to_segment(center, a, b), a) for a, b in zip(pts, pts[1:]))
                if near < edge - EPS and self._gap_between(r, rim) < clear + self._deck(r, rim):
                    yield _fault("turntable", f"track center is {max(0.0, near - radius):.2f} in from "
                                 f"the edge of the turntable, track {t.id}; it needs {reach:.2f} in",
                                 [t.id, r.track.id], p, max(0.0, near - radius), round(reach, 3))
            for u in tables[n + 1:]:
                (other, size), theirs = u.turntable, self._rim(u)
                over = radius + size - dist(center, other)
                if over > EPS and self._gap_between(rim, theirs) < clear + self._deck(rim, theirs):
                    yield _fault("turntable", f"two turntables overlap by {over:.2f} in",
                                 [t.id, u.id], center, over, 0)
            set_to = [e.elevation for e in t.ends if e.elevation is not None]
            if set_to and max(set_to) - min(set_to) > 0.01:
                yield _fault("level track", "the turntable's exits are set to different heights, "
                             f"{min(set_to):g} to {max(set_to):g} in; it must be level", [t.id],
                             center, max(set_to) - min(set_to), 0)
            if all(e.joined is None for e in t.ends):
                yield _fault("open end", f"nothing is joined to the turntable, track {t.id}",
                             [t.id], center, 0, 0)

    def _leads(self, t: Track, reach: float) -> set[int]:
        """The turntable and the tracks leading off it, as far as they are still beside it."""
        center, radius = t.turntable
        own, todo = {t.id}, [t]
        while todo:
            u = todo.pop()
            for i, e in enumerate(u.ends):
                m = self.layout.mate(u, i)
                if m and m[0].id not in own and dist(center, e.pos) < radius + reach:
                    own.add(m[0].id)
                    todo.append(m[0])
        return own

    def walls(self):
        """Track and deck edges outside the room, and track too near a wall.

        The wall counts as the backdrop for track that no drawn deck carries.
        """
        back = self.rules["min_backdrop_in"]
        w, h = self.layout.room
        hits, where = [], {}
        for r in self.outlines:
            room, p = min((min(x, y, w - x, h - y) - self.half_gauge, (x, y)) for x, y in r.points())
            own = all(any(d.low - DECK_STEP <= z <= d.high + DECK_STEP for d in self.decks)
                      for z in self._heights(r))
            need = 0 if own else back
            if room < need - EPS:
                hits.append((r, room))
                where[id(r)] = p, need
        for run in self._grouped(hits):
            r, worst = min(run, key=lambda x: x[1])
            p, need = where[id(r)]
            text = (f"track goes {-worst:.2f} in outside the room" if worst < 0 else
                    f"{self._far(r)} is {worst:.2f} in from the wall; it needs {need:g} in")
            yield _fault("room", text, [x[0].track.id for x in run], p, worst, need)
        for d in self.decks:
            for name, line in (("fascia", d.fascia), ("backdrop", d.backdrop)):
                out, p = min((min(x, y, w - x, h - y), (x, y)) for x, y in line)
                if out < -EPS:
                    yield _fault("room", f"the {d.name} deck's {name} goes {-out:.2f} in outside "
                                 "the room", [], p, out, 0)

    def easements(self):
        """Every change of grade needs a vertical curve, clear of turnouts and level track."""
        need, level = self.rules["vertical_easement_in"], self.rules["level_roles"]
        found = easements.changes(self.layout, self.z, self.rules["grade_change_tolerance"], level)
        others = easements.joints(found)
        for c in found:
            ids = [t for t, _ in c.ends]
            ends = [easements.room(self.layout, c, s, need / 2, level, others) for s in (0, 1)]
            space, why = min(ends)
            if space < need / 2 - EPS:
                yield _fault("vertical easement",
                             f"grade changes by {c.change:.2f}%, and a {need:g} in easement "
                             f"centered here would overlap {why}", ids, c.at,
                             max(0.0, 2 * space), need)
                continue
            got = easements.marked(self.layout, c)
            if got < need - EASE_SLACK:
                yield _fault("vertical easement",
                             f"grade changes by {c.change:.2f}% "
                             + (f"over {got:.1f} in" if got else "in a kink")
                             + f"; it must ease over {need:g} in or more", ids, c.at, got, need)

    def reach_limit(self, height: float) -> float:
        """How far back a track may be at this railhead height, between the heights given."""
        table = sorted(self.rules["max_reach_in"])
        for (h1, r1), (h2, r2) in zip(table, table[1:]):
            if height <= h2:
                return r1 + (r2 - r1) * max(0.0, (height - h1) / (h2 - h1))
        return table[-1][1]

    def benchwork(self):
        """Yield (is it a warning, fault) for track against its deck's front and back edges.

        Reach is measured from the fascia or from the edge of a reach-through opening, where the
        operator stands, whichever is nearer. Track inside removable scenery that is too far to
        reach is a warning. With min_access_margin_in, track must keep that much deck between its
        near rail and a reach-through opening."""
        front, back = self.rules["min_fascia_in"], self.rules["min_backdrop_in"]
        margin = self.rules.get("min_access_margin_in")
        found: dict[tuple, dict] = {}       # (rule, deck, scenery, measured from) -> route -> worst

        def note(key, r, excess, p, value, limit):
            hits = found.setdefault(key, {})
            if id(r) not in hits or excess > hits[id(r)][1]:
                hits[id(r)] = (r, excess, p, value, limit)
        holes = {d.name: [(n, [*s, s[0]]) for n, (k, s) in enumerate(d.access, 1) if k == KINDS[0]]
                 for d in self.decks}
        for r in self.outlines:
            pts = r.points(1.0)
            low, high = self._heights(r)
            for i, p in enumerate(pts):
                z = low + (high - low) * i / (len(pts) - 1)
                here = [d for d in self.decks if d.low - DECK_STEP <= z <= d.high + DECK_STEP]
                if not here:
                    self.no_deck.add(r.track.id)
                    continue
                d = next((d for d in here if within(p, d.outline)), None)
                if d is None:
                    d = min(here, key=lambda d: to_line(p, [*d.outline, d.outline[0]]))
                    past = to_line(p, [*d.outline, d.outline[0]]) + self.half_gauge
                    note(("benchwork", d.name, None, None), r, past, p, -past, 0)
                    continue
                f, b = to_line(p, d.fascia), to_line(p, d.backdrop) - self.half_gauge
                if f - self.half_gauge < front - EPS:
                    note(("fascia", d.name, None, None), r, -f, p, f - self.half_gauge, front)
                if b < back - EPS:
                    note(("backdrop", d.name, None, None), r, -b, p, b, back)
                reach, source = f + self.half_gauge, "fascia"
                for n, ring in holes[d.name]:
                    edge = to_line(p, ring)
                    inside = within(p, ring[:-1], edge=0)
                    near = -(edge + self.half_gauge) if inside else edge - self.half_gauge
                    if margin is not None and near < margin - EPS:
                        note(("access margin", d.name, None, n), r, -near, p, near, margin)
                    away = 0.0 if inside else edge + self.half_gauge     # in the hole: at hand
                    if away < reach:
                        reach, source = away, n
                limit = self.reach_limit(z)
                if reach > limit + EPS:
                    scenery = next((k for k, s in d.access if k != KINDS[0] and within(p, s)), None)
                    note(("reach", d.name, scenery, source), r, reach - limit, p,
                         reach, round(limit, 2))
        for (rule, deck, spot, source), hits in found.items():
            for run in self._grouped([(h[0], h[1]) for h in hits.values()]):
                r = max(run, key=lambda x: x[1])[0]
                _, _, p, value, limit = hits[id(r)]
                where = f"the {deck} deck's fascia" if source == "fascia" else \
                    f"the edge of the {deck} deck's access area {source} ({KINDS[0]})"
                text = {"benchwork": f"track is {-value:.2f} in off the {deck} deck",
                        "fascia": f"{self._far(r, 'near')} is {value:.2f} in from the {deck} deck's fascia; "
                                  f"it needs {limit:g} in",
                        "backdrop": f"{self._far(r)} is {value:.2f} in from the {deck} deck's backdrop; "
                                    f"it needs {limit:g} in",
                        "reach": f"{self._far(r)} is {value:.2f} in from {where}, the nearest place "
                                 f"to reach from; the reach limit there is {limit:g} in",
                        "access margin": (
                            f"{self._far(r, 'near')} is {value:.2f} in from {where}; it needs "
                            f"{limit:g} in of deck" if value >= 0 else
                            f"track runs into the {deck} deck's access area {source} "
                            f"({KINDS[0]}), {-value:.2f} in past its edge; it needs {limit:g} in of deck")}[rule]
                if spot:
                    text = f"access opening ({spot}): {text}"
                fault = _fault(rule, text, [x[0].track.id for x in run], p, value, limit)
                if rule in ("reach", "access margin"):
                    fault["measured_from"] = "fascia" if source == "fascia" else f"access area {source}"
                yield bool(spot), fault

    def cut_pieces(self):
        if not self.rules["stock_pieces_only"]:
            return
        for t in self.layout.tracks.values():
            if t.kind in ("TURNOUT", "TURNTABLE") or not t.routes:
                continue
            r = t.routes[0]
            curve = f", {round(r.min_radius, 2):g} in radius" if r.min_radius else ""
            yield _fault("cut piece", f"needs a cut piece, {r.length:.2f} in{curve}", [t.id],
                         self.mid[id(r)], r.length, 0)

    def _loose(self):
        for e in self.layout.open_ends():
            if (e["role"] not in self.rules["open_end_roles"] and
                    not any(w in e["part"].lower() for w in self.rules["closed_end_parts"])):
                yield e

    def open_ends(self):
        loose = list(self._loose())
        paired = set()
        if self.rules["stock_pieces_only"]:     # two ends in line are one gap, not two faults
            pairs = []
            for i, e in enumerate(loose):
                for f in loose[i + 1:]:
                    a, b = (e["track"], e["endpoint"]), (f["track"], f["endpoint"])
                    gap = facing(self.layout.end(*a), self.layout.end(*b))
                    if gap is not None and gap <= LONGEST_GAP:
                        pairs.append((gap, a, b))
            for _, a, b in sorted(pairs):
                if a not in paired and b not in paired:
                    paired |= {a, b}
                    yield stock_fault(self.layout, a, b)
        for e in loose:
            if (e["track"], e["endpoint"]) in paired:
                continue
            yield _fault("open end", f"endpoint {e['endpoint']} of track {e['track']} is not "
                         "joined to anything", [e["track"]], (e["x"], e["y"]), 0, 0)


def stock_fault(layout: Layout, a: tuple[int, int], b: tuple[int, int]) -> dict:
    """The fault for a gap between two open endpoints, each (track, endpoint from 1)."""
    p, q = layout.end(*a), layout.end(*b)
    at = ((p.pos[0] + q.pos[0]) / 2, (p.pos[1] + q.pos[1]) / 2)
    gap = facing(p, q)
    if gap is None:
        return _fault("gap", f"no stock pieces were found to close the {span(p, q):.2f} in between "
                      f"track {a[0]} and track {b[0]}", [a[0], b[0]], at, span(p, q), 0)
    run = straight_run(layout.parts, gap)
    if run:
        return _fault("gap", f"{gap:.2f} in gap; stock pieces close it: "
                      + ", ".join(m.part.description for m in run), [a[0], b[0]], at, gap, 0)
    cut = cut_length(layout.parts, gap)
    return _fault("cut piece", f"needs a cut piece, {cut:.2f} in", [a[0], b[0]], at, cut, 0)


def check(layout: Layout, rules: dict | str = "") -> dict:
    return Checker(layout, rules_for(layout, rules) if isinstance(rules, str) else rules).run()


def profile(layout: Layout, start: int, end: int, goal: int) -> dict:
    """Heights along the shortest run that leaves track `start` by endpoint `end` (from 1)."""
    layout.end(start, end)
    layout.track(goal)
    way = layout.path(start, end - 1, goal)
    if way is None:
        raise ValueError(f"no run leaves track {start} by endpoint {end} and reaches track {goal}")
    z = layout.elevations()
    d = 0.0
    rows = [{"distance": 0.0, "elevation": round(z[start, end - 1], 3)}]
    for r in way:
        d += r.length
        a, b = z[r.track.id, r.a], z[r.track.id, r.b]
        rows.append({"distance": round(d, 3), "elevation": round(b, 3), "track": r.track.id,
                     "grade": round(100 * (b - a) / r.length, 3) if r.length else 0.0,
                     "radius": round(r.min_radius, 3) if r.min_radius else None})
    grades = [abs(x.get("grade", 0)) for x in rows]
    return {"length": round(d, 3), "rise": round(rows[-1]["elevation"] - rows[0]["elevation"], 3),
            "steepest": max(grades), "points": rows}

