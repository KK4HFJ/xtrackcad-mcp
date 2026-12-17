"""HO and N: the presets, XTrackCAD's own HO and N libraries, and pictures that agree."""
import asyncio
import json

import pytest
from test_mcp import OUT, agreement, real, server

from xtcmcp.checks import RULES_DIR, check, load_rules
from xtcmcp.layout import Layout, find_part, load_library
from xtcmcp.library import HO_NAMES, N_NAMES, installed_files
from xtcmcp.stock import close_gap, moves

PARAMS = installed_files() / "params"


def library(*names):
    return next(PARAMS / n for n in names if (PARAMS / n).is_file())


EZ_HO, EZ_N = library(*HO_NAMES), library(*N_NAMES)
KATO = library("N-Kato Track and Structures.xtp")
# Kato's 11 in radius, 45 degree curve. XTrackCAD 5.3.1 has it only under its newer number.
KATO_11 = next(n for n in ("20-110", "20-114")
               if any(p.number == n for p in load_library(KATO)))


def oval(file, scale, room, start, south, east, north, west, turnouts=()):
    """Lay an oval, counterclockwise from the south side. turnouts: left and right ones, which
    start and end the south side and get a passing siding between them."""
    lay = Layout.new(f"{scale} oval", *room, load_library(file), scale)
    at = {"x": start[0], "y": start[1], "angle": 90}

    def add(part, leg=1):
        nonlocal at
        t = lay.add_part(part, leg, "main", **at)["track"]
        at = {"join_track": t, "join_endpoint": 2 if leg == 1 else 1}
        return t
    if turnouts:
        a = add(turnouts[0])
    for p in south:
        add(p)
    if turnouts:
        b = add(turnouts[1], leg=2)
        got = close_gap(lay, (a, 3), (b, 3), "siding", load_rules(f"{scale.lower()}-default"))
        assert got["closed"], got
    for p in east:      # a curve bends left when it is joined by its other end
        add(p, leg=2)
    for p in north:
        add(p)
    for p in west:
        add(p, leg=2)
    return lay


def ho_4x8():
    """An HO E-Z Track 4x8: 22 in curves, with a passing siding between two #5 turnouts."""
    half = ["44503"] * 8
    return oval(EZ_HO, "HO", (96, 48), (24, 2), ["44511", "44511", "44512", "44592A", "44592A"],
                half, ["44584", "44511", "44512"], half, ("44132", "44133"))


def n_ez():
    """An N E-Z Track oval: 11.25 in curves, with a passing siding between two #4 turnouts."""
    half = ["44801"] * 6
    return oval(EZ_N, "N", (60, 30), (14, 3), ["44815", "44811", "44899B", "44899B"],
                half, ["44887"], half, ("44863", "44864"))


def n_kato():
    half = [KATO_11] * 4
    return oval(KATO, "N", (60, 30), (20, 3), ["20-000"] * 2, half, ["20-000"] * 2, half)


def ho_tight():
    """The 4x8 oval with one corner of 18 in curves."""
    return oval(EZ_HO, "HO", (96, 48), (24, 2), ["44584", "44511", "44512"],
                ["44501"] * 3 + ["44512", "44592D"] + ["44503"] * 4,
                ["44584", "44513", "44513", "44592A", "44592B"], ["44503"] * 8)


def n_tight():
    """The Kato oval with one corner of 9.75 in curves."""
    return oval(KATO, "N", (60, 30), (20, 3), ["20-000", "20-000", "20-092A"],
                ["20-100"] * 2 + ["20-092A"] + [KATO_11] * 2, ["20-000"] * 2, [KATO_11] * 4)


@pytest.mark.parametrize("build", [ho_4x8, n_ez, n_kato])
def test_a_clean_layout_has_no_faults(build):
    lay = build()
    got = check(lay)
    assert got["rules"] == f"{lay.scale} defaults"
    assert got["faults"] == [] and got["ok"] and lay.open_ends() == []


@pytest.mark.parametrize("build,radius,limit", [(ho_tight, 18, 22), (n_tight, 9.8, 11)])
def test_one_tight_curve_is_the_only_fault(build, radius, limit):
    lay = build()
    assert lay.open_ends() == []
    (fault,) = check(lay)["faults"]
    assert (fault["rule"], fault["limit"]) == ("minimum radius", limit)
    assert fault["value"] == pytest.approx(radius, abs=0.01)


def test_sidings_say_how_many_cars_they_hold():
    for lay, size in ((ho_4x8(), 6), (n_ez(), 3.5)):
        (spot,) = check(lay)["car_spots"]
        assert spot["role"] == "siding" and spot["cars"] == int(spot["length"] / size)


@pytest.mark.parametrize("scale,gauge", [("On30", 0.6496), ("HO", 0.6496), ("N", 0.3543)])
def test_rail_distance_follows_the_gauge(scale, gauge):
    lay = Layout.new("x", 60, 30, scale=scale)
    lay.add_cut_track(10, x=20, y=0.5, angle=90)
    (f,) = [f for f in check(lay)["faults"] if f["rule"] == "room"]
    assert f["value"] == pytest.approx(0.5 - gauge / 2, abs=1e-3)


def test_presets_are_complete_and_say_where_values_come_from():
    cmt = load_rules("cmt")
    for name in ("ho-default", "n-default"):
        rules = json.loads((RULES_DIR / f"{name}.json").read_text("utf-8"))
        assert set(cmt) <= set(rules) and set(cmt["min_radius"]) == set(rules["min_radius"])
        assert "Check every value" in rules["note"]
        assert rules["max_reach_in"] == cmt["max_reach_in"]         # people, not trains
        for key in ("track_centers", "overhead_clearance"):
            assert "NMRA RP-7.1" in rules["sources"][key]


def test_rules_for_another_scale_are_pointed_out():
    lay = n_kato()
    assert not any("these rules are for" in n for n in check(lay)["notes"])
    assert "these rules are for HO, but the layout is N" in check(lay, "ho-default")["notes"]
    with pytest.raises(ValueError, match="no included rule set for O scale"):
        check(Layout.new("x", 60, 30, scale="O"))


def test_n_parts_with_inch_marks_in_their_names_are_read():
    parts = load_library(EZ_N)
    assert find_part(parts, "44887").description == 'Straight 30"'
    assert find_part(parts, "44863").description == "#4 Turnout Left"       # not 44863/64


def test_a_part_drawn_at_the_wrong_length_is_not_used_to_fill_gaps():
    parts = load_library(EZ_N)
    assert "name says 15 in" in find_part(parts, "44883").doubt
    used = {m.part.number for m in moves(parts)}
    assert "44815" in used and "44883" not in used


def test_the_short_ho_number_six_is_warned_about(tmp_path):
    parts = load_library(EZ_HO)
    assert {p.number for p in parts if p.doubt} == {"44135", "44136"}
    assert not {"44135", "44136"} & {m.part.number for m in moves(parts, turnouts=True)}

    async def go():
        async with server(tmp_path) as t:
            for scale, short in (("HO", True), ("On30", False)):
                await t("new_layout", title="x", width=60, height=30, scale=scale)
                got = await t("add_part", part="44135", x=10, y=10, angle=90)
                assert ("owners measure 15.5 in" in got.get("warning", "")) == short
                assert "warning" not in await t("add_part", part="44501", x=10, y=20, angle=90)
    asyncio.run(go())


def test_the_default_library_follows_the_scale(tmp_path):
    async def go():
        async with server(tmp_path) as t:
            for scale, part in (("HO", "44503"), ("N", "44887"), ("On30", "44135")):
                made = await t("new_layout", title="x", width=60, height=30, scale=scale)
                assert len(made["libraries"]) == 1 and "note" not in made
                assert (await t("list_parts", search=part))["count"] == 1
            made = await t("new_layout", title="x", width=60, height=30, scale="N",
                           libraries=[KATO.stem])
            assert (await t("list_parts", search="20-220"))["count"] == 1
            assert "no O parts library" in (
                await t("new_layout", title="x", width=60, height=30, scale="O"))["note"]
            assert (await t("render")).startswith(b"\x89PNG")       # no rules, so no faults
    asyncio.run(go())


@real
@pytest.mark.parametrize("build,file", [(ho_4x8, EZ_HO), (n_ez, EZ_N), (n_kato, KATO)])
def test_our_picture_agrees_with_xtrackcads(build, file, tmp_path):
    lay = build()
    (tmp_path / "oval.xtc").write_bytes(lay.doc.dump())

    async def go():
        async with server(tmp_path) as t:
            await t("open_layout", name="oval.xtc", libraries=[file.stem])
            ours, theirs = await t("render"), await t("xtrackcad_screenshot")
            OUT.mkdir(exist_ok=True)
            (OUT / f"{build.__name__}-render.png").write_bytes(ours)
            (OUT / f"{build.__name__}-xtrackcad.png").write_bytes(theirs)
            # XTrackCAD's thin gray lines come out paler than 200 where they straddle two pixels.
            got = agreement(ours, theirs, pale=235)
            print("agreement", got)
            assert min(got) > 0.99
            # Control: with one track missing it must not pass as the same picture.
            await t("remove_track", track=max(lay.tracks, key=lambda i: max(
                (r.length for r in lay.tracks[i].routes), default=0)))
            less = await t("render", show_faults=False)
            assert min(agreement(less, theirs, pale=235)) < 0.99
    asyncio.run(go())
