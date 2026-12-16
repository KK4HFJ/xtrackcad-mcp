"""Tests 4 and 5: build with add_part, and check against the Chilkoot rules."""
import math

import pytest

from xtcmcp.checks import check, profile
from xtcmcp.driver import XTrackCAD, missing_programs
from xtcmcp.geometry import dist
from xtcmcp.layout import Layout, LayoutError, load_library
from xtcmcp.library import on30_path
from xtcmcp.xtcfile import XtcFile

PARTS = load_library(on30_path())
real = pytest.mark.skipif(bool(missing_programs()), reason="needs the real XTrackCAD")


def new(w=144, h=96):
    return Layout.new("Test", w, h, PARTS)


def run(lay, pieces, role="main", at=None, **start):
    """Lay pieces end to end. A piece is a part, (part, leg), or a dict for cut track."""
    for p in pieces:
        place = start if start else {"join_track": at[0], "join_endpoint": at[1]}
        start = {}
        if isinstance(p, dict):
            tid, out = lay.add_cut_track(role=role, **p, **place)["track"], 2
        else:
            name, leg = p if isinstance(p, tuple) else (p, 1)
            tid = lay.add_part(name, leg, role, **place)["track"]
            out = 2 if leg == 1 else 1
        at = (tid, out)
    return at


def oval(lay):
    end = ["44501"] * 6
    run(lay, ["44511", "44511", *end, "44511", "44511", *end], x=19, y=37, angle=90)


# --- test 4: the WP&Y set's 56 x 38 in oval ----------------------------------
def test_oval_closes():
    lay = new()
    oval(lay)
    assert len(lay.tracks) == 16
    assert lay.open_ends() == []
    for t in lay.tracks.values():
        for i, e in enumerate(t.ends):
            other, j = lay.mate(t, i)
            assert dist(e.pos, other.ends[j].pos) < 0.01
    box = lay.bounds()
    # Track centers span 54 x 36; the 2 in wide roadbed makes it 56 x 38.
    assert box[2] - box[0] == pytest.approx(54, abs=0.01)
    assert box[3] - box[1] == pytest.approx(36, abs=0.01)
    assert {(r["number"], r["count"]) for r in lay.parts_list()["parts"]} == {
        ("44511/44411", 4), ("44501/44401", 12)}


@real
def test_oval_opens_in_xtrackcad(tmp_path):
    lay = new()
    oval(lay)
    (tmp_path / "oval.xtc").write_bytes(lay.doc.dump())
    with XTrackCAD(tmp_path / "oval.xtc") as x:
        assert x.unexpected_windows() == []
        x.resave(tmp_path / "saved.xtc")
        assert x.log_text() == ""
    back = Layout(XtcFile.read(tmp_path / "saved.xtc"))
    assert len(back.tracks) == 16 and back.open_ends() == []


def test_missing_piece_leaves_two_open_ends():
    lay = new()
    oval(lay)
    lay.remove_track(8)
    assert len(lay.open_ends()) == 2


# --- test 5: four deliberate faults, and the same layout without them --------
def switching_layout(faulty: bool) -> Layout:
    """Run-around on a main line, a climb, a curve and a spur; faults can be switched on."""
    lay = new(260, 96)
    angle, r = 9.594076, 34.905365
    back = {"length": math.radians(angle) * r, "radius": r}
    # Main line through the run-around: #6 left turnout, straight, #6 right turnout backward.
    west = run(lay, ["44511"], x=12, y=40, angle=90)
    run(lay, ["44591"], at=(west[0], 1))                            # bumper
    sw = lay.add_part("44135", join_track=west[0], join_endpoint=2)["track"]
    # 7.5 in along the diverging line first, to bring the tracks over 3 in apart.
    a = run(lay, [{"length": 7.5}, {**back, "direction": "right"}], "runaround", (sw, 3))
    assert lay.end(*a).pos[1] - 40 > 3
    inner = 18.0 if faulty else 36.0
    a = run(lay, [{"length": inner}], "runaround", a)
    a = run(lay, [{**back, "direction": "right"}, {"length": 7.5}], "runaround", a)
    ne = lay.add_part("44136", leg=3, join_track=a[0], join_endpoint=2)["track"]
    gap = lay.end(ne, 2).pos[0] - lay.end(sw, 2).pos[0]
    done = lay.add_cut_track(gap, join_track=sw, join_endpoint=2)
    assert lay.end(done["track"], 2).joined == ne
    # East: straight, a spur turnout, a climb, then a curve at the top.
    e = run(lay, ["44511"], at=(ne, 1))
    spur_sw = lay.add_part("44133", join_track=e[0], join_endpoint=2)["track"]
    s = run(lay, ["44511", "44511"], "spur", (spur_sw, 3))
    run(lay, ["44591"], "spur", s)
    foot = run(lay, ["44511"], at=(spur_sw, 2))
    e = run(lay, ["44584"], "climb", foot)
    lay.set_elevation(foot[0], foot[1], 0)
    lay.set_elevation(e[0], e[1], 36 * (0.04 if faulty else 0.03))
    e = run(lay, ["44511"], at=e)
    lay.set_elevation(e[0], e[1], 36 * (0.04 if faulty else 0.03))
    e = run(lay, ["44503"] * 4 if faulty else ["44519"] * 5, at=e)
    run(lay, ["44591"], at=e)
    if faulty:
        lay.set_elevation(spur_sw, 3, 0)
        lay.set_elevation(s[0], s[1], 0.36)
    return lay


def test_the_four_faults_are_found():
    got = check(switching_layout(True))
    for f in got["faults"]:
        print(f)
    assert sorted(f["rule"] for f in got["faults"]) == [
        "level track", "minimum radius", "ruling grade", "run-around"]
    by = {f["rule"]: f for f in got["faults"]}
    assert by["minimum radius"]["value"] == 22 and len(by["minimum radius"]["tracks"]) == 4
    assert by["ruling grade"]["value"] == pytest.approx(4.0, abs=0.01)
    assert by["run-around"]["value"] == pytest.approx(30, abs=1)
    assert by["level track"]["value"] == pytest.approx(2.0, abs=0.01)


def test_the_clean_version_has_none():
    assert check(switching_layout(False))["faults"] == []


# --- each remaining rule, on its own -----------------------------------------
def rules_hit(lay):
    return sorted(f["rule"] for f in check(lay)["faults"])


def closed_run(lay, pieces, role="main", **start):
    end = run(lay, pieces, role, **start)
    first = end[0] - len(pieces) + 1
    run(lay, ["44591"], role, (first, 1))
    run(lay, ["44591"], role, end)
    return first, end


@pytest.mark.parametrize("apart,expect", [(2.9, ["track centers"]), (3.0, [])])
def test_track_centers(apart, expect):
    lay = new()
    closed_run(lay, ["44511"] * 3, x=20, y=20, angle=90)
    closed_run(lay, ["44511"] * 3, x=20, y=20 + apart, angle=90)
    assert rules_hit(lay) == expect


@pytest.mark.parametrize("height,expect", [(3.9, ["overhead clearance"]), (4.0, [])])
def test_overhead_clearance(height, expect):
    lay = new()
    closed_run(lay, ["44511"] * 3, x=20, y=30, angle=90)
    first, end = closed_run(lay, ["44511"] * 3, x=33, y=15, angle=0)
    lay.set_elevation(first, 1, height)
    lay.set_elevation(end[0], 2, height)
    assert rules_hit(lay) == expect


def test_curve_counts_toward_the_grade():
    # 2.5% on a 28 in curve feels like 2.5 + 32/28 = 3.64%.
    lay = new()
    first, end = closed_run(lay, ["44506"] * 3, x=30, y=60, angle=90)
    length = 3 * math.radians(18) * 28
    lay.set_elevation(first, 1, 0)
    lay.set_elevation(end[0], 2, length * 0.025)
    assert rules_hit(lay) == ["ruling grade"]
    lay.set_elevation(end[0], 2, length * 0.023)
    assert rules_hit(lay) == []


def test_open_ends_are_reported_unless_cassette():
    lay = new()
    run(lay, ["44511"], x=20, y=20, angle=90)
    assert rules_hit(lay) == ["open end", "open end"]
    lay = new()
    run(lay, ["44511"], "cassette", x=20, y=20, angle=90)
    assert rules_hit(lay) == []


def test_tight_curve_is_allowed_on_a_spur():
    for role, expect in (("main", ["minimum radius"]), ("spur", []), ("loop", [])):
        lay = new()
        closed_run(lay, ["44501"] * 2, role, x=30, y=50, angle=90)
        assert rules_hit(lay) == expect


def test_profile_and_bad_requests():
    lay = switching_layout(False)
    climb = next(t.id for t in lay.tracks.values() if lay.role(t) == "climb")
    p = profile(lay, 1, 2, climb)
    assert p["rise"] == pytest.approx(1.08) and p["steepest"] == pytest.approx(3.0)
    with pytest.raises(LayoutError, match="matches"):
        lay.add_part("turnout", x=1, y=1)
    with pytest.raises(LayoutError, match="already joined"):
        lay.add_part("44511", join_track=1, join_endpoint=2)


@real
@pytest.mark.parametrize("faulty", [True, False])
def test_heights_agree_with_xtrackcad(faulty, tmp_path):
    """XTrackCAD writes the height it works out for every joint. Ours must match."""
    lay = switching_layout(faulty)
    (tmp_path / "a.xtc").write_bytes(lay.doc.dump())
    with XTrackCAD(tmp_path / "a.xtc") as x:
        assert x.unexpected_windows() == []
        x.resave(tmp_path / "b.xtc")
        assert x.log_text() == ""
    back, z = Layout(XtcFile.read(tmp_path / "b.xtc")), lay.elevations()
    assert back.tracks.keys() == lay.tracks.keys()
    for t in lay.tracks.values():
        # The last number on an endpoint line is the height at the middle of the track.
        theirs = float(back.tracks[t.id].ends[0].tail[-1])
        ours = [z[t.id, i] for i in range(len(t.ends))]
        assert sum(ours) / len(ours) == pytest.approx(theirs, abs=0.001), t.name
