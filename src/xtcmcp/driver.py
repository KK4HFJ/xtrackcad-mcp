"""Run the real XTrackCAD out of sight and drive it.

XTrackCAD's macro playback can't do this: it clears the open layout first and has no bitmap
export command. On Linux it runs on a virtual display, which needs Xvfb, xdotool and scrot.
On Windows it runs on a desktop of its own; see windows.py.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .library import NOT_INSTALLED, on30_path, xtrackcad

NEEDED = ("Xvfb", "xdotool", "scrot")
UNSUPPORTED = ("running XTrackCAD from here is not supported on Mac yet, only on Linux and Windows. "
               "Use render for a picture, or save the plan and open it in XTrackCAD yourself")


class DriverError(RuntimeError):
    pass


@dataclass
class Window:
    id: str | int
    name: str
    x: int
    y: int
    w: int
    h: int


def missing_programs() -> list[str]:
    if sys.platform == "win32":
        return [] if xtrackcad() else ["xtrkcad"]
    if not sys.platform.startswith("linux"):
        return ["Linux or Windows"]
    return ([] if xtrackcad() else ["xtrkcad"]) + [p for p in NEEDED if not shutil.which(p)]


def library_contents(path: Path) -> str:
    for line in Path(path).read_text("utf-8", "replace").splitlines():
        if line.startswith("CONTENTS "):
            return line[9:].strip()
    raise DriverError(f"{path} has no CONTENTS line")


def XTrackCAD(layout, libraries=None, scale="On30", size=(1600, 1100),  # noqa: N802
              dpi: float = 10) -> Session:
    """One XTrackCAD process working on a copy of a layout. Use it in a `with` statement."""
    if sys.platform == "win32":
        if not xtrackcad():
            raise DriverError(NOT_INSTALLED)
        from .windows import WindowsSession
        return WindowsSession(layout, libraries, scale, size, dpi)
    if not sys.platform.startswith("linux"):
        raise DriverError(UNSUPPORTED)
    if not xtrackcad():
        raise DriverError(NOT_INSTALLED)
    gone = missing_programs()
    if gone:
        raise DriverError(f"XTrackCAD is installed, but running it with no screen also needs "
                          f"{', '.join(gone)}")
    return LinuxSession(layout, libraries, scale, size, dpi)


class Session:
    """What the two systems share."""

    def __init__(self, layout, libraries, scale, size, dpi):
        if libraries is None:
            libraries = [on30_path()] if on30_path().is_file() else []
        self.source = Path(layout).resolve()
        self.libraries = [Path(p).resolve() for p in libraries]
        self.scale, self.size, self.dpi = scale, size, dpi

    def __enter__(self):
        self.tmp = self._folder()
        self.layout = self.tmp / "layout.xtc"
        try:
            self._start()
        except BaseException:
            self.close()
            raise
        return self

    def _folder(self) -> Path:
        return Path(tempfile.mkdtemp(prefix="xtcmcp-"))

    def __exit__(self, *exc):
        self.close()

    def _wait_until_open(self):
        self.main = self.wait_window(r" - XTrackCAD|^Error$", 60)
        end = time.time() + 60
        while "layout.xtc" not in self.main.name:
            if any(w.name == "Error" for w in self.windows()):
                raise DriverError("XTrackCAD could not read the layout and showed an error")
            if time.time() > end:
                raise DriverError("XTrackCAD started but did not open the layout")
            time.sleep(0.3)
            self.main = self.wait_window(" - XTrackCAD", 60)
        time.sleep(2)

    def wait_window(self, pattern: str, timeout=20.0) -> Window:
        end = time.time() + timeout
        while time.time() < end:
            for w in self.windows():
                if re.search(pattern, w.name):
                    return w
            if not self.running():
                raise DriverError(f"XTrackCAD exited: {self.log_text()}")
            time.sleep(0.2)
        raise DriverError(f"no window matching {pattern!r}; open: "
                          f"{[w.name for w in self.windows()]}; log: {self.log_text()}")

    def wait_save_dialog(self) -> Window:
        """The save dialog, which XTrackCAD offers at once unless the picture would be huge."""
        w = self.wait_window("^Save Bitmap$|^Notice$|^xtrkcad$", 60)
        if w.name != "Save Bitmap":
            raise DriverError("XTrackCAD warns that this picture would be very large; "
                              "use a lower dpi")
        return w

    def unexpected_windows(self) -> list[str]:
        """Warning or error boxes: anything but the main, map and tip windows."""
        return [w.name for w in self.windows()
                if w.name not in ("Map", "Tip of the Day") and " - XTrackCAD" not in w.name]

    def log_text(self) -> str:
        return ""

    # --- jobs ----------------------------------------------------------------
    def export_bitmap(self, out):
        """Export the layout as a PNG at self.dpi pixels per inch."""
        out = Path(out).resolve()
        out.unlink(missing_ok=True)
        made = self.tmp / "export.png"
        made.unlink(missing_ok=True)
        self._choose_bitmap(made)

        def complete():
            # A finished PNG ends with an IEND chunk; big layouts take a while to write.
            return (made.exists() and made.stat().st_size > 8
                    and b"IEND" in made.read_bytes()[-12:])
        self._wait(complete, 180, "no complete PNG was written")
        shutil.copyfile(made, out)

    def resave(self, out):
        """Have XTrackCAD save the open layout, and copy the file it writes to `out`."""
        before = self.layout.stat().st_mtime_ns
        self._save()

        def saved():
            if self.layout.stat().st_mtime_ns == before:
                return False
            return self.layout.read_bytes().rstrip().endswith((b"END", b"END$TRACKS"))
        self._wait(saved, 60, "XTrackCAD did not save the layout")
        time.sleep(0.3)
        shutil.copyfile(self.layout, out)

    def _wait(self, test, timeout, message):
        end = time.time() + timeout
        while time.time() < end:
            try:
                if test():
                    return
            except OSError:         # Windows: XTrackCAD still has the file to itself
                pass
            if not self.running():
                break
            time.sleep(0.2)
        raise DriverError(f"{message}; open windows: {[w.name for w in self.windows()]}; "
                          f"log: {self.log_text()}")


class LinuxSession(Session):
    def __init__(self, *args):
        super().__init__(*args)
        self.procs: list[subprocess.Popen] = []

    def _start(self):
        home = self.tmp / "home"
        (home / ".local/share").mkdir(parents=True)
        (home / ".xtrkcad").mkdir()
        # pref-units 0 is English: inches, whatever the locale. Density is the export's dpi.
        rc = ["misc.firstrun: 0", f"misc.scale: {self.scale}", "misc.version: 5.3.0GA",
              "DialogItem.pref-units: 0", f"DialogItem.outputbitmap-density: {self.dpi:g}"]
        for i, lib in enumerate(self.libraries, 1):
            name = library_contents(lib)
            rc += [f"Parameter File Names.File{i}: {name}", f"Parameter File Map.{name}: {lib}"]
        (home / ".xtrkcad/xtrkcad.rc").write_text("\n".join(rc) + "\n", "utf-8")
        shutil.copyfile(self.source, self.layout)

        r, w = os.pipe()
        self.procs.append(subprocess.Popen(
            ["Xvfb", "-displayfd", str(w), "-screen", "0", f"{self.size[0]}x{self.size[1]}x24",
             "-nolisten", "tcp"], pass_fds=(w,), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        os.close(w)
        with os.fdopen(r) as f:
            display = f.readline().strip()
        if not display:
            raise DriverError("Xvfb did not start")
        self.env = dict(os.environ, DISPLAY=f":{display}", HOME=str(home))
        self.env.pop("WAYLAND_DISPLAY", None)
        self.log = self.tmp / "app.log"
        with open(self.log, "wb") as log:
            self.app = subprocess.Popen([xtrackcad(), str(self.layout)], env=self.env, cwd=self.tmp,
                                        stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        self.procs.append(self.app)
        self._wait_until_open()

    def close(self):
        for p in reversed(self.procs):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
        self.procs = []
        shutil.rmtree(self.tmp, ignore_errors=True)

    def running(self) -> bool:
        return self.app.poll() is None

    # --- windows and input ---------------------------------------------------
    def xdo(self, *args) -> str:
        return subprocess.run(["xdotool", *map(str, args)], env=self.env, capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, timeout=60).stdout

    def windows(self) -> list[Window]:
        found = []
        for wid in self.xdo("search", "--onlyvisible", "--name", ".").split():
            geo = dict(re.findall(r"^(\w+)=(-?\d+)$",
                                  self.xdo("getwindowgeometry", "--shell", wid), re.M))
            if "WIDTH" in geo:
                found.append(Window(wid, self.xdo("getwindowname", wid).strip(), int(geo["X"]),
                                    int(geo["Y"]), int(geo["WIDTH"]), int(geo["HEIGHT"])))
        return found

    def key(self, window: Window, *keys):
        self.xdo("windowfocus", "--sync", window.id)
        self.xdo("key", *keys)

    def click(self, window: Window, x, y):
        self.xdo("mousemove", "--window", window.id, x, y, "click", 1)

    def log_text(self) -> str:
        return self.log.read_text("utf-8", "replace") if self.log.exists() else ""

    def screenshot(self, out):
        subprocess.run(["scrot", "-o", str(out)], env=self.env, check=True, timeout=30,
                       stdin=subprocess.DEVNULL)

    # --- jobs ----------------------------------------------------------------
    def _choose_bitmap(self, out):
        self.key(self.main, "ctrl+shift+q")
        dialog = self.wait_window("^Export to bitmap$")
        time.sleep(0.5)
        self.click(dialog, 333, 30)
        chooser = self.wait_save_dialog()
        self.xdo("windowfocus", "--sync", chooser.id)
        time.sleep(0.5)
        self.xdo("key", "ctrl+a")
        self.xdo("type", "--delay", 15, str(out))
        time.sleep(0.5)
        self.xdo("key", "Return")

    def _save(self):
        self.key(self.main, "ctrl+s")
