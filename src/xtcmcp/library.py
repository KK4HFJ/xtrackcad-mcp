"""Find XTrackCAD and its parts libraries, and make the On30 copy of E-Z Track.

No XTrackCAD file is part of this package. `xtrackcad-mcp setup-library` makes the On30
library from the HO one in the user's own XTrackCAD installation.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import sys
from pathlib import Path

ON30_NAME = "BachmannEZ-On30"
# 5.3.0 has the second; 5.3.1 also has the third, which is the same track plus an 18 in straight.
HO_NAMES = ("BachmannEZ-HO.xtp", "HO-Bachmann EZ.xtp", "HO-BachmannEZ.xtp")
N_NAMES = ("BachmannEZ-N.xtp", "N-Bachmann EZ.xtp")
NOT_INSTALLED = ("XTrackCAD not installed: it is not on the PATH, and XTRKCAD_PATH does not "
                 "point to it")
NO_LIBRARY = ("the On30 E-Z Track library has not been made yet; run "
              "`xtrackcad-mcp setup-library`")
NOTICE = """\
# Bachmann E-Z Track for On30, made by xtrackcad-mcp setup-library.
# Modified copy of "{source}" from XTrackCAD: the scale was changed from HO to On30
# and the title was changed to match. The #6 turnouts (44135 and 44136) were also redrawn
# 15.5 in long instead of 11.5, from owners' measurements. Nothing else was changed.
# XTrackCAD is free software under the GNU General Public License, version 2 or later, and
# so is this file: <https://www.gnu.org/licenses/old-licenses/gpl-2.0.html>.
"""


# The #6 turnouts. XTrackCAD draws them 11.5 in long; owners measure 15.5 in on the straight.
# An owner also found that an 18 in radius, 10 degree curve on the diverging leg ends 2 3/8 in
# from the main's center and 3 3/32 in past the turnout, which puts the diverging end here.
# The angle and the radius are XTrackCAD's. See the Bachmann forum, messages 251851 and 67052.
NO6_LENGTH, NO6_END, NO6_ANGLE, NO6_RADIUS = 15.5, (15.468, 2.10), 9.594, 34.905365
NO6 = {"44135": 1, "44136": -1}         # left and right


class LibraryError(RuntimeError):
    pass


def path_setting(name: str) -> Path | None:
    """A path from the environment, or None if it isn't set.

    The Claude desktop app can pass on ${HOME} as it stands, and Windows has no HOME variable.
    """
    given = os.environ.get(name, "").strip()
    if not given or given.startswith("${user_config."):       # left empty in the desktop app
        return None
    for home in ("${HOME}", "$HOME"):
        if given == home or given.startswith((home + "/", home + "\\")):
            given = "~" + given[len(home):]
    return Path(os.path.expandvars(given)).expanduser()


def xtrackcad() -> str | None:
    """The XTrackCAD program: XTRKCAD_PATH (the program or its folder), or from the PATH."""
    p = path_setting("XTRKCAD_PATH")
    if p:
        for c in (p, p / "xtrkcad", p / "xtrkcad.exe", p / "bin/xtrkcad", p / "bin/xtrkcad.exe"):
            if c.is_file():
                return str(c)
    return shutil.which("xtrkcad")


def installed_files() -> Path | None:
    """XTrackCAD's shared folder, which holds params and examples."""
    places = []
    if os.environ.get("XTRKCADLIB"):
        places.append(Path(os.environ["XTRKCADLIB"]))
    program = xtrackcad()
    if program:
        bin_dir = Path(program).resolve().parent
        places += [bin_dir.parent / "share/xtrkcad", bin_dir / "share/xtrkcad"]
    places += [Path("/usr/share/xtrkcad"), Path("/usr/local/share/xtrkcad")]
    return next((p for p in places if (p / "params").is_dir()), None)


def user_params() -> Path:
    """The user's own XTrackCAD parameter folder."""
    given = path_setting("XTRKCAD_PARAMS")
    if given:
        return given
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "XTrackCAD" / "params"
    return Path.home() / ".xtrkcad" / "params"


def on30_path() -> Path:
    return user_params() / f"{ON30_NAME}.xtp"


def number_six(side: int) -> str:
    """The body of a #6 turnout; side is 1 for left, -1 for right."""
    r, (ex, ey), a = NO6_RADIUS, NO6_END, math.radians(NO6_ANGLE)
    sin, cos, bed, road = math.sin(a), math.cos(a), 0.984375, "11579568 0.053333"
    # Where the curve starts, so that it runs out along the line to the diverging end.
    start = ex - (ey - r * (1 - cos)) * cos / sin - r * sin
    x, y = start + r * sin, r * (1 - cos)
    first = 180 - NO6_ANGLE if side > 0 else 0

    def line(kind, *v):
        return f"\t{kind} " + " ".join(f"{n:.6f}" for n in v)
    return "\n".join([
        '\tP "Normal" 1 2', '\tP "Reverse" 1 3 4',
        line("E", 0, 0, 270), line("E", NO6_LENGTH, 0, 90),
        line("E", ex, side * ey, 90 - side * NO6_ANGLE),
        line("S 0 0", 0, 0, start, 0), line("S 0 0", start, 0, NO6_LENGTH, 0),
        line("C 0 0", -side * r, start, side * r, first, NO6_ANGLE),
        line("S 0 0", x, side * y, ex, side * ey),
        line(f"L {road}", 0, -side * bed, NO6_LENGTH, -side * bed),
        line(f"L {road}", 0, side * bed, start, side * bed),
        line(f"A {road}", r - bed, start, side * r, first, NO6_ANGLE),
        line(f"L {road}", x - bed * sin, side * (y + bed * cos),
             ex - bed * sin, side * (ey + bed * cos)), "\tEND"])


def to_on30(text: str, source: str) -> str:
    text, parts = re.subn(r"^TURNOUT HO(?=\s)", "TURNOUT On30", text, flags=re.M)
    text, titles = re.subn(r"^CONTENTS (.*\S)", r"CONTENTS \1 (On30)", text, count=1, flags=re.M)
    fixed = 0
    for number, side in NO6.items():
        text, n = re.subn(rf'^(TURNOUT On30 +"[^"\n]*\t{number}".*)\n(?:\t.*\n)*?\tEND$',
                          lambda m, s=side: m[1] + "\n" + number_six(s), text, flags=re.M)
        fixed += n
    if not parts or not titles or fixed != len(NO6):
        raise LibraryError(f"{source} does not look like the HO E-Z Track library")
    return NOTICE.format(source=source) + text


def setup_library() -> tuple[Path, bool]:
    """Make the On30 library. Returns its path and whether anything was written."""
    shared = installed_files()
    if not shared:
        raise LibraryError("XTrackCAD's parts libraries were not found. Install XTrackCAD, or "
                           "set XTRKCAD_PATH to the program")
    source = next((shared / "params" / n for n in HO_NAMES
                   if (shared / "params" / n).is_file()), None)
    if not source:
        raise LibraryError(f"no HO E-Z Track library in {shared / 'params'}")
    data = to_on30(source.read_bytes().decode("utf-8"), source.name).encode("utf-8")
    out = on30_path()
    if out.is_file() and out.read_bytes() == data:
        return out, False
    if out.is_file() and b"made by xtrackcad-mcp" not in out.read_bytes()[:200]:
        raise LibraryError(f"{out} already exists and was not made by this command; "
                           "move it away first")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return out, True
