"""Build the Claude desktop extension: python tools/build_extension.py [folder]"""
import json
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def contents() -> dict[str, Path]:
    files = {n: ROOT / "extension" / n for n in ("manifest.json", "server.py")}
    files.update({n: ROOT / n for n in ("pyproject.toml", "README.md", "LICENSE")})
    for f in sorted((ROOT / "src/xtcmcp").rglob("*")):
        if f.suffix in (".py", ".json"):
            files[f.relative_to(ROOT).as_posix()] = f
    return files


def build(folder: Path) -> Path:
    version = json.loads((ROOT / "extension/manifest.json").read_text("utf-8"))["version"]
    if version != tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]:
        raise SystemExit("extension/manifest.json and pyproject.toml have different versions")
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"xtrackcad-mcp-{version}.mcpb"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, path in contents().items():
            # A fixed date, so the same source always makes the same file.
            data = path.read_bytes()
            if name == "manifest.json":         # the version, where the Extensions page shows it
                m = json.loads(data)
                m["display_name"] = f"{m['display_name']} {version}"
                m["description"] = f"{version}: {m['description']}"
                data = (json.dumps(m, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            z.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), data, zipfile.ZIP_DEFLATED)
    return out


if __name__ == "__main__":
    print(build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist"))
