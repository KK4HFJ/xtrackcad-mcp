"""Turntables: from the libraries, and drawn by hand in XTrackCAD."""
import asyncio

import pytest
from test_mcp import OUT, agreement, real, server

from xtcmcp.benchwork import set_deck
from xtcmcp.checks import check, load_rules
from xtcmcp.geometry import dist, polar
from xtcmcp.layout import Endpoint, Layout, LayoutError, Track, load_library
from xtcmcp.library import installed_files
from xtcmcp.xtcfile import XtcFile

SHARED = installed_files()
PARAMS = SHARED / "params" if SHARED else None
installed = pytest.mark.skipif(not SHARED, reason="XTrackCAD's files are not installed")


def library(scale):
    return load_library(next(p for n in ("BachmannEZ", "Bachmann EZ") for p in PARAMS.glob(f"{scale}-{n}.xtp")))


def table(scale="HO", x=40, y=30, **more):
    """A layout with one E-Z Track turntable, lined up east to west, centered on x, y."""
    lay = Layout.new("x", 96, 60, library(scale), scale)
    part = {"HO": "46299", "N": "46799"}[scale]
    tid = lay.add_part(part, x=x, y=y, angle=90, **more)["track"]
    return lay, lay.track(tid)


def faults(lay, rule=None, rules="ho-default"):
    return [f for f in check(lay, rules)["faults"] if rule in (None, f["rule"])]


def hand_drawn(lay, at, radius, angles):
    """XTrackCAD's own kind, with exits at these angles."""
    head = (f"TURNTABLE {lay._next_id()} 0 0 0 0 {lay.scale} 2 {at[0]:.6f} {at[1]:.6f} 0 "
            f"{radius:.6f} 0")
    ends = [Endpoint(polar(at, radius, a), a) for a in angles]
    return lay.track(lay._add(Track.build(head, ends), None)["track"])


# --- the parts ---------------------------------------------------------------
@installed
@pytest.mark.parametrize("scale, number, exits, across, radius",
                         [("HO", "46299", 16, 7, 7.0), ("N", "46799", 12, 5, 3.75)])
def test_the_ez_track_turntables_can_be_placed(scale, number, exits, across, radius):
    lay, t = table(scale)
    assert len(t.ends) == exits and len(t.routes) == across
    assert t.turntable[1] == pytest.approx(radius, abs=1e-4)
    assert dist(t.turntable[0], (40 + radius, 30)) < 1e-4       # placed by its first exit
    assert t.record.head[3] == "512"            # the flag XTrackCAD's library gives it
    assert Track(XtcFile.parse(lay.doc.dump()).records[-2]).turntable == t.turntable


@installed
def test_every_turntable_in_the_libraries_loads():
    found, unlike = 0, []
    for f in sorted(PARAMS.glob("*.xtp")):
        for p in load_library(f):
            if not p.turntable:
                assert not p.options        # double slips and the like stay out
                continue
            found += 1
            lay = Layout.new("x", 99, 99, [p], "HO")
            t = lay.track(lay.add_part(p, x=40, y=40, angle=90)["track"])
            # XTrackCAD 5.3.0 draws Marklin 7186 with exits in one quarter only, none opposite.
            quarter = p.number == "7186" and len(p.ends) == 6
            if not t.turntable or len(t.routes) < (0 if quarter else 2):
                unlike.append(p.title)
    assert found >= 25 and not unlike


# --- joining -----------------------------------------------------------------
@installed
def test_track_runs_straight_across_between_opposite_exits():
    lay, t = table()
    a = lay.add_cut_track(10, join_track=t.id, join_endpoint=1)["track"]
    far = next(r for r in t.routes if 0 in (r.a, r.b))
    far = far.b if far.a == 0 else far.a
    b = lay.add_cut_track(10, join_track=t.id, join_endpoint=far + 1)["track"]
    assert [r.track.id for r in lay.path(a, 1 if lay.mate(lay.track(a), 1) else 0, b)] == [t.id, b]
    c = lay.add_cut_track(10, join_track=t.id, join_endpoint=2)["track"]
    assert lay.path(a, 0, c) is None            # 20 degrees round: not in line


@installed
def test_spare_exits_are_not_open_ends():
    lay, t = table()
    assert lay.open_ends() == [] and len(lay.free_exits(t.id)) == 16
    (f,) = faults(lay)
    assert f["rule"] == "open end" and "nothing is joined to the turntable" in f["message"]
    out = lay.add_part("44511", join_track=t.id, join_endpoint=1)["track"]
    assert len(lay.free_exits(t.id)) == 15
    (f,) = faults(lay)                          # only the far end of that straight
    assert f["tracks"] == [out]


@installed
def test_a_turntable_can_be_joined_to_track_that_is_there():
    lay, _ = table()
    lay = Layout.new("x", 96, 60, library("HO"), "HO")
    s = lay.add_part("44511", x=10, y=30, angle=90)["track"]
    got = lay.add_part("46299", leg=5, join_track=s, join_endpoint=2)["track"]
    assert lay.end(s, 2).joined == got and lay.end(got, 5).joined == s
    with pytest.raises(LayoutError, match="endpoints 1 to 16"):
        lay.add_part("46299", leg=17, x=0, y=0)


# --- height ------------------------------------------------------------------
@installed
def test_a_turntable_is_level():
    lay, t = table()
    out = lay.add_cut_track(20, join_track=t.id, join_endpoint=3)["track"]
    lay.set_elevation(t.id, 1, 4)
    z = lay.elevations()
    assert {z[t.id, i] for i in range(16)} == {4}
    lay.set_elevation(t.id, 9, 5)               # moves all of it, not one exit
    z = lay.elevations()
    assert {z[t.id, i] for i in range(16)} == {5} and not faults(lay, "level track")
    far = 1 if lay.mate(lay.track(out), 0) else 0
    lay.set_elevation(out, far + 1, 5.4)        # 2%, starting at the turntable
    (f,) = faults(lay, "vertical easement")
    assert f"the turntable, track {t.id}" in f["message"]


@installed
def test_exits_set_to_different_heights_are_a_fault():
    lay, t = table()
    t.ends[0].elevation, t.ends[4].elevation = 1, 2     # as a file could have them
    (f,) = faults(lay, "level track")
    assert f["tracks"] == [t.id] and f["value"] == 1


# --- room to turn ------------------------------------------------------------
@installed
def test_other_track_must_stay_clear_of_the_pit():
    lay, t = table(x=40, y=30)                  # center 47, 30, radius 7
    need = load_rules("ho-default")["track_centers"] / 2
    near = lay.add_cut_track(40, x=27, y=37.5, angle=90)["track"]
    (f,) = faults(lay, "turntable")
    assert f["tracks"] == [t.id, near] and f["value"] == pytest.approx(0.5, abs=0.01)
    assert dist(f["at"], (47, 37.5)) < 1
    lay.remove_track(near)
    through = lay.add_cut_track(40, x=27, y=32, angle=90)["track"]
    (f,) = faults(lay, "turntable")
    assert f["value"] == 0 and through in f["tracks"]
    assert not faults(lay, "overhead clearance") and not faults(lay, "track centers")
    lay.remove_track(through)
    lay.add_cut_track(40, x=27, y=37 + need + 0.01, angle=90)
    assert not faults(lay, "turntable")


@installed
def test_track_on_another_deck_may_cross_above_the_pit():
    lay, _ = table()
    over = lay.add_cut_track(40, x=27, y=32, angle=90)["track"]
    for n in (1, 2):
        lay.set_elevation(over, n, 3)           # 3 in up, less 1 in of deck: too low
    assert faults(lay, "turntable")
    for n in (1, 2):
        lay.set_elevation(over, n, 12)
    assert not faults(lay, "turntable")


@installed
def test_its_own_leads_are_not_in_the_way():
    lay, t = table()
    for exit_ in (1, 2, 3):
        e = (t.id, exit_)
        for _ in range(3):                      # short pieces, so several are near the pit
            got = lay.add_cut_track(0.5, join_track=e[0], join_endpoint=e[1])["track"]
            e = got, 2
    assert not faults(lay, "turntable")


@installed
def test_two_turntables_may_not_overlap():
    lay, t = table()
    u = lay.add_part("46299", x=50, y=30, angle=90)["track"]
    (f,) = faults(lay, "turntable")
    assert f["tracks"] == [t.id, u] and "overlap by 4.00 in" in f["message"]


@installed
def test_the_whole_turntable_must_fit_the_room_and_the_deck():
    lay, t = table(y=8)                         # its edge is 1 in from the wall
    (f,) = faults(lay, "room")
    assert "turntable's edge is 1.00 in from the wall" in f["message"]
    set_deck(lay, "Lower", [(0, 0.5), (96, 0.5)], [(0, 40), (96, 40)], 0)
    (f,) = faults(lay, "fascia")
    assert "turntable's edge is 0.50 in" in f["message"] and f["tracks"] == [t.id]


@installed
def test_a_turntable_is_not_taken_for_a_turnout_or_for_storage():
    lay, t = table()
    lay.add_cut_track(30, role="runaround", join_track=t.id, join_endpoint=1)
    got = check(lay, "ho-default")
    assert any("does not have a turnout at both ends" in f["message"] for f in got["faults"])
    assert [c["length"] for c in got["car_spots"]] == [30]


# --- drawn by hand -----------------------------------------------------------
def test_a_hand_drawn_turntable_is_treated_the_same():
    lay = Layout.new("x", 96, 60, [], "HO")
    t = hand_drawn(lay, (47, 30), 6, (270, 90, 0))
    assert len(t.routes) == 1 and t.routes[0].length == pytest.approx(12)
    a = lay.add_cut_track(10, join_track=t.id, join_endpoint=1)["track"]
    b = lay.add_cut_track(10, join_track=t.id, join_endpoint=2)["track"]
    assert [r.track.id for r in lay.path(a, 0, b)] == [t.id, b]
    got = check(lay, "ho-default")
    assert got["approximated_tracks"] == [] and not faults(lay, "turntable")
    assert {tuple(f["tracks"]) for f in got["faults"]} == {(a,), (b,)}      # their far ends
    assert lay.parts_list()["cut_pieces"][0] == {"track": t.id, "kind": "turntable", "diameter": 12}


def test_a_hand_drawn_turntable_with_no_exits_yet():
    from xtcmcp.render import render
    lay = Layout.new("x", 96, 60, [], "HO")
    t = hand_drawn(lay, (47, 2), 6, ())
    assert lay.bounds() == (41, -4, 53, 8)
    (f,) = faults(lay, "room")
    assert f["tracks"] == [t.id] and "outside the room" in f["message"]
    assert render(lay, labels=True)


# --- through the tools, and the real XTrackCAD --------------------------------
@installed
def test_the_tools_list_place_and_describe_one(tmp_path):
    async def go():
        async with server(tmp_path) as t:
            await t("new_layout", title="T", width=96, height=48, scale="HO")
            (p,) = (await t("list_parts", search="turntable"))["parts"]
            assert p["number"] == "46299" and len(p["endpoints"]) == 16
            got = await t("add_part", part="turntable", x=30, y=24, angle=90)
            assert got["open_endpoints"] == [] and len(got["free_exits"]) == 16
            (d,) = (await t("describe"))["tracks"]
            assert d["turntable"] == {"center": [37, 24], "diameter": 14} and d["length"] == 0
            assert (await t("parts_list"))["parts"][0]["number"] == "46299"
    asyncio.run(go())


def engine_terminal():
    """A turntable with a lead, four stalls, and a hand-drawn one beside it."""
    lay, t = table(x=34, y=30)
    lay.add_part("44511", join_track=t.id, join_endpoint=1)
    for n in (8, 9, 10, 11):
        lay.add_part("44511", role="spur", join_track=t.id, join_endpoint=n)
    u = hand_drawn(lay, (78, 14), 6, (270, 90, 0))
    for n in (1, 2, 3):
        lay.add_cut_track(8, role="spur", join_track=u.id, join_endpoint=n)
    return lay


@real
def test_xtrackcad_keeps_and_draws_turntables_the_same(tmp_path):
    from xtcmcp.driver import XTrackCAD
    lay = engine_terminal()
    path = tmp_path / "terminal.xtc"
    path.write_bytes(lay.doc.dump())
    with XTrackCAD(path, [], "HO", dpi=10) as app:
        assert not app.unexpected_windows()
        app.resave(tmp_path / "again.xtc")
    back = Layout(XtcFile.read(tmp_path / "again.xtc"))
    assert len(back.tracks) == len(lay.tracks)
    assert sorted(len(t.routes) for t in back.tracks.values() if t.turntable) == [1, 7]
    key = lambda f: (f["rule"], f["message"].split(" of track")[0], f["at"])        # noqa: E731
    assert sorted(map(key, faults(back))) == sorted(map(key, faults(lay)))

    async def go():
        async with server(tmp_path) as t:
            await t("open_layout", name="terminal.xtc")
            ours = await t("render", show_faults=False)
            theirs = await t("xtrackcad_screenshot")
            OUT.mkdir(exist_ok=True)
            (OUT / "turntables-render.png").write_bytes(ours)
            (OUT / "turntables-xtrackcad.png").write_bytes(theirs)
            got = agreement(ours, theirs, pale=235)
            print('agreement', got)
            assert min(got) > 0.98, got
    asyncio.run(go())
