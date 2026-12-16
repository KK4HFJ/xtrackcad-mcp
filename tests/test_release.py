"""What the release workflow uses: one version everywhere, notes, the registry entry, the example."""
import hashlib
import re
import subprocess
import sys
from pathlib import Path

from xtcmcp.checks import check
from xtcmcp.layout import Layout
from xtcmcp.xtcfile import XtcFile

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import build_extension  # noqa: E402
import release_files  # noqa: E402


def test_every_file_gives_the_same_version():
    (version,) = set(release_files.versions().values())
    assert release_files.notes(version).strip()
    run = [sys.executable, ROOT / "tools/release_files.py", "check"]
    assert subprocess.run([*run, version]).returncode == 0
    assert subprocess.run([*run, "9.9.9"], capture_output=True).returncode != 0


def test_the_registry_entry(tmp_path):
    bundle = build_extension.build(tmp_path)
    entry = release_files.server(bundle)
    assert len(entry["description"]) <= 100
    pypi, mcpb = entry["packages"]
    assert pypi["identifier"] == "xtrackcad-mcp"
    assert mcpb["fileSha256"] == hashlib.sha256(bundle.read_bytes()).hexdigest()
    assert mcpb["identifier"].endswith(f"/v{entry['version']}/{bundle.name}")
    # The registry looks for this line in the README on PyPI.
    readme = (ROOT / "README.md").read_text("utf-8")
    assert re.search(rf"<!-- mcp-name: {re.escape(entry['name'])} -->", readme)


def test_the_example_plan_passes_its_rules():
    lay = Layout(XtcFile.read(ROOT / "examples/chilkoot/chilkoot.xtc"))
    assert lay.scale == "On30" and lay.room == (324, 240)
    got = check(lay)
    assert got["faults"] == [] and [w["rule"] for w in got["warnings"]] == ["reach"]


def test_no_parts_library_is_in_the_repository():
    files = [p for p in ROOT.rglob("*.xtp")
             if not {".venv", "spike", "out", "dist", "build"} & set(p.relative_to(ROOT).parts)]
    assert files == []
