"""MCP server (stdio) for reading, building, checking and drawing XTrackCAD plans.

One layout is open at a time, in memory. Only save_layout writes to disk, and only inside
the layouts folder: XTCMCP_DIR, or ~/xtrackcad-layouts.
"""
from __future__ import annotations

import functools
import os
import sys
import tempfile
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError

from . import benchwork, checks, easements, stock
from .driver import XTrackCAD, library_contents, missing_programs
from .layout import ROLES, Layout, LayoutError, load_library
from .library import (NO_LIBRARY, ON30_NAME, LibraryError, installed_files, on30_path,
                      setup_library)
from .render import render as draw
from .xtcfile import XtcFile

DEFAULT_LIBRARY = ON30_NAME

INSTRUCTIONS = f"""Build model railroad plans for XTrackCAD.

Lengths are inches. Angles are degrees clockwise from north, so 90 points east (right).
Start with new_layout or open_layout, then add_part. Place the first part with x, y and
angle (the heading the track sets off in); join each later part to an open endpoint with
join_track and join_endpoint. `leg` picks which endpoint of the new part goes there: for a
turnout, 1 is the points end, 2 the straight leg, 3 the diverging leg.
Each track has a role, which decides the rules it is checked against: {', '.join(ROLES)}.
Any endpoint that lands within 0.01 in of another open one is joined to it automatically;
near_misses lists ones that came close. To meet an existing endpoint,
use close_gap, which finds stock pieces that fit. Nothing is written to disk until save_layout."""

mcp = MCPServer("xtrackcad", instructions=INSTRUCTIONS)


class State:
    layout: Layout | None = None
    libraries: list[Path] = []


def home() -> Path:
    d = Path(os.environ.get("XTCMCP_DIR", "~/xtrackcad-layouts")).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    return d.resolve()


def inside(name: str) -> Path:
    path = (home() / name).resolve()
    if not path.is_relative_to(home()) or path.suffix.lower() != ".xtc":
        raise LayoutError("layout names must end in .xtc and stay inside the layouts folder")
    return path


def shared(kind: str) -> Path:
    """XTrackCAD's own params or examples folder."""
    folder = installed_files()
    if not folder:
        raise LayoutError(f"XTrackCAD's {kind} were not found; is it installed?")
    return (folder / kind).resolve()


def library_path(name: str) -> Path:
    if name == DEFAULT_LIBRARY:
        if not on30_path().is_file():
            raise LayoutError(NO_LIBRARY)
        return on30_path()
    folder = shared("params")
    path = (folder / f"{name}.xtp").resolve()
    if path.parent != folder or not path.is_file():
        raise LayoutError(f"no parts library {name!r}; list_parts shows the names")
    return path


def library_names() -> list[str]:
    folder = installed_files()
    return [DEFAULT_LIBRARY, *(sorted(p.stem for p in (folder / "params").glob("*.xtp"))
                               if folder else [])]


def use_libraries(names) -> list:
    if not names and not on30_path().is_file():
        State.libraries = []
        return []
    State.libraries = [library_path(n) for n in (names or [DEFAULT_LIBRARY])]
    return [p for lib in State.libraries for p in load_library(lib)]


def current() -> Layout:
    if State.layout is None:
        raise LayoutError("no layout is open; use new_layout or open_layout")
    return State.layout


def tool(fn):
    """Register a tool. ToolError is the only kind whose message reaches the client."""
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (LayoutError, ValueError, FileNotFoundError, RuntimeError) as e:
            raise ToolError(str(e)) from None
    return mcp.tool(structured_output=False)(wrapped)


def after(result: dict) -> dict:
    return {**result, "open_endpoints": current().open_ends()}


def in_xtrackcad(job, dpi: float = 10):
    """Run job(app) on the open layout in the real XTrackCAD."""
    with tempfile.TemporaryDirectory(prefix="xtcmcp-") as d:
        path = Path(d) / "layout.xtc"
        path.write_bytes(current().doc.dump())
        with XTrackCAD(path, State.libraries, current().scale, dpi=dpi) as app:
            return job(app, Path(d))


@tool
def list_parts(search: str = "", library: str = DEFAULT_LIBRARY) -> dict:
    """List the parts in a library, optionally only those containing the search words.

    The default library is Bachmann E-Z Track for On30. `other_libraries` names the ones that
    come with XTrackCAD, such as Atlas. Each part's endpoints are given with the part lying at
    0,0 and pointing east.
    """
    others = [n for n in library_names() if n != library]
    if library == DEFAULT_LIBRARY and not on30_path().is_file():
        return {"library": library, "count": 0, "parts": [], "note": NO_LIBRARY,
                "other_libraries": others}
    words = search.lower().split()
    found = [{"part": p.description, "number": p.number, "maker": p.maker, "section": p.section,
              "endpoints": [[round(e.pos[0], 3), round(e.pos[1], 3), round(e.angle, 3)]
                            for e in p.ends]}
             for p in load_library(library_path(library))
             if all(w in f"{p.title} {p.section}".lower() for w in words)]
    return {"library": library_contents(library_path(library)), "count": len(found),
            "parts": found, "other_libraries": others}


@tool
def new_layout(title: str, width: float, height: float, scale: str = "On30",
               libraries: list[str] | None = None) -> dict:
    """Start an empty layout in a room width x height inches, replacing the open one."""
    State.layout = Layout.new(title, width, height, use_libraries(libraries), scale)
    return describe_current()


@tool
def open_layout(name: str, example: bool = False, libraries: list[str] | None = None) -> dict:
    """Open a saved layout, or with example=true one of XTrackCAD's own examples.

    Files in an older format are first converted by XTrackCAD itself, in memory. Without
    XTrackCAD they open read-only: they can be checked and drawn but not changed.
    """
    if example:
        folder = shared("examples")
        path = (folder / (name if name.endswith(".xtc") else f"{name}.xtc")).resolve()
        if path.parent != folder:
            raise LayoutError("no such example")
    else:
        path = inside(name)
    if not path.is_file():
        raise LayoutError(f"no layout called {name!r}")
    parts = use_libraries(libraries)
    layout = Layout(XtcFile.read(path), parts)
    old = layout.version < 12
    converted = old and not missing_programs()
    if converted:
        with tempfile.TemporaryDirectory(prefix="xtcmcp-") as d:
            with XTrackCAD(path, State.libraries, layout.scale) as app:
                app.resave(Path(d) / "new.xtc")
            layout = Layout(XtcFile.read(Path(d) / "new.xtc"), parts)
    State.layout = layout
    return {"converted_from_older_format": converted, "read_only": old and not converted,
            **describe_current()}


@tool
def save_layout(name: str, overwrite: bool = False) -> dict:
    """Write the open layout to the layouts folder as NAME.xtc."""
    path = inside(name if name.lower().endswith(".xtc") else f"{name}.xtc")
    if path.exists() and not overwrite:
        raise LayoutError(f"{path.name} already exists; pass overwrite=true to replace it")
    path.parent.mkdir(parents=True, exist_ok=True)
    data = current().doc.dump()
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return {"saved": str(path), "bytes": len(data)}


@tool
def add_part(part: str, role: str = "main", leg: int = 1, join_track: int | None = None,
             join_endpoint: int | None = None, x: float | None = None, y: float | None = None,
             angle: float | None = None) -> dict:
    """Add a library part, found by number ("44135") or words ("#6 left turnout").

    Give join_track and join_endpoint to attach it to an open endpoint, or x, y and angle to
    place it freely. `leg` is the part's own endpoint that goes there. To curve the other way,
    attach a curve by its other end (leg=2).
    """
    if not current().parts:
        raise LayoutError(NO_LIBRARY)
    return after(current().add_part(part, leg, role, join_track, join_endpoint, x, y, angle))


@tool
def add_cut_track(length: float, radius: float | None = None, direction: str = "right",
                  role: str = "main", join_track: int | None = None,
                  join_endpoint: int | None = None, x: float | None = None,
                  y: float | None = None, angle: float | None = None) -> dict:
    """Add a piece cut to length, straight or curved. Use close_gap first.

    A railroad that uses stock pieces only, such as `cmt`, counts each cut piece as a fault.
    parts_list reports them separately, because they can't be bought as they are.
    """
    return after(current().add_cut_track(length, radius, direction, role, join_track,
                                         join_endpoint, x, y, angle))


@tool
def close_gap(from_track: int, from_endpoint: int, to_track: int, to_endpoint: int,
              role: str = "main", turnouts: bool = False, rules: str = "cmt",
              add: bool = True) -> dict:
    """Join two open endpoints using stock pieces only: straights and curves, within 0.01 in.

    Of the ways it finds, it adds the one that breaks fewest rules, then the one with
    fewest pieces and least bending. turnouts=true lets it use turnouts too, whose other leg is left open. add=false
    only reports. If nothing fits, the layout is left as it was and the fault says why, such
    as "needs a cut piece, 0.55 in": move one side by a stock length and try again.
    """
    return after(stock.close_gap(current(), (from_track, from_endpoint), (to_track, to_endpoint),
                                 role, checks.load_rules(rules), turnouts, add))


@tool
def remove_track(track: int) -> dict:
    """Remove one track. Its neighbors' endpoints become open."""
    return after(current().remove_track(track))


@tool
def set_elevation(track: int, endpoint: int, height: float | None = None) -> dict:
    """Set the height in inches of an endpoint, or clear it by leaving height out.

    Track between two set heights climbs evenly.
    """
    return after(current().set_elevation(track, endpoint, height))


@tool
def ease_grades(length: float = 12, rules: str = "cmt") -> dict:
    """Mark a vertical easement, a smooth curve from one grade to the next, at every change of grade.

    Set all the heights first, then call this; call it again after changing them. Each easement
    is centered on the joint where the grade changes, so it needs half its length free on each
    side. no_room says what is in the way: a turnout, level track such as a spur or gate, or the
    next easement. Move the change of grade away from it and call this again.
    """
    if not 0 < length <= 120:
        raise LayoutError("length is in inches and must be above 0")
    return {"easements": easements.mark(current(), checks.load_rules(rules), length)}


@tool
def set_deck_thickness(track: int, thickness: float | None = None) -> dict:
    """Set how thick the bridge or deck under one track is, for the overhead clearance check.

    Give the upper track at a crossing, and the inches from its railhead to the underside of
    what carries it. Leave thickness out to go back to the rules' figure, which is for a whole
    deck with its framing (5 in for `cmt`).
    """
    return after(current().set_deck(track, thickness))


@tool
def set_benchwork(deck: str, railhead: float, fascia: list[list[float]],
                  backdrop: list[list[float]], railhead_to: float | None = None) -> dict:
    """Draw a deck's front edge (fascia) and back edge (backdrop), each a list of [x, y] points.

    Track is checked against the deck that carries its railhead height: `railhead`, or from
    `railhead` up to `railhead_to` for a deck that climbs. Calling it again for the same deck
    replaces its edges and removes its access spots. They are saved with the layout.
    """
    benchwork.set_deck(current(), deck, fascia, backdrop, railhead, railhead_to)
    return {"benchwork": describe_decks()}


@tool
def mark_access(deck: str, x: float, y: float, width: float, depth: float,
                kind: str = benchwork.KINDS[0]) -> dict:
    """Mark a spot on a deck where track can be reached another way than over the fascia.

    The spot is a rectangle: x, y is its southwest corner, width runs east and depth north.
    kind is "reach-through opening" or "removable scenery". Track inside it that is too far
    from the fascia is then a warning, not a fault.
    """
    benchwork.add_access(current(), deck, kind, x, y, width, depth)
    return {"benchwork": describe_decks()}


def describe_decks() -> list[dict]:
    return [{"deck": d.name, "railhead": [d.low, d.high], "fascia": d.fascia,
             "backdrop": d.backdrop,
             "access": [{"kind": k, "outline": s} for k, s in d.access]}
            for d in benchwork.decks(current())]


def describe_current() -> dict:
    lay = current()
    length: dict[str, float] = {}
    tracks = []
    z = lay.elevations()
    for t in lay.tracks.values():
        role = lay.role(t)
        run = max((r.length for r in t.routes), default=0.0)
        length[role] = round(length.get(role, 0.0) + run, 3)
        deck = {} if lay.deck(t) is None else {"deck_thickness": lay.deck(t)}
        tracks.append({"track": t.id, "part": t.name, "role": role, "length": round(run, 3), **deck,
                       "endpoints": [{"x": round(e.pos[0], 3), "y": round(e.pos[1], 3),
                                      "angle": round(e.angle, 3), "joined_to": e.joined,
                                      "height": round(z[t.id, i], 3)}
                                     for i, e in enumerate(t.ends)]})
    box = lay.bounds()
    note = {} if lay.parts else {"note": NO_LIBRARY}
    return {**note, "title": lay.doc.value("TITLE1"), "scale": lay.scale, "room": lay.room,
            "libraries": [library_contents(p) for p in State.libraries],
            "track_count": len(tracks), "length_by_role": length,
            "track_area": [round(v, 3) for v in box] if box else None,
            "benchwork": describe_decks(),
            "tracks": tracks, "open_endpoints": lay.open_ends()}


@tool
def describe() -> dict:
    """Describe the open layout: every track, its joints and heights, and the open endpoints."""
    return describe_current()


@tool
def check_layout(rules: str = "cmt") -> dict:
    """Check the open layout against a rule set. `cmt` is the Chilkoot Mining & Timber.

    Fascia, backdrop and reach are checked once set_benchwork has drawn the decks.
    """
    return checks.check(current(), rules)


@tool
def parts_list() -> dict:
    """Count the parts used, with track cut to length listed separately."""
    return current().parts_list()


@tool
def profile(start_track: int, start_endpoint: int, to_track: int) -> dict:
    """Heights and grades along the shortest run that leaves start_track by start_endpoint."""
    return checks.profile(current(), start_track, start_endpoint, to_track)


@tool
def render(dpi: float = 10, labels: bool = False, show_faults: bool = True,
           rules: str = "cmt", format: str = "png"):
    """Draw the open layout. Faults are red and circled; labels=true adds track numbers."""
    lay = current()
    faults = checks.check(lay, rules)["faults"] if show_faults else []
    data = draw(lay, faults, dpi, format, labels)
    return data.decode("utf-8") if format == "svg" else Image(data=data, format="png")


@tool
def xtrackcad_screenshot(dpi: float = 10):
    """Have the real XTrackCAD open the layout and export a picture of it. Takes ~10 s."""
    if not 1 <= dpi <= 100:
        raise LayoutError("dpi must be between 1 and 100")

    def job(app, folder):
        seen = app.unexpected_windows()
        if seen:
            raise LayoutError(f"XTrackCAD showed {', '.join(seen)} on opening the layout")
        app.export_bitmap(folder / "out.png")
        return (folder / "out.png").read_bytes()
    return Image(data=in_xtrackcad(job, dpi), format="png")


def main():
    args = sys.argv[1:]
    if args == ["setup-library"]:
        try:
            path, written = setup_library()
        except (LibraryError, OSError) as e:
            sys.exit(f"setup-library: {e}")
        print(f"made {path}" if written else f"{path} is up to date; nothing to change")
        print("To use it in XTrackCAD yourself: File > Parameter Files > Browse.")
    elif args:
        sys.exit("usage: xtrackcad-mcp [setup-library]")
    else:
        if missing_programs():
            print("xtrackcad-mcp: not found: " + ", ".join(missing_programs())
                  + "; xtrackcad_screenshot is unavailable", file=sys.stderr)
        mcp.run("stdio")


if __name__ == "__main__":
    main()
