# Privacy policy

xtrackcad-mcp runs on your own computer. It has no server of its own, no accounts and no
analytics, and it sends nothing to its author or anyone else.

## What it reads and writes

- **Track plans** in its layouts folder (`~/xtrackcad-layouts` by default, or the folder you set),
  and nowhere else. It refuses names that would lead outside that folder.
- **XTrackCAD's track libraries and example plans**, from the folder XTrackCAD is installed in. `setup-library`
  writes a copy of one into the layouts folder.
- **Pictures** of a plan. To make one with XTrackCAD itself, it writes the plan to a temporary
  folder, has XTrackCAD open and export it, and deletes the folder afterwards.

Plans and pictures go only to the AI app that called the tool. What that app does with them is
covered by that app's own privacy policy, such as
[Anthropic's](https://www.anthropic.com/legal/privacy) for Claude.

## Network

By default it talks to the AI app over standard input and output, and opens no network port.

If you start it with `--http`, it listens on this computer only (127.0.0.1) and turns away any
request without the token you made with `make-token`. The token stays in a `.env` file that only
your user can read. Only if you put your own HTTPS web server in front of it and name that with
`--public-host` can it be reached from elsewhere.

It never connects out to the internet.

## Contact

Questions: open an issue at <https://github.com/KK4HFJ/xtrackcad-mcp/issues>.
