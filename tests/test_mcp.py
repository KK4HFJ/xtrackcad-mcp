"""Tests 6 and 7, made only through MCP: the server runs as a separate process on stdio."""
import asyncio
import base64
import io
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client
from PIL import Image, ImageChops, ImageFilter

from xtcmcp.driver import missing_programs

real = pytest.mark.skipif(bool(missing_programs()), reason="needs the real XTrackCAD")
OUT = Path(os.environ.get("XTCMCP_TEST_OUT", "out"))


class Tools:
    def __init__(self, session):
        self.session = session

    async def raw(self, tool, /, **args):
        return await self.session.call_tool(tool, args)

    async def __call__(self, tool, /, **args):
        r = await self.raw(tool, **args)
        text = r.content[0]
        assert not getattr(r, "is_error", getattr(r, "isError", False)), text
        if text.type == "image":
            return base64.b64decode(text.data)
        return json.loads(text.text)

    async def lay(self, at, *pieces, role="main"):
        """Lay library parts end to end from an open endpoint; returns the new open end."""
        for p in pieces:
            part, leg = p if isinstance(p, tuple) else (p, 1)
            r = await self("add_part", part=part, leg=leg, role=role, join_track=at[0],
                           join_endpoint=at[1])
            at = (r["track"], 2 if leg == 1 else 1)
        return at


@asynccontextmanager
async def server(folder):
    params = StdioServerParameters(command=sys.executable, args=["-m", "xtcmcp.server"],
                                   env={**os.environ, "XTCMCP_DIR": str(folder)})
    async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
        await s.initialize()
        yield Tools(s)


def ink(png: bytes, pale=200) -> Image.Image:
    """The inside of the room as a 1-bit picture, 10 pixels to the inch, cropped at its border."""
    im = Image.open(io.BytesIO(png)).convert("L")
    dark = im.point(lambda v: 255 if v < 100 else 0)
    w, h = dark.size
    px = dark.load()
    rows = [y for y in range(h) if sum(px[x, y] > 0 for x in range(w)) > 0.7 * w]
    cols = [x for x in range(w) if sum(px[x, y] > 0 for y in range(h)) > 0.45 * h]
    box = (cols[0] + 4, rows[0] + 4, cols[-1] - 3, rows[-1] - 3)
    return im.point(lambda v: 255 if v < pale else 0).crop(box)


def agreement(a: bytes, b: bytes, pale=200) -> tuple[float, float]:
    """Share of each picture's ink that lies within 3 pixels (0.3 in) of the other's."""
    p, q = ink(a, pale), ink(b, pale)
    assert abs(p.width - q.width) <= 3 and abs(p.height - q.height) <= 3, (p.size, q.size)
    size = min(p.width, q.width), min(p.height, q.height)
    p, q = (i.crop((0, 0, *size)) for i in (p, q))

    def share(x, y):
        near = y.filter(ImageFilter.MaxFilter(7))
        return ImageChops.multiply(x, near).histogram()[255] / x.histogram()[255]
    return share(p, q), share(q, p)


BETWEEN = ("44584", "44511", "44511", "44514", "44592D")      # 59.5 in


async def build_junction(t: Tools, between=BETWEEN):
    """Chilkoot Junction: main, run-around, interchange, engine house spur and depot track."""
    await t("new_layout", title="Chilkoot Junction", width=240, height=48)
    first = (await t("add_part", part="44511", role="cassette", x=12, y=24, angle=90))["track"]
    at = await t.lay((first, 2), "44511")
    # Interchange: a #6 with its points to the east, so the interchange track runs back west.
    inter = (await t("add_part", part="44136", leg=2, join_track=at[0], join_endpoint=at[1]))
    inter = inter["track"]
    end = await t.lay((inter, 3), "44511", role="siding")
    await t.lay(end, "44511", role="cassette")
    at = await t.lay((inter, 1), "44511")
    # Run-around between two #5s: lay the main between them, then close the other side.
    west = (await t("add_part", part="44132", join_track=at[0], join_endpoint=at[1]))["track"]
    at = await t.lay((west, 2), *between)
    east = (await t("add_part", part="44133", leg=2, join_track=at[0],
                    join_endpoint=at[1]))["track"]
    got = await t("close_gap", from_track=west, from_endpoint=3, to_track=east, to_endpoint=3,
                  role="runaround")
    assert got["closed"], got
    # Engine house spur, then the depot track beside the main.
    at = await t.lay((east, 1), "44511")
    sw = (await t("add_part", part="44135", join_track=at[0], join_endpoint=at[1]))["track"]
    await t.lay((sw, 3), "44511", "44511", "44511", "44591", role="spur")
    at = await t.lay((sw, 2), "44511")
    sw = (await t("add_part", part="44133", join_track=at[0], join_endpoint=at[1]))["track"]
    await t.lay((sw, 3), "44512", "44513", ("44532", 2), "44511", "44511", "44591", role="spur")
    at = await t.lay((sw, 2), "44511", "44511", "44511", "44511")
    await t.lay(at, "44511", role="cassette")


def test_chilkoot_junction_passes_the_rules(tmp_path):
    async def go():
        async with server(tmp_path) as t:
            await build_junction(t)
            assert list(tmp_path.iterdir()) == []       # nothing is written before saving
            got = await t("check_layout")
            assert got["faults"] == []
            parts = await t("parts_list")
            counts = {p["part"]: p["count"] for p in parts["parts"]}
            assert counts["#5 Left Turnout"] + counts["#5 Right Turnout"] == 3
            assert counts["#6 Left Turnout"] + counts["#6 Right Turnout"] == 2
            assert parts["cut_pieces"] == []         # stock pieces only
            OUT.mkdir(exist_ok=True)
            (OUT / "junction-render.png").write_bytes(await t("render"))
            (OUT / "junction-parts.json").write_text(json.dumps(parts, indent=1))
            await t("save_layout", name="chilkoot-junction")
            before = await t("describe")
            again = await t("open_layout", name="chilkoot-junction.xtc")
            assert again["tracks"] == before["tracks"]
            (OUT / "chilkoot-junction.xtc").write_bytes(
                (tmp_path / "chilkoot-junction.xtc").read_bytes())
    asyncio.run(go())


def test_a_short_runaround_is_reported(tmp_path):
    async def go():
        async with server(tmp_path) as t:
            await build_junction(t, between=("44584", "44511", "44512"))
            got = await t("check_layout")
            assert [f["rule"] for f in got["faults"]] == ["run-around"]
    asyncio.run(go())


@real
def test_both_pictures_agree(tmp_path):
    async def go():
        async with server(tmp_path) as t:
            await build_junction(t)
            ours, theirs = await t("render"), await t("xtrackcad_screenshot")
            OUT.mkdir(exist_ok=True)
            (OUT / "junction-xtrackcad.png").write_bytes(theirs)
            got = agreement(ours, theirs)
            print("agreement", got)
            assert min(got) > 0.99
            # Control: a layout with one 9 in track missing must not pass as the same picture.
            d = await t("describe")
            spur = next(x["track"] for x in d["tracks"]
                        if x["role"] == "spur" and "Straight 9in" in x["part"])
            await t("remove_track", track=spur)
            assert min(agreement(await t("render", show_faults=False), theirs)) < 0.99
    asyncio.run(go())


def test_files_stay_in_the_layouts_folder(tmp_path):
    async def go():
        async with server(tmp_path) as t:
            await t("new_layout", title="x", width=48, height=48)
            for name in ("../escape", "/tmp/escape", "a/../../escape"):
                r = await t.raw("save_layout", name=name)
                assert getattr(r, "is_error", getattr(r, "isError", False)), name
                assert "stay inside the layouts folder" in r.content[0].text
            await t("save_layout", name="ok")
            r = await t.raw("save_layout", name="ok")
            assert getattr(r, "is_error", getattr(r, "isError", False))     # no silent overwrite
            assert [p.name for p in tmp_path.iterdir()] == ["ok.xtc"]
    asyncio.run(go())


def test_tools_offered(tmp_path):
    async def go():
        async with server(tmp_path) as t:
            tools = (await t.session.list_tools()).tools
            names = {x.name for x in tools}
            for x in tools:                 # every hint set, and none reaches the internet
                a = x.annotations
                hints = (a.read_only_hint, a.destructive_hint, a.idempotent_hint, a.open_world_hint)
                assert all(isinstance(h, bool) for h in hints) and not a.open_world_hint, x.name
            by = {x.name: x.annotations for x in tools}
            assert by["render"].read_only_hint and by["describe"].read_only_hint
            assert by["remove_track"].destructive_hint and not by["add_part"].read_only_hint
            assert names == {
                "list_parts", "new_layout", "open_layout", "save_layout", "add_part",
                "add_cut_track", "close_gap", "remove_track", "set_elevation", "set_deck_thickness",
                "set_benchwork", "mark_access", "remove_access", "ease_grades", "describe", "check_layout",
                "parts_list", "profile", "render", "xtrackcad_screenshot"}
            svg = (await t.raw("new_layout", title="x", width=48, height=48)) and (
                await t.raw("render", format="svg")).content[0].text
            assert svg.startswith("<?xml")
    asyncio.run(go())


@real
def test_a_huge_screenshot_is_refused_with_advice(tmp_path):
    async def go():
        async with server(tmp_path) as t:
            await t("new_layout", title="x", width=324, height=240)
            return await t.raw("xtrackcad_screenshot", dpi=100)
    r = asyncio.run(go())
    assert r.is_error and "use a lower dpi" in r.content[0].text


@real
@pytest.mark.parametrize("dpi,per_inch", [(10, 1), (25, 4)])
def test_screenshot_is_in_inches_at_the_resolution_asked_for(dpi, per_inch, tmp_path):
    async def go():
        async with server(tmp_path) as t:
            await t("new_layout", title="x", width=96, height=48)
            return await t("xtrackcad_screenshot", dpi=dpi)
    im = Image.open(io.BytesIO(asyncio.run(go()))).convert("L")
    px = im.load()
    w, h = im.size
    top = next(y for y in range(h) if sum(px[x, y] < 100 for x in range(w)) > 0.7 * w)
    side = [x for x in range(w) if sum(px[x, y] < 100 for y in range(h)) > 0.6 * h]
    assert side[-1] - side[0] == pytest.approx(96 * dpi, abs=3)
    # The ruler above the room has a tick every inch, or every quarter inch when there is
    # room. Metric rulers have one every cm.
    ticks = [x for x in range(side[0] - 2, side[-1] + 3) if px[x, top - 4] < 160]
    ticks = [x for i, x in enumerate(ticks) if not i or x - ticks[i - 1] > 1]
    assert len(ticks) == 96 * per_inch + 1


@real
def test_old_example_and_atlas_library(tmp_path):
    async def go():
        async with server(tmp_path) as t:
            d = await t("open_layout", name="timesavr", example=True)
            assert d["converted_from_older_format"] and d["track_count"] == 20
            names = (await t("list_parts", search="#6"))["other_libraries"]
            atlas = "HO-Atlas Code 100 Track"
            assert atlas in names
            await t("new_layout", title="Atlas", width=96, height=48, scale="HO",
                    libraries=[atlas])
            part = (await t("list_parts", library=atlas))["parts"][0]
            r = await t("add_part", part=part["part"], x=20, y=20, angle=90)
            assert r["track"] == 1
    asyncio.run(go())
