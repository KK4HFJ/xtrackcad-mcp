"""The layout model: tracks, the parts library, placing parts, and elevations."""
from __future__ import annotations

import heapq
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .geometry import (Arc, Bezier, Line, Point, bearing, dist, heading, norm, point_to_segment,
                       polar, rotate, transform, turn)
from .xtcfile import Record, XtcFile, num, quote, tokens, unquote

SNAP = 0.01             # inches between two endpoints that are to be joined
SNAP_ANGLE = 1.0        # degrees of kink allowed in a joint
TRACK_KINDS = {"STRAIGHT", "CURVE", "TURNOUT", "JOINT", "CORNU", "BEZIER", "TURNTABLE"}
CURVED = {"JOINT", "CORNU", "BEZIER"}       # easements and Bezier curves
# Bachmann sells the plain nickel-silver #6 turnouts as these numbers. XTrackCAD's 44135 and
# 44136 are the E-Z Command DCC versions, with the same track and a decoder.
PLAIN_NUMBERS = {"44135": "44559", "44136": "44560"}
TURNTABLE = re.compile(r"turn ?table|drehscheibe", re.I)      # in a part's name
WHITE = "16777215"      # XTrackCAD's libraries draw a turntable's bridge in it, to hide it
CURVE_FIT = 0.1        # inches between a curve's ends and its endpoints, for rounding in old files
NO_ELEV = ["0", "0.0", "0.0", "0.0", "0.0", "0", "0", "0", "0.000000"]
ROLES = {"main": "Main", "climb": "Climb", "spur": "Spur", "siding": "Siding",
         "runaround": "Run-around", "loop": "Loop", "industry": "Industry",
         "cassette": "Cassette", "gate": "Gate"}

# Track gauge in inches for the common scales. Others are drawn and measured as HO.
GAUGES = {"HO": 0.6496, "OO": 0.6496, "On30": 0.6496, "N": 0.3543, "HOn30": 0.3543, "HOn3": 0.413,
          "TT": 0.472, "S": 0.875, "O": 1.25, "On3": 0.75, "Z": 0.256, "G": 1.77,
          "EM": 0.7165, "P4": 0.7413, "P48": 1.177, "O(Fine)": 1.25, "O(EU)": 1.25,
          "O(SpecialFine)": 1.2283, "ScaleSeven": 1.2992}


class LayoutError(ValueError):
    pass


def role_key(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def role_of_layer(name: str) -> str:
    return next((r for r in ROLES if r in role_key(name)), "main")


def segment(line: str):
    """Geometry of a track segment line (S, C or W), or None."""
    t = tokens(line)
    if not t or not re.fullmatch(r"[SCW]\d?", t[0]):
        return None
    v = [float(x) for x in t[3:]]
    if t[0][0] == "S":
        return Line((v[0], v[1]), (v[2], v[3]))
    if t[0][0] == "C":
        r, cx, cy, a0, a1 = v[:5]
        arc = Arc((cx, cy), abs(r), a0, a1)
        return arc if r >= 0 else arc.reversed()
    return Bezier(*((v[i], v[i + 1]) for i in (0, 2, 4, 6)))


def segments(lines: list[str]) -> list:
    """The track segments in a record's body. The arcs listed under a Bezier segment are
    XTrackCAD's own approximation of it, so they are left out."""
    out, inside = [], False
    for line in lines:
        word = line.split(None, 1)[0] if line.strip() else ""
        if word in ("SUBSEGS", "SUBSEND"):
            inside = word == "SUBSEGS"
        elif not inside and (s := segment(line)):
            out.append(s)
    return out


@dataclass
class Endpoint:
    pos: Point
    angle: float                    # heading out of the track
    joined: int | None = None       # id of the track it is connected to
    tail: list[str] = field(default_factory=lambda: list(NO_ELEV))

    @property
    def elevation(self) -> float | None:
        """The height set here by hand, if any."""
        if len(self.tail) > 3 and int(self.tail[0]) & 7 == 1:
            return float(self.tail[3])
        return None

    @elevation.setter
    def elevation(self, height):
        self.tail = list(NO_ELEV) if height is None else [
            "9", "0.000000", "0.000000", num(height), num(height), "1", "1", "0", num(height)]

    def line(self) -> str:
        start = f"\tT4 {self.joined}" if self.joined is not None else "\tE4"
        return " ".join([start, num(self.pos[0]), num(self.pos[1]), num(self.angle),
                         *self.tail]) + " "


def pivot(ends: list[Endpoint]) -> tuple[Point, float] | None:
    """The center of a turntable, and how far out its exits are.

    None unless at least 4 in 5 of its endpoints face straight away from one point.
    """
    keep = ends
    for _ in range(2):          # again without any odd ones, for a better center
        # Nearest point to every endpoint's line, by least squares.
        xx = xy = yy = x = y = 0.0
        for e in keep:
            s, c = heading(e.angle)
            d = c * e.pos[0] - s * e.pos[1]
            xx, xy, yy = xx + c * c, xy - c * s, yy + s * s
            x, y = x + c * d, y - s * d
        det = xx * yy - xy * xy
        if abs(det) < 1e-6:
            return None
        center = (yy * x - xy * y) / det, (xx * y - xy * x) / det
        keep = [e for e in ends if abs(turn(bearing(center, e.pos), e.angle)) < 5]
        if len(keep) < 5 or len(keep) < 0.8 * len(ends):
            return None
    return center, max(dist(center, e.pos) for e in keep)


@dataclass
class Route:
    """A way through one track, from endpoint `a` to endpoint `b` (counted from 0)."""
    track: "Track"
    a: int
    b: int
    segs: list

    @property
    def length(self):
        return sum(s.length for s in self.segs) + self.track.extra_length

    @property
    def min_radius(self):
        return min((s.radius for s in self.segs if s.radius), default=None)

    @property
    def tightest_at(self) -> Point | None:
        """Where an easement or Bezier curve is tightest. On a plain curve it is all the same."""
        s = min((s for s in self.segs if s.radius), key=lambda s: s.radius, default=None)
        return s.tightest_at if isinstance(s, Bezier) else None

    def reversed(self):
        return Route(self.track, self.b, self.a, [s.reversed() for s in reversed(self.segs)])

    def points(self, step=0.0):
        out = []
        for s in self.segs:
            out += s.points(step)[1 if out else 0:]
        return out


class Track:
    def __init__(self, record: Record):
        self.record = record
        h = record.head
        self.id, self.kind, self.layer = int(h[1]), record.kind, int(h[2])
        self.title, self.origin, self.angle = "", (0.0, 0.0), 0.0
        self.ends: list[Endpoint] = []
        self._at: list[int] = []
        for i, line in enumerate(record.lines[1:], 1):
            t = tokens(line)
            if t and t[0] in ("T", "T4", "E", "E4"):
                joined = int(t.pop(1)) if t[0][0] == "T" else None
                self.ends.append(Endpoint((float(t[1]), float(t[2])), float(t[3]), joined, t[4:]))
                self._at.append(i)
        if self.kind == "TURNOUT":
            # Version 7 files have one field fewer between the origin and the angle.
            at = next(i for i, x in enumerate(h) if x[0] == '"')
            self.origin, self.angle = (float(h[8]), float(h[9])), float(h[at - 1])
            self.title = unquote(h[at])
        self.extra_length = 0.0
        if self.kind == "CURVE":
            self.extra_length = float(h[12]) * 2 * math.pi * float(h[11])   # helix turns
        self.approximate = False        # a curve that had to be measured as straight
        # For a turntable: its center, and how far out its exits are.
        self.turntable: tuple[Point, float] | None = None
        if self.kind == "TURNTABLE":
            self.turntable = (float(h[8]), float(h[9])), float(h[11])
        elif self.kind == "TURNOUT" and TURNTABLE.search(self.title):
            self.turntable = pivot(self.ends)
        self.routes = self._routes()

    @classmethod
    def build(cls, head: str, ends: list[Endpoint], body=()) -> "Track":
        return cls(Record(head.split()[0], [head, *(e.line() for e in ends), *body, "\tEND$SEGS"]))

    def save_ends(self):
        for i, e in zip(self._at, self.ends):
            self.record.lines[i] = e.line()

    def repair(self):
        """Put a curve's endpoints in XTrackCAD's order, clockwise.

        Version 0.2.0 and older wrote left-hand cut curves the other way round, and XTrackCAD
        then drew the rest of the circle.
        """
        if self.kind == "CURVE" and self.routes and self.routes[0].a == 1:
            self.ends.reverse()
            self.save_ends()
            self.routes = self._routes()

    @property
    def name(self):
        name = self.title.replace("\t", " ").strip() or self.kind.capitalize()
        maker, _, number = name.rpartition(" ")
        if "E-Z Track" in maker and number in PLAIN_NUMBERS:      # say it as it is sold
            name = f"{maker} {PLAIN_NUMBERS[number]}"
        return name

    def _across(self) -> list[Route]:
        """The ways straight across a turntable, between exits opposite each other."""
        center, out = self.turntable[0], []
        for i, e in enumerate(self.ends):
            for j in range(i + 1, len(self.ends)):
                f = self.ends[j]
                if (abs(turn(e.angle, f.angle + 180)) <= SNAP_ANGLE
                        and point_to_segment(center, e.pos, f.pos) <= 0.1):
                    out.append(Route(self, i, j, [Line(e.pos, f.pos)]))
        return out

    def drawn(self) -> list[list]:
        """The track to draw, as runs of segments. A turntable shows its stubs, not every
        position of its bridge."""
        if not self.turntable:
            return [r.segs for r in self.routes]
        if self.kind == "TURNOUT":
            own = [x for x in self.record.lines[1:] if WHITE not in x.split()[1:2]]
            return [[s.moved(self.origin, self.angle)] for s in segments(own)]
        center, radius = self.turntable
        at = int(self.record.head[12]) if len(self.record.head) > 12 else -1
        angle = bearing(center, self.ends[at].pos) if 0 <= at < len(self.ends) else 90.0
        return [[Line(polar(center, radius, angle + 180), polar(center, radius, angle))]]

    def _routes(self) -> list[Route]:
        if self.turntable:
            return self._across()
        if self.kind == "CURVE":
            h = self.record.head
            center, radius = (float(h[8]), float(h[9])), float(h[11])
            if len(self.ends) < 2:
                return []
            a, b = 0, 1
            # The arc runs clockwise from the end that faces counterclockwise.
            if abs(turn(self.ends[0].angle, bearing(center, self.ends[0].pos) - 90)) > 90:
                a, b = 1, 0
            start = bearing(center, self.ends[a].pos)
            sweep = norm(bearing(center, self.ends[b].pos) - start)
            return [Route(self, a, b, [Arc(center, radius, start, sweep)])]
        if self.kind != "TURNOUT":
            if len(self.ends) != 2:
                return []
            if self.kind in CURVED:
                way = self._curve()
                if way:
                    return [Route(self, 0, 1, way)]
                self.approximate = True
            return [Route(self, 0, 1, [Line(self.ends[0].pos, self.ends[1].pos)])]
        segs = segments(self.record.lines[1:])
        routes, seen = [], set()
        for line in self.record.lines[1:]:
            t = tokens(line)
            if not t or t[0] != "P":
                continue
            path: list[int] = []
            for n in [int(x) for x in t[2:]] + [0]:
                if n:
                    path.append(n)
                    continue
                if path and all(abs(k) <= len(segs) for k in path):
                    way = [segs[k - 1] if k > 0 else segs[-k - 1].reversed() for k in path]
                    way = [s.moved(self.origin, self.angle) for s in way]
                    a, b = self._end_at(way[0].a), self._end_at(way[-1].b)
                    if a is not None and b is not None and a != b and (a, b) not in seen:
                        seen |= {(a, b), (b, a)}
                        routes.append(Route(self, a, b, way))
                path = []
        return routes

    def _curve(self) -> list | None:
        """The true shape of an easement or Bezier track, from endpoint 0 to endpoint 1.

        None if the record doesn't hold one that meets the endpoints.
        """
        h = self.record.head
        try:
            if self.kind == "JOINT":
                # y = x^3 / 6RL from a point and heading. An S runs through that point, with
                # its first length ahead of it and the second behind.
                first, last, radius, length = map(float, h[8:12])
                x0, x1 = (-last, first) if h[14] != "0" else (first, last)
                side = -1 if h[13] != "0" else 1
                way = [Bezier.cubic_spiral(radius * length, x0, x1)]
                way = [Bezier(*((side * p[1], p[0]) for p in (s.p0, s.p1, s.p2, s.p3)))
                       .moved((float(h[15]), float(h[16])), float(h[18])) for s in way]
            elif self.kind == "BEZIER":
                at = [float(x) for x in h[8:16]]
                way = [Bezier(*((at[i], at[i + 1]) for i in (0, 2, 4, 6)))]
            else:
                way = [s for s in segments(self.record.lines[1:]) if s.length > 1e-6]
        except (IndexError, ValueError, ZeroDivisionError):
            return None
        if not way:
            return None
        a, b = self.ends[0].pos, self.ends[1].pos
        if dist(way[0].a, a) + dist(way[-1].b, b) > dist(way[0].a, b) + dist(way[-1].b, a):
            way = [s.reversed() for s in reversed(way)]
        gaps = [dist(way[0].a, a), dist(way[-1].b, b),
                *(dist(s.b, t.a) for s, t in zip(way, way[1:]))]
        return way if max(gaps) <= CURVE_FIT else None

    def _end_at(self, p: Point, within=0.05):
        best = min(range(len(self.ends)), key=lambda i: dist(self.ends[i].pos, p), default=None)
        return best if best is not None and dist(self.ends[best].pos, p) < within else None

    def route(self, a: int, b: int) -> Route | None:
        for r in self.routes:
            if (r.a, r.b) == (a, b):
                return r
            if (r.b, r.a) == (a, b):
                return r.reversed()
        return None


@dataclass
class Part:
    title: str
    section: str
    ends: list[Endpoint]
    body: list[str]             # path and segment lines
    options: int = 0            # XTrackCAD's own flags, kept when the part is placed

    @property
    def turntable(self) -> bool:
        return bool(TURNTABLE.search(self.title)) and pivot(self.ends) is not None

    def _field(self, i):
        return (self.title.split("\t") + ["", ""])[i].strip()

    @property
    def maker(self):
        return self._field(0)

    @property
    def description(self):
        return self._field(1)

    @property
    def number(self):
        return self._field(2)

    @property
    def plain_number(self) -> str:
        """The number to buy it by, where the library's is a different version of it."""
        return PLAIN_NUMBERS.get(self.number, "") if "E-Z Track" in self.maker else ""

    @property
    def numbers(self) -> list[str]:
        return [n for n in (self.plain_number, self.number) if n]

    @property
    def doubt(self) -> str:
        """Why not to trust this part. XTrackCAD draws N straight 44883, "15 in", 10 in long."""
        m = re.search(r'\bStraight ([\d.]+)(?:"|in)$', self.description)
        if not m or len(self.ends) != 2:
            return ""
        length = dist(self.ends[0].pos, self.ends[1].pos)
        return "" if abs(length - float(m[1])) < 0.1 else (
            f"the name says {m[1]} in but the library draws it {length:g} in long; measure one")


def load_library(path) -> list[Part]:
    parts, section = [], ""
    for r in XtcFile.read(path).records:
        if r.kind == "SUBCONTENTS":
            section = r.lines[0].split(" ", 1)[1].split(" - ")[-1].strip()
        if r.kind != "TURNOUT":
            continue
        title, options = unquote(r.head[2]) if len(r.head) == 3 else "", 0
        if not title:           # an inch mark inside the quotes, or flags after them
            m = re.fullmatch(r'TURNOUT\s+\S+\s+"([^\t]*\t[^\t]*\t[^\t]*)"\s*(\d*)\s*', r.lines[0])
            if not m:
                continue
            title, options = m[1].replace('""', '"'), int(m[2] or 0)
        ends = [Endpoint((float(t[1]), float(t[2])), norm(float(t[3])))
                for t in map(tokens, r.lines[1:]) if t and t[0] == "E"]
        body = [x for x in r.lines[1:] if x.strip() and not re.match(r"\s*(E\s|END)", x)]
        part = _real_six(Part(title, section, ends, body, options))
        if options and not part.turntable:      # double slips and other special parts
            continue
        parts.append(part)
    return parts


def _real_six(part: Part) -> Part:
    """XTrackCAD draws the HO E-Z Track #6 turnouts 11.5 in long; they are 15.5 in. Redraw them
    as setup-library does for On30. See NO6 in library.py."""
    from .library import NO6, number_six
    side = NO6.get(part.number)
    if (not side or "E-Z Track" not in part.maker or len(part.ends) != 3
            or dist(part.ends[0].pos, part.ends[1].pos) > 15):
        return part
    lines = [x for x in number_six(side).split("\n") if x.strip() != "END"]
    ends = [Endpoint((float(t[1]), float(t[2])), norm(float(t[3])))
            for t in map(tokens, lines) if t[0] == "E"]
    return Part(part.title, part.section, ends, [x for x in lines if tokens(x)[0] != "E"],
                part.options)


def find_part(parts: list[Part], query: str) -> Part:
    """By part number, by exact description, or by words that match only one part."""
    q = query.strip().lower()
    words = q.split()

    def title(p):
        return p.title.lower().replace("\t", " ")
    found = [p for p in parts if q in (*(n.lower() for n in p.numbers), p.description.lower())]
    found = found or [p for p in parts if any(q in n.lower().split("/") for n in p.numbers)]
    found = found or [p for p in parts if all(w in title(p).split() for w in words)]
    found = found or [p for p in parts if all(w in title(p) for w in words)]
    if len(found) == 1:
        return found[0]
    if not found:
        raise LayoutError(f"no part matches {query!r}; use list_parts to see them")
    raise LayoutError(f"{query!r} matches {len(found)} parts: "
                      + "; ".join(f"{p.description} ({p.plain_number or p.number})" for p in found[:12]))


class Layout:
    def __init__(self, doc: XtcFile, parts=()):
        self.doc, self.parts = doc, list(parts)
        self.tracks: dict[int, Track] = {}
        for r in doc.records:
            if r.kind in TRACK_KINDS:
                t = Track(r)
                t.repair()
                self.tracks[t.id] = t

    @classmethod
    def new(cls, title: str, width: float, height: float, parts=(), scale="On30") -> "Layout":
        if re.search(r"[\r\n]", title):
            raise LayoutError("the title must be one line")
        if not (0 < width <= 12000 and 0 < height <= 12000):
            raise LayoutError("room width and height are in inches and must be above 0")
        lines = ["#XTrackCAD layout written by xtrackcad-mcp", "VERSION 12 5.2.0",
                 f"TITLE1 {title}", "TITLE2 ", "MAPSCALE 64",
                 f"ROOMSIZE {num(width)} x {num(height)}", f"SCALE {scale}"]
        lines += [f'LAYERS {i} 1 0 1 0 0 0 0 0 "{n}"' for i, n in enumerate(ROLES.values())]
        lines += ["LAYERS CURRENT 0", "END$TRACKS", ""]
        return cls(XtcFile.parse("\n".join(lines).encode()), parts)

    # --- basics --------------------------------------------------------------
    @property
    def scale(self):
        return self.doc.value("SCALE")

    @property
    def gauge(self) -> float:
        """Distance between the rails, inches."""
        return GAUGES.get(self.scale, GAUGES["HO"])

    @property
    def version(self) -> int:
        return int((self.doc.value("VERSION").split() or ["0"])[0])

    @property
    def room(self) -> Point:
        w, h = re.findall(r"[\d.]+", self.doc.value("ROOMSIZE"))[:2]
        return float(w), float(h)

    @property
    def layers(self) -> dict[int, str]:
        out = {}
        for r in self.doc.records:
            h = r.head if r.kind == "LAYERS" else []
            if len(h) > 9 and h[1].isdigit():
                out[int(h[1])] = next((unquote(x) for x in h if x[0] == '"'), "")
        return out

    def role(self, track: Track) -> str:
        return role_of_layer(self.layers.get(track.layer, ""))

    def layer_for(self, role: str) -> int:
        key = role_key(role)
        if key not in ROLES:
            raise LayoutError(f"unknown role {role!r}; use one of {', '.join(ROLES)}")
        layers = self.layers
        for i, name in layers.items():
            if role_key(name) == key:
                return i
        return self._new_layer(ROLES[key])

    def _new_layer(self, name: str) -> int:
        i = max(self.layers, default=-1) + 1
        at = max((n for n, r in enumerate(self.doc.records)
                  if r.kind == "LAYERS" and r.head[1].isdigit()), default=None)
        if at is None:
            at = next(n for n, r in enumerate(self.doc.records) if r.kind == "SCALE")
        self.doc.records.insert(
            at + 1, Record("LAYERS", [f'LAYERS {i} 1 0 1 0 0 0 0 0 "{name}"']))
        return i

    def deck(self, track: Track) -> float | None:
        """The thickness set for what carries this track, from its layer's name, if any."""
        m = re.search(r"\(deck ([\d.]+) in\)", self.layers.get(track.layer, ""))
        return float(m[1]) if m else None

    def set_deck(self, tid: int, thickness: float | None) -> dict:
        """Give one track its own deck thickness, or None to go back to the rules' figure.

        It is kept in the layer name, such as "Main (deck 1.5 in)", so XTrackCAD saves it.
        """
        self._editable()
        t = self.track(tid)
        if thickness is not None and not 0 < thickness <= 100:
            raise LayoutError("deck thickness is in inches and must be above 0")
        layer = self.layer_for(self.role(t))
        if thickness is not None:
            name = f"{ROLES[self.role(t)]} (deck {thickness:g} in)"
            layer = next((i for i, n in self.layers.items() if n == name), None)
            if layer is None:
                layer = self._new_layer(name)
        head = t.record.lines[0].split(" ", 3)
        head[2] = str(layer)
        t.record.lines[0], t.layer = " ".join(head), layer
        return {"changed": [tid]}

    def track(self, tid: int) -> Track:
        if tid not in self.tracks:
            raise LayoutError(f"no track {tid}")
        return self.tracks[tid]

    def end(self, tid: int, n: int) -> Endpoint:
        t = self.track(tid)
        if not 1 <= n <= len(t.ends):
            raise LayoutError(f"track {tid} has endpoints 1 to {len(t.ends)}, not {n}")
        return t.ends[n - 1]

    def mate(self, t: Track, i: int) -> tuple[Track, int] | None:
        """The endpoint that endpoint i of t is joined to."""
        other = self.tracks.get(t.ends[i].joined)
        if not other:
            return None
        near = [(dist(e.pos, t.ends[i].pos), j) for j, e in enumerate(other.ends)
                if e.joined == t.id and not (other is t and j == i)]
        return (other, min(near)[1]) if near else None

    def open_ends(self) -> list[dict]:
        """Endpoints that nothing is joined to. A turntable's spare exits are not listed."""
        return [{**self._where(t, i), "part": t.name, "role": self.role(t)}
                for t in self.tracks.values() if not t.turntable
                for i, e in enumerate(t.ends) if e.joined is None]

    def free_exits(self, tid: int) -> list[dict]:
        """A turntable's exits that nothing is joined to."""
        t = self.track(tid)
        return [self._where(t, i) for i, e in enumerate(t.ends) if e.joined is None]

    @staticmethod
    def _where(t: Track, i: int) -> dict:
        e = t.ends[i]
        return {"track": t.id, "endpoint": i + 1, "x": round(e.pos[0], 4),
                "y": round(e.pos[1], 4), "angle": round(e.angle, 3)}

    # --- changes -------------------------------------------------------------
    def _editable(self):
        if self.version < 12:
            raise LayoutError("this file is in an older format; re-save it with XTrackCAD first")

    def _target(self, join_track, join_endpoint, x, y, angle) -> tuple[Point, float]:
        """Where the new track starts, and the heading it sets off in."""
        if join_track is not None:
            if x is not None or y is not None or angle is not None:
                raise LayoutError("give either a track to join or x, y and angle, not both")
            n = join_endpoint or 1
            e = self.end(join_track, n)
            if e.joined is not None:
                raise LayoutError(f"endpoint {n} of track {join_track} is already joined "
                                  f"to track {e.joined}")
            return e.pos, e.angle
        if x is None or y is None:
            raise LayoutError("give join_track and join_endpoint, or x, y and angle")
        return (x, y), norm(90.0 if angle is None else angle)

    def _add(self, track: Track, join) -> dict:
        at = next((n for n, r in enumerate(self.doc.records) if r.kind.startswith("END")),
                  len(self.doc.records))
        self.doc.records.insert(at, track.record)
        self.tracks[track.id] = track
        changed, near = {track.id}, []
        for i, e in enumerate(track.ends):
            best = None
            for other in self.tracks.values():
                for j, f in enumerate(other.ends):
                    if other is track or f.joined is not None:
                        continue
                    gap, kink = dist(e.pos, f.pos), abs(turn(e.angle, f.angle + 180))
                    if gap <= SNAP and kink <= SNAP_ANGLE:
                        rank = ((other.id, j + 1) != join, gap)
                        if best is None or rank < best[0]:
                            best = (rank, other, f)
                    elif gap <= 1.0 and kink <= 15:
                        near.append({"track": track.id, "endpoint": i + 1, "to_track": other.id,
                                     "to_endpoint": j + 1, "gap": round(gap, 4),
                                     "kink": round(kink, 3)})
            if best:
                _, other, f = best
                e.joined, f.joined = other.id, track.id
                if f.elevation is not None:
                    e.elevation = f.elevation
                other.save_ends()
                changed.add(other.id)
        track.save_ends()
        return {"track": track.id, "changed": sorted(changed), "near_misses": near}

    def _next_id(self):
        ids = [int(r.head[1]) for r in self.doc.records
               if r.kind not in ("", "VERSION", "LAYERS", "MAPSCALE") and r.kind not in FREE
               and len(r.head) > 1 and r.head[1].isdigit()]
        return max([0, *ids, *self.tracks]) + 1

    def add_part(self, query: "str | Part", leg=1, role="main", join_track=None, join_endpoint=None,
                 x=None, y=None, angle=None) -> dict:
        self._editable()
        part = query if isinstance(query, Part) else find_part(self.parts, query)
        if not 1 <= leg <= len(part.ends):
            raise LayoutError(f"{part.description} has endpoints 1 to {len(part.ends)}, not {leg}")
        pos, away = self._target(join_track, join_endpoint, x, y, angle)
        mine = part.ends[leg - 1]
        turned = norm(away + 180 - mine.angle)
        dx, dy = rotate(mine.pos, turned)
        origin = pos[0] - dx, pos[1] - dy
        ends = [Endpoint(transform(e.pos, origin, turned), norm(e.angle + turned))
                for e in part.ends]
        layer = self.layer_for(role)
        head = (f"TURNOUT {self._next_id()} {layer} {part.options} 0 0 {self.scale} 2 "
                f"{num(origin[0])} "
                f"{num(origin[1])} 0 {num(turned)} {quote(part.title)}")
        body = ["\tD 0.000000 0.000000"]
        for line in part.body:      # filled shapes have deeper-indented point lines
            indent = line[:len(line) - len(line.lstrip())] or "\t"
            body.append(indent + " ".join(tokens(line)))
        return self._add(Track.build(head, ends, body), (join_track, join_endpoint or 1))

    def add_cut_track(self, length: float, radius=None, direction="right", role="main",
                      join_track=None, join_endpoint=None, x=None, y=None, angle=None) -> dict:
        """A piece that is not in the library: straight, or curved when radius is given.

        A curve to the left has its endpoints the other way round: 2 is where it starts.
        """
        self._editable()
        if length <= 0 or (radius is not None and radius <= 0):
            raise LayoutError("length and radius must be above 0")
        if direction not in ("left", "right"):
            raise LayoutError("direction must be left or right")
        pos, away = self._target(join_track, join_endpoint, x, y, angle)
        back = norm(away + 180)
        if radius is None:
            spec, far, end = "0.000000 0.000000", polar(pos, length, away), away
        else:
            side = 1 if direction == "right" else -1
            sweep = math.degrees(length / radius)
            if sweep >= 360:
                raise LayoutError("a curve must be less than a full circle")
            center = polar(pos, radius, away + 90 * side)
            far = polar(center, radius, away - 90 * side + sweep * side)
            end = norm(away + sweep * side)
            spec = f"{num(center[0])} {num(center[1])} 0 {num(radius)} 0 0.000000 0.000000"
        layer = self.layer_for(role)
        head = (f"{'CURVE' if radius else 'STRAIGHT'} {self._next_id()} {layer} 0 0 0 "
                f"{self.scale} 2 {spec}")
        ends = [Endpoint(pos, back), Endpoint(far, end)]
        if radius and direction == "left":
            ends.reverse()      # XTrackCAD draws a curve clockwise from its first endpoint
        return self._add(Track.build(head, ends),
                         (join_track, join_endpoint or 1))

    def remove_track(self, tid: int) -> dict:
        self._editable()
        t = self.track(tid)
        changed = []
        for other in self.tracks.values():
            if other is not t and any(e.joined == tid for e in other.ends):
                for e in other.ends:
                    if e.joined == tid:
                        e.joined = None
                other.save_ends()
                changed.append(other.id)
        self.doc.records = [r for r in self.doc.records if r is not t.record]
        del self.tracks[tid]
        return {"removed": tid, "changed": changed}

    def set_elevation(self, tid: int, n: int, height: float | None) -> dict:
        self._editable()
        t, e = self.track(tid), self.end(tid, n)
        changed = [tid]
        e.elevation = height
        for i, other in enumerate(t.ends):
            if other is not e:
                if not t.turntable or other.elevation is None:
                    continue
                other.elevation = height        # a turntable is level, so they all move
            mate = self.mate(t, i)
            if mate:
                mate[0].ends[mate[1]].elevation = height
                mate[0].save_ends()
                changed.append(mate[0].id)
        t.save_ends()
        return {"changed": changed}

    # --- elevations ----------------------------------------------------------
    def elevations(self) -> dict[tuple[int, int], float]:
        """Height at each (track id, endpoint from 0).

        Heights that were set are fixed. Between them the track climbs evenly; a branch
        with no height of its own past a junction stays level with the junction. Track
        with no heights at all is at 0.
        """
        # Endpoints that must share a height: the two sides of a joint, and all the
        # endpoints of a turntable, which is level.
        node: dict[tuple[int, int], int] = {}
        for t in self.tracks.values():
            for i in range(len(t.ends)):
                if (t.id, i) in node:
                    continue
                n, stack = len(node), [(t, i)]
                while stack:
                    u, k = stack.pop()
                    if (u.id, k) in node:
                        continue
                    node[u.id, k] = n
                    m = self.mate(u, k)
                    if m:
                        stack.append(m)
                    if u.turntable:
                        stack += [(u, j) for j in range(len(u.ends))]
        fixed: dict[int, float] = {}
        links = defaultdict(list)
        for t in self.tracks.values():
            for i, e in enumerate(t.ends):
                if e.elevation is not None:
                    fixed[node[t.id, i]] = e.elevation
            for r in t.routes:
                a, b = node[t.id, r.a], node[t.id, r.b]
                if a != b and r.length > 0:
                    links[a].append((b, 1 / r.length))
                    links[b].append((a, 1 / r.length))
        height = dict(fixed)
        todo = set(node.values()) - set(fixed)
        while todo:
            first = min(todo)
            group, stack = {first}, [first]
            while stack:
                for b, _ in links[stack.pop()]:
                    if b not in fixed and b not in group:
                        group.add(b)
                        stack.append(b)
            todo -= group
            height.update(_settle(group, links, fixed))
        return {k: height[n] for k, n in node.items()}

    # --- paths ---------------------------------------------------------------
    def onward(self, t: Track, i: int, skip=frozenset()):
        """Routes through the track joined to endpoint i of t, starting at that joint."""
        m = self.mate(t, i)
        if m and m[0].id not in skip:
            for j in range(len(m[0].ends)):
                r = m[0].route(m[1], j) if j != m[1] else None
                if r:
                    yield r

    def path(self, tid: int, end: int, goal: int, skip=frozenset()) -> list[Route] | None:
        """Shortest run leaving track tid by endpoint `end` (from 0) that reaches track goal.

        It never reverses: a piece is always left by a different end from the one it was
        entered by. The routes returned start after tid and finish through goal.
        """
        queue, seen, n = [(0.0, 0, tid, end, [])], set(), 0
        while queue:
            d, _, at, i, way = heapq.heappop(queue)
            if way and at == goal:
                return way
            if (at, i) in seen:
                continue
            seen.add((at, i))
            for r in self.onward(self.tracks[at], i, skip):
                n += 1
                heapq.heappush(queue, (d + r.length, n, r.track.id, r.b, way + [r]))
        return None

    # --- reports -------------------------------------------------------------
    def parts_list(self) -> dict:
        library, cut = Counter(), []
        for t in self.tracks.values():
            if t.kind == "TURNOUT":
                library[t.title] += 1
            else:
                r = t.routes[0] if t.routes else None
                if t.turntable:
                    cut.append({"track": t.id, "kind": "turntable",
                                "diameter": round(2 * t.turntable[1], 3)})
                    continue
                cut.append({"track": t.id, "kind": t.kind.lower(),
                            "length": round(r.length, 3) if r else None,
                            "radius": round(r.min_radius, 3) if r and r.min_radius else None})
        rows = []
        for title, n in sorted(library.items()):
            maker, desc, number = (title.split("\t") + ["", ""])[:3]
            row = {"count": n, "maker": maker, "part": desc, "number": number}
            plain = Part(title, "", [], []).plain_number
            if plain:
                row.update(number=plain, note=f"plain version; {number} is the E-Z Command DCC "
                                              "version, with the same track and a decoder")
            rows.append(row)
        return {"parts": rows, "cut_pieces": cut}

    def bounds(self):
        pts = [p for t in self.tracks.values() for r in t.routes for p in r.points()]
        for t in self.tracks.values():
            if t.turntable:
                (x, y), radius = t.turntable
                pts += [(x - radius, y - radius), (x + radius, y + radius)]
        if not pts:
            return None
        xs, ys = zip(*pts)
        return min(xs), min(ys), max(xs), max(ys)


FREE = {"TITLE1", "TITLE2", "NOTE", "ROOMSIZE", "SCALE"}


def _settle(group, links, fixed) -> dict[int, float]:
    """Solve for heights where each joint is the length-weighted mean of its neighbors."""
    if not any(b in fixed for n in group for b, _ in links[n]):
        return dict.fromkeys(group, 0.0)
    # Sparse elimination, always removing the joint with the fewest links left.
    rows = {n: defaultdict(float) for n in group}
    rhs, diag = dict.fromkeys(group, 0.0), dict.fromkeys(group, 0.0)
    for n in group:
        for b, w in links[n]:
            diag[n] += w
            if b in fixed:
                rhs[n] += w * fixed[b]
            else:
                rows[n][b] += w
    order, left = [], set(group)
    heap = [(len(rows[n]), n) for n in group]
    heapq.heapify(heap)
    while heap:
        size, n = heapq.heappop(heap)
        if n not in left or size != len(rows[n]):
            continue
        left.discard(n)
        near = dict(rows[n])
        order.append((n, near, rhs[n], diag[n]))
        for b, w in near.items():
            f = w / diag[n]
            rhs[b] += f * rhs[n]
            diag[b] -= f * w
            del rows[b][n]
            for c, v in near.items():
                if c != b:
                    rows[b][c] += f * v
        for b in near:
            heapq.heappush(heap, (len(rows[b]), b))
    out: dict[int, float] = {}
    for n, near, r, d in reversed(order):
        out[n] = (r + sum(w * out[b] for b, w in near.items())) / d
    return out
