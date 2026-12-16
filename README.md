# xtrackcad-mcp

An [MCP](https://modelcontextprotocol.io) server that lets an AI read, build, check and draw
[XTrackCAD](https://sourceforge.net/projects/xtrkcad-fork/) model railroad plans.

Ask for "a run-around with #5 turnouts and an engine house spur" and the AI can place real track
parts, join them end to end, check the result against your railroad's standards, and have
XTrackCAD itself open the plan and export a picture.

![Chilkoot Junction, drawn by this server](https://raw.githubusercontent.com/KK4HFJ/xtrackcad-mcp/main/docs/junction-render.png)

The same file, opened and exported by XTrackCAD:

![Chilkoot Junction, exported by XTrackCAD](https://raw.githubusercontent.com/KK4HFJ/xtrackcad-mcp/main/docs/junction-xtrackcad.png)

## What you need

- Python 3.11 or newer, and the cairo graphics library (`libcairo2` on Debian, Ubuntu and Pi OS).
- [XTrackCAD](https://sourceforge.net/projects/xtrkcad-fork/), which is not included here. On
  Debian, Ubuntu and Pi OS it is the `xtrkcad` package; for Windows and Mac, use the installer
  from SourceForge.
- For `xtrackcad_screenshot` only: Linux with `xvfb`, `xdotool` and `scrot`, which run XTrackCAD
  with no screen.

On Debian, Ubuntu or Pi OS, this installs all of it:

```
sudo apt install xtrkcad libcairo2 xvfb xdotool scrot
```

It was built and tested on a Raspberry Pi 5 with Debian 13 and XTrackCAD 5.3.0. It has not been
tested on Windows or Mac.

XTrackCAD is looked for on the PATH, or where `XTRKCAD_PATH` points. Once the parts library below
has been made, every tool except `xtrackcad_screenshot` works without it.

## Install

```
git clone https://github.com/KK4HFJ/xtrackcad-mcp
cd xtrackcad-mcp
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/xtrackcad-mcp setup-library
```

`setup-library` copies the HO E-Z Track library from your XTrackCAD installation to your own
parameter folder (`~/.xtrkcad/params`, or `%APPDATA%\XTrackCAD\params` on Windows) as
`BachmannEZ-On30.xtp`, with its scale changed to On30. Running it again changes nothing. To use
that library in XTrackCAD yourself, choose File > Parameter Files > Browse.

Add it to Claude Code on the same machine:

```
claude mcp add xtrackcad -- /path/to/xtrackcad-mcp/.venv/bin/xtrackcad-mcp
```

Or from another computer, over SSH with a key:

```
claude mcp add xtrackcad -- ssh -T user@your-pi /path/to/xtrackcad-mcp/.venv/bin/xtrackcad-mcp
```

Layouts are saved in `~/xtrackcad-layouts`. Set `XTCMCP_DIR` to use another folder.

## Tools

| Tool | What it does |
| --- | --- |
| `list_parts` | Search a parts library and list the other libraries |
| `new_layout`, `open_layout`, `save_layout` | Start, open and save. Only `save_layout` writes to disk |
| `add_part` | Add a part, joined to an open endpoint or placed at x, y and angle |
| `add_cut_track` | Add a straight or curve cut to length, for railroads that allow cut pieces |
| `close_gap` | Join two open endpoints with stock pieces only, or say what cut piece is needed |
| `remove_track`, `set_elevation` | Change what is there |
| `describe` | Every track, joint, height and open endpoint |
| `check_layout` | Check the plan against a rule set |
| `set_deck_thickness` | Set how thick the bridge is at one crossing |
| `parts_list` | Count the parts, with cut pieces listed separately |
| `profile` | Heights and grades along a run |
| `render` | Draw the plan as PNG or SVG, with faults in red |
| `xtrackcad_screenshot` | Have the real XTrackCAD open the plan and export a picture |

Lengths are inches. Angles are degrees clockwise from north, as in XTrackCAD.

## Parts libraries

The default is Bachmann E-Z Track for On30, made by `setup-library`. On30 uses the same track gauge
as HO. Any library that comes with XTrackCAD, such as Atlas, works too: pass its name in
`libraries` when you start a layout.

## Rules

The included rule set, `cmt`, is for the Chilkoot Mining & Timber, an On30 railroad:

| Rule | Limit |
| --- | --- |
| Radius on main and climb | 26 in or more |
| Radius on spurs, sidings, run-arounds and loops | 18 in or more |
| Grade, plus 32 / radius on curves | 3.5% or less |
| Change of grade | Eased over 12 in or more, clear of turnouts, level track and other easements |
| Spurs, industry tracks, cassettes and gates | Level |
| Run-around length between fouling points | 42 in or more |
| Clearance under a crossing track, from the lower railhead to the underside of its deck | 4 in or more |
| Centers of parallel straight tracks | 3 in or more |
| Near rail to the fascia (front edge of the deck) | 2 in or more |
| Far rail to the backdrop, or to the wall where no deck is drawn | 3 in or more |
| Track and deck edges | Inside the room |
| Reach, from the fascia to the far rail of the farthest track | 24 in at 36 in railhead, down to 18 in at 54 in |
| Pieces | Stock only; a gap that needs a cut piece is a fault, with its length |
| Open endpoints | Reported, unless cassette or bumper |

A track's role comes from the name of its XTrackCAD layer: Main, Climb, Spur, Siding, Run-around,
Loop, Industry, Cassette or Gate. Anything else counts as main.

`set_benchwork` draws a deck's front and back edges, and `mark_access` marks a reach-through opening or
removable scenery, where too long a reach is a warning instead of a fault. Both are kept as drawn lines
on layers such as "Benchwork lower fascia (36 in)", so XTrackCAD shows and saves them. Fascia and reach
are only checked where benchwork is drawn.

`ease_grades` marks a vertical easement at every change of grade, as a line drawn along the track on the
layer "Vertical easement". Heights in the file still change grade at a joint, which is the middle of the
easement, as on a surveyor's profile.

To use your own standards, copy `src/xtcmcp/rules/cmt.json` to a new name in the same folder, edit
it, and pass that name to `check_layout`.

## Limits

- XTrackCAD draws the #6 turnouts (44135, 44136) 11.5 in long, but owners measure 15.5 in, so
  `setup-library` redraws them. Where the diverging end sits comes from one owner's measurements.
  Check a real one before you buy or cut to a plan. The other turnouts are XTrackCAD's, unmeasured.
- If you ran `setup-library` before this fix, run it again. Plans already saved keep the old, short #6 turnouts, so lay them out again.
- A fouling point is where track centers are 3 in apart (`fouling_distance` in the rules).
- An upper deck is taken as 5 in thick, from its railhead to the bottom of its benchwork, so
  stacked decks need 9 in railhead to railhead (`deck_thickness_in` in the rules). For a bridge,
  which is thinner, use `set_deck_thickness` on each upper piece that crosses. It is kept in that
  track's layer name, such as "Main (deck 1.5 in)".
- `close_gap` tries up to three pieces from each side with a straight run between them. A gap it
  can't close may still have a longer solution. Joints may be off by 0.01 in and 1 degree.
- Easements, Bezier curves and turntables are treated as straight lines, and their radius is not
  checked. `check_layout` says when a plan has any.
- Where track branches between two heights you have set, the heights in between can differ from
  XTrackCAD's. Set a height at each junction to avoid this. Unbranched runs match.
- Turntables can't be added, so `list_parts` leaves them out.
- Layouts saved in XTrackCAD's older formats are converted by XTrackCAD when opened. Without it
  they open read-only.
- One layout is open at a time.

## Tests

```
.venv/bin/pip install -e ".[test]"
.venv/bin/pytest
```

They make the On30 library, read and rewrite all of XTrackCAD's example layouts, build an oval and
a junction, plant faults to be found, and compare this server's picture with XTrackCAD's. Tests that
need XTrackCAD are skipped if it is not installed.

## License

GPL-2.0-or-later. No XTrackCAD files are included. The library that `setup-library` makes is a
modified copy of XTrackCAD's, and stays under XTrackCAD's license (GPL-2.0-or-later). Bachmann, E-Z
Track and Atlas are trademarks of their owners, who have no part in this project.
