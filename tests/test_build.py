"""Tests 4 and 5: build with add_part, and check against the Chilkoot rules."""
import math

import pytest

from xtcmcp.benchwork import add_access, circle, decks, remove_access, set_deck
from xtcmcp.checks import check, load_rules, profile
from xtcmcp.easements import mark as ease
from xtcmcp.driver import XTrackCAD, missing_programs
from xtcmcp.geometry import dist
from xtcmcp.layout import Layout, LayoutError, load_library
from xtcmcp.library import on30_path
from xtcmcp.stock import close_gap, straight_run
from xtcmcp.xtcfile import XtcFile

PARTS = load_library(on30_path())
RULES = load_rules("cmt")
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
    # Main line through the run-around: #5 left turnout, straight, #5 right turnout backward.
    west = run(lay, ["44511"], x=12, y=40, angle=90)
    run(lay, ["44591"], at=(west[0], 1))                            # bumper
    sw = lay.add_part("44132", join_track=west[0], join_endpoint=2)["track"]
    e = run(lay, ["44584", "44512", "44512"] if faulty else ["44584", "44584"], at=(sw, 2))
    ne = lay.add_part("44133", leg=2, join_track=e[0], join_endpoint=e[1])["track"]
    # The run-around's length is the fault wanted, so only the other rules guide the search.
    got = close_gap(lay, (sw, 3), (ne, 3), "runaround", {**RULES, "runaround_clear": 0})
    assert got["closed"]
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
    ease(lay, RULES, 12)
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
    assert switching_layout(True).parts_list()["cut_pieces"] == []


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


def crossing_tracks(rails):
    """Level track with another crossing over it; returns the piece that is above."""
    lay = new()
    closed_run(lay, ["44511"] * 3, x=20, y=30, angle=90)
    first, end = closed_run(lay, ["44511"] * 3, x=33, y=15, angle=0)
    lay.set_elevation(first, 1, rails)
    lay.set_elevation(end[0], 2, rails)
    return lay, first + 1


@pytest.mark.parametrize("rails,expect", [
    (4.5, ["overhead clearance"]),      # over 4 in railhead to railhead, but not under the deck
    (3.99 + RULES["deck_thickness_in"], ["overhead clearance"]),
    (4.0 + RULES["deck_thickness_in"], []),
    (18, [])])                          # the Chilkoot's decks
def test_overhead_clearance_is_measured_under_the_deck(rails, expect):
    lay, _ = crossing_tracks(rails)
    faults = check(lay)["faults"]
    assert [f["rule"] for f in faults] == expect
    if faults:
        assert faults[0]["value"] == pytest.approx(max(0, rails - RULES["deck_thickness_in"]))
        assert faults[0]["value"] < 4


def test_a_bridge_can_have_its_own_thickness():
    assert RULES["deck_thickness_in"] == 5
    lay, above = crossing_tracks(5.5)
    assert rules_hit(lay) == ["overhead clearance"]
    lay.set_deck(above, 1.5)
    assert rules_hit(lay) == []
    back = Layout(XtcFile.parse(lay.doc.dump()), PARTS)         # kept when saved
    assert back.deck(back.track(above)) == 1.5 and back.role(back.track(above)) == "main"
    assert rules_hit(back) == []
    lay.set_deck(above, 1.6)
    assert rules_hit(lay) == ["overhead clearance"]
    lay.set_deck(above, None)
    assert lay.deck(lay.track(above)) is None and rules_hit(lay) == ["overhead clearance"]


def test_setting_the_lower_track_does_not_help():
    lay, _ = crossing_tracks(5.5)
    lay.set_deck(2, 1.5)
    assert rules_hit(lay) == ["overhead clearance"]


def test_one_thin_bridge_does_not_excuse_another_crossing():
    lay, above = crossing_tracks(5.5)
    first, end = closed_run(lay, ["44511"] * 3, x=42, y=15, angle=0)
    lay.set_elevation(first, 1, 5.5)
    lay.set_elevation(end[0], 2, 5.5)
    lay.set_deck(above, 1.5)
    faults = check(lay)["faults"]
    assert [f["rule"] for f in faults] == ["overhead clearance"] and first + 1 in faults[0]["tracks"]


@real
def test_xtrackcad_keeps_the_bridge_thickness(tmp_path):
    lay, above = crossing_tracks(5.5)
    lay.set_deck(above, 1.5)
    (tmp_path / "a.xtc").write_bytes(lay.doc.dump())
    with XTrackCAD(tmp_path / "a.xtc") as x:
        assert x.unexpected_windows() == []
        x.resave(tmp_path / "b.xtc")
        assert x.log_text() == ""
    back = Layout(XtcFile.read(tmp_path / "b.xtc"), PARTS)
    assert back.deck(back.track(above)) == 1.5 and rules_hit(back) == []


@pytest.mark.parametrize("x,y,angle,expect", [
    (3.3, 50, 0, ["room"]), (3.33, 50, 0, []),              # along the west wall, 3 in to the rail
    (140.7, 50, 0, ["room"]), (140.67, 50, 0, []),          # east
    (50, 3.3, 90, ["room"]), (50, 92.7, 90, ["room"]),      # south and north
    (-5, 50, 0, ["room"]),                                  # wholly outside
    (20, 50, 270, ["room"])])                               # through the west wall
def test_track_must_stay_in_the_room(x, y, angle, expect):
    lay = new()
    closed_run(lay, ["44511"] * 3, x=x, y=y, angle=angle)
    faults = check(lay)["faults"]
    assert [f["rule"] for f in faults] == expect            # one fault for the whole run


def test_a_curve_that_bulges_through_the_wall_is_found():
    lay = new()                                             # both ends are inside the room
    closed_run(lay, ["44519"] * 10, x=30, y=40, angle=270)
    assert rules_hit(lay) == []
    lay = new()
    closed_run(lay, ["44519"] * 10, x=20, y=40, angle=270)
    (fault,) = check(lay)["faults"]
    assert fault["rule"] == "room" and fault["value"] == pytest.approx(-6.325, abs=0.01)


def test_track_outside_the_room_fails_with_benchwork_too():
    lay = on_deck(20, 36, rails=10)
    run(lay, ["44511"] * 2, x=8, y=80, angle=270)           # through the west wall
    for t in lay.tracks:
        lay.set_elevation(t, 1, 36)
    (fault,) = [f for f in check(lay)["faults"] if f["rule"] == "room"]
    assert fault["value"] == pytest.approx(-10.325, abs=0.01)


def test_deck_edges_must_be_inside_the_room():
    lay = on_deck(20, 36, backdrop=-2, rails=10)
    (fault,) = check(lay)["faults"]
    assert fault["rule"] == "room" and "backdrop" in fault["message"] and fault["value"] == -2


def test_the_wall_is_the_backdrop_where_no_deck_is_drawn():
    lay = on_deck(20, 36, rails=10)
    closed_run(lay, ["44511"] * 3, x=141.5, y=30, angle=0)          # at height 0: no deck there
    (fault,) = check(lay)["faults"]
    assert fault["rule"] == "room" and fault["value"] == pytest.approx(2.175, abs=0.01)


# --- vertical easements -------------------------------------------------------
def hill(before, up, after, gate=False):
    """Level track, 3% up, level track; a turnout before it and a turnout or gate after."""
    lay = new(260, 96)
    a = lay.add_part("44135", leg=2, x=20, y=40, angle=90)["track"]     # points to the east
    foot = run(lay, straight(before), at=(a, 1))
    top = run(lay, straight(up), "climb", foot)
    lay.set_elevation(*foot, 0)
    lay.set_elevation(*top, 0.03 * up)
    end = run(lay, straight(after), at=top)
    if gate:
        end = run(lay, ["44584"], "gate", end)
    else:
        end = (lay.add_part("44135", join_track=end[0], join_endpoint=end[1])["track"], 2)
    lay.set_elevation(*end, 0.03 * up)
    return lay


def straight(length):
    return [m.part.number.split("/")[0] for m in straight_run(PARTS, length)] if length else []


def eased(lay):
    return [f for f in check(lay)["faults"] if f["rule"] == "vertical easement"]


def test_a_kink_is_a_fault_until_it_is_eased():
    lay = hill(9, 36, 9)
    # The turnout starts at 20 and is 15.5 long, then 9 level, then 36 up.
    assert [f["at"][0] for f in eased(lay)] == pytest.approx([44.5, 80.5], abs=0.01)
    assert all("kink" in f["message"] for f in eased(lay))
    ease(lay, RULES, 9)
    assert [f["value"] for f in eased(lay)] == pytest.approx([9, 9], abs=0.01)
    ease(lay, RULES, 12)
    assert eased(lay) == []


@pytest.mark.parametrize("before,up,after,gate,expect", [
    (6, 12, 6, False, []), (6, 12, 6, True, []),            # just fits
    (4.5, 36, 9, False, ["turnout"]), (9, 36, 4.5, False, ["turnout"]),
    (9, 36, 4.5, True, ["gate"]), (9, 36, 0, True, ["gate"]),
    (9, 9, 9, False, ["next change", "next change"])])
def test_an_easement_stays_off_turnouts_gates_and_other_easements(before, up, after, gate, expect):
    lay = hill(before, up, after, gate)
    ease(lay, RULES, 12)
    got = eased(lay)
    assert len(got) == len(expect) and all(w in f["message"] for w, f in zip(expect, got))


def test_the_climb_is_still_held_to_the_ruling_grade():
    lay = hill(9, 36, 9)
    lay.set_elevation(max(t.id for t in lay.tracks.values() if lay.role(t) == "climb"), 2, 1.3)
    ease(lay, RULES, 12)
    assert "ruling grade" in rules_hit(lay)


def test_an_easement_follows_a_curve_and_moves_with_the_grade():
    lay = new(260, 96)
    start = run(lay, ["44511"], x=30, y=20, angle=90)
    foot = run(lay, ["44584"], at=start)
    bend = run(lay, ["44519"] * 2, "climb", foot)
    top = run(lay, ["44584"], "climb", bend)
    lay.set_elevation(*foot, 0)
    lay.set_elevation(*bend, 0.3)
    lay.set_elevation(*top, 0.3 + 0.03 * 36)
    ease(lay, RULES, 12)
    assert eased(lay) == []
    lay.set_elevation(*foot, None)                          # now it starts somewhere else
    lay.set_elevation(*start, 0)
    (fault,) = eased(lay)
    assert "kink" in fault["message"] and fault["at"][0] == pytest.approx(39, abs=0.01)


@real
def test_xtrackcad_keeps_the_easements(tmp_path):
    lay = hill(9, 36, 9)
    ease(lay, RULES, 12)
    (tmp_path / "a.xtc").write_bytes(lay.doc.dump())
    with XTrackCAD(tmp_path / "a.xtc", [on30_path()]) as x:
        assert x.unexpected_windows() == []
        x.resave(tmp_path / "b.xtc")
    assert eased(Layout(XtcFile.read(tmp_path / "b.xtc"), PARTS)) == []


# --- benchwork: fascia, backdrop and reach ------------------------------------
def on_deck(deep, height, backdrop=0.0, rails=None, high=None):
    """A straight track on a deck along the west wall; rails is its distance from the wall."""
    lay = new()
    first, _ = closed_run(lay, ["44511"] * 3, x=rails, y=30, angle=0)
    lay.set_elevation(first, 1, height)
    set_deck(lay, "lower", [(deep, 0), (deep, 96)], [(backdrop, 0), (backdrop, 96)], height, high)
    return lay


@pytest.mark.parametrize("near,expect", [(1.5, ["fascia"]), (2.5, [])])
def test_near_rail_to_the_fascia(near, expect):
    assert rules_hit(on_deck(20, 36, rails=20 - near - 0.325)) == expect


@pytest.mark.parametrize("far,expect", [(2.5, ["backdrop"]), (3.1, [])])
def test_far_rail_to_the_backdrop(far, expect):
    assert rules_hit(on_deck(20, 36, backdrop=2, rails=2 + far + 0.325)) == expect


@pytest.mark.parametrize("height,back,limit", [
    (36, 26, 24), (36, 23.9, None), (50, 20, 19.33), (50, 19.3, None), (54, 18.1, 18),
    (54, 17.9, None), (20, 24.1, 24), (60, 18.1, 18)])
def test_reach_shrinks_as_the_deck_rises(height, back, limit):
    lay = on_deck(40, height, rails=40 - back + 0.325)
    faults = check(lay)["faults"]
    assert [f["rule"] for f in faults] == (["reach"] if limit else [])
    if limit:
        assert faults[0]["limit"] == pytest.approx(limit, abs=0.01)
        assert faults[0]["value"] == pytest.approx(back, abs=0.01)


def test_removable_scenery_turns_a_reach_fault_into_a_warning():
    lay = on_deck(40, 36, rails=40 - 26 + 0.325)
    assert rules_hit(lay) == ["reach"]
    add_access(lay, "lower", "removable scenery", 8, 20, 12, 60)
    report = check(lay)
    assert report["ok"] and "access opening" in report["warnings"][0]["message"]
    lay = on_deck(40, 36, rails=40 - 26 + 0.325)
    add_access(lay, "lower", "removable scenery", 8, 20, 12, 15)    # covers only part of it
    assert rules_hit(lay) == ["reach"] and len(check(lay)["warnings"]) == 1


def test_access_spots_can_be_replaced_and_removed():
    lay = on_deck(40, 36, rails=40 - 26 + 0.325)
    add_access(lay, "lower", "removable scenery", 0, 0, 5, 5)        # in the wrong place
    assert rules_hit(lay) == ["reach"]
    add_access(lay, "lower", "removable scenery", 8, 20, 12, 60)
    assert len(decks(lay)[0].access) == 2 and rules_hit(lay) == []
    add_access(lay, "lower", "removable scenery", 8, 20, 12, 60, replace=True)
    (spot,) = decks(lay)[0].access
    assert spot[0] == "removable scenery" and rules_hit(lay) == []
    remove_access(lay, "lower", 1)
    assert decks(lay)[0].access == [] and rules_hit(lay) == ["reach"]
    with pytest.raises(LayoutError, match="no access spot 1; it has none"):
        remove_access(lay, "lower", 1)


def test_removing_one_access_spot_keeps_the_others():
    lay = on_deck(40, 36, rails=40 - 26 + 0.325)
    for x in (0, 30, 60):
        add_access(lay, "lower", "reach-through opening", x, 0, 5, 5)
    remove_access(lay, "lower", 2)
    assert [s[0][0] for _, s in decks(lay)[0].access] == [0, 60]
    with pytest.raises(LayoutError, match="it has 1 to 2"):
        remove_access(lay, "lower", 3)


def test_a_round_access_opening():
    lay = on_deck(40, 36, rails=40 - 26 + 0.325)
    add_access(lay, "lower", "removable scenery", 14, 48, diameter=80)
    (kind, shape), = decks(lay)[0].access
    (cx, cy), d = circle(shape)
    assert (cx, cy, d) == (pytest.approx(14), pytest.approx(48), pytest.approx(80))
    report = check(lay)
    assert report["ok"] and "access opening" in report["warnings"][0]["message"]
    assert circle([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]) is None
    with pytest.raises(LayoutError, match="not both"):
        add_access(lay, "lower", "reach-through opening", 14, 48, 5, 5, diameter=10)
    with pytest.raises(LayoutError, match="width and depth for a rectangle"):
        add_access(lay, "lower", "reach-through opening", 14, 48)


# The track runs north from y 30 to 57, 26 in back from the fascia at x 40: too far at 54 in.
def test_track_is_reached_from_a_reach_through_opening():
    lay = on_deck(40, 54, rails=40 - 26 + 0.325)
    assert rules_hit(lay) == ["reach"]
    add_access(lay, "lower", "reach-through opening", 25, 48, diameter=10)
    report = check(lay)
    assert report["ok"] and report["warnings"] == []


def test_an_opening_too_far_away_does_not_help():
    lay = on_deck(40, 54, rails=40 - 26 + 0.325)
    add_access(lay, "lower", "reach-through opening", 35, 48, diameter=10)
    (fault,) = check(lay)["faults"]
    assert fault["rule"] == "reach" and fault["measured_from"] == "access area 1"
    assert "access area 1 (reach-through opening), the nearest place to reach from" in fault["message"]
    assert fault["value"] == pytest.approx(math.hypot(35 - 14, 48 - 30) - 5, abs=0.1)


def test_reach_says_where_it_was_measured_from():
    (fault,) = check(on_deck(40, 54, rails=40 - 26 + 0.325))["faults"]
    assert fault["measured_from"] == "fascia" and "deck's fascia, the nearest" in fault["message"]


@pytest.mark.parametrize("diameter,expect", [(14, []), (16, ["access margin"]), (30, ["access margin"])])
def test_an_opening_keeps_deck_between_it_and_the_track(diameter, expect):
    lay = on_deck(40, 54, rails=40 - 26 + 0.325)
    add_access(lay, "lower", "reach-through opening", 25, 48, diameter=diameter)
    faults = check(lay)["faults"]
    assert [f["rule"] for f in faults] == expect
    if expect:
        f = faults[0]
        assert f["limit"] == 3 and f["value"] == pytest.approx(25 - diameter / 2 - 14.65, abs=0.01)
        assert ("runs into" in f["message"]) == (f["value"] < 0)


def test_an_opening_does_not_excuse_a_fascia_fault():
    lay = on_deck(20, 36, rails=18.2)
    add_access(lay, "lower", "removable scenery", 0, 0, 20, 96)
    assert rules_hit(lay) == ["fascia"]


def test_track_off_the_deck_and_track_with_no_deck():
    lay = on_deck(20, 36, rails=25)
    (fault,) = check(lay)["faults"]
    assert fault["rule"] == "benchwork" and fault["value"] == pytest.approx(-5.325, abs=0.01)
    lay.set_elevation(min(lay.tracks), 1, 50)
    assert rules_hit(lay) == [] and "no deck carries" in check(lay)["notes"][-1]


def test_each_track_is_checked_against_its_own_deck():
    lay = on_deck(20, 36, rails=10)
    set_deck(lay, "upper", [(11, 0), (11, 96)], [(0, 0), (0, 96)], 54)      # right above
    assert rules_hit(lay) == []
    set_deck(lay, "lower", [(11, 0), (11, 96)], [(0, 96), (0, 0)], 36)      # replaced
    assert rules_hit(lay) == ["fascia"] and len(decks(lay)) == 2


@real
def test_xtrackcad_keeps_the_benchwork(tmp_path):
    lay = on_deck(40, 36, rails=14.325, high=54)
    add_access(lay, "lower", "reach-through opening", 8, 20, 12, 60)
    add_access(lay, "lower", "removable scenery", 14, 80, diameter=10)
    (tmp_path / "a.xtc").write_bytes(lay.doc.dump())
    with XTrackCAD(tmp_path / "a.xtc", [on30_path()]) as x:
        assert x.unexpected_windows() == []
        x.resave(tmp_path / "b.xtc")
    back = Layout(XtcFile.read(tmp_path / "b.xtc"), PARTS)
    assert decks(back) == decks(lay) and check(back) == check(lay)
    assert circle(decks(back)[0].access[1][1]) is not None
    remove_access(back, "lower", 1)
    assert [k for k, _ in decks(back)[0].access] == ["removable scenery"]


# --- stock pieces only -------------------------------------------------------
def two_ends(gap, aside=0.0, turned=0.0):
    """Two bumper-ended straights facing each other across a gap."""
    lay = new()
    a = run(lay, ["44511"], x=20, y=30, angle=90)
    b = run(lay, ["44511"], x=29 + gap + 9, y=30 + aside, angle=270 + turned)
    run(lay, ["44591"], at=(a[0], 1))
    run(lay, ["44591"], at=(b[0], 1))
    return lay, a, b


def test_every_quarter_inch_can_be_made_from_stock():
    assert straight_run(PARTS, 0.5) is None
    for q in range(3, 200):
        assert sum(m.length for m in straight_run(PARTS, q / 4)) == pytest.approx(q / 4)


def test_gap_is_closed_with_stock_straights():
    lay, a, b = two_ends(18 + 3.75)
    assert [f["rule"] for f in check(lay)["faults"]] == ["gap"]
    got = close_gap(lay, a, b, rules=RULES)
    assert got["closed"] and got["pieces"].count("Straight 9in") == 2
    assert check(lay)["faults"] == [] and lay.parts_list()["cut_pieces"] == []


def test_gap_needing_a_cut_piece_is_a_fault_and_adds_nothing():
    lay, a, b = two_ends(18.55)
    before = lay.doc.dump()
    got = close_gap(lay, a, b, rules=RULES)
    assert not got["closed"] and got["fault"]["message"] == "needs a cut piece, 0.55 in"
    assert lay.doc.dump() == before
    assert [f["message"] for f in check(lay)["faults"]] == ["needs a cut piece, 0.55 in"]


def test_a_cut_piece_in_the_plan_is_a_fault():
    lay, a, b = two_ends(0.55)
    lay.add_cut_track(0.55, join_track=a[0], join_endpoint=a[1])
    assert lay.open_ends() == []
    assert [f["message"] for f in check(lay)["faults"]] == ["needs a cut piece, 0.55 in"]


def test_gap_around_a_bend_uses_curves():
    lay = new()
    a = run(lay, ["44511"], x=20, y=50, angle=90)
    far = run(lay, ["44519", "44519", "44514"], at=a)
    back = run(lay, ["44511"], at=far)
    for t in range(a[0] + 1, far[0] + 1):
        lay.remove_track(t)
    got = close_gap(lay, a, (back[0], 1), rules=RULES)
    assert got["closed"] and got["final_gap"] <= 0.01 and got["final_kink"] <= 1
    assert len(lay.open_ends()) == 2            # only the two outer ends
    assert not {"minimum radius", "cut piece", "gap"} & {f["rule"] for f in check(lay)["faults"]}


def test_looking_without_adding_changes_nothing():
    lay, a, b = two_ends(12.75)
    before = lay.doc.dump()
    got = close_gap(lay, a, b, rules=RULES, add=False)
    assert not got["closed"] and got["pieces"] and lay.doc.dump() == before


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
