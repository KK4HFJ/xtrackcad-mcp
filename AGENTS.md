# Installing xtrackcad-mcp: instructions for an AI assistant

Someone has asked you to help them install this. It is an MCP server that lets an AI build and check
XTrackCAD model railroad plans. Work through this file with them. `README.md` has the same commands,
the tools, and the limits. If you can't run commands on their computer, give them one step at a time
and ask what it printed.

## Rules

- Ask before you install system packages, use `sudo`, or change a config file that already exists.
  Add to a config file; keep what is there.
- Never ask for a password, an SSH private key or the HTTP token, and never print one. They type
  those themselves.
- Never put the HTTP server on the internet, open a router port or set up a tunnel unless they ask
  for exactly that. Never try to run it without its token.
- Don't delete or overwrite layouts (`.xtc`) or parts libraries (`.xtp`).
- Don't say a step worked until you have seen the output that shows it.

## 1. Ask three questions

1. Which Claude do you use: Claude Code, the desktop app, or claude.ai on the web or a phone?
2. Where is XTrackCAD: on that same computer, or on another one, such as a Raspberry Pi?
3. Which scale do you model in? On30 needs `setup-library` below. HO and N use XTrackCAD's own libraries.

| Claude | Server on | Do |
| --- | --- | --- |
| Claude Code | same computer | 2, 3, then 4A |
| Claude Code or desktop app | another computer | 2 and 3 on that computer, then 4B |
| Desktop app, Windows | same computer | 2, then 4C |
| Desktop app, Mac or Linux | same computer | 2, 3, then 4D |
| claude.ai web or phone | any | 2, 3, then 4E. Read its warning to them first |

For another AI app that supports MCP, use 2 and 3, then that app's own instructions for a stdio server.
The command is the full path to `xtrackcad-mcp` in the `.venv`.

## 2. Check what is there

- Python 3.11 or newer: `python3 --version` (`python --version` on Windows).
- XTrackCAD. It is not included here.
  - Debian, Ubuntu, Raspberry Pi OS: `sudo apt install python3-venv xtrkcad libcairo2 xvfb xdotool scrot`
  - Windows and Mac: the installer at https://sourceforge.net/projects/xtrkcad-fork/
  - Mac also needs cairo: `brew install cairo`

Tell them what has been tested: a Raspberry Pi 5 with Debian 13 and XTrackCAD 5.3.0, and Windows 11
with XTrackCAD 5.3.1. Mac is untested, and `xtrackcad_screenshot` does not work there. The other
tools don't need it.

## 3. Install the server

Linux and Mac:

```
mkdir xtrackcad-mcp
cd xtrackcad-mcp
python3 -m venv .venv
.venv/bin/pip install xtrackcad-mcp
.venv/bin/xtrackcad-mcp setup-library
```

Windows, in PowerShell:

```
mkdir xtrackcad-mcp
cd xtrackcad-mcp
python -m venv .venv
.venv\Scripts\pip install xtrackcad-mcp
.venv\Scripts\xtrackcad-mcp setup-library
```

`setup-library` should print `made ...BachmannEZ-On30.xtp` or `... is up to date`. If it can't find
XTrackCAD, set `XTRKCAD_PATH` to the XTrackCAD program or its folder and run it again. Set the same
variable where the server is started (`env` in 4D, `--env` in 4A).

Use full paths from here on.

## 4. Connect it

### 4A. Claude Code, same computer

```
claude mcp add --scope user xtrackcad -- /full/path/xtrackcad-mcp/.venv/bin/xtrackcad-mcp
```

On Windows the program is `C:\full\path\xtrackcad-mcp\.venv\Scripts\xtrackcad-mcp.exe`. With an
environment variable: `claude mcp add --scope user --env XTRKCAD_PATH=/path --transport stdio xtrackcad -- ...`

### 4B. Server on another computer, over SSH

Key login must work first. This has to print `ok` without asking for anything:

```
ssh -T -o BatchMode=yes user@host echo ok
```

If it doesn't, they need a key: `ssh-keygen -t ed25519`, then `ssh-copy-id user@host`. They run these
and type the password. On Windows, which has no `ssh-copy-id`, they add the line in their `.pub` file
to `~/.ssh/authorized_keys` on the other computer. A key with a passphrase also needs an SSH agent.

Claude Code:

```
claude mcp add --scope user xtrackcad -- ssh -T -o BatchMode=yes user@host /full/path/xtrackcad-mcp/.venv/bin/xtrackcad-mcp
```

Desktop app: as in 4D, with `"command": "ssh"` and
`"args": ["-T", "-o", "BatchMode=yes", "user@host", "/full/path/xtrackcad-mcp/.venv/bin/xtrackcad-mcp"]`.
On Windows, also add `"env": { "ProgramData": "C:\\ProgramData" }`: without that variable, Windows' `ssh`
can stop at once with no message.

XTrackCAD, Xvfb and xdotool are needed only on the other computer, and plans are saved there.

### 4C. Desktop app on Windows: the extension

They download the `.mcpb` file from https://github.com/KK4HFJ/xtrackcad-mcp/releases/latest and open it with the Claude desktop app, choose
Install, and pick the folder XTrackCAD is installed in. If Windows doesn't know what to open the file
with, they look in the app's Settings > Extensions > Advanced settings for Install extension (searching the
settings for "extensions" finds it). It makes the parts library itself. To update, they install the newer
file the same way and choose Update; a restart is only needed if it still behaves like the old version.

### 4D. Desktop app: by hand

In the desktop app: Settings > Developer > Edit Config. Add this inside `mcpServers`, keeping any other
servers. In JSON, each backslash in a Windows path is written twice.

```json
{
  "mcpServers": {
    "xtrackcad": {
      "command": "/full/path/xtrackcad-mcp/.venv/bin/xtrackcad-mcp",
      "env": { "XTRKCAD_PATH": "/path/to/XTrackCAD" }
    }
  }
}
```

Leave `env` out if `setup-library` worked without it. Quit the app fully and start it again.

### 4E. claude.ai on the web or a phone

Warn them first: claude.ai connects from Anthropic's computers, so the server has to be reachable from
the public internet, over HTTPS on port 443. Whoever has the token can read and change the plans in the
layouts folder. If they also use Claude Code or the desktop app, 4A to 4D are simpler and safer. Go on
only if they still want this, and follow "claude.ai, web and mobile" in `README.md`.

## 5. Check that it works

Restart Claude, or run `/mcp` in Claude Code, and look for `xtrackcad` as connected. Then have them ask:

> Use xtrackcad to start an 8 x 4 ft HO layout, add a #6 left turnout and show me a picture.

That should give a picture with one turnout, with red circles at its three ends. Those only mean that
nothing is joined there yet. Nothing is saved until they ask for it.

## If it doesn't work

| What you see | Do this |
| --- | --- |
| XTrackCAD's parts libraries were not found | Set `XTRKCAD_PATH`, then run `setup-library` again |
| `BachmannEZ-On30.xtp` already exists and was not made by this command | It is theirs. Ask before moving it |
| An error naming `cairo` | Linux: `sudo apt install libcairo2`. Mac: `brew install cairo` |
| `xtrackcad_screenshot is unavailable` | Normal on Mac. On Windows, set `XTRKCAD_PATH`. On Linux, install `xvfb xdotool scrot` |
| Not connected, over SSH | Run the 4B test again. The host key must have been accepted once by hand |
| Not connected, same computer | Run the command yourself. It should sit and wait with no error; stop it with Ctrl+C |
| 401 over HTTP | The token is wrong or missing |
| 421 over HTTP | `--public-host` doesn't match the name in the address |

If you are stuck, they can open an issue at https://github.com/KK4HFJ/xtrackcad-mcp/issues with the
error text. Check it for names, addresses and tokens first.

## If you are changing the code

Clone the repository, make a `.venv` in it, and run `.venv/bin/pip install -e ".[test]"` and `.venv/bin/pytest`. Don't commit `.env`, layouts or parts
libraries: XTrackCAD's are under its own license.
