# Changelog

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
