"""Test 3: read and write XTrackCAD's own example layouts."""
import re
from pathlib import Path

import pytest

from xtcmcp.driver import DriverError, XTrackCAD, missing_programs
from xtcmcp.layout import Layout, LayoutError
from xtcmcp.library import installed_files
from xtcmcp.xtcfile import XtcFile, reformatted, tokens

EXAMPLES = (installed_files() or Path("/usr/share/xtrkcad")) / "examples"
ALL = sorted(EXAMPLES.glob("*.xtc"))
pytestmark = pytest.mark.skipif(not ALL, reason="XTrackCAD's examples are not installed")


def same_but_for_numbers(a: bytes, b: bytes) -> list[str]:
    """Lines that differ by more than how a number is written or how fields are spaced."""
    la, lb = (x.decode("latin-1").splitlines() for x in (a, b))
    bad = [] if len(la) == len(lb) else [f"{len(la)} lines became {len(lb)}"]
    for x, y in zip(la, lb):
        if x == y:
            continue
        tx, ty = tokens(x), tokens(y)
        same = len(tx) == len(ty) and all(
            p == q or (re.fullmatch(r"-?[\d.]+(e[-+]?\d+)?", p) and "." in p
                       and abs(float(p) - float(q)) <= 5.1e-7) for p, q in zip(tx, ty))
        if not same:
            bad.append(f"{x!r} -> {y!r}")
    return bad


@pytest.mark.parametrize("path", ALL, ids=lambda p: p.stem)
def test_unchanged_file_is_byte_identical(path):
    data = path.read_bytes()
    assert XtcFile.parse(data).dump() == data


@pytest.mark.parametrize("path", ALL, ids=lambda p: p.stem)
def test_rebuilt_file_differs_only_in_number_format(path):
    data = path.read_bytes()
    assert same_but_for_numbers(data, reformatted(XtcFile.parse(data)).dump()) == []


@pytest.mark.parametrize("path", ALL, ids=lambda p: p.stem)
def test_every_example_loads_as_a_layout(path):
    Layout(XtcFile.read(path)).elevations()


@pytest.mark.skipif(bool(missing_programs()), reason="needs the real XTrackCAD")
@pytest.mark.parametrize("name", ["timesavr", "stonega", "cascade"])
def test_xtrackcad_opens_the_rebuilt_copy(name, tmp_path):
    source = EXAMPLES / f"{name}.xtc"
    copy = tmp_path / f"{name}.xtc"
    copy.write_bytes(reformatted(XtcFile.read(source)).dump())
    saved = []
    for i, f in enumerate((source, copy)):
        with XTrackCAD(f) as x:
            assert x.unexpected_windows() == []
            assert x.log_text() == ""
            x.resave(tmp_path / f"saved{i}.xtc")
        text = (tmp_path / f"saved{i}.xtc").read_text("latin-1")
        saved.append(re.sub(r"^#XTrackCAD Version.*\n", "", text))
    # XTrackCAD read the same layout from our copy as from the original.
    assert same_but_for_numbers(saved[0].encode("latin-1"), saved[1].encode("latin-1")) == []


@pytest.mark.skipif(bool(missing_programs()), reason="needs the real XTrackCAD")
def test_a_damaged_file_is_noticed(tmp_path):
    """Control: the no-warnings check above must be able to fail."""
    bad = tmp_path / "bad.xtc"
    text = (EXAMPLES / "timesavr.xtc").read_text("latin-1")
    bad.write_text(text.replace("STRAIGHT 3 0 0 0 0 HO 2", "STRAIGHT 3 oops", 1), "latin-1")
    with pytest.raises(DriverError, match="could not read"):
        with XTrackCAD(bad):
            pass


def test_old_files_cannot_be_edited_in_place():
    with pytest.raises(LayoutError, match="older format"):
        Layout(XtcFile.read(EXAMPLES / "timesavr.xtc")).remove_track(1)
