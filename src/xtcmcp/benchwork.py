"""Deck outlines: each deck's fascia (front edge), backdrop (back edge) and access spots.

They are kept in the layout as XTrackCAD's own drawn lines, on layers such as
"Benchwork lower fascia (36 in)" and "Benchwork climb backdrop (36 to 54 in)", so XTrackCAD
shows them and saves them. The heights in the name are the railheads that the deck carries.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .geometry import Point, dist, point_to_segment, transform
from .layout import Layout, LayoutError
from .xtcfile import Record, num, tokens

KINDS = ("reach-through opening", "removable scenery")
NAME = re.compile(r"Benchwork (.+) (fascia|backdrop|" + "|".join(KINDS)
                  + r") \(([\d.]+)(?: to ([\d.]+))? in\)")
COLORS = {"fascia": 0x8B4513, "backdrop": 0x1F4E79, KINDS[0]: 0x2E8B57, KINDS[1]: 0x2E8B57}
WIDTH = 0.25
SIDES = 72                  # a round opening is drawn as a polygon with this many sides


@dataclass
class Deck:
    name: str
    low: float              # railhead heights it carries
    high: float
    fascia: list[Point] = field(default_factory=list)
    backdrop: list[Point] = field(default_factory=list)
    access: list[tuple[str, list[Point]]] = field(default_factory=list)
    drawings: list[Record] = field(default_factory=list, compare=False, repr=False)  # each spot's record

    @property
    def outline(self) -> list[Point]:
        """Along the backdrop and back along the fascia, whichever way each was drawn."""
        f = self.fascia
        if dist(self.backdrop[-1], f[0]) + dist(self.backdrop[0], f[-1]) > \
                dist(self.backdrop[-1], f[-1]) + dist(self.backdrop[0], f[0]):
            f = f[::-1]
        return [*self.backdrop, *f]

    def spot(self, p: Point) -> str | None:
        """The kind of access there is at p, if any."""
        return next((kind for kind, shape in self.access if within(p, shape)), None)


def to_line(p: Point, line: list[Point]) -> float:
    return min(point_to_segment(p, a, b) for a, b in zip(line, line[1:]))


def within(p: Point, shape: list[Point], edge=0.05) -> bool:
    """Whether p is inside a closed shape, or within `edge` of its border."""
    ring = [*shape, shape[0]]
    if to_line(p, ring) <= edge:
        return True
    odd = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:]):
        if (ay > p[1]) != (by > p[1]) and p[0] < ax + (p[1] - ay) * (bx - ax) / (by - ay):
            odd = not odd
    return odd


def drawn_lines(layout: Layout, layer: int) -> list[list[Point]]:
    """The polylines drawn on a layer, one for each drawing record."""
    return [pts for _, pts in drawn(layout, layer)]


def drawn(layout: Layout, layer: int) -> list[tuple[Record, list[Point]]]:
    """Each drawing record on a layer, with its polyline."""
    out = []
    for r in layout.doc.records:
        h = r.head if r.kind == "DRAW" else []
        if len(h) < 10 or int(h[2]) != layer:
            continue
        origin, angle, pts = (float(h[6]), float(h[7])), float(h[9]), []
        for t in map(tokens, r.lines[1:]):
            if not t or not re.fullmatch(r"L[234]?", t[0]):
                continue
            v = [float(x) for x in t[3:]]
            ends = [(v[0], v[1]), (v[3], v[4]) if t[0] in ("L3", "L4") else (v[2], v[3])]
            pts += [transform(p, origin, angle) for p in (ends if not pts else ends[1:])]
        if pts:
            out.append((r, pts))
    return out


def decks(layout: Layout) -> list[Deck]:
    """The decks that have both a fascia and a backdrop."""
    found: dict[str, Deck] = {}
    for layer, name in layout.layers.items():
        m = NAME.fullmatch(name)
        lines = drawn(layout, layer) if m else []
        if not lines:
            continue
        low = float(m[3])
        d = found.setdefault(m[1], Deck(m[1], low, float(m[4] or low)))
        if m[2] in KINDS:
            d.access += [(m[2], shape) for _, shape in lines]
            d.drawings += [r for r, _ in lines]
        else:
            setattr(d, m[2], [p for _, line in lines for p in line])
    return [d for d in found.values() if d.fascia and d.backdrop]


def draw_line(layout: Layout, layer_name: str, color: int, pts: list[Point]):
    """Add a drawn polyline on a layer, which is made if it is not there."""
    layer = next((i for i, n in layout.layers.items() if n == layer_name), None)
    if layer is None:
        layer = layout._new_layer(layer_name)
    lines = [f"DRAW {layout._next_id()} {layer} 0 0 0 0.000000 0.000000 0 0.000000"]
    lines += [f"\tL3 {color} {num(WIDTH)} {num(a[0])} {num(a[1])} 0 {num(b[0])} {num(b[1])} 0"
              for a, b in zip(pts, pts[1:])]
    records = layout.doc.records
    at = next((n for n, r in enumerate(records) if r.kind.startswith("END")), len(records))
    records.insert(at, Record("DRAW", [*lines, "\tEND$SEGS"]))


def _draw(layout: Layout, deck: str, what: str, low: float, high: float, pts: list[Point]):
    span = f"{low:g} in" if low == high else f"{low:g} to {high:g} in"
    name = f"Benchwork {deck} {what} ({span})"
    draw_line(layout, name, COLORS[what], pts)


def _erase(layout: Layout, deck: str):
    gone = {i for i, n in layout.layers.items() if (m := NAME.fullmatch(n)) and m[1] == deck}
    layout.doc.records = [r for r in layout.doc.records
                          if r.kind != "DRAW" or int(r.head[2]) not in gone]


def set_deck(layout: Layout, deck: str, fascia, backdrop, low: float, high: float | None = None):
    """Draw a deck's front and back edges, replacing any it has, access spots included."""
    layout._editable()
    high = low if high is None else high
    if not re.fullmatch(r"\w+(?: \w+)*", deck):
        raise LayoutError("a deck's name must be plain words, such as lower or upper")
    if high < low:
        raise LayoutError("railhead_to must not be below railhead")
    edges = []
    for name, line in (("fascia", fascia), ("backdrop", backdrop)):
        if len(line) < 2 or any(len(p) != 2 for p in line):
            raise LayoutError(f"the {name} needs at least two points, each [x, y]")
        edges.append([(float(x), float(y)) for x, y in line])
    _erase(layout, deck)
    for name, line in zip(("fascia", "backdrop"), edges):
        _draw(layout, deck, name, low, high, line)


def circle(shape: list[Point]) -> tuple[Point, float] | None:
    """The centre and diameter, if the shape is a round opening as add_access draws one."""
    ring = shape[:-1] if len(shape) > 1 and dist(shape[0], shape[-1]) < 1e-6 else shape
    if len(ring) != SIDES:
        return None
    c = (sum(p[0] for p in ring) / SIDES, sum(p[1] for p in ring) / SIDES)
    radii = [dist(c, p) for p in ring]
    if max(radii) - min(radii) > 1e-3 * max(radii):
        return None
    return c, 2 * max(radii)


def _deck(layout: Layout, deck: str) -> Deck:
    d = next((d for d in decks(layout) if d.name == deck), None)
    if not d:
        raise LayoutError(f"no deck called {deck!r}; use set_benchwork first")
    return d


def add_access(layout: Layout, deck: str, kind: str, x: float, y: float,
               width: float | None = None, depth: float | None = None, *,
               diameter: float | None = None, replace: bool = False):
    """Mark where the track can be reached: a rectangle given by its southwest corner and its
    width and depth, or with a diameter, a round opening centred on x, y.

    With replace, the deck's other access spots are removed first."""
    layout._editable()
    if kind not in KINDS:
        raise LayoutError(f"kind must be {' or '.join(KINDS)}")
    if diameter is None:
        if width is None or depth is None:
            raise LayoutError("give width and depth for a rectangle, or a diameter for a round opening")
        if width <= 0 or depth <= 0:
            raise LayoutError("width and depth must be above 0")
        shape = [(x, y), (x + width, y), (x + width, y + depth), (x, y + depth), (x, y)]
    else:
        if width is not None or depth is not None:
            raise LayoutError("give either a diameter or a width and depth, not both")
        if diameter <= 0:
            raise LayoutError("diameter must be above 0")
        r = diameter / 2
        shape = [(x + r * math.sin(2 * math.pi * i / SIDES), y + r * math.cos(2 * math.pi * i / SIDES))
                 for i in range(SIDES)]
        shape.append(shape[0])
    d = _deck(layout, deck)
    if replace:
        _remove(layout, d.drawings)
    _draw(layout, deck, kind, d.low, d.high, shape)


def remove_access(layout: Layout, deck: str, index: int):
    """Remove one access spot, numbered from 1 in the order decks() lists them."""
    layout._editable()
    d = _deck(layout, deck)
    if not 1 <= index <= len(d.drawings):
        have = f"1 to {len(d.drawings)}" if d.drawings else "none"
        raise LayoutError(f"the {deck} deck has no access spot {index}; it has {have}")
    _remove(layout, [d.drawings[index - 1]])


def _remove(layout: Layout, records: list[Record]):
    gone = {id(r) for r in records}
    layout.doc.records = [r for r in layout.doc.records if id(r) not in gone]
