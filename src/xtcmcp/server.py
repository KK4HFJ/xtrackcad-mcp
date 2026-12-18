"""MCP server for reading, building, checking and drawing XTrackCAD plans.

Each session has one layout open at a time, in memory. Only save_layout writes to disk, and
only inside the layouts folder: XTCMCP_DIR, or ~/xtrackcad-layouts.
"""
from __future__ import annotations

import argparse
from importlib import metadata
import functools
import inspect
import os
import sys
import tempfile
import threading
from contextvars import ContextVar
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.mcpserver import Context, Image
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import benchwork, checks, easements, stock
from .driver import XTrackCAD, library_contents, missing_programs
from .layout import ROLES, Layout, LayoutError, find_part, load_library
from .library import (HO_NAMES, N_NAMES, NO_LIBRARY, ON30_NAME, LibraryError, installed_files,
                      on30_path, path_setting, setup_library)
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

try:
    VERSION = metadata.version("xtrackcad-mcp")
except metadata.PackageNotFoundError:   # run from a source folder that was never installed
    VERSION = "unknown"

mcp = MCPServer("xtrackcad", version=VERSION, instructions=INSTRUCTIONS)


class State:
    """What one session has open."""

    def __init__(self):
        self.layout: Layout | None = None
        self.libraries: list[Path] = []
        self.lock = threading.Lock()        # one tool call at a time


LOCAL = State()                             # stdio has one client, so one state
OVER_HTTP = False
_state: ContextVar[State] = ContextVar("state")
_saving = threading.Lock()
_xtrackcad = threading.Lock()               # run one XTrackCAD at a time


def state_of(ctx: Context) -> State:
    """The caller's own state. Over HTTP it lives and dies with the caller's session."""
    if not OVER_HTTP:
        return LOCAL
    connection = ctx.request_context.session._connection
    if connection.session_id is None:
        raise LayoutError("this server needs a client that keeps an MCP session")
    return connection.state.setdefault("xtcmcp", State())


def home() -> Path:
    d = path_setting("XTCMCP_DIR") or Path.home() / "xtrackcad-layouts"
    if not d.is_absolute():
        # It would depend on where the server was started. For the desktop extension that is
        # its own folder, which an update may replace.
        raise LayoutError(f"the layouts folder (XTCMCP_DIR) must be a full path, not {str(d)!r}")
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


def default_library(scale: str) -> str | None:
    """The E-Z Track library for a scale, if it is there."""
    if scale == "On30":
        return DEFAULT_LIBRARY if on30_path().is_file() else None
    names = {"HO": HO_NAMES, "N": N_NAMES}.get(scale, ())
    here = library_names()
    return next((n for n in (Path(x).stem for x in names) if n in here), None)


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


def no_parts(scale: str) -> str:
    return NO_LIBRARY if scale == "On30" else (
        f"no {scale} parts library is in use; list_parts shows the names, and new_layout and "
        "open_layout take them in `libraries`")


def use_libraries(names, scale: str) -> list:
    names = names or [n for n in [default_library(scale)] if n]
    _state.get().libraries = [library_path(n) for n in names]
    return [p for lib in _state.get().libraries for p in load_library(lib)]


def current() -> Layout:
    if _state.get().layout is None:
        raise LayoutError("no layout is open; use new_layout or open_layout")
    return _state.get().layout


def tool(hints: ToolAnnotations):
    """Register a tool with its hints. No tool reaches the internet, so none is open-world.

    Destructive means it replaces or removes something that was there. ToolError is the only
    kind of error whose message reaches the client.
    """
    return lambda fn: _register(fn, hints)


def _register(fn, hints: ToolAnnotations):
    @functools.wraps(fn)
    def wrapped(ctx, **kwargs):
        try:
            state = state_of(ctx)
            with state.lock:
                _state.set(state)
                return fn(**kwargs)
        except (LayoutError, ValueError, FileNotFoundError, RuntimeError) as e:
            raise ToolError(str(e)) from None
    # The client does not see ctx; the MCP library fills it in.
    sig = inspect.signature(fn)
    ctx = inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=Context)
    del wrapped.__wrapped__
    wrapped.__signature__ = sig.replace(parameters=[*sig.parameters.values(), ctx])
    wrapped.__annotations__ = {**fn.__annotations__, "ctx": Context}
    return mcp.tool(structured_output=False, annotations=hints)(wrapped)


def after(result: dict) -> dict:
    return {**result, "open_endpoints": current().open_ends()}


def in_xtrackcad(job, dpi: float = 10):
    """Run job(app) on the open layout in the real XTrackCAD."""
    with tempfile.TemporaryDirectory(prefix="xtcmcp-") as d:
        path = Path(d) / "layout.xtc"
        path.write_bytes(current().doc.dump())
        with _xtrackcad, XTrackCAD(path, _state.get().libraries, current().scale, dpi=dpi) as app:
            return job(app, Path(d))


@tool(ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                      openWorldHint=False))
def list_parts(search: str = "", library: str = "") -> dict:
    """List the parts in a library, optionally only those containing the search words.

    Without `library` it uses the open layout's, or Bachmann E-Z Track for On30 if none is open.
    `other_libraries` names the rest, such as Atlas, and Kato for N. Each part's endpoints are given with the part lying at
    0,0 and pointing east.
    """
    if not library:
        used = _state.get().libraries if _state.get().layout else []
        library = DEFAULT_LIBRARY if not used or used[0] == on30_path() else used[0].stem
    others = [n for n in library_names() if n != library]
    if library == DEFAULT_LIBRARY and not on30_path().is_file():
        return {"library": library, "count": 0, "parts": [], "note": NO_LIBRARY,
                "other_libraries": others}
    words = search.lower().split()
    found = [{"part": p.description, "number": p.plain_number or p.number, "maker": p.maker,
              "section": p.section,
              **({"also": f"{p.number}, the E-Z Command DCC version"} if p.plain_number else {}),
              "endpoints": [[round(e.pos[0], 3), round(e.pos[1], 3), round(e.angle, 3)]
                            for e in p.ends], **({"warning": p.doubt} if p.doubt else {})}
             for p in load_library(library_path(library))
             if all(w in f"{p.title} {p.plain_number} {p.section}".lower() for w in words)]
    return {"library": library_contents(library_path(library)), "count": len(found),
            "parts": found, "other_libraries": others}


@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True,
                      openWorldHint=False))
def new_layout(title: str, width: float, height: float, scale: str = "On30",
               libraries: list[str] | None = None) -> dict:
    """Start an empty layout in a room width x height inches, replacing the open one.

    scale is XTrackCAD's name for it: On30, HO or N have an E-Z Track library and a rule set
    that are used by default. O (US 1:48), O(Fine) (British 7 mm) and OO have a rule set but no
    default library. For other track, give `libraries` names from list_parts.
    """
    _state.get().layout = Layout.new(title, width, height, use_libraries(libraries, scale), scale)
    return describe_current()


@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True,
                      openWorldHint=False))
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
    doc = XtcFile.read(path)
    parts = use_libraries(libraries, doc.value("SCALE"))
    layout = Layout(doc, parts)
    old = layout.version < 12
    converted = old and not missing_programs()
    if converted:
        with tempfile.TemporaryDirectory(prefix="xtcmcp-") as d:
            with _xtrackcad, XTrackCAD(path, _state.get().libraries, layout.scale) as app:
                app.resave(Path(d) / "new.xtc")
            layout = Layout(XtcFile.read(Path(d) / "new.xtc"), parts)
    _state.get().layout = layout
    return {"converted_from_older_format": converted, "read_only": old and not converted,
            **describe_current()}


@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True,
                      openWorldHint=False))
def save_layout(name: str, overwrite: bool = False) -> dict:
    """Write the open layout to the layouts folder as NAME.xtc."""
    path = inside(name if name.lower().endswith(".xtc") else f"{name}.xtc")
    data = current().doc.dump()
    with _saving:
        if path.exists() and not overwrite:
            raise LayoutError(f"{path.name} already exists; pass overwrite=true to replace it")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
    return {"saved": str(path), "bytes": len(data)}


@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False,
                      openWorldHint=False))
def add_part(part: str, role: str = "main", leg: int = 1, join_track: int | None = None,
             join_endpoint: int | None = None, x: float | None = None, y: float | None = None,
             angle: float | None = None) -> dict:
    """Add a library part, found by number ("44559") or words ("#6 left turnout").

    Give join_track and join_endpoint to attach it to an open endpoint, or x, y and angle to
    place it freely. `leg` is the part's own endpoint that goes there. To curve the other way,
    attach a curve by its other end (leg=2).

    A turntable is a library part too ("turntable" in list_parts). `leg` is the exit that goes
    there, and free_exits lists the rest. Spare exits are not open endpoints and need no track.
    Exits opposite each other count as joined across the bridge.
    """
    if not current().parts:
        raise LayoutError(no_parts(current().scale))
    lay = current()
    result = after(lay.add_part(part, leg, role, join_track, join_endpoint, x, y, angle))
    if lay.track(result["track"]).turntable:
        result["free_exits"] = lay.free_exits(result["track"])
    doubt = find_part(lay.parts, part).doubt
    return {**result, "warning": doubt} if doubt else result


@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False,
                      openWorldHint=False))
def add_cut_track(length: float, radius: float | None = None, direction: str = "right",
                  role: str = "main", join_track: int | None = None,
                  join_endpoint: int | None = None, x: float | None = None,
                  y: float | None = None, angle: float | None = None) -> dict:
    """Add a piece cut to length, straight or curved. Use close_gap first.

    Its endpoint 2 is the far end, except that on a curve to the left it is endpoint 1;
    open_endpoints in the reply shows which is free.

    A railroad that uses stock pieces only, such as `cmt`, counts each cut piece as a fault.
    parts_list reports them separately, because they can't be bought as they are.
    """
    return after(current().add_cut_track(length, radius, direction, role, join_track,
                                         join_endpoint, x, y, angle))


@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False,
                      openWorldHint=False))
def close_gap(from_track: int, from_endpoint: int, to_track: int, to_endpoint: int,
              role: str = "main", turnouts: bool = False, rules: str = "",
              add: bool = True) -> dict:
    """Join two open endpoints using stock pieces only: straights and curves, within 0.01 in.

    Of the ways it finds, it adds the one that breaks fewest rules, then the one with
    fewest pieces and least bending. turnouts=true lets it use turnouts too, whose other leg is left open. add=false
    only reports. If nothing fits, the layout is left as it was and the fault says why, such
    as "needs a cut piece, 0.55 in": move one side by a stock length and try again.
    """
    return after(stock.close_gap(current(), (from_track, from_endpoint), (to_track, to_endpoint),
                                 role, optional_rules(rules), turnouts, add))


@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True,
                      openWorldHint=False))
def remove_track(track: int) -> dict:
    """Remove one track. Its neighbors' endpoints become open."""
    return after(current().remove_track(track))


@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True,
                      openWorldHint=False))
def set_elevation(track: int, endpoint: int, height: float | None = None) -> dict:
    """Set the height in inches of an endpoint, or clear it by leaving height out.

    Track between two set heights climbs evenly.
    """
    return after(current().set_elevation(track, endpoint, height))


@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True,
                      openWorldHint=False))
def ease_grades(length: float | None = None, rules: str = "") -> dict:
    """Mark a vertical easement, a smooth curve from one grade to the next, at every change of grade.

    Set all the heights first, then call this; call it again after changing them. Each easement
    is centered on the joint where the grade changes, so it needs half its length free on each
    side. no_room says what is in the way: a turnout, level track such as a spur or gate, or the
    next easement. Move the change of grade away from it and call this again. length is in inches;
    without it, the rules' own is used.
    """
    limits = checks.rules_for(current(), rules)
    length = limits["vertical_easement_in"] if length is None else length
    if not 0 < length <= 120:
        raise LayoutError("length is in inches and must be above 0")
    return {"easements": easements.mark(current(), limits, length)}


@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True,
                      openWorldHint=False))
def set_deck_thickness(track: int, thickness: float | None = None) -> dict:
    """Set how thick the bridge or deck under one track is, for the overhead clearance check.

    Give the upper track at a crossing, and the inches from its railhead to the underside of
    what carries it. Leave thickness out to go back to the rules' figure, which is for a whole
    deck with its framing in `cmt` (5 in), and for a plain roadbed in the HO and N sets (1 in).
    """
    return after(current().set_deck(track, thickness))


@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True,
                      openWorldHint=False))
def set_benchwork(deck: str, railhead: float, fascia: list[list[float]],
                  backdrop: list[list[float]], railhead_to: float | None = None) -> dict:
    """Draw a deck's front edge (fascia) and back edge (backdrop), each a list of [x, y] points.

    Track is checked against the deck that carries its railhead height: `railhead`, or from
    `railhead` up to `railhead_to` for a deck that climbs. Calling it again for the same deck
    replaces its edges and removes its access spots. They are saved with the layout.
    """
    benchwork.set_deck(current(), deck, fascia, backdrop, railhead, railhead_to)
    return {"benchwork": describe_decks()}


@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False,
                      openWorldHint=False))
def mark_access(deck: str, x: float, y: float, width: float | None = None,
                depth: float | None = None, kind: str = benchwork.KINDS[0],
                diameter: float | None = None, replace: bool = False) -> dict:
    """Mark a spot on a deck where track can be reached another way than over the fascia.

    A rectangle: x, y is its southwest corner, width runs east and depth north. A round
    opening: give diameter instead of width and depth, and x, y is its centre.
    kind is "reach-through opening", a hole in the deck the operator stands in: reach is then
    measured from its edge or the fascia, whichever is nearer, and the track must keep the
    rules' min_access_margin_in of deck between its near rail and the hole. Or "removable
    scenery": track inside it that is too far from the fascia is then a warning, not a fault. With replace=true the deck's other access
    spots are removed first; otherwise this one is added beside them. remove_access removes one.
    """
    benchwork.add_access(current(), deck, kind, x, y, width, depth,
                         diameter=diameter, replace=replace)
    return {"benchwork": describe_decks()}


@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False,
                      openWorldHint=False))
def remove_access(deck: str, index: int) -> dict:
    """Remove one access spot from a deck. index is the spot's number in describe's
    benchwork list, counted from 1; the spots after it move up one."""
    benchwork.remove_access(current(), deck, index)
    return {"benchwork": describe_decks()}


def describe_access(n: int, kind: str, shape) -> dict:
    round_ = benchwork.circle(shape)
    if round_:
        (cx, cy), d = round_
        return {"index": n, "kind": kind, "shape": "circle",
                "center": [round(cx, 3), round(cy, 3)], "diameter": round(d, 3)}
    return {"index": n, "kind": kind, "shape": "outline", "outline": shape}


def optional_rules(name: str) -> dict | None:
    """The named rules, or the ones for the layout's scale, or None if it has none."""
    return checks.rules_for(current(), name) if name or checks.default_rules(current().scale) else None


def describe_decks() -> list[dict]:
    return [{"deck": d.name, "railhead": [d.low, d.high], "fascia": d.fascia,
             "backdrop": d.backdrop,
             "access": [describe_access(n, k, s) for n, (k, s) in enumerate(d.access, 1)]}
            for d in benchwork.decks(current())]


def describe_current() -> dict:
    lay = current()
    length: dict[str, float] = {}
    tracks = []
    z = lay.elevations()
    for t in lay.tracks.values():
        role = lay.role(t)
        run = 0.0 if t.turntable else max((r.length for r in t.routes), default=0.0)
        table = {} if not t.turntable else {"turntable": {
            "center": [round(v, 3) for v in t.turntable[0]],
            "diameter": round(2 * t.turntable[1], 3)}}
        length[role] = round(length.get(role, 0.0) + run, 3)
        deck = {} if lay.deck(t) is None else {"deck_thickness": lay.deck(t)}
        tracks.append({"track": t.id, "part": t.name, "role": role, "length": round(run, 3), **deck, **table,
                       "endpoints": [{"x": round(e.pos[0], 3), "y": round(e.pos[1], 3),
                                      "angle": round(e.angle, 3), "joined_to": e.joined,
                                      "height": round(z[t.id, i], 3)}
                                     for i, e in enumerate(t.ends)]})
    box = lay.bounds()
    note = {} if lay.parts else {"note": no_parts(lay.scale)}
    return {**note, "server_version": VERSION, "title": lay.doc.value("TITLE1"), "scale": lay.scale, "room": lay.room,
            "libraries": [library_contents(p) for p in _state.get().libraries],
            "track_count": len(tracks), "length_by_role": length,
            "track_area": [round(v, 3) for v in box] if box else None,
            "benchwork": describe_decks(),
            "tracks": tracks, "open_endpoints": lay.open_ends()}


@tool(ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                      openWorldHint=False))
def describe() -> dict:
    """Describe the open layout: every track, its joints and heights, and the open endpoints."""
    return describe_current()


@tool(ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                      openWorldHint=False))
def check_layout(rules: str = "") -> dict:
    """Check the open layout against a rule set.

    Without `rules` it uses the one for the layout's scale: `cmt` for On30 (the Chilkoot Mining
    & Timber, an example), `ho-default`, `n-default`, `o-us-default` for O, `o-uk-default` for
    O(Fine) or `oo-default` for OO. All but `cmt` are starting points: tell the user to check them
    against their own equipment.

    Fascia, backdrop and reach are checked once set_benchwork has drawn the decks.
    """
    return checks.check(current(), rules)


@tool(ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                      openWorldHint=False))
def parts_list() -> dict:
    """Count the parts used, with track cut to length listed separately."""
    return current().parts_list()


@tool(ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                      openWorldHint=False))
def profile(start_track: int, start_endpoint: int, to_track: int) -> dict:
    """Heights and grades along the shortest run that leaves start_track by start_endpoint."""
    return checks.profile(current(), start_track, start_endpoint, to_track)


@tool(ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                      openWorldHint=False))
def render(dpi: float = 10, labels: bool = False, show_faults: bool = True,
           rules: str = "", format: str = "png"):
    """Draw the open layout. Faults are red and circled; labels=true adds track numbers."""
    lay = current()
    faults = checks.check(lay, r)["faults"] if show_faults and (r := optional_rules(rules)) else []
    data = draw(lay, faults, dpi, format, labels)
    return data.decode("utf-8") if format == "svg" else Image(data=data, format="png")


# Not read-only: it writes a temporary copy of the plan for XTrackCAD to open.
@tool(ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True,
                      openWorldHint=False))
def xtrackcad_screenshot(dpi: float = 10):
    """Have the real XTrackCAD open the layout and export a picture of it. Takes ~10 s.

    This works where the server runs on Linux or Windows; XTrackCAD stays out of sight. The server
    may be on another computer, such as a Raspberry Pi reached over SSH. On a Mac, use render.
    """
    if not 1 <= dpi <= 100:
        raise LayoutError("dpi must be between 1 and 100")

    def job(app, folder):
        seen = app.unexpected_windows()
        if seen:
            raise LayoutError(f"XTrackCAD showed {', '.join(seen)} on opening the layout")
        app.export_bitmap(folder / "out.png")
        return (folder / "out.png").read_bytes()
    return Image(data=in_xtrackcad(job, dpi), format="png")


def make_library(quiet=False):
    try:
        path, written = setup_library()
    except (LibraryError, OSError) as e:
        if not quiet:
            sys.exit(f"setup-library: {e}")
        print(f"xtrackcad-mcp: {e}", file=sys.stderr)
        return
    if not quiet:
        print(f"made {path}" if written else f"{path} is up to date; nothing to change")
        print("To use it in XTrackCAD yourself: File > Parameter Files > Browse.")


def main(argv: list[str] | None = None):
    global OVER_HTTP
    p = argparse.ArgumentParser(prog="xtrackcad-mcp", description="With no options, serves one "
                                "client on stdio.")
    p.add_argument("command", nargs="?", choices=["setup-library", "make-token"],
                   help="make the On30 parts library, or a token for --http, and stop")
    p.add_argument("--http", action="store_true",
                   help="serve over HTTP, on this computer only; needs a token")
    p.add_argument("--port", type=int, help="port for --http (8000)")
    p.add_argument("--public-host", metavar="NAME",
                   help="name of the HTTPS site that passes requests on to --http")
    a = p.parse_args(argv)
    if a.command and (a.http or a.port or a.public_host):
        p.error(f"{a.command} takes no options")
    if not a.http and (a.port is not None or a.public_host):
        p.error("--port and --public-host go with --http")
    if a.command == "setup-library":
        return make_library()
    if a.http or a.command:
        from . import http
        try:
            if a.command:
                print(f"made a token in {http.make_token()}; keep that file private")
                return None
            OVER_HTTP = True
            return http.serve(mcp, 8000 if a.port is None else a.port, a.public_host)
        except (http.TokenError, OSError) as e:
            sys.exit(f"xtrackcad-mcp: {e}")
    if missing_programs():
        print("xtrackcad-mcp: not found: " + ", ".join(missing_programs())
              + "; xtrackcad_screenshot is unavailable", file=sys.stderr)
    mcp.run("stdio")
    return None


if __name__ == "__main__":
    main()
