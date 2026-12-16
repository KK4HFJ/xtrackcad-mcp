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

- Linux. It was built and tested on a Raspberry Pi 5 with Debian 13 and XTrackCAD 5.3.0.
- Python 3.11 or newer.
- XTrackCAD, plus the tools that run it with no screen:

```
sudo apt install xtrkcad xvfb xdotool scrot
```

Without those programs you can still build, check and render plans with the Bachmann E-Z Track
library. `xtrackcad_screenshot`, XTrackCAD's examples and its other parts libraries need them.

## Install

```
git clone https://github.com/KK4HFJ/xtrackcad-mcp
cd xtrackcad-mcp
python3 -m venv .venv
.venv/bin/pip install -e .
```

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
| `add_cut_track` | Add a straight or curve cut to length, for gaps no part fills |
| `remove_track`, `set_elevation` | Change what is there |
| `describe` | Every track, joint, height and open endpoint |
| `check_layout` | Check the plan against a rule set |
| `parts_list` | Count the parts, with cut pieces listed separately |
| `profile` | Heights and grades along a run |
| `render` | Draw the plan as PNG or SVG, with faults in red |
| `xtrackcad_screenshot` | Have the real XTrackCAD open the plan and export a picture |

Lengths are inches. Angles are degrees clockwise from north, as in XTrackCAD.

## Parts libraries

The default is Bachmann E-Z Track for On30, a copy of the HO library that ships with XTrackCAD
with the scale changed. On30 uses the same track gauge as HO. Any library that comes with
XTrackCAD, such as Atlas, works too: pass its name in `libraries` when you start a layout.

## Rules

The included rule set, `cmt`, is for the Chilkoot Mining & Timber, an On30 railroad:

| Rule | Limit |
| --- | --- |
| Radius on main and climb | 26 in or more |
| Radius on spurs, sidings, run-arounds and loops | 18 in or more |
| Grade, plus 32 / radius on curves | 3.5% or less |
| Spurs and industry tracks | Level |
| Run-around length between fouling points | 42 in or more |
| Height between crossing tracks | 4 in or more |
| Centers of parallel straight tracks | 3 in or more |
| Open endpoints | Reported, unless cassette or bumper |

A track's role comes from the name of its XTrackCAD layer: Main, Climb, Spur, Siding, Run-around,
Loop, Industry or Cassette. Anything else counts as main.

To use your own standards, copy `src/xtcmcp/rules/cmt.json` to a new name in the same folder, edit
it, and pass that name to `check_layout`.

## Limits

- The turnout dimensions are XTrackCAD's. They have not been measured against real pieces.
- A fouling point is where track centers are 2.5 in apart. That is this project's assumption; change
  `fouling_distance` in the rules if your equipment needs more.
- Overhead clearance is measured from railhead to railhead, so allow for the thickness of the
  upper track's deck.
- Easements, Bezier curves and turntables are treated as straight lines, and their radius is not
  checked. `check_layout` says when a plan has any.
- Where track branches between two heights you have set, the heights in between can differ from
  XTrackCAD's. Set a height at each junction to avoid this. Unbranched runs match.
- One layout is open at a time.

## Tests

```
.venv/bin/pip install -e ".[test]"
.venv/bin/pytest
```

They read and rewrite all of XTrackCAD's example layouts, build an oval and a junction, plant
faults to be found, and compare this server's picture with XTrackCAD's. Tests that need XTrackCAD
are skipped if it is not installed.

## License

GPL-2.0-or-later, the same as XTrackCAD. `BachmannEZ-On30.xtp` is a modified copy of XTrackCAD's
`HO-Bachmann EZ.xtp`; its header says what was changed. Bachmann, E-Z Track and Atlas are
trademarks of their owners, who have no part in this project.
