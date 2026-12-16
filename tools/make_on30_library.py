"""Make BachmannEZ-On30.xtp from the HO library that ships with XTrackCAD.

    python tools/make_on30_library.py "/usr/share/xtrkcad/params/HO-Bachmann EZ.xtp" OUT

Only the scale word on each TURNOUT line and the library's title change. E-Z Track's
HO gauge (16.5 mm) is On30's gauge, so every dimension stays as it was.
"""
import re
import sys
from pathlib import Path

NOTICE = """\
# Bachmann E-Z Track for On30.
# Modified copy of "HO-Bachmann EZ.xtp" from XTrackCAD 5.3.0: the scale was changed from HO
# to On30 and the title was changed to match, 2026-12-16. Nothing else was changed.
# XTrackCAD is Copyright (C) Sillub Technology, Dave Bullis, Martin Fischer and others.
# This file is free software; you can redistribute it and/or modify it under the terms of
# the GNU General Public License as published by the Free Software Foundation; either
# version 2 of the License, or (at your option) any later version. It comes with NO
# WARRANTY. See <https://www.gnu.org/licenses/old-licenses/gpl-2.0.html>.
"""


def convert(text: str) -> tuple[str, int]:
    text, n = re.subn(r"^TURNOUT HO(?=\s)", "TURNOUT On30", text, flags=re.M)
    text, c = re.subn(r"^CONTENTS (.*\S)", r"CONTENTS \1 (On30)", text, count=1, flags=re.M)
    assert c == 1
    return NOTICE + text, n


if __name__ == "__main__":
    out, n = convert(Path(sys.argv[1]).read_bytes().decode("utf-8"))
    Path(sys.argv[2]).write_bytes(out.encode("utf-8"))
    print(n, "parts converted")
