"""Help the release workflow: check VERSION | notes VERSION | server FILE.mcpb"""
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "https://github.com/KK4HFJ/xtrackcad-mcp"


def read(name: str) -> dict:
    return json.loads((ROOT / name).read_text("utf-8"))


def versions() -> dict[str, str]:
    """The version as each file gives it."""
    server = read("server.json")
    found = {"pyproject.toml": tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
             ["project"]["version"],
             "extension/manifest.json": read("extension/manifest.json")["version"],
             "server.json": server["version"]}
    return found | {f"server.json, {p['registryType']}": p["version"] for p in server["packages"]}


def notes(version: str) -> str:
    """One version's part of CHANGELOG.md."""
    text = (ROOT / "CHANGELOG.md").read_text("utf-8")
    m = re.search(rf"^## {re.escape(version)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m:
        raise SystemExit(f"CHANGELOG.md has nothing for {version}")
    return m[1].strip() + "\n"


def server(bundle: Path) -> dict:
    """server.json with the desktop extension added, which is only known once it is built."""
    out = read("server.json")
    version = out["version"]
    out["packages"].append({
        "registryType": "mcpb",
        "identifier": f"{REPO}/releases/download/v{version}/{bundle.name}",
        "version": version,
        "fileSha256": hashlib.sha256(bundle.read_bytes()).hexdigest(),
        "transport": {"type": "stdio"}})
    return out


if __name__ == "__main__":
    job, value = sys.argv[1:]
    if job == "check":
        wrong = {k: v for k, v in versions().items() if v != value}
        if wrong:
            raise SystemExit(f"these are not {value}: {wrong}")
        notes(value)
    elif job == "notes":
        sys.stdout.write(notes(value))
    elif job == "server":
        print(json.dumps(server(Path(value)), indent=2))
    else:
        raise SystemExit(__doc__)
