"""Draw a layout with cairo, as PNG or SVG. Faulty track is drawn in red."""
from __future__ import annotations

import io
import math

try:
    import cairo                # pycairo, which brings cairo with it on Windows
except ImportError:
    import cairocffi as cairo

from .geometry import Arc, Bezier, Line, heading, transform
from .layout import GAUGES, Layout, Track
from .xtcfile import tokens, unquote

MARGIN = 6.0            # inches of layout around the room
MAX_PIXELS = 40_000_000
RED, EDGE, TIE = (0.85, 0, 0), (0.69, 0.69, 0.69), (0.72, 0.55, 0.45)
TIE_LENGTH, TIE_WIDTH, TIE_SPACING = 1.25, 0.18, 0.6
TINT = {"main": (0.15, 0.1, 0.08), "climb": (0.55, 0.27, 0.07), "spur": (0.1, 0.35, 0.65),
        "siding": (0.1, 0.5, 0.25), "runaround": (0.1, 0.5, 0.25), "loop": (0.45, 0.2, 0.6),
        "industry": (0.1, 0.35, 0.65), "cassette": (0.5, 0.5, 0.1), "gate": (0.8, 0.45, 0)}


def _color(value: str):
    v = int(value)
    return (v >> 16 & 255) / 255, (v >> 8 & 255) / 255, (v & 255) / 255


def _shapes(lines: list[str]):
    """Yield (color, width, points or Arc, filled) for drawing-only segment lines."""
    i = 0
    while i < len(lines):
        t = tokens(lines[i])
        i += 1
        if not t:
            continue
        kind = t[0][0]
        if t[0] in ("L", "L2", "L3", "L4"):
            v = [float(x) for x in t[3:]]
            # L3 has a height after each point.
            a, b = ((v[0], v[1]), (v[3], v[4])) if t[0] in ("L3", "L4") else (
                (v[0], v[1]), (v[2], v[3]))
            yield _color(t[1]), float(t[2]), [a, b], False
        elif t[0] in ("A", "A3", "A4"):
            v = [float(x) for x in t[3:]]
            if t[0] != "A":
                del v[3]
            yield _color(t[1]), float(t[2]), Arc((v[1], v[2]), abs(v[0]), v[3], v[4]), False
        elif t[0] in ("G", "G3", "G4"):
            v = [float(x) for x in t[3:]]
            yield _color(t[1]), 0.0, Arc((v[1], v[2]), abs(v[0]), 0, 360), True
        elif kind in "FY" and t[0] in ("F", "F3", "F4", "Y", "Y3", "Y4"):
            n = int(t[3])
            pts = [tuple(float(x) for x in tokens(x)[:2]) for x in lines[i:i + n]]
            i += n
            if len(pts) > 1:
                yield _color(t[1]), float(t[2]), pts + pts[:1], kind == "F"


class Sheet:
    def __init__(self, layout: Layout, dpi: float, svg: bool, labels: bool):
        self.layout, self.dpi, self.labels = layout, dpi, labels
        self.room = layout.room
        self.k = layout.gauge / GAUGES["HO"]     # sizes below are for 16.5 mm gauge
        box = layout.bounds() or (0, 0, 0, 0)
        self.x0, self.y0 = min(0, box[0]) - MARGIN, min(0, box[1]) - MARGIN
        self.w = max(self.room[0], box[2]) + MARGIN - self.x0
        self.h = max(self.room[1], box[3]) + MARGIN - self.y0
        size = math.ceil(self.w * dpi), math.ceil(self.h * dpi)
        if not svg and size[0] * size[1] > MAX_PIXELS:
            raise ValueError(f"{size[0]} x {size[1]} pixels is too big; use a lower dpi")
        self.out = io.BytesIO()
        self.svg = svg
        self.surface = cairo.SVGSurface(self.out, *size) if svg else \
            cairo.ImageSurface(cairo.FORMAT_RGB24, *size)
        self.c = cairo.Context(self.surface)
        self.c.set_source_rgb(1, 1, 1)
        self.c.paint()
        self.c.set_line_cap(cairo.LINE_CAP_BUTT)

    def px(self, p):
        return (p[0] - self.x0) * self.dpi, (self.y0 + self.h - p[1]) * self.dpi

    def path(self, shape):
        self.c.new_path()
        if isinstance(shape, Arc):
            x, y = self.px(shape.center)
            # Compass angle a is cairo angle a - 90 on a y-down page.
            a = math.radians(shape.start - 90)
            b = math.radians(shape.start + shape.sweep - 90)
            draw = self.c.arc if shape.sweep >= 0 else self.c.arc_negative
            draw(x, y, max(shape.radius, 0) * self.dpi, a, b)
        else:
            pts = [shape.a, shape.b] if isinstance(shape, Line) else shape
            for i, p in enumerate(pts):
                (self.c.line_to if i else self.c.move_to)(*self.px(p))

    def stroke(self, shape, color, width):
        self.path(shape)
        self.c.set_source_rgb(*color)
        self.c.set_line_width(max(width * self.dpi, 1.3))
        self.c.stroke()

    def text(self, p, text, size, color=(0, 0, 0), center=True):
        self.c.set_source_rgb(*color)
        self.c.select_font_face("sans-serif")
        self.c.set_font_size(size)
        x, y = self.px(p)
        if center:
            e = self.c.text_extents(text)
            x, y = x - e[2] / 2 - e[0], y - e[3] / 2 - e[1]
        self.c.move_to(x, y)
        self.c.show_text(text)

    # --- content -------------------------------------------------------------
    def frame(self):
        w, h = self.room
        self.stroke([(0, 0), (w, 0), (w, h), (0, h), (0, 0)], (0, 0, 0), 0.15)
        for size, put in ((w, lambda v, d: ((v, 0), (v, -d))), (h, lambda v, d: ((0, v), (-d, v)))):
            every = 12 * max(1, round(size / 12 / 24))
            for n in range(0, int(size) + 1, every):
                a, b = put(n, 1.2)
                self.stroke([a, b], (0, 0, 0), 0.08)
                self.text(put(n, 2.8)[1], f"{n // 12}'", max(8, 1.6 * self.dpi))
        title = self.layout.doc.value("TITLE1")
        self.text((w / 2, self.y0 + self.h - MARGIN / 2), title, max(10, 2.4 * self.dpi))

    def scenery(self, record):
        h = record.head
        origin, angle = (0.0, 0.0), 0.0
        if record.kind == "STRUCTURE":
            at = next((i for i, x in enumerate(h) if x[0] == '"'), None)
            if at is None:
                return
            origin, angle = (float(h[8]), float(h[9])), float(h[at - 1])
        elif record.kind == "DRAW" and len(h) > 9:
            origin, angle = (float(h[6]), float(h[7])), float(h[9])
        self.shapes(record.lines[1:], origin, angle)

    def shapes(self, lines, origin, angle, color=None):
        for own, width, shape, filled in _shapes(lines):
            shape = shape.moved(origin, angle) if isinstance(shape, Arc) else [
                transform(p, origin, angle) for p in shape]
            if filled:
                self.path(shape)
                self.c.set_source_rgb(*(color or own))
                self.c.fill()
            else:
                self.stroke(shape, color or own, width)

    def track(self, t: Track, bad: bool):
        color = RED if bad else TINT[self.layout.role(t)]
        if t.kind == "TURNOUT":
            self.shapes(t.record.lines[1:], t.origin, t.angle)
        gauge, k = self.layout.gauge, self.k
        if t.kind == "TURNTABLE":
            self.stroke(Arc(*t.turntable, 0, 360), RED if bad else (0, 0, 0), 0.08 * k)
        self.ties(t)
        done = set()
        for way in t.drawn():
            for s in way:
                key = tuple(round(v, 3) for p in sorted((s.a, s.b)) for v in p)
                if key in done:
                    continue
                done.add(key)
                for side in (-gauge / 2, gauge / 2):
                    self.stroke(_beside(s, side), color, (0.14 if bad else 0.08) * k)
        if not t.routes and t.ends and not t.turntable:       # one-ended parts such as bumpers
            e = t.ends[0]
            dx, dy = heading(e.angle + 180)
            self.stroke([e.pos, (e.pos[0] + 2.5 * k * dx, e.pos[1] + 2.5 * k * dy)], color, gauge)
        for e in t.ends:
            dx, dy = heading(e.angle + 90)
            shut = e.joined is not None or t.turntable
            half = (0.5 if shut else 1.0) * k
            self.stroke([(e.pos[0] - dx * half, e.pos[1] - dy * half),
                         (e.pos[0] + dx * half, e.pos[1] + dy * half)],
                        EDGE if shut else RED if bad else (0, 0.45, 0.9), 0.08)

    def ties(self, t: Track):
        ways, k = t.drawn(), self.k
        if len(t.ends) == 1 and not t.turntable:        # bumpers: the track inward from the only joint
            dx, dy = heading(t.ends[0].angle + 180)
            x, y = t.ends[0].pos
            ways = [[Line((x, y), (x + 2.5 * k * dx, y + 2.5 * k * dy))]]
        for s in (s for way in ways for s in way):
            n = max(1, round(s.length / (TIE_SPACING * k)))
            for i in range(n):
                at = (i + 0.5) / n * s.length
                a, b = s.at(max(0, at - 0.05)), s.at(min(s.length, at + 0.05))
                d = math.hypot(b[0] - a[0], b[1] - a[1]) or 1
                half = TIE_LENGTH * k / 2
                ox, oy = (b[1] - a[1]) / d * half, -(b[0] - a[0]) / d * half
                x, y = s.at(at)
                self.stroke([(x - ox, y - oy), (x + ox, y + oy)], TIE, TIE_WIDTH * k)

    def names(self, t: Track):
        if t.turntable:
            (x, y), _ = t.turntable
        elif t.routes:
            s = max(t.routes[0].segs, key=lambda s: s.length)
            x, y = s.at(s.length / 2)
        else:
            x, y = t.ends[0].pos
        self.text((x, y + 1.5), str(t.id), max(7, 1.1 * self.dpi), (0.3, 0.3, 0.3))

    def bytes(self) -> bytes:
        if self.svg:
            self.surface.finish()
        else:
            self.surface.write_to_png(self.out)
        return self.out.getvalue()


def _beside(s, offset):
    """The segment moved sideways, to its right for a positive offset."""
    if isinstance(s, Bezier):
        return s.beside(offset)
    if isinstance(s, Arc):
        toward = -offset if s.sweep >= 0 else offset
        return Arc(s.center, s.radius + toward, s.start, s.sweep)
    dx, dy = s.b[0] - s.a[0], s.b[1] - s.a[1]
    n = math.hypot(dx, dy) or 1
    ox, oy = dy / n * offset, -dx / n * offset
    return Line((s.a[0] + ox, s.a[1] + oy), (s.b[0] + ox, s.b[1] + oy))


def render(layout: Layout, faults=(), dpi=10.0, fmt="png", labels=False) -> bytes:
    if fmt not in ("png", "svg"):
        raise ValueError("format must be png or svg")
    if not 1 <= dpi <= 200:
        raise ValueError("dpi must be between 1 and 200")
    sheet = Sheet(layout, dpi, fmt == "svg", labels)
    bad = {tid for f in faults for tid in f["tracks"]}
    for r in layout.doc.records:
        if r.kind in ("DRAW", "STRUCTURE", "BZRLIN"):
            sheet.scenery(r)
    sheet.frame()
    for t in sorted(layout.tracks.values(), key=lambda t: t.id in bad):
        sheet.track(t, t.id in bad)
    for r in layout.doc.records:
        h = r.head if r.kind == "TEXT" else []
        if len(h) > 9 and h[9][0] == '"':
            sheet.text((float(h[6]), float(h[7])), unquote(h[9]),
                       max(6, float(h[10]) / 72 * dpi) if len(h) > 10 else 10, center=False)
    if labels:
        for t in layout.tracks.values():
            sheet.names(t)
    for f in faults:
        x, y = sheet.px(f["at"])
        sheet.c.new_path()
        sheet.c.arc(x, y, 2.2 * dpi, 0, 2 * math.pi)
        sheet.c.set_source_rgb(*RED)
        sheet.c.set_line_width(max(1.5, 0.15 * dpi))
        sheet.c.stroke()
    return sheet.bytes()
