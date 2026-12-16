"""Compare our joint heights with the ones XTrackCAD saves for its own example layouts."""
import sys
import tempfile
from pathlib import Path

from xtcmcp.driver import XTrackCAD
from xtcmcp.layout import Layout
from xtcmcp.xtcfile import XtcFile

for name in sys.argv[1:]:
    with tempfile.TemporaryDirectory() as d, XTrackCAD(f"/usr/share/xtrkcad/examples/{name}.xtc") as x:
        x.resave(Path(d) / "s.xtc")
        lay = Layout(XtcFile.read(Path(d) / "s.xtc"))
    z = lay.elevations()
    n = ok = 0
    worst = []
    for t in lay.tracks.values():
        if not t.ends or len({e.tail[-1] for e in t.ends}) != 1:
            print("  ends differ", t.id, [e.tail[-1] for e in t.ends]) if t.ends else None
            continue
        hs = [z[t.id, i] for i in range(len(t.ends))]
        d = abs(sum(hs) / len(hs) - float(t.ends[0].tail[-1]))
        n += 1
        ok += d < 0.01
        worst.append((round(d, 3), t.id, t.kind, [round(h, 3) for h in hs], t.ends[0].tail[-1]))
    worst.sort(reverse=True)
    print(name, f"{ok} of {n} tracks agree within 0.01 in", *worst[:6], sep="\n  ")
