# Changelog

## 0.4.5

- The desktop extension's name includes its version ("XTrackCAD 0.4.5"), as the Extensions
  page now shows only the name and no longer the description.

## 0.4.4

- A reach-through opening is now a place to reach from, as the operator stands in it: reach is
  measured from its edge or the fascia, whichever is nearer. Before, it only excused track
  inside it, the way removable scenery still does.
- New rule `min_access_margin_in` (3 in in every included set): track must keep that much deck
  between its near rail and a reach-through opening, and must not run into one. A reach-through
  opening drawn over the track now faults; mark that as removable scenery instead.
- Reach and margin faults give `measured_from`: the fascia, or access area n.
- The Chilkoot example's upper deck has the 29 in round opening from Book Two in place of the
  old rectangle, and now checks with no faults or warnings.

## 0.4.3

- `mark_access` takes `replace=true`, which removes the deck's other access spots first, and
  `diameter`, for a round opening centred on x, y.
- `remove_access` removes one access spot by its number.
- `describe` numbers each deck's access spots and gives a round one as a centre and diameter.

## 0.4.2

- The tool hints are written next to each tool, where checkers that read the source find them.
  `xtrackcad_screenshot` is no longer marked read-only, as it writes a temporary copy of the plan.
- `new_layout`, `open_layout` and `describe` give `server_version`, and the extension's
  description starts with its version, so you can tell which one is running.
- A turnout curve too tight for the main line now says that its diverging leg is held to the
  rule for the track it leads to, so a siding there should have the siding role.
- Open endpoints on a #6 turnout name it 44559 or 44560, as the parts list does.

## 0.4.1

- Every tool says whether it only reads, replaces or removes something, and can be repeated
  safely (MCP tool annotations). None reaches the internet.
- A privacy policy, [PRIVACY.md](PRIVACY.md), linked from the README and the extension.

## 0.4.0

- Rule sets for O and OO: `o-us-default` (1:48, from NMRA RP-11 and RP-7.1), `o-uk-default` (British
  7 mm, from the Gauge O Guild manual) and `oo-default`. `check_layout` picks one by the layout's scale;
  use XTrackCAD's "O(Fine)" for British 7 mm.
- The HO E-Z Track #6 turnouts are 15.5 in long, as in On30, instead of XTrackCAD's 11.5 in with a
  warning. `close_gap` now uses them in HO. Expect HO plans to change where they have #6 turnouts.
- The #6 turnouts are listed and counted as 44559 and 44560, the plain versions; XTrackCAD's 44135
  and 44136 are the E-Z Command DCC versions. Either number finds them.

## 0.3.1

- Turntables can be added: `list_parts` shows those in XTrackCAD's libraries, such as Bachmann E-Z Track
  46299 and 46799, and `add_part` places one. Exits opposite each other count as joined.
- Turntables drawn in XTrackCAD are read and drawn properly too.
- `check_layout` keeps other track clear of a turntable, and fits its whole circle in the room and on the
  deck. Setting the height of one exit moves them all.

## 0.3.0

- Easements, Cornu and Bezier track are measured, checked and drawn along their true shape instead of as
  straight lines. `check_layout` compares the tightest radius with the rules and says where it is.
  Expect new faults in a flex-track plan that passed before.
- `render` also draws Bezier lines that are not track.
- Fixed: XTrackCAD drew curves made with `add_cut_track` to the left as the rest of the circle. Opening
  and saving an affected plan here repairs it. `close_gap` and library parts were never affected.

## 0.2.0

- `xtrackcad_screenshot` works on Windows. XTrackCAD runs out of sight, with settings of its own, so
  nothing appears on your screen and your XTrackCAD settings are not touched. Windows does add the
  temporary picture's name to its list of recently saved PNG files.
- Asking for a screenshot too large for XTrackCAD now says to use a lower dpi, instead of waiting and
  failing.

## 0.1.1

- `cmt` allows 6 in for each car, so `check_layout` says how many cars its sidings hold.
- On Windows and Mac, `xtrackcad_screenshot` says plainly that it needs Linux.
- In HO, `list_parts` and `add_part` warn that XTrackCAD draws the E-Z Track #6 turnouts shorter than
  owners measure them, and `close_gap` no longer uses them.
- Fixed: with the desktop extension's default layouts folder, plans were saved inside the extension
  itself, where an update could delete them. They now go to `xtrackcad-layouts` in your home folder.
  If you used 0.1.0 that way, copy your plans out before you update.
- The guides give the setting that Windows' `ssh` needs when the desktop app starts it.

## 0.1.0

First release.

- Build, check, draw and save XTrackCAD plans from Claude or another AI app that supports MCP.
- Works in On30, HO and N with XTrackCAD's Bachmann E-Z Track. Its other libraries, such as Kato N
  Unitrack and Atlas, work too.
- Three rule sets: `cmt` (an On30 example), `ho-default` and `n-default`. Clearance and track spacing for
  HO and N come from NMRA RP-7.1. Treat them as starting points and check them against your own trains.
- Checks radius, grade, vertical easements, run-around length, track spacing, overhead clearance, the
  room's edges, benchwork and reach, and open ends.
- Fills gaps with stock track pieces, and says when a piece has to be cut.
- Connects to Claude Code, the Claude desktop app, a Raspberry Pi over SSH, or claude.ai over HTTP
  with a token.
- An example plan: the Chilkoot Mining & Timber, On30, two decks, 27 x 20 ft.

XTrackCAD is needed and not included.

Tested on a Raspberry Pi 5 with Debian 13 and XTrackCAD 5.3.0. The Windows desktop extension has run on
Windows 11 with parts files copied from the Pi, but not yet with a Windows XTrackCAD or inside the Claude
app. Mac is untested.
