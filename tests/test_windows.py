"""Running the real XTrackCAD on Windows: out of sight, and leaving nothing behind."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from xtcmcp.driver import DriverError, XTrackCAD, missing_programs

pytestmark = pytest.mark.skipif(sys.platform != "win32" or bool(missing_programs()),
                                reason="needs Windows and the real XTrackCAD")
EMPTY = Path(__file__).parent / "empty-on30.xtc"


def running() -> int:
    return subprocess.run(["tasklist"], capture_output=True, text=True).stdout.count("xtrkcad.exe")


def test_the_users_settings_and_screen_are_left_alone(tmp_path, monkeypatch):
    import ctypes
    from ctypes import wintypes

    from xtcmcp import windows
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    settings = Path(os.environ["APPDATA"]) / "XTrackCad"
    before = {p: p.read_bytes() for p in settings.rglob("*") if p.is_file()}
    count = running()
    with XTrackCAD(EMPTY) as x:
        assert running() == count + 1
        here = windows._collect(
            lambda _, f, n: ctypes.windll.user32.EnumWindows(f, wintypes.LPARAM(n)), None)
        assert here and x.main.id not in here           # not among the windows on the screen
        x.export_bitmap(x.tmp / "a.png")
        x.resave(x.tmp / "b.xtc")
    assert running() == count
    assert list(tmp_path.iterdir()) == []
    assert {p: p.read_bytes() for p in settings.rglob("*") if p.is_file()} == before


def test_xtrackcad_stops_when_the_server_is_killed(tmp_path):
    count = running()
    p = subprocess.Popen([sys.executable, "-c", f"""
import time
from xtcmcp.driver import XTrackCAD
with XTrackCAD({str(EMPTY)!r}):
    print("up", flush=True)
    time.sleep(60)"""], stdout=subprocess.PIPE, env={**os.environ, "TEMP": str(tmp_path)})
    with p:
        assert p.stdout.readline().strip() == b"up" and running() == count + 1
        p.kill()
    time.sleep(2)
    assert running() == count


@pytest.mark.parametrize("name", ["with space", "\u00c9mile", "\u0421\u0442\u0438\u0432"])
def test_folder_names_in_other_languages(name, tmp_path, monkeypatch):
    from xtcmcp.library import on30_path
    folder = tmp_path / name
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    library = shutil.copy(on30_path(), folder)
    try:
        with XTrackCAD(EMPTY, [library]) as x:
            assert x.unexpected_windows() == []
            x.export_bitmap(folder / "a.png")
    except DriverError as e:        # a disk without short names can't offer the library
        assert "letters in its name" in str(e)
        pytest.skip(str(e))
    assert not x.tmp.exists()
    assert (folder / "a.png").read_bytes().startswith(b"\x89PNG")
