"""Make the On30 library in a temporary folder, so tests never touch the user's own."""
import os
import tempfile

_folder = tempfile.TemporaryDirectory(prefix="xtcmcp-params-")
os.environ["XTRKCAD_PARAMS"] = _folder.name

from xtcmcp.library import LibraryError, setup_library  # noqa: E402

collect_ignore = []
try:
    setup_library()
except LibraryError:
    # Without XTrackCAD's files there are no parts to build with.
    collect_ignore += ["test_build.py", "test_mcp.py", "test_library.py"]
