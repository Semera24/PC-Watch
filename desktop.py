"""The icon near the clock, the keyboard shortcut, and the small floating window."""
import ctypes
import os
import threading
import time
from ctypes import wintypes

import winproc

user32, shell32, kernel32 = winproc.user32, winproc.shell32, winproc.kernel32
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
WM_DESTROY, WM_CLOSE, WM_HOTKEY, WM_LEFT, WM_RIGHT, BALLOON_CLICK = 0x2, 0x10, 0x312, 0x202, 0x205, 0x405
WM_TRAY, WM_KEY, WM_SAY = 0x8001, 0x8002, 0x8003
CTRL, ALT, SHIFT, NO_REPEAT = 2, 1, 4, 0x4000
HOTKEYS = {"Ctrl+Alt+W": (CTRL | ALT, 0x57), "Ctrl+Shift+F10": (CTRL | SHIFT, 0x79), "Ctrl+Alt+F12": (CTRL | ALT, 0x7B), "Off": None}


class WndClass(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("proc", WNDPROC), ("a", ctypes.c_int), ("b", ctypes.c_int), ("instance", wintypes.HINSTANCE), ("icon", wintypes.HANDLE),
                ("cursor", wintypes.HANDLE), ("back", wintypes.HANDLE), ("menu", wintypes.LPCWSTR), ("name", wintypes.LPCWSTR)]


class NotifyIcon(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("hwnd", wintypes.HWND), ("id", wintypes.UINT), ("flags", wintypes.UINT), ("message", wintypes.UINT), ("icon", wintypes.HANDLE),
                ("tip", wintypes.WCHAR * 128), ("state", wintypes.DWORD), ("mask", wintypes.DWORD), ("info", wintypes.WCHAR * 256), ("version", wintypes.UINT),
                ("title", wintypes.WCHAR * 64), ("infoflags", wintypes.DWORD), ("guid", ctypes.c_byte * 16), ("balloon", wintypes.HANDLE)]


for name, result, args in (
        ("DefWindowProcW", LRESULT, [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]),
        ("CreateWindowExW", wintypes.HWND, [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD] + [ctypes.c_int] * 4 + [wintypes.HANDLE] * 3 + [ctypes.c_void_p]),
        ("LoadImageW", wintypes.HANDLE, [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]),
        ("PostMessageW", wintypes.BOOL, [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]),
        ("DestroyWindow", wintypes.BOOL, [wintypes.HWND]),
        ("RegisterHotKey", wintypes.BOOL, [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]), ("UnregisterHotKey", wintypes.BOOL, [wintypes.HWND, ctypes.c_int]),
        ("CreatePopupMenu", wintypes.HANDLE, []), ("AppendMenuW", wintypes.BOOL, [wintypes.HANDLE, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]),
        ("TrackPopupMenu", wintypes.BOOL, [wintypes.HANDLE, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]),
        ("DestroyMenu", wintypes.BOOL, [wintypes.HANDLE])):
    getattr(user32, name).restype, getattr(user32, name).argtypes = result, args
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NotifyIcon)]
kernel32.GetModuleHandleW.restype, kernel32.GetModuleHandleW.argtypes = wintypes.HMODULE, [wintypes.LPCWSTR]


class Tray:
    def __init__(self, icon_file, menu, on_open, on_key):
        """menu() returns [(label, function)]; a label of None draws a line."""
        self.icon_file, self.menu, self.on_open, self.on_key = str(icon_file), menu, on_open, on_key
        self.hwnd, self.key, self.key_ok, self.words = None, "Off", True, []
        self.answered, self.started = threading.Event(), threading.Event()
        threading.Thread(target=self.run, daemon=True).start()
        self.started.wait(10)

    def run(self):
        try:
            self.proc = WNDPROC(self.handle)   # kept, so Python does not free it while Windows uses it
            me = kernel32.GetModuleHandleW(None)
            user32.RegisterClassW(ctypes.byref(WndClass(proc=self.proc, instance=me, name="PCWatchTray")))
            self.explorer_restarted = user32.RegisterWindowMessageW("TaskbarCreated")
            self.icon = user32.LoadImageW(None, self.icon_file, 1, 0, 0, 0x10 | 0x40)
            self.hwnd = user32.CreateWindowExW(0, "PCWatchTray", "PC Watch tray", 0, 0, 0, 0, 0, None, None, me, None)
            self.show(0)
        finally:
            self.started.set()
        msg = wintypes.MSG()
        while self.hwnd and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.DispatchMessageW(ctypes.byref(msg))

    def show(self, what, text=""):
        n = NotifyIcon(hwnd=self.hwnd, id=1, flags=7 | (0x10 if text else 0), message=WM_TRAY, icon=self.icon, tip="PC Watch", info=text[:255], title="PC Watch" if text else "")
        n.cb = ctypes.sizeof(n)
        shell32.Shell_NotifyIconW(what, ctypes.byref(n))

    def handle(self, hwnd, msg, w, l):
        try:
            if msg == WM_TRAY and l in (WM_LEFT, BALLOON_CLICK):
                self.later(self.on_open)
            elif msg == WM_TRAY and l == WM_RIGHT:
                self.popup()
            elif msg == WM_HOTKEY:
                self.later(self.on_key)
            elif msg == WM_KEY:
                user32.UnregisterHotKey(hwnd, 1)
                keys = HOTKEYS[self.key]
                self.key_ok = not keys or bool(user32.RegisterHotKey(hwnd, 1, keys[0] | NO_REPEAT, keys[1]))
                self.answered.set()
            elif msg == WM_SAY and self.words:
                self.show(1, self.words.pop(0))
            elif msg == self.explorer_restarted:
                self.show(0)
            elif msg == WM_CLOSE:
                self.show(2)
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                user32.PostQuitMessage(0)
        except Exception:
            pass   # an error here must never stop the icon
        return user32.DefWindowProcW(hwnd, msg, w, l)

    @staticmethod
    def later(work):
        threading.Thread(target=work, daemon=True).start()

    def popup(self):
        entries, at, m = self.menu(), wintypes.POINT(), user32.CreatePopupMenu()
        for i, (label, _) in enumerate(entries, 1):
            user32.AppendMenuW(m, 0x800 if label is None else 0, i, label)
        user32.GetCursorPos(ctypes.byref(at))
        user32.SetForegroundWindow(self.hwnd)   # otherwise the menu stays open after a click elsewhere
        pick = user32.TrackPopupMenu(m, 0x100 | 0x80, at.x, at.y, 0, self.hwnd, None)
        user32.DestroyMenu(m)
        if pick:
            self.later(entries[pick - 1][1])

    def set_key(self, key):
        """Returns False when another program already uses this shortcut."""
        self.key = key
        self.answered.clear()
        user32.PostMessageW(self.hwnd, WM_KEY, 0, 0)
        return self.answered.wait(5) and self.key_ok

    def say(self, text):
        self.words.append(text)
        user32.PostMessageW(self.hwnd, WM_SAY, 0, 0)

    def close(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
            time.sleep(0.3)


class Mini:
    """A small window that stays on top. All of it lives on one thread, as Tk requires."""
    BACK, INK, SOFT, LINE = "#1f1c2e", "#eeecf8", "#aca8c4", "#363150"

    def __init__(self, info, on_open, on_boost, on_hide, position, save_position):
        self.info, self.on_open, self.on_boost, self.on_hide = info, on_open, on_boost, on_hide
        self.position, self.save_position = position, save_position
        self.visible, self.error, self.drawn = False, "", False
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        try:
            import tkinter as tk
            self.tk = tk
            self.root = r = tk.Tk()
            r.withdraw()
            r.title("PC Watch small window")
            r.overrideredirect(True)
            r.attributes("-topmost", True, "-alpha", 0.96)
            self.scale = s = r.winfo_fpixels("1i") / 96
            r.configure(bg=self.LINE)
            box = tk.Frame(r, bg=self.BACK, padx=int(12 * s), pady=int(9 * s))
            box.pack(padx=1, pady=1)
            font, small = ("Segoe UI", 10), ("Segoe UI", 9)
            top = tk.Frame(box, bg=self.BACK)
            top.pack(fill="x")
            self.title = tk.Label(top, text="PC Watch", bg=self.BACK, fg=self.INK, font=("Segoe UI Semibold", 10))
            self.title.pack(side="left")
            close = tk.Label(top, text=" ✕ ", bg=self.BACK, fg=self.SOFT, font=font, cursor="hand2")
            close.pack(side="right")
            close.bind("<ButtonRelease-1>", lambda e: self.on_hide())
            self.bars = {}
            for key, label, color in (("ram", "RAM", "#338ced"), ("cpu", "CPU", "#e76624")):
                row = tk.Frame(box, bg=self.BACK)
                row.pack(fill="x", pady=(int(5 * s), 0))
                tk.Label(row, text=label, bg=self.BACK, fg=self.SOFT, font=small, width=4, anchor="w").pack(side="left")
                bar = tk.Canvas(row, width=int(110 * s), height=int(8 * s), bg=self.LINE, highlightthickness=0)
                bar.pack(side="left")
                fill = bar.create_rectangle(0, 0, 0, int(8 * s), fill=color, width=0)
                text = tk.Label(row, bg=self.BACK, fg=self.INK, font=small, width=5, anchor="e")
                text.pack(side="left")
                self.bars[key] = (bar, fill, text)
            self.line = tk.Label(box, bg=self.BACK, fg=self.SOFT, font=small, anchor="w")
            self.line.pack(fill="x", pady=(int(4 * s), int(4 * s)))
            buttons = tk.Frame(box, bg=self.BACK)
            buttons.pack(fill="x")
            self.boost = self.button(buttons, "Boost", "#5b3fd6", lambda: self.on_boost())
            self.button(buttons, "Open", self.LINE, lambda: self.on_open())
            for w in (box, top, self.title, self.line):
                w.bind("<Button-1>", self.grab)
                w.bind("<B1-Motion>", self.drag)
                w.bind("<ButtonRelease-1>", lambda e: self.save_position([r.winfo_x(), r.winfo_y()]))
            self.ticks = winproc.cpu_ticks()
            self.watch()
            self.update()
            r.mainloop()
        except Exception as e:
            self.error = str(e)

    def button(self, parent, text, color, work):
        b = self.tk.Label(parent, text=text, bg=color, fg="#ffffff", font=("Segoe UI Semibold", 9), pady=int(4 * self.scale), cursor="hand2")
        b.pack(side="left", expand=True, fill="x", padx=1)
        b.bind("<ButtonRelease-1>", lambda e: threading.Thread(target=work, daemon=True).start())
        return b

    def grab(self, e):
        self.start = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())

    def drag(self, e):
        self.root.geometry(f"+{e.x_root - self.start[0]}+{e.y_root - self.start[1]}")

    def watch(self):
        """Show or hide when asked from another thread."""
        if self.visible != self.drawn:
            self.drawn = self.visible
            if self.visible:
                self.root.update_idletasks()
                self.root.geometry("+{}+{}".format(*self.place()))
                self.root.deiconify()
                self.root.attributes("-topmost", True)
            else:
                self.root.withdraw()
        self.root.after(150, self.watch)

    def place(self):
        """The saved place, moved back inside if that screen is gone."""
        left, top, width, height = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        x, y = self.position or (user32.GetSystemMetrics(0) - w - 24, user32.GetSystemMetrics(1) - h - 72)
        return max(left, min(x, left + width - w)), max(top, min(y, top + height - h))

    def update(self):
        if self.visible:
            try:
                m, now = winproc.memory(), winproc.cpu_ticks()
                total = now[1] - self.ticks[1]
                cpu = 1 - (now[0] - self.ticks[0]) / total if total else 0
                self.ticks = now
                for key, share in (("ram", m["ramUsed"] / m["ram"]), ("cpu", cpu)):
                    bar, fill, text = self.bars[key]
                    share = min(1, max(0, share))
                    bar.coords(fill, 0, 0, int(share * bar.winfo_width()), bar.winfo_height())
                    text.configure(text=f"{share:.0%}")
                info = self.info()
                self.line.configure(text=info["line"])
                self.boost.configure(text="Finish Boost" if info["boost"] else "Boost")
            except Exception as e:
                self.line.configure(text=str(e)[:40])
        self.root.after(1500, self.update)


class Desktop:
    def __init__(self, icon_file, monitor, open_window, stop, load, save):
        self.monitor, self.open_window, self.save = monitor, open_window, save
        self.settings = {"mini": False, "hotkey": "Ctrl+Alt+W", "position": None} | load("settings.json", {})
        if self.settings["hotkey"] not in HOTKEYS:
            self.settings["hotkey"] = "Ctrl+Alt+W"
        self.stop = stop
        self.tray = Tray(icon_file, self.menu, self.open_window, self.toggle)
        self.key_ok = self.tray.set_key(self.settings["hotkey"])
        self.mini = Mini(self.info, self.open_window, self.boost, lambda: self.set_mini(False), self.settings["position"], self.moved)
        self.mini.visible = self.settings["mini"]

    def store(self):
        self.save("settings.json", self.settings)

    def moved(self, position):
        self.settings["position"] = self.mini.position = position
        self.store()

    def set_mini(self, on):
        self.settings["mini"] = self.mini.visible = on
        self.store()

    def toggle(self):
        self.set_mini(not self.mini.visible)

    def set_hotkey(self, key):
        """Returns a sentence for the user, or '' when the name is unknown."""
        if key not in HOTKEYS:
            return ""
        self.key_ok = self.tray.set_key(key)
        self.settings["hotkey"] = key
        self.store()
        return ("The keyboard shortcut is off." if key == "Off" else f"{key} now shows and hides the small window." if self.key_ok
                else f"Another program already uses {key}. Choose a different one.")

    def info(self):
        t, score = self.monitor.quick_info()
        return {"line": "   ".join(([f"{t} °C"] if t else []) + ([f"Health {score}"] if score is not None else [])) or "First check is running…", "boost": bool(self.monitor.boost.at)}

    def boost(self):
        text, ok = self.monitor.quick_boost()
        self.tray.say(text)
        if not ok:
            self.open_window("boost")

    def menu(self):
        return [("Open PC Watch", self.open_window), ("Hide small window" if self.mini.visible else "Show small window", self.toggle), (None, None),
                ("Finish Boost" if self.monitor.boost.at else "Boost now", self.boost), ("Clean up", lambda: self.open_window("clean")),
                ("Health", lambda: self.open_window("health")), (None, None), ("Stop monitoring", self.stop)]

    def snapshot(self):
        return {"mini": self.mini.visible, "miniError": self.mini.error, "hotkey": self.settings["hotkey"], "hotkeys": list(HOTKEYS), "keyOk": self.key_ok}
