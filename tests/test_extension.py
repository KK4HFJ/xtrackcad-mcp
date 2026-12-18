"""The Claude desktop extension builds, and its manifest fits the published MCPB 0.4 schema."""
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import jsonschema
import pytest

from xtcmcp.layout import LayoutError
from xtcmcp.server import home

ROOT = Path(__file__).parent.parent
SCHEMA = json.loads((Path(__file__).parent / "mcpb-manifest-v0.4.schema.json").read_text("utf-8"))


@pytest.fixture
def unpacked(tmp_path):
    run = subprocess.run([sys.executable, ROOT / "tools/build_extension.py", tmp_path / "out"],
                         capture_output=True, text=True, check=True)
    with zipfile.ZipFile(run.stdout.strip()) as z:
        z.extractall(tmp_path / "in")
    return tmp_path / "in"


def test_the_manifest_is_valid(unpacked):
    manifest = json.loads((unpacked / "manifest.json").read_text("utf-8"))
    jsonschema.validate(manifest, SCHEMA)
    assert manifest["user_config"]["xtrkcad_path"]["required"]
    version = manifest["version"]       # shown on the Extensions page, which shows only the name
    assert manifest["display_name"] == f"XTrackCAD {version}"
    assert manifest["description"].startswith(f"{version}: ")
    assert manifest["server"]["mcp_config"]["env"]["XTRKCAD_PATH"] == "${user_config.xtrkcad_path}"
    with pytest.raises(jsonschema.ValidationError):         # the schema does catch mistakes
        jsonschema.validate({**manifest, "server": {"type": "uv"}}, SCHEMA)


def test_nothing_private_is_packed(unpacked):
    names = {p.relative_to(unpacked).as_posix() for p in unpacked.rglob("*") if p.is_file()}
    assert {"manifest.json", "server.py", "pyproject.toml", "src/xtcmcp/rules/cmt.json"} <= names
    assert not [n for n in names if ".env" in n or n.endswith((".xtp", ".xtc", ".pyc"))]


def test_the_packed_server_starts_and_makes_the_library(unpacked, tmp_path):
    import asyncio

    from mcp import ClientSession, StdioServerParameters, stdio_client

    async def go():
        env = {**os.environ, "PYTHONPATH": str(unpacked / "src"),
               "XTRKCAD_PARAMS": str(tmp_path / "params"), "XTCMCP_DIR": str(tmp_path / "plans")}
        params = StdioServerParameters(command=sys.executable, args=["server.py"],
                                       cwd=unpacked, env=env)
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            got = await s.call_tool("list_parts", {"search": "44135"})
            return json.loads(got.content[0].text)
    assert asyncio.run(go())["count"] == 1


@pytest.mark.parametrize("given,saved", [
    ("${HOME}/xtrackcad-layouts", "xtrackcad-layouts"),     # as the desktop app passes it on
    ("$HOME/plans", "plans"), ("~/plans", "plans"),
    ("${user_config.layouts}", "xtrackcad-layouts"), ("", "xtrackcad-layouts")])
def test_the_layouts_folder_is_in_the_home_folder(given, saved, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(Path, "expanduser",
                        lambda p: tmp_path / str(p)[2:] if str(p).startswith("~") else p)
    monkeypatch.delenv("HOME", raising=False)               # as on Windows
    monkeypatch.setenv("XTCMCP_DIR", given)
    assert home() == (tmp_path / saved).resolve() and home().is_dir()


@pytest.mark.parametrize("given", ["plans", "${NOT_SET}/plans"])
def test_a_relative_layouts_folder_is_refused(given, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XTCMCP_DIR", given)
    with pytest.raises(LayoutError, match="must be a full path"):
        home()
    assert not list(tmp_path.iterdir())
