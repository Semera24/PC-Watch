"""Small Windows calls: memory totals, open windows, pausing programs, Recycle Bin."""
import ctypes
import os
import shutil
import winreg
from ctypes import wintypes
from datetime import datetime

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
for _f in (ntdll.NtSuspendProcess, ntdll.NtResumeProcess):
    _f.argtypes, _f.restype = [wintypes.HANDLE], ctypes.c_long
SUSPEND_RESUME, QUERY_LIMITED = 0x0800, 0x1000


class MemoryStatus(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
        (n, ctypes.c_ulonglong) for n in ("ram", "ram_free", "commit", "commit_free", "virtual", "virtual_free", "extended")]


def memory():
    m = MemoryStatus()
    m.length = ctypes.sizeof(m)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        raise ctypes.WinError(ctypes.get_last_error())
    return {"ram": m.ram, "ramUsed": m.ram - m.ram_free, "commit": m.commit, "commitUsed": m.commit - m.commit_free}


def fixed_drives():
    mask = kernel32.GetLogicalDrives()
    roots = [f"{chr(65 + i)}:\\" for i in range(26) if mask >> i & 1]
    return [r for r in roots if kernel32.GetDriveTypeW(r) == 3]


def disks():
    out = []
    for root in fixed_drives():
        try:
            use = shutil.disk_usage(root)
            out.append({"name": root[:2], "total": use.total, "free": use.free})
        except OSError:
            pass  # for example a locked BitLocker drive
    return out


def pids_with_window():
    """Process ids that have a window the user can see or switch to, minimised ones included."""
    found = set()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) and not user32.GetWindowLongW(hwnd, -20) & 0x80:
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, name, 64)
            cloaked = wintypes.DWORD()
            if name.value in ("ApplicationFrameWindow", "Windows.UI.Core.CoreWindow"):
                # Closed Store apps keep a hidden ("cloaked") window.
                ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), 4)
            if not cloaked.value:
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
                found.add(pid.value)
        return True

    user32.EnumWindows(visit, 0)
    return found


def set_paused(pid, started, pause):
    """Pause or resume one process. Returns False if it has already closed."""
    handle = kernel32.OpenProcess(SUSPEND_RESUME | QUERY_LIMITED, False, pid)
    if not handle:
        if ctypes.get_last_error() == 87:  # no such process
            return False
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            raise ctypes.WinError(ctypes.get_last_error())
        ticks = (times[0].dwHighDateTime << 32) + times[0].dwLowDateTime
        created = datetime.fromtimestamp((ticks - 116444736000000000) // 10_000_000)
        if created.strftime("%Y-%m-%d %H:%M:%S") != started:
            return False  # Windows gave this id to another program
        status = (ntdll.NtSuspendProcess if pause else ntdll.NtResumeProcess)(handle)
        if status < 0:
            raise OSError(f"Windows refused (0x{status & 0xFFFFFFFF:08x})")
        return True
    finally:
        kernel32.CloseHandle(handle)


class FileOp(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("func", wintypes.UINT), ("source", ctypes.c_void_p), ("target", ctypes.c_void_p),
                ("flags", ctypes.c_ushort), ("aborted", wintypes.BOOL), ("mappings", ctypes.c_void_p), ("title", wintypes.LPCWSTR)]


def bin_problem(path, size=None):
    """Why Windows would delete this file for good instead of recycling it, or ''."""
    volume = ctypes.create_unicode_buffer(64)
    if not kernel32.GetVolumeNameForVolumeMountPointW(os.path.splitdrive(path)[0] + "\\", volume, 64):
        return "Windows could not say whether this disk has a Recycle Bin."
    guid = volume.value[volume.value.find("{"):volume.value.find("}") + 1]
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume" + "\\" + guid) as k:
            limit = winreg.QueryValueEx(k, "MaxCapacity")[0] * 1024 * 1024
            off = winreg.QueryValueEx(k, "NukeOnDelete")[0]
    except OSError:
        return ""  # default settings; the flag below still makes Windows ask first
    if off:
        return "The Recycle Bin is turned off for this disk, so the file could not be restored."
    if (os.path.getsize(path) if size is None else size) > limit:
        return "It is larger than the Recycle Bin allows, so it could not be restored. Use Open folder to delete it yourself."
    return ""


def recycle(path):
    buffer = ctypes.create_unicode_buffer(path + "\0")  # the list of files ends with two nulls
    # Allow undo, no progress window, no ordinary prompt, but still ask before any permanent delete.
    op = FileOp(None, 3, ctypes.cast(buffer, ctypes.c_void_p), None, 0x40 | 0x4 | 0x10 | 0x4000, False, None, None)
    code = shell32.SHFileOperationW(ctypes.byref(op))
    if code or op.aborted or os.path.exists(path):
        raise OSError(f"The file was not moved (code {code}). It may be open in another program.")


kernel32.GetSystemTimes.argtypes = [ctypes.POINTER(wintypes.FILETIME)] * 3


def cpu_ticks():
    """(idle, total) processor time so far. The difference between two calls gives the load."""
    idle, kernel, user = (wintypes.FILETIME() for _ in range(3))
    kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
    i, k, u = ((t.dwHighDateTime << 32) + t.dwLowDateTime for t in (idle, kernel, user))
    return i, k + u


class PowerStatus(ctypes.Structure):
    _fields_ = [("plugged", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("percent", ctypes.c_ubyte), ("saver", ctypes.c_ubyte),
                ("seconds", wintypes.DWORD), ("full", wintypes.DWORD)]


def power():
    """Charge and charger, or None when this PC has no battery."""
    p = PowerStatus()
    if not kernel32.GetSystemPowerStatus(ctypes.byref(p)) or p.flags & 128 or p.percent > 100:
        return None
    return {"percent": p.percent, "plugged": p.plugged == 1, "charging": bool(p.flags & 8), "minutes": 0 if p.seconds == 0xFFFFFFFF else p.seconds // 60}


user32.SetForegroundWindow.argtypes = user32.IsIconic.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]


def focus_window(title, class_name):
    """Bring an open window to the front. Returns False when there is none."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        text, kind = ctypes.create_unicode_buffer(200), ctypes.create_unicode_buffer(64)
        user32.GetWindowTextW(wintypes.HWND(hwnd), text, 200)
        user32.GetClassNameW(wintypes.HWND(hwnd), kind, 64)
        if text.value == title and kind.value == class_name and user32.IsWindowVisible(wintypes.HWND(hwnd)):
            found.append(hwnd)
        return not found

    user32.EnumWindows(visit, 0)
    if found:
        if user32.IsIconic(found[0]):
            user32.ShowWindow(found[0], 9)
        user32.SetForegroundWindow(found[0])
    return bool(found)
