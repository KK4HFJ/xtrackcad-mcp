# xtrackcad-mcp

[![Tests](https://github.com/KK4HFJ/xtrackcad-mcp/actions/workflows/tests.yml/badge.svg)](https://github.com/KK4HFJ/xtrackcad-mcp/actions/workflows/tests.yml) [![PyPI](https://img.shields.io/pypi/v/xtrackcad-mcp)](https://pypi.org/project/xtrackcad-mcp/) [![M8ven Verified](https://m8ven.ai/api/agent-verify/badge?id=973a1c43483cadf5)](https://m8ven.ai/verified/verify?id=973a1c43483cadf5)

<!-- mcp-name: io.github.KK4HFJ/xtrackcad-mcp -->

An [MCP](https://modelcontextprotocol.io) server that lets an AI read, build, check and draw
[XTrackCAD](https://sourceforge.net/projects/xtrkcad-fork/) model railroad plans.

Ask for "a run-around with #5 turnouts and an engine house spur" and the AI can place real track
parts, join them end to end, check the result against your railroad's standards, and have
XTrackCAD itself open the plan and export a picture. It works in On30, HO, N, O and OO.

![Chilkoot Junction, drawn by this server](https://raw.githubusercontent.com/KK4HFJ/xtrackcad-mcp/main/docs/junction-render.png)

The same file, opened and exported by XTrackCAD:

![Chilkoot Junction, exported by XTrackCAD](https://raw.githubusercontent.com/KK4HFJ/xtrackcad-mcp/main/docs/junction-xtrackcad.png)

## What you need

- Python 3.11 or newer, and the cairo graphics library (`libcairo2` on Debian, Ubuntu and Pi OS).
- [XTrackCAD](https://sourceforge.net/projects/xtrkcad-fork/), which is not included here. On
  Debian, Ubuntu and Pi OS it is the `xtrkcad` package; for Windows and Mac, use the installer
  from SourceForge.
- For `xtrackcad_screenshot` only: Windows, or Linux with `xvfb`, `xdotool` and `scrot`. Either way
  XTrackCAD runs out of sight, with settings of its own, so yours are not touched.

On Debian, Ubuntu or Pi OS, this installs all of it:

```
sudo apt install xtrkcad libcairo2 xvfb xdotool scrot
```

It was built and tested on a Raspberry Pi 5 with Debian 13 and XTrackCAD 5.3.0, and on Windows 11
with XTrackCAD 5.3.1. Mac is untested, and `xtrackcad_screenshot` does not work there.

XTrackCAD is looked for on the PATH, or where `XTRKCAD_PATH` points. Once the parts library below
has been made, every tool except `xtrackcad_screenshot` works without it.

## Install

Want your own AI to help? Point it at
[AGENTS.md](https://github.com/KK4HFJ/xtrackcad-mcp/blob/main/AGENTS.md) and say "help me install this".

```
mkdir xtrackcad-mcp
cd xtrackcad-mcp
python3 -m venv .venv
.venv/bin/pip install xtrackcad-mcp
.venv/bin/xtrackcad-mcp setup-library
```

On Windows, use `python` for `python3` and `.venv\Scripts\` for `.venv/bin/`.

HO and N need no setup: XTrackCAD's own libraries are used. `setup-library` is for On30, and for checking
that XTrackCAD is found.

`setup-library` copies the HO E-Z Track library from your XTrackCAD installation to your own
parameter folder (`~/.xtrkcad/params`, or `%APPDATA%\XTrackCAD\params` on Windows) as
`BachmannEZ-On30.xtp`, with its scale changed to On30. Running it again changes nothing. To use
that library in XTrackCAD yourself, choose File > Parameter Files > Browse.

Layouts are saved in `~/xtrackcad-layouts`. Set `XTCMCP_DIR` to use another folder.

## Choosing a scale

Say which scale you model in, and the matching track library and rules are used.

| Scale | Track library | Rules | Try asking |
| --- | --- | --- | --- |
| On30 | Bachmann E-Z Track, made by `setup-library` | `cmt` | "Start an On30 plan for a 12 x 8 ft room with a run-around and a mine spur." |
| HO | Bachmann E-Z Track | `ho-default` | "Build an HO 4x8 oval with 22 in curves and a passing siding, then check it." |
| N | Bachmann E-Z Track | `n-default` | "Build an N scale oval in Kato Unitrack on a 60 x 30 in table and show me a picture." |
| O (US, 1:48) | none; name one, such as `O-Atlas2Rail` | `o-us-default` | "Start an O scale switching layout, 16 x 2 ft, in Atlas 2-rail." |
| O(Fine) (British 7 mm, 1:43.5) | none; name one, such as `O-Peco-Bullhead` | `o-uk-default` | "Start a 7 mm branch terminus, 16 x 2 ft, in Peco bullhead." |
| OO (British, 1:76.2) | none; name one, such as `OO-Peco-Code75Bullhead` | `oo-default` | "Start an OO fiddle-yard-to-terminus layout, 8 x 2 ft, in Peco bullhead." |

For British 7 mm, start the layout in XTrackCAD's scale "O(Fine)" (or "ScaleSeven"), not "O", which is
US 1:48. Peco's O libraries work in both. Their bullhead range has turnouts but no plain track, so use
`add_cut_track` between them, as flexible track.

The default rule sets are starting points, not standards. Check them against your own
locomotives, cars and track before you build. Each file in
[`src/xtcmcp/rules`](https://github.com/KK4HFJ/xtrackcad-mcp/tree/main/src/xtcmcp/rules) says where its values come from. `cmt` is one
railroad's own rules, as an example.

XTrackCAD has libraries for other scales too. The tools work with them, but there are no rules to check
them against until you [write your own](#rules).

For a finished plan to look at, see the
[Chilkoot Mining & Timber](https://github.com/KK4HFJ/xtrackcad-mcp/blob/main/examples/chilkoot/README.md).

## Connecting to Claude

Pick the one that matches where Claude and the server run.

### Claude Code, on the same computer

1. Install the server as above.
2. Run this with the full path:

   ```
   claude mcp add --scope user xtrackcad -- /path/to/xtrackcad-mcp/.venv/bin/xtrackcad-mcp
   ```

   On Windows the program is `.venv\Scripts\xtrackcad-mcp.exe`.
3. Start Claude Code and run `/mcp`. `xtrackcad` should be connected.

### Claude desktop app, on the same computer

On Windows, as an extension:

1. Install XTrackCAD.
2. Download the `.mcpb` file from the
   [latest release](https://github.com/KK4HFJ/xtrackcad-mcp/releases/latest).
3. Open that file with the Claude desktop app and choose Install. If Windows doesn't know what to open
   it with, look in the app's Settings > Extensions > Advanced settings for Install extension. Search
   the settings for "extensions" if you don't see it.
4. Choose the folder XTrackCAD is installed in. The extension makes the On30 library from it.

To update, do the same with the newer file and choose Update. If it still behaves like the old version,
restart the app.

By hand, on any system:

1. Install the server as above.
2. In the app, open Settings > Developer > Edit Config, and add:

   ```json
   {
     "mcpServers": {
       "xtrackcad": {
         "command": "/path/to/xtrackcad-mcp/.venv/bin/xtrackcad-mcp",
         "env": { "XTRKCAD_PATH": "/path/to/XTrackCAD" }
       }
     }
   }
   ```

   Keep any servers already listed. Leave `env` out if `setup-library` found XTrackCAD without it. In
   a Windows path, write each backslash twice.
3. Quit the app and start it again.

### Server on a Raspberry Pi or another computer, over SSH

Claude starts the server through `ssh`, and everything goes over that connection. No port is opened.

1. On the Pi, install the server as above. XTrackCAD, Xvfb and xdotool are needed there, not on
   Claude's computer. Plans are saved there too.
2. On Claude's computer, set up login with a key: `ssh-keygen -t ed25519`, then
   `ssh-copy-id user@your-pi`. (Windows has no `ssh-copy-id`: add the line in your `.pub` file to
   `~/.ssh/authorized_keys` on the Pi.)
3. Check it. This must print `ok` without asking for anything:

   ```
   ssh -T -o BatchMode=yes user@your-pi echo ok
   ```
4. For Claude Code:

   ```
   claude mcp add --scope user xtrackcad -- ssh -T -o BatchMode=yes user@your-pi /path/to/xtrackcad-mcp/.venv/bin/xtrackcad-mcp
   ```

   For the desktop app, edit the config as above with `"command": "ssh"` and
   `"args": ["-T", "-o", "BatchMode=yes", "user@your-pi", "/path/to/xtrackcad-mcp/.venv/bin/xtrackcad-mcp"]`.
   On Windows, also add `"env": { "ProgramData": "C:\\ProgramData" }`. Without it, Windows' `ssh` can
   stop at once with no message, because apps may start servers without that variable.

### claude.ai, web and mobile

claude.ai connects from Anthropic's computers, not from yours, so the server must be on the public
internet, over HTTPS on port 443. An address with another port, such as `:8443`, is not accepted. If you
can use one of the ways above instead, do: they put nothing on the internet.

1. On the server's computer, make a token. It goes in `.env` in the current folder; keep that private.

   ```
   .venv/bin/xtrackcad-mcp make-token
   ```
2. Start the server from the same folder, with the name the public will use:

   ```
   .venv/bin/xtrackcad-mcp --http --port 8000 --public-host plans.example.com
   ```

   It listens on that computer only, at `http://127.0.0.1:8000/mcp`.
3. Run a web server that does HTTPS, such as Caddy or nginx, on the same computer. Have it pass
   `https://plans.example.com` on to `http://127.0.0.1:8000`, with the Host header unchanged.
4. In Claude, open Customize > Connectors and add a custom connector with the address
   `https://plans.example.com/mcp`. For the sign-in method choose API key, sent as
   "Authorization: Bearer", and enter the token from `.env`.

Anthropic's [guide to custom connectors](https://support.claude.com/en/articles/11175166) has the
details, including the addresses Claude connects from, so that you can block all others. Anthropic's
[MCP tunnels](https://platform.claude.com/docs/en/agents-and-tools/mcp-tunnels/overview) reach servers on
a private network, but they are a research preview for the Claude API, and don't work for claude.ai
connectors.

About the HTTP server:

- Every request needs the token, and the server won't start without one. The token is one key to
  everything: whoever has it can open and replace any plan in the layouts folder.
- Each session has its own open layout, which other sessions can't see. Saved plans are in one folder,
  shared by everyone with the token.
- An unused session ends after 4 hours, and what it had not saved is lost.
- To change the token, delete its line from `.env`, run `make-token` and restart the server.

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
| `set_benchwork`, `mark_access`, `remove_access` | Draw the decks' edges, and add or remove access openings |
| `ease_grades` | Mark a vertical easement at each change of grade |
| `parts_list` | Count the parts, with cut pieces listed separately |
| `profile` | Heights and grades along a run |
| `render` | Draw the plan as PNG or SVG, with faults in red |
| `xtrackcad_screenshot` | Have the real XTrackCAD open the plan and export a picture |

Lengths are inches. Angles are degrees clockwise from north, as in XTrackCAD.

## Parts libraries

Each scale above has a default library. Any other that comes with XTrackCAD, such as Atlas or Kato, works
too: pass its name in `libraries` when you start a layout. `list_parts` shows the names.

## Rules

| Rule | `cmt` (On30) | `ho-default` | `n-default` |
| --- | --- | --- | --- |
| Radius on main and climb, at least | 26 in | 22 in | 11 in |
| Radius on spurs, sidings, run-arounds and loops, at least | 18 in | 18 in | 9.75 in |
| Grade, with an allowance added on curves, at most | 3.5% | 3% | 3% |
| Allowance on curves, in percent | 32 / radius | 32 / radius | 17.5 / radius |
| Length to ease a change of grade over | 12 in | 12 in | 8 in |
| Run-around length between fouling points, at least | 42 in | 30 in | 18 in |
| Clearance from a railhead to the underside of what crosses above, at least | 4 in | 3.17 in | 1.73 in |
| Thickness of what carries the upper track, if you don't set it | 5 in | 1 in | 1 in |
| Centers of parallel straight tracks, at least | 3 in | 1.93 in | 1.05 in |
| Near rail to the fascia (front edge of the deck), at least | 2 in | 1.5 in | 1 in |
| Far rail to the backdrop, or to the wall where no deck is drawn, at least | 3 in | 1.5 in | 1 in |
| Length allowed for one car | 6 in, for short ore, coal and log cars | 6 in | 3.5 in |
| A piece that has to be cut | a fault | allowed | allowed |

| Rule | `o-us-default` | `o-uk-default` | `oo-default` |
| --- | --- | --- | --- |
| Radius on main and climb, at least | 40 in | 72 in (1.8 m) | 19.9 in (505 mm) |
| Radius on spurs, sidings, run-arounds and loops, at least | 32.5 in | 36 in (915 mm) | 17.2 in (438 mm) |
| Grade, with an allowance added on curves, at most | 3% | 2.75% (1 in 36) | 2.75% (1 in 36) |
| Allowance on curves, in percent | 62 / radius | 62 / radius | 32 / radius |
| Length to ease a change of grade over | 22 in | 24 in | 14 in |
| Run-around length between fouling points, at least | 55 in | 36 in | 20 in |
| Clearance from a railhead to the underside of what crosses above, at least | 5.75 in | 3.75 in | 2.2 in |
| Centers of parallel straight tracks, at least | 3.5 in | 3.15 in (80 mm) | 2 in (51 mm) |
| Near rail to the fascia, and far rail to the backdrop, at least | 2.5 in | 2 in | 1.5 in |
| Length allowed for one car or wagon | 11 in | 5 in | 3 in |

HO, N and US O clearance and track centers are from
[NMRA RP-7.1](https://www.nmra.org/index-nmra-standards-and-recommended-practices), modern era, and their
radii from NMRA RP-11. British 7 mm radii and track centres are from the
[Gauge O Guild](https://www.gaugeoguild.com/) manual; for a minor branch line the Guild gives 48 in
(1.22 m) on the main. OO radii are set-track sizes and its track centres Peco Streamline's. British
overhead clearance is scaled from the W6A loading gauge with a little room added; it is not from a
standard. Tracks side
by side on curves need more room than that, and this is not checked.

These are the same in every set:

- Spurs, industry tracks, cassettes and gates are level.
- Easements stay clear of turnouts, turntables, level track and each other.
- Other track stays clear of a turntable by half the track centers distance, unless it crosses well above
  or below. A turntable is level. Its spare exits are not open endpoints.
- Track and deck edges are inside the room.
- Reach, from the fascia to the far rail of the farthest track, is 24 in at a 36 in railhead, down to 18
  in at 54 in. It depends on the person, not the trains.
- Open endpoints are reported, unless cassette or bumper.

Where a car length is set, `check_layout` also says about how many cars each siding, run-around, spur and
industry track holds. That counts all its plain track, so leave some for clearance at the turnouts.

A track's role comes from the name of its XTrackCAD layer: Main, Climb, Spur, Siding, Run-around,
Loop, Industry, Cassette or Gate. Anything else counts as main.

`set_benchwork` draws a deck's front and back edges, and `mark_access` marks a reach-through opening or
removable scenery. A reach-through opening is a hole the operator stands in: reach is measured from its
edge or from the fascia, whichever is nearer, and the track must keep `min_access_margin_in` of deck
(3 in) between its near rail and the hole. Under removable scenery, too long a reach is a warning
instead of a fault. An opening is a rectangle,
or round with `diameter`. `replace=true` clears the deck's other openings first, and `remove_access`
removes one by the number `describe` gives it. Both are kept as drawn lines
on layers such as "Benchwork lower fascia (36 in)", so XTrackCAD shows and saves them. Fascia and reach
are only checked where benchwork is drawn.

`ease_grades` marks a vertical easement at every change of grade, as a line drawn along the track on the
layer "Vertical easement". Heights in the file still change grade at a joint, which is the middle of the
easement, as on a surveyor's profile.

To use your own standards, copy the nearest file in `src/xtcmcp/rules` to a new name in the same folder, edit
it, and pass that name to `check_layout`. The copy's `scales` and `gauge` should be your own.

## Limits

- XTrackCAD draws the E-Z Track #6 turnouts 11.5 in long, but they are 15.5 in: a 44560 measured
  15.5 to 15.6 in on each leg, and Model Railroader's review (June 2007) gives 15 15/32 in. They are
  redrawn at 15.5 in in HO and On30. Where the diverging end sits comes from one owner's measurements.
  The other turnouts are XTrackCAD's, unmeasured.
- Plans saved before 0.4.0 (HO) or before the On30 fix keep the old, short #6 turnouts, so lay them out again.
- XTrackCAD lists the #6 turnouts as 44135 and 44136, which Bachmann sells as the E-Z Command DCC
  versions. `list_parts` and `parts_list` give the plain ones, 44559 (left) and 44560 (right), and either
  number finds them.
- XTrackCAD's N library names straight 44883 "15 in" but draws it 10 in long. `list_parts` warns about it,
  and `close_gap` won't use it. Measure one.
- A fouling point is where track centers are as close as `fouling_distance` in the rules: 3 in for `cmt`.
- `cmt` takes an upper deck as 5 in thick, from its railhead to the bottom of its benchwork, so stacked
  decks need 9 in railhead to railhead. The HO and N sets allow 1 in, enough for a board and roadbed but
  not for a framed deck (`deck_thickness_in` in the rules). Where the real thickness is different, use `set_deck_thickness` on each upper piece that crosses. It is kept in that
  track's layer name, such as "Main (deck 1.5 in)".
- `close_gap` tries up to three pieces from each side with a straight run between them. A gap it
  can't close may still have a longer solution. Joints may be off by 0.01 in and 1 degree.
- Easements and Bezier curves are measured along their true shape, and checked where they are tightest.
  They can't be added here, only read from a plan made in XTrackCAD. The radius found can be smaller
  than XTrackCAD shows, because it stores them as a few arcs that average out the tight spots.
- Where track branches between two heights you have set, the heights in between can differ from
  XTrackCAD's. Set a height at each junction to avoid this. Unbranched runs match.
- A turntable is checked as a level circle out to the ends of its exits. Parts outside that, such as a
  motor housing, are drawn but not checked, and so is whether a locomotive fits the bridge. Transfer
  tables and double slips can't be added.
- Layouts saved in XTrackCAD's older formats are converted by XTrackCAD when opened. Without it
  they open read-only.
- One layout is open at a time in each session.

## Tests

```
git clone https://github.com/KK4HFJ/xtrackcad-mcp
cd xtrackcad-mcp
python3 -m venv .venv
.venv/bin/pip install -e ".[test]"
.venv/bin/pytest
```

They make the On30 library, read and rewrite all of XTrackCAD's example layouts, build ovals in
On30, HO and N and a junction, plant faults to be found, and compare this server's picture with XTrackCAD's. Tests that
need XTrackCAD are skipped if it is not installed.

## Privacy

It runs on your computer and sends nothing anywhere. See the
[privacy policy](https://github.com/KK4HFJ/xtrackcad-mcp/blob/main/PRIVACY.md).

## License

The bridge is under the [MIT License](https://github.com/KK4HFJ/xtrackcad-mcp/blob/main/LICENSE).

XTrackCAD and its parameter files (parts libraries) are separate works under the GNU General Public
License, version 2 or later (GPLv2). None of them ship with this repository. `setup-library` creates the
On30 library on your own computer, from your own copy of XTrackCAD. That file is a modified copy of
XTrackCAD's, so it stays under the GPL, and it says so at the top.

`tests/mcpb-manifest-v0.4.schema.json` is an unchanged copy from
[modelcontextprotocol/mcpb](https://github.com/modelcontextprotocol/mcpb), under that project's license
(Apache-2.0, with older parts under MIT).

Bachmann, E-Z Track, Kato, Unitrack and Atlas are trademarks of their owners, who have no part in this
project.
