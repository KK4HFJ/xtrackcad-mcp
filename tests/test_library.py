"""Test 2: setup-library, what XTrackCAD makes of its result, and life without XTrackCAD."""
import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image
from test_mcp import server

from xtcmcp.driver import DriverError, XTrackCAD, missing_programs
from xtcmcp.layout import Layout, load_library
from xtcmcp.library import HO_NAMES, installed_files, on30_path, user_params

SHARED = installed_files()
HO = next(SHARED / "params" / n for n in HO_NAMES if (SHARED / "params" / n).is_file())
real = pytest.mark.skipif(bool(missing_programs()), reason="needs the real XTrackCAD")


def command(folder, **env):
    return subprocess.run([sys.executable, "-m", "xtcmcp.server", "setup-library"],
                          env={**os.environ, "XTRKCAD_PARAMS": str(folder), **env},
                          capture_output=True, text=True, timeout=60)


def blocks(text):
    """The library as {first line: the rest}, one entry for each part or heading."""
    out, key = {}, None
    for x in text[text.index("CONTENTS"):].splitlines():
        if x[:1].isalpha():
            out[key := x] = []
        else:
            out[key].append(x)
    return out


def test_setup_library_changes_only_scale_title_and_number_sixes(tmp_path):
    r = command(tmp_path)
    assert r.returncode == 0, r.stderr
    new = blocks((tmp_path / "BachmannEZ-On30.xtp").read_text("utf-8"))
    old = blocks(HO.read_text("utf-8"))
    body = []
    for (a, was), (b, now) in zip(old.items(), new.items(), strict=True):
        assert b in (a, a.replace("TURNOUT HO", "TURNOUT On30", 1), a + " (On30)")
        assert ("HO" in b.split('"')[0]) is False or not b.startswith("TURNOUT")
        if was != now:
            body.append(b.split("\t")[-1].strip('"'))
    assert body == ["44135", "44136"]


def test_number_six_turnouts_match_the_measurements():
    parts = {p.number: p for p in load_library(on30_path())}
    for number, side in (("44135", 1), ("44136", -1)):
        ends = parts[number].ends
        assert ends[1].pos == (15.5, 0)
        assert ends[2].pos == pytest.approx((15.468, side * 2.10))
        lay = Layout.new("x", 96, 48, list(parts.values()))
        t = lay.add_part(number, x=10, y=20, angle=90)["track"]
        (through, off) = lay.track(t).routes
        assert (through.a, through.b, off.a, off.b) == (0, 1, 0, 2)
        for p, q in zip(off.segs, off.segs[1:]):                # no gaps or kinks inside
            assert p.b == pytest.approx(q.a, abs=1e-4)
        c = lay.add_part("44530", leg=1 if side > 0 else 2, join_track=t, join_endpoint=3)["track"]
        end = lay.end(c, 2 if side > 0 else 1)
        assert abs(end.pos[1] - 20) == pytest.approx(2.375, abs=0.03)
        assert end.pos[0] - 25.5 == pytest.approx(3 + 3 / 32, abs=0.03)


def test_running_it_twice_changes_nothing(tmp_path):
    command(tmp_path)
    made = tmp_path / "BachmannEZ-On30.xtp"
    before = made.read_bytes(), made.stat().st_mtime_ns
    r = command(tmp_path)
    assert r.returncode == 0 and "nothing to change" in r.stdout
    assert (made.read_bytes(), made.stat().st_mtime_ns) == before


def test_it_will_not_replace_someone_elses_file(tmp_path):
    mine = tmp_path / "BachmannEZ-On30.xtp"
    mine.write_text("CONTENTS my own parts\n")
    r = command(tmp_path)
    assert r.returncode != 0 and "move it away" in r.stderr
    assert mine.read_text() == "CONTENTS my own parts\n"


def test_default_folder_is_the_users_own(monkeypatch):
    monkeypatch.delenv("XTRKCAD_PARAMS")
    assert user_params().is_relative_to(Path.home())


def parts_bar(library, tmp_path):
    """How much is drawn in XTrackCAD's parts bar, and the color of the library's marker."""
    with XTrackCAD(Path(__file__).parent / "empty-on30.xtc", [library]) as x:
        for w in x.windows():
            if w.name.startswith("Tip"):
                x.click(w, 350, 63)
        time.sleep(0.5)
        x.key(x.main, "ctrl+alt+s")
        x.wait_window("^Parameter Files$")
        time.sleep(0.5)
        x.screenshot(tmp_path / "s.png")
    im = Image.open(tmp_path / "s.png").convert("RGB")
    bar = im.crop((495, 124, 1020, 147)).convert("L")
    return sum(bar.histogram()[:128]), im.getpixel((24, 30))


@real
@pytest.mark.skipif(sys.platform == "win32", reason="reads a picture of the Linux window")
def test_xtrackcad_lists_the_parts_on_an_on30_layout(tmp_path):
    drawn, (r, g, b) = parts_bar(on30_path(), tmp_path)
    assert drawn > 500
    assert g > r and g > b              # green: an exact fit for the layout's scale
    # Controls: the HO original is only a near fit (yellow), and N scale shows nothing.
    _, (r, g, b) = parts_bar(HO, tmp_path)
    assert r >= g > b
    drawn, (r, g, b) = parts_bar(SHARED / "params" / "N-Bachmann EZ.xtp", tmp_path)
    assert drawn == 0 and r > g


def without_xtrackcad(tmp_path, monkeypatch):
    """A PATH with no XTrackCAD in it. Its parts and examples can still be found."""
    monkeypatch.setattr("os.environ", {**os.environ, "PATH": str(tmp_path / "nowhere"),
                                       "XTRKCAD_PATH": str(tmp_path / "nowhere"),
                                       "XTRKCADLIB": str(SHARED)})


def test_every_other_tool_works_without_xtrackcad(tmp_path, monkeypatch):
    without_xtrackcad(tmp_path, monkeypatch)

    async def go():
        async with server(tmp_path / "layouts") as t:
            assert (await t("list_parts"))["count"] == 48       # all but the turntable
            await t("new_layout", title="No XTrackCAD", width=96, height=48)
            a = await t("add_part", part="44135", x=20, y=20, angle=90)
            b = await t("add_cut_track", length=5, join_track=a["track"], join_endpoint=3)
            await t("set_elevation", track=a["track"], endpoint=1, height=1)
            await t("profile", start_track=b["track"], start_endpoint=1, to_track=a["track"])
            await t("remove_track", track=b["track"])
            await t("describe")
            await t("check_layout")
            await t("parts_list")
            assert (await t("render")).startswith(b"\x89PNG")
            await t("save_layout", name="x")
            await t("open_layout", name="x.xtc")
            old = await t("open_layout", name="timesavr", example=True)
            assert old["read_only"] and old["track_count"] == 20
            r = await t.raw("xtrackcad_screenshot")
            assert r.is_error and "XTrackCAD not installed" in r.content[0].text
    asyncio.run(go())


def test_without_the_library_the_server_says_how_to_make_it(tmp_path, monkeypatch):
    without_xtrackcad(tmp_path, monkeypatch)
    os.environ["XTRKCAD_PARAMS"] = str(tmp_path / "empty")

    async def go():
        async with server(tmp_path / "layouts") as t:
            assert "setup-library" in (await t("list_parts"))["note"]
            assert "setup-library" in (await t("new_layout", title="x", width=48,
                                                height=48))["note"]
            await t("add_cut_track", length=9, x=5, y=5, angle=90)
            r = await t.raw("add_part", part="44511", x=1, y=1)
            assert r.is_error and "setup-library" in r.content[0].text
    asyncio.run(go())


def test_the_screenshot_says_it_does_not_work_on_a_mac(monkeypatch):
    monkeypatch.setattr("xtcmcp.driver.sys.platform", "darwin")
    assert missing_programs()
    with pytest.raises(DriverError, match="not supported on Mac yet"):
        XTrackCAD("x.xtc")


def test_windows_needs_only_xtrackcad(monkeypatch):
    monkeypatch.setattr("xtcmcp.driver.sys.platform", "win32")
    monkeypatch.setattr("xtcmcp.driver.xtrackcad", lambda: "xtrkcad.exe")
    assert missing_programs() == []
    monkeypatch.setattr("xtcmcp.driver.xtrackcad", lambda: None)
    assert missing_programs() == ["xtrkcad"]
    with pytest.raises(DriverError, match="XTrackCAD not installed"):
        XTrackCAD("x.xtc")
