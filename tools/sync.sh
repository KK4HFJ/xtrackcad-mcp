#!/bin/bash
# Copy the project to the machine that runs XTrackCAD: PI=user@host tools/sync.sh
set -e
: "${PI:?set PI=user@host}"
cd "$(dirname "$0")/.."
tar cf - --exclude=.git --exclude=__pycache__ --exclude=out --exclude=spike . |
    ssh -o BatchMode=yes "$PI" 'mkdir -p ~/xtrackcad-mcp && tar xf - -C ~/xtrackcad-mcp'
