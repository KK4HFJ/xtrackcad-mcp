"""Run the real XTrackCAD on Windows without showing it, and drive it with window messages.

Windows lets a program run on a desktop of its own, which is never switched to. That does here
what Xvfb does on Linux: nothing appears on the screen and no key or click goes astray. The
program also gets a home folder of its own, so the user's XTrackCAD settings are never touched.
Only the standard library is needed.
"""
from __future__ import annotations

import ctypes as C
import itertools
import os
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes as W
from pathlib import Path

from .driver import DriverError, Session, Window, library_contents
from .library import xtrackcad

user32 = C.WinDLL("user32", use_last_error=True)
kernel32 = C.WinDLL("kernel32", use_last_error=True)

WM_SETTEXT, WM_GETTEXT, WM_COMMAND, BM_CLICK = 0x000C, 0x000D, 0x0111, 0x00F5
IDOK = 1
CREATE_SUSPENDED, CREATE_UNICODE_ENVIRONMENT = 0x4, 0x400
GENERIC_ALL = 0x10000000
SMTO_ABORTIFHUNG = 2
JOB_EXTENDED_LIMITS, KILL_ON_JOB_CLOSE = 9, 0x2000
FILE_NAME_IDS = (1001, 1148)        # the name box in the current and the older save dialog

ENUM_PROC = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)


class STARTUPINFO(C.Structure):
    _fields_ = [("cb", W.DWORD), ("reserved", W.LPWSTR), ("desktop", W.LPWSTR),
                ("title", W.LPWSTR), ("x", W.DWORD), ("y", W.DWORD), ("w", W.DWORD),
                ("h", W.DWORD), ("columns", W.DWORD), ("rows", W.DWORD), ("fill", W.DWORD),
                ("flags", W.DWORD), ("show", W.WORD), ("cb2", W.WORD), ("reserved2", C.c_void_p),
                ("stdin", W.HANDLE), ("stdout", W.HANDLE), ("stderr", W.HANDLE)]


class PROCESS_INFORMATION(C.Structure):
    _fields_ = [("process", W.HANDLE), ("thread", W.HANDLE), ("pid", W.DWORD), ("tid", W.DWORD)]


class JOB_LIMITS(C.Structure):      # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [("process_time", C.c_int64), ("job_time", C.c_int64), ("flags", W.DWORD),
                ("min_set", C.c_size_t), ("max_set", C.c_size_t), ("active", W.DWORD),
                ("affinity", C.c_size_t), ("priority", W.DWORD), ("scheduling", W.DWORD),
                ("io", C.c_uint64 * 6), ("process_memory", C.c_size_t),
                ("job_memory", C.c_size_t), ("peak_process", C.c_size_t),
                ("peak_job", C.c_size_t)]


def _declare(dll, name, result, *args):
    f = getattr(dll, name)
    f.restype, f.argtypes = result, args


_declare(user32, "CreateDesktopW", W.HANDLE, W.LPCWSTR, C.c_void_p, C.c_void_p, W.DWORD, W.DWORD,
         C.c_void_p)
_declare(user32, "CloseDesktop", W.BOOL, W.HANDLE)
_declare(user32, "SetThreadDesktop", W.BOOL, W.HANDLE)
_declare(user32, "EnumDesktopWindows", W.BOOL, W.HANDLE, ENUM_PROC, W.LPARAM)
_declare(user32, "EnumChildWindows", W.BOOL, W.HWND, ENUM_PROC, W.LPARAM)
_declare(user32, "IsWindowVisible", W.BOOL, W.HWND)
_declare(user32, "GetWindowRect", W.BOOL, W.HWND, C.POINTER(W.RECT))
_declare(user32, "GetClassNameW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
_declare(user32, "GetDlgCtrlID", C.c_int, W.HWND)
_declare(user32, "GetMenu", W.HMENU, W.HWND)
_declare(user32, "GetSubMenu", W.HMENU, W.HMENU, C.c_int)
_declare(user32, "GetMenuItemCount", C.c_int, W.HMENU)
_declare(user32, "GetMenuItemID", W.UINT, W.HMENU, C.c_int)
_declare(user32, "GetMenuStringW", C.c_int, W.HMENU, W.UINT, W.LPWSTR, C.c_int, W.UINT)
_declare(user32, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_declare(user32, "SendMessageTimeoutW", C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, C.c_void_p, W.UINT,
         W.UINT, C.POINTER(C.c_size_t))
_declare(kernel32, "CreateProcessW", W.BOOL, W.LPCWSTR, W.LPWSTR, C.c_void_p, C.c_void_p, W.BOOL,
         W.DWORD, C.c_void_p, W.LPCWSTR, C.POINTER(STARTUPINFO), C.POINTER(PROCESS_INFORMATION))
_declare(kernel32, "CreateJobObjectW", W.HANDLE, C.c_void_p, W.LPCWSTR)
_declare(kernel32, "SetInformationJobObject", W.BOOL, W.HANDLE, C.c_int, C.c_void_p, W.DWORD)
_declare(kernel32, "AssignProcessToJobObject", W.BOOL, W.HANDLE, W.HANDLE)
_declare(kernel32, "ResumeThread", W.DWORD, W.HANDLE)
_declare(kernel32, "TerminateProcess", W.BOOL, W.HANDLE, W.UINT)
_declare(kernel32, "WaitForSingleObject", W.DWORD, W.HANDLE, W.DWORD)
_declare(kernel32, "GetShortPathNameW", W.DWORD, W.LPCWSTR, W.LPWSTR, W.DWORD)
_declare(kernel32, "CloseHandle", W.BOOL, W.HANDLE)

_numbers = itertools.count(1)


def _check(ok, what):
    if not ok:
        raise DriverError(f"{what}: {C.FormatError(C.get_last_error()).strip()}")
    return ok


def fits(path) -> bool:
    """Whether XTrackCAD can use a path: it only knows the letters of Windows' old code page."""
    try:
        return bool(str(path).encode("mbcs"))
    except UnicodeEncodeError:
        return False


def plain_path(path) -> str:
    """A path XTrackCAD can read from, by the folder's short name if need be."""
    if fits(path):
        return str(path)
    buffer = C.create_unicode_buffer(1024)
    if kernel32.GetShortPathNameW(str(path), buffer, 1024) and fits(buffer.value):
        return buffer.value
    raise DriverError(f"XTrackCAD cannot open {path}, because of the letters in its name")


def _text(hwnd) -> str:
    # GetWindowText can't read another program's controls; asking the window itself can.
    buffer, result = C.create_unicode_buffer(1024), C.c_size_t()
    user32.SendMessageTimeoutW(hwnd, WM_GETTEXT, 1024, buffer, SMTO_ABORTIFHUNG, 1000,
                               C.byref(result))
    return buffer.value


def _class(hwnd) -> str:
    buffer = C.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buffer, 128)
    return buffer.value


def _collect(enumerate_windows, parent) -> list[int]:
    found = []

    def add(hwnd, _):
        found.append(hwnd)
        return True
    enumerate_windows(parent, ENUM_PROC(add), 0)
    return found


def _menu_items(menu):
    for i in range(user32.GetMenuItemCount(menu)):
        sub = user32.GetSubMenu(menu, i)
        if sub:
            yield from _menu_items(sub)
        else:
            buffer = C.create_unicode_buffer(256)
            user32.GetMenuStringW(menu, i, buffer, 256, 0x400)      # 0x400: by position
            yield buffer.value, user32.GetMenuItemID(menu, i)


class WindowsSession(Session):
    job = process = desktop = None

    def _folder(self):
        # The save dialog needs the long name, so a short name for this folder would not do.
        parent = None if fits(tempfile.gettempdir()) else os.environ.get("PUBLIC")
        return Path(tempfile.mkdtemp(prefix="xtcmcp-", dir=parent))

    def _start(self):
        # SetThreadDesktop works only on a thread with no windows, so use one of our own.
        self.thread = ThreadPoolExecutor(1, "xtrackcad")
        name = f"xtcmcp-{os.getpid()}-{next(_numbers)}"
        self.desktop = _check(user32.CreateDesktopW(name, None, None, 0, GENERIC_ALL, None),
                              "Windows did not make a desktop for XTrackCAD")
        self._do(lambda: _check(user32.SetThreadDesktop(self.desktop),
                                "Windows did not let the server use XTrackCAD's desktop"))
        self._write_settings()
        shutil.copyfile(self.source, self.layout)
        self._launch(name)
        self._wait_until_open()

    def _write_settings(self):
        folder = self.tmp / "AppData/Roaming/XTrackCad"
        folder.mkdir(parents=True)
        names, paths = [], []
        for i, lib in enumerate(self.libraries, 1):
            title = library_contents(lib)
            names.append(f"File{i}={title}")
            paths.append(f"{title}={plain_path(lib)}")
        # Without a path the save dialog opens in Documents. When OneDrive keeps that folder,
        # showing it starts a OneDrive helper, which would inherit the temporary home folder.
        ini = ["[misc]", "firstrun=0", f"scale={self.scale}", "[paths]", f"bitmap={self.tmp}",
               "[DialogItem]", "pref-units=0",
               f"outputbitmap-density={self.dpi:g}", "[Parameter File Names]", *names,
               "[Parameter File Map]", *paths]
        (folder / "xtrkcad.ini").write_text("\n".join(ini) + "\n", "mbcs", "replace")

    def _launch(self, desktop_name):
        self.job = _check(kernel32.CreateJobObjectW(None, None), "Windows did not make a job")
        limits = JOB_LIMITS(flags=KILL_ON_JOB_CLOSE)
        _check(kernel32.SetInformationJobObject(self.job, JOB_EXTENDED_LIMITS, C.byref(limits),
                                                C.sizeof(limits)), "Windows did not set up a job")
        # XTrackCAD keeps its settings in AppData under the user's profile folder.
        env = {**os.environ, "USERPROFILE": str(self.tmp)}
        block = C.create_unicode_buffer(
            "".join(f"{k}={v}\0" for k, v in sorted(env.items(), key=lambda i: i[0].upper())) + "\0")
        start = STARTUPINFO(cb=C.sizeof(STARTUPINFO), desktop=desktop_name)
        made = PROCESS_INFORMATION()
        program = xtrackcad()
        _check(kernel32.CreateProcessW(
            program, C.create_unicode_buffer(f'"{program}" "{self.layout}"'), None, None, False,
            CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT, block, str(self.tmp), C.byref(start),
            C.byref(made)), "XTrackCAD did not start")
        self.process = made.process
        try:
            # Nobody could see or close a hidden XTrackCAD, so it must not outlive this server.
            _check(kernel32.AssignProcessToJobObject(self.job, made.process),
                   "Windows did not put XTrackCAD in its job")
            kernel32.ResumeThread(made.thread)
        finally:
            kernel32.CloseHandle(made.thread)

    def close(self):
        if self.process:
            kernel32.TerminateProcess(self.process, 1)
            kernel32.WaitForSingleObject(self.process, 5000)
        for handle in (self.process, self.job):
            if handle:
                kernel32.CloseHandle(handle)
        self.process = self.job = None
        self.thread.shutdown()
        if self.desktop:
            user32.CloseDesktop(self.desktop)
            self.desktop = None
        for _ in range(10):         # the save dialog's helpers can hold files for a moment
            shutil.rmtree(self.tmp, ignore_errors=True)
            if not self.tmp.exists():
                break
            time.sleep(0.2)

    def running(self) -> bool:
        return kernel32.WaitForSingleObject(self.process, 0) != 0

    # --- windows and input ---------------------------------------------------
    def _do(self, f):
        return self.thread.submit(f).result()

    def windows(self) -> list[Window]:
        def look():
            found = []
            for h in _collect(user32.EnumDesktopWindows, self.desktop):
                if user32.IsWindowVisible(h) and (name := _text(h)):
                    r = W.RECT()
                    user32.GetWindowRect(h, C.byref(r))
                    found.append(Window(h, name, r.left, r.top, r.right - r.left, r.bottom - r.top))
            return found
        return self._do(look)

    def _controls(self, window: Window, kind: str) -> list[int]:
        return [h for h in _collect(user32.EnumChildWindows, window.id) if _class(h) == kind]

    def menu(self, label: str):
        """Choose a menu command by its name, without the & or the shortcut."""
        def choose():
            for text, command in _menu_items(user32.GetMenu(self.main.id)):
                if text.split("\t")[0].replace("&", "") == label:
                    return user32.PostMessageW(self.main.id, WM_COMMAND, command, 0)
            raise DriverError(f"XTrackCAD has no {label!r} menu command")
        self._do(choose)

    def press(self, window: Window, label: str):
        def click():
            for h in self._controls(window, "Button"):
                if _text(h).replace("&", "").lower() == label.lower():
                    return user32.PostMessageW(h, BM_CLICK, 0, 0)
            raise DriverError(f"XTrackCAD's {window.name!r} window has no {label} button")
        self._do(click)

    # --- jobs ----------------------------------------------------------------
    def _choose_bitmap(self, out):
        self.menu("Export to Bitmap")
        dialog = self.wait_window("^Export to bitmap$")
        time.sleep(0.3)
        self.press(dialog, "Ok")
        chooser = self.wait_save_dialog()
        name = str(out)

        def name_it():
            for h in self._controls(chooser, "Edit"):
                if user32.GetDlgCtrlID(h) in FILE_NAME_IDS:
                    user32.SendMessageTimeoutW(h, WM_SETTEXT, 0, C.c_wchar_p(name),
                                               SMTO_ABORTIFHUNG, 1000, C.byref(C.c_size_t()))
                    return _text(h) == name
            return False

        def named():
            # The dialog fills itself in as it opens, so the name has to still be there later.
            if not self._do(name_it):
                return False
            time.sleep(0.5)
            return self._do(name_it)
        self._wait(named, 30, "the save dialog did not take the file name")
        self._do(lambda: user32.PostMessageW(chooser.id, WM_COMMAND, IDOK, 0))

    def _save(self):
        self.menu("Save")
