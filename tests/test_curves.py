"""Easements, Cornu and Bezier track: true shape, length and tightest radius."""
import asyncio
import math
from collections import Counter

import pytest
from test_mcp import OUT, agreement, real, server

from xtcmcp.checks import check
from xtcmcp.driver import XTrackCAD
from xtcmcp.geometry import Bezier, bearing, dist, transform, turn
from xtcmcp.layout import Endpoint, Layout, Track, load_library
from xtcmcp.library import installed_files
from xtcmcp.xtcfile import Record, XtcFile, num

SHARED = installed_files()
EXAMPLES = sorted((SHARED / "examples").glob("*.xtc")) if SHARED else []
ATLAS = SHARED / "params" / "HO-Atlas Code 100 Track.xtp" if SHARED else None
CORNUS = "Ondaville Franklin and Carolina RR"
installed = pytest.mark.skipif(not EXAMPLES, reason="XTrackCAD's files are not installed")


def add(lay, track, role="main"):
    head = track.record.lines[0].split(" ", 3)
    head[1], head[2] = str(lay._next_id()), str(lay.layer_for(role))
    track.record.lines[0] = " ".join(head)
    return lay._add(Track(track.record), None)["track"]


def bezier(lay, *p, role="main"):
    """Bezier track with these four control points."""
    ends = [Endpoint(p[0], bearing(p[1], p[0])), Endpoint(p[3], bearing(p[2], p[3]))]
    head = f"BEZIER 0 0 0 0 0.000000 {lay.scale} 2 " + " ".join(num(v) for q in p for v in q)
    return add(lay, Track.build(head + " 0 0.000000 0.000000", ends), role)


def easement(lay, radius, length, at, angle, left=False, role="main"):
    """Easement from straight at `at`, heading `angle`, into a curve of this radius."""
    end, slope = length * length / (6 * radius), math.degrees(math.atan(length / (2 * radius)))
    side = -1 if left else 1
    far = transform((side * end, length), at, angle)
    head = (f"JOINT 0 0 0 0 0 {lay.scale} 2 0.000000 {num(length)} {num(radius)} {num(length)} "
            f"0 {int(left)} 0 {num(at[0])} {num(at[1])} 0 {num(angle)} 0.000000 0.000000")
    return add(lay, Track.build(head, [Endpoint(at, angle + 180),
                                       Endpoint(far, (angle + side * slope) % 360)]), role)


# --- the shape itself --------------------------------------------------------
def test_a_bezier_drawn_as_a_quarter_circle_measures_like_one():
    k = 24 * 4 / 3 * math.tan(math.radians(90) / 4)
    b = Bezier((0, 0), (0, k), (24 - k, 24), (24, 24))
    assert b.length == pytest.approx(math.pi * 12, rel=1e-3)
    assert b.radius == pytest.approx(24, rel=0.01)
    assert dist(b.at(b.length / 2), (24 - 24 * math.sqrt(.5), 24 * math.sqrt(.5))) < 0.01


def test_the_tightest_point_is_found_between_samples():
    b = Bezier((0, 0), (30, 0), (30, 1), (0, 1))            # a hairpin, tightest in the middle
    assert b.tightest_at == pytest.approx(b.point(0.5), abs=1e-3)
    finest = min(1 / b._bend(i / 100_000) for i in range(100_001) if b._bend(i / 100_000))
    assert b.radius == pytest.approx(finest, rel=1e-6)
    m = b.moved((5, 7), 33)
    assert m.radius == pytest.approx(b.radius) and m.length == pytest.approx(b.length)
    assert b.reversed().radius == pytest.approx(b.radius)


def test_a_straight_bezier_has_no_radius():
    b = Bezier((0, 0), (4, 0), (8, 0), (12, 0))
    assert b.radius is None and b.length == pytest.approx(12) and len(b.points()) >= 2


@installed
def test_every_example_easement_meets_its_track():
    """All of XTrackCAD's own: the curve ends at the endpoints and leaves along their headings."""
    seen, kinks = Counter(), []
    for path in EXAMPLES:
        for r in XtcFile.read(path).records:
            if r.kind not in ("JOINT", "CORNU"):
                continue
            t = Track(r)
            assert not t.approximate, (path.stem, t.id)
            p = t.routes[0].points(0.02)
            kinks += [abs(turn(t.ends[0].angle, bearing(p[1], p[0]))),
                      abs(turn(t.ends[1].angle, bearing(p[-2], p[-1])))]
            seen[r.kind] += 1
    assert seen["JOINT"] > 400 and seen["CORNU"] > 200
    assert max(kinks) < 3.5 and sorted(kinks)[len(kinks) // 2] < 0.1


@installed
def test_a_cornu_between_straights_peaks_where_a_spiral_does():
    """Bending evenly up and back down, it must peak at twice its average bend."""
    path = next(p for p in EXAMPLES if p.stem == CORNUS)
    by = {r.head[1]: Track(r) for r in XtcFile.read(path).records if r.kind == "CORNU"}
    for tid in ("819", "1365"):
        t = by[tid]
        turned = math.radians(abs(turn(t.ends[1].angle, t.ends[0].angle + 180)))
        assert t.routes[0].min_radius == pytest.approx(t.routes[0].length / turned / 2, rel=0.06)


# --- the checks --------------------------------------------------------------
def flex_plan(radius=24.0, handle=24.0):
    """Atlas HO turnout, then flex track: an easement into a curve, and a Bezier S off the end.

    The easement and curve have this radius; a shorter handle makes the S tighter.
    """
    lay = Layout.new("Flex", 120, 60, load_library(ATLAS), "HO")
    part = next(p for p in lay.parts if "#6" in p.description and "Left" in p.description
                and len(p.ends) == 3)
    sw = lay.add_part(part, role="main", x=10, y=10, angle=90)["track"]
    e = lay.end(sw, 2)
    tid = easement(lay, radius, 12, e.pos, e.angle, left=True)
    e = lay.end(tid, 2)
    out = lay.add_cut_track(role="main", length=radius * 0.6, radius=radius, direction="left",
                            join_track=tid, join_endpoint=2)["track"]
    e = lay.end(out, 1)         # a left-hand curve starts at its endpoint 2

    def ahead(along, right=0.0):
        return transform((right, along), e.pos, e.angle)
    last = bezier(lay, e.pos, ahead(handle), ahead(40 - handle, 6), ahead(40, 6))
    return lay, tid, last


def radius_faults(lay):
    return [f for f in check(lay, "ho-default")["faults"] if f["rule"] == "minimum radius"]


@installed
def test_a_flex_track_plan():
    lay, tid, last = flex_plan()
    assert [lay.end(t, 1).joined is not None for t in (tid, last)] == [True, True]
    got = check(lay, "ho-default")
    assert got["approximated_tracks"] == [] and not any("straight" in n for n in got["notes"])
    assert radius_faults(lay) == []


@installed
def test_a_tight_easement_is_a_fault_at_its_tight_end():
    lay, tid, _ = flex_plan(radius=18)
    (f,) = radius_faults(lay)
    assert tid in f["tracks"] and f["value"] == pytest.approx(18, abs=0.01)     # the curve
    lay.remove_track(next(t for t in f["tracks"] if t != tid))
    (f,) = radius_faults(lay)               # now on its own
    assert f["tracks"] == [tid] and "easement, at its tightest" in f["message"]
    assert dist(f["at"], lay.end(tid, 2).pos) < 0.02
    # y = x^3 / 6RL bends at radius RL / x only where it is level; here it slopes 1 in 3.
    assert f["value"] == pytest.approx(18 * (1 + (12 / 36) ** 2) ** 1.5, abs=0.01)


@installed
def test_a_tight_bezier_is_a_fault_where_it_is_tight():
    lay, _, last = flex_plan(handle=38)
    (f,) = radius_faults(lay)
    assert f["tracks"] == [last] and "Bezier curve, at its tightest" in f["message"]
    s = lay.tracks[last].routes[0].segs[0]
    assert f["value"] == pytest.approx(s.radius, abs=1e-3) and f["value"] < 22
    assert dist(f["at"], s.tightest_at) < 0.02


def test_length_follows_the_curve():
    lay = Layout.new("x", 60, 60, [], "HO")
    tid = bezier(lay, (10, 10), (10, 40), (40, 40), (40, 10))
    t = lay.tracks[tid]
    assert t.routes[0].length > 1.9 * dist(t.ends[0].pos, t.ends[1].pos)
    assert lay.bounds()[3] == pytest.approx(32.5, abs=0.01)     # the top of the hump


def test_a_curve_that_misses_its_endpoints_is_not_trusted():
    lay = Layout.new("x", 60, 60, [], "HO")
    tid = bezier(lay, (10, 10), (20, 10), (30, 20), (40, 20))
    r = lay.tracks[tid].record
    bad = Track(Record(r.kind, [r.lines[0].replace("40.000000", "45.000000"), *r.lines[1:]]))
    assert bad.approximate and bad.routes[0].min_radius is None
    lay.tracks[tid] = bad
    got = check(lay, "ho-default")
    assert got["approximated_tracks"] == [tid] and any(str(tid) in n for n in got["notes"])


def cut_curves():
    lay = Layout.new("x", 96, 60, [], "HO")
    for direction, x in (("left", 20), ("right", 60)):
        lay.add_cut_track(length=20, radius=24, direction=direction, x=x, y=30, angle=90)
    return lay


def test_cut_curves_list_their_endpoints_clockwise():
    lay = cut_curves()
    assert [(t.routes[0].a, t.routes[0].b) for t in lay.tracks.values()] == [(0, 1), (0, 1)]
    left, right = lay.tracks.values()
    assert left.ends[1].pos == (20, 30) and right.ends[0].pos == (60, 30)
    joined = lay.add_cut_track(length=5, join_track=left.id, join_endpoint=1)
    assert left.ends[0].joined == joined["track"]


def test_a_left_hand_curve_from_an_older_version_is_repaired():
    lay = cut_curves()
    left = next(iter(lay.tracks.values()))
    good = list(left.record.lines)
    left.record.lines[1:3] = reversed(good[1:3])        # as 0.2.0 wrote it
    back = Layout(XtcFile.parse(lay.doc.dump()))
    assert back.tracks[left.id].record.lines == good
    assert back.tracks[left.id].routes[0].length == pytest.approx(20, abs=1e-4)


# --- and the real XTrackCAD --------------------------------------------------
def all_kinds(tmp_path):
    """The flex plan with three of the example Cornus beside it."""
    lay, *_ = flex_plan()
    path = next(p for p in EXAMPLES if p.stem == CORNUS)
    by = {r.head[1]: r for r in XtcFile.read(path).records if r.kind == "CORNU"}
    names = iter(range(3))
    for tid in ("819", "747", "1349"):
        old = Track(by[tid])
        x, y = old.ends[0].pos
        dx, dy = 40 + 25 * next(names) - x, 48 - y
        lines = []
        for n, line in enumerate(by[tid].lines):
            v = line.split()
            def shift(*at):
                for i in at:
                    v[i] = num(float(v[i]) + dx)
                    v[i + 1] = num(float(v[i + 1]) + dy)
            if n == 0:
                v[6] = "HO"
                shift(8, 14, *(i for i in (12, 18) if float(v[i - 1])))
            elif v[0] in ("T4", "E4"):
                if v[0] == "T4":
                    v[:2] = ["E4"]
                shift(1)
            elif v[0] == "W3":
                shift(3, 5, 7, 9)
            elif v[0] == "C":
                shift(4)
            elif v[0] == "S":
                shift(3, 5)
            lines.append(("" if n == 0 else "\t") + " ".join(v))
        add(lay, Track(Record("CORNU", lines)))
    return lay


@real
def test_xtrackcad_keeps_and_draws_the_same_curves(tmp_path):
    lay = all_kinds(tmp_path)
    assert not any(t.approximate for t in lay.tracks.values())
    (tmp_path / "curves.xtc").write_bytes(lay.doc.dump())
    with XTrackCAD(tmp_path / "curves.xtc", [ATLAS], "HO") as x:
        assert x.unexpected_windows() == []
        x.resave(tmp_path / "saved.xtc")
    back = Layout(XtcFile.read(tmp_path / "saved.xtc"))
    assert Counter(t.kind for t in back.tracks.values()) == Counter(
        t.kind for t in lay.tracks.values())
    for tid, t in lay.tracks.items():
        a, b = t.routes[0], back.tracks[tid].routes[0]
        assert a.length == pytest.approx(b.length, abs=0.01), t.kind
        assert (a.min_radius or 0) == pytest.approx(b.min_radius or 0, rel=0.01), t.kind

    async def go():
        async with server(tmp_path) as t:
            await t("open_layout", name="curves.xtc", libraries=[ATLAS.stem])
            ours = await t("render", show_faults=False)
            theirs = await t("xtrackcad_screenshot")
            OUT.mkdir(exist_ok=True)
            (OUT / "curves-render.png").write_bytes(ours)
            (OUT / "curves-xtrackcad.png").write_bytes(theirs)
            got = agreement(ours, theirs, pale=235)
            print("agreement", got)
            assert min(got) > 0.99
            # Control: the same plan with the Bezier drawn straight must not pass.
            last = next(x for x in lay.tracks.values() if x.kind == "BEZIER")
            await t("remove_track", track=last.id)
            assert min(agreement(await t("render", show_faults=False), theirs, pale=235)) < 0.99
    asyncio.run(go())


@real
def test_xtrackcad_draws_cut_curves_the_same(tmp_path):
    (tmp_path / "cut.xtc").write_bytes(cut_curves().doc.dump())

    async def go():
        async with server(tmp_path) as t:
            await t("open_layout", name="cut.xtc")
            ours = await t("render", show_faults=False)
            got = agreement(ours, await t("xtrackcad_screenshot"), pale=235)
            assert min(got) > 0.99, got
    asyncio.run(go())
