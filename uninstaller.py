"""Lists installed apps, starts their own uninstallers, and finds folders they leave behind."""
import ctypes
import os
import re
import shutil
import time
import winreg

import actions
import winproc
from cleaner import children, is_link, measure
from knowledge import in_windows
from paths import DATA, EXE, HERE

KEY = r"Microsoft\Windows\CurrentVersion\Uninstall"
PLACES = ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + KEY), (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node" + "\\" + KEY),
          (winreg.HKEY_CURRENT_USER, "Software\\" + KEY))
PARTS = re.compile(r"visual c\+\+|redistributable|\.net |runtime|driver|webview|update health|compatibility fix|software development kit|sdk addon|launcher|"
                   r"visual studio installer|microsoft edge$|vs_", re.I)
SHARED = {"microsoft", "windows", "common", "commonfiles", "packages", "programs", "temp", "google", "adobe", "nvidia", "nvidiacorporation", "intel", "amd",
          "packagecache", "microsoftshared", "windowsapps", "internetexplorer"}


def roots():
    names = [os.environ.get(v) for v in ("ProgramFiles", "ProgramFiles(x86)", "ProgramData", "LOCALAPPDATA", "APPDATA")]
    out = [n for n in names if n]
    local = os.environ.get("LOCALAPPDATA")
    return out + ([os.path.join(local, "Programs"), local + "Low"] if local else [])


def plain(name):
    return re.sub(r"[\W_]+", "", name.lower())


def short_name(name):
    """The name without a version number, "(64-bit)" and so on."""
    name = re.sub(r"\([^)]*\)|\b(x64|x86|64-bit|32-bit|version)\b", " ", name, flags=re.I)
    return re.sub(r"\s+v?\d+(\.\d+)*\s*$", "", name.strip())


def read_apps():
    out = {}
    for hive, base in PLACES:
        try:
            top = winreg.OpenKey(hive, base)
        except OSError:
            continue
        with top:
            for i in range(winreg.QueryInfoKey(top)[0]):
                try:
                    sub = winreg.EnumKey(top, i)
                    with winreg.OpenKey(top, sub) as k:
                        v = {n: d for n, d, _ in (winreg.EnumValue(k, j) for j in range(winreg.QueryInfoKey(k)[1]))}
                except OSError:
                    continue
                name = str(v.get("DisplayName") or "").strip()
                if not name or v.get("SystemComponent") == 1 or v.get("ParentKeyName") or not v.get("UninstallString"):
                    continue
                key = f'{"HKCU" if hive == winreg.HKEY_CURRENT_USER else "HKLM"}\\{base}\\{sub}'
                date = str(v.get("InstallDate") or "")
                size = v.get("EstimatedSize")
                out[key] = {"id": key, "name": name, "version": str(v.get("DisplayVersion") or ""), "publisher": str(v.get("Publisher") or ""),
                            "size": size * 1024 if isinstance(size, int) else 0, "date": f"{date[:4]}-{date[4:6]}-{date[6:8]}" if re.fullmatch(r"\d{8}", date) else "",
                            "location": str(v.get("InstallLocation") or "").strip('" ').rstrip("\\"), "command": os.path.expandvars(str(v["UninstallString"])).strip(),
                            "part": bool(PARTS.search(name)), "why": "Windows says this cannot be removed." if v.get("NoRemove") == 1 else ""}
    return out


def split_command(command):
    """Program and options of an uninstall command."""
    m = re.match(r'"([^"]+)"\s*(.*)$', command) or re.match(r"(.+?\.exe)(?:\s+(.*))?$", command, re.I) or re.match(r"(\S+)\s*(.*)$", command)
    if not m:
        return "", ""
    exe, args = m.group(1), m.group(2) or ""
    if os.path.basename(exe).lower() in ("msiexec", "msiexec.exe"):
        code = re.search(r"\{[0-9A-Fa-f-]{36}\}", args)
        return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "msiexec.exe"), f"/X{code.group(0)}" if code else ""
    if "\\" not in exe:
        exe = shutil.which(exe) or ""
    return exe, args


class Uninstaller:
    def __init__(self, load, save, used_paths=lambda: {}, log=lambda *a: None):
        self.load, self.save, self.used_paths, self.log = load, save, used_paths, log
        self.started = load("uninstalled.json", {})   # apps whose uninstaller was opened from here
        self.sizes = {}

    def snapshot(self):
        apps = read_apps()
        gone = [{"id": k, "name": a["name"], "at": a["at"], "folders": self.leftovers(a, apps)} for k, a in self.started.items() if k not in apps]
        return {"apps": [{k: v for k, v in a.items() if k != "command"} | {"started": a["id"] in self.started} for a in apps.values()], "gone": gone}

    def uninstall(self, app_id):
        app = read_apps().get(app_id)
        if not app:
            raise actions.Refused("This app is not in the list any more.")
        if app["why"]:
            raise actions.Refused(app["why"])
        exe, args = split_command(app["command"])
        if not exe or not os.path.isfile(exe) or (exe.lower().endswith("msiexec.exe") and not args):
            raise actions.Refused("Its uninstaller is missing. Use Open Windows list, and look for it there.")
        self.started[app_id] = {k: app[k] for k in ("name", "publisher", "location")} | {"at": time.strftime("%Y-%m-%d %H:%M")}
        self.save("uninstalled.json", self.started)
        # The app's own uninstaller opens, and Windows asks for approval when it is needed.
        code = ctypes.windll.shell32.ShellExecuteW(None, "open", exe, args or None, os.path.dirname(exe), 1)
        if code <= 32:
            del self.started[app_id]
            self.save("uninstalled.json", self.started)
            raise actions.Refused("The uninstaller did not start. Nothing was removed.")
        self.log("Your action", f'Opened the uninstaller of {app["name"]}.', app["location"])
        return f'The uninstaller of {app["name"]} is opening. Follow its steps, then come back here to see what it left behind.'

    def forget(self, app_id):
        self.started.pop(app_id, None)
        self.save("uninstalled.json", self.started)
        return "Done."

    def leftovers(self, gone, apps):
        """Folders that carry exactly the removed app's name, or where it was installed. Nothing is guessed from similar names."""
        names = {plain(gone["name"]), plain(short_name(gone["name"]))}
        names = {n for n in names if len(n) >= 3 and n not in SHARED}
        if names & {n for a in apps.values() for n in (plain(a["name"]), plain(short_name(a["name"])))}:
            return []   # another version is still installed and may use the same folders
        found = []
        for root in roots():
            for top in children(root):
                base = plain(os.path.basename(top))
                if base in names:
                    found.append(top)
                elif gone["publisher"] and base == plain(gone["publisher"]):
                    found += [c for c in children(top) if plain(os.path.basename(c)) in names]
        place = gone["location"]
        if place and any(place.lower().startswith(r.lower() + "\\") for r in roots()) and plain(os.path.basename(place)) not in SHARED:
            found.append(place)
        out = {}
        for path in found:
            path = os.path.normpath(path)
            if os.path.isdir(path) and not is_link(path) and not self.shared(path, apps):
                if path.lower() not in self.sizes:
                    self.sizes[path.lower()] = measure(path)[0]
                out[path.lower()] = {"path": path, "size": self.sizes[path.lower()]}
        return [f for k, f in out.items() if not any(k.startswith(o + "\\") for o in out)]

    def shared(self, path, apps):
        inside = path.lower() + "\\"
        if in_windows(path) or any(str(p).lower().startswith(path.lower()) for p in (HERE, DATA, EXE) if p):
            return True
        return (any((a["location"].lower() + "\\").startswith(inside) for a in apps.values() if a["location"])
                or any(p.startswith(inside) for p in self.used_paths()))

    def remove_leftover(self, app_id, path):
        apps, gone = read_apps(), self.started.get(app_id)
        if not gone or app_id in apps:
            raise actions.Refused("The app is still installed.")
        item = next((f for f in self.leftovers(gone, apps) if f["path"] == path), None)
        if not item:
            raise actions.Refused("This folder is not in the list any more, or another program uses it.")
        problem = winproc.bin_problem(path, measure(path)[0])
        if problem:
            raise actions.Refused(problem)
        winproc.recycle(path)
        self.log("Your action", f'Moved a folder left by {gone["name"]} to the Recycle Bin.', path)
        return f"Moved {path} to the Recycle Bin."
