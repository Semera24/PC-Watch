"""Actions the user can take on an item, with the rules for what is allowed.

The window sends only an item id. The path, process ids and so on always come
from PC Watch's own latest scan, and every rule is checked again here.
"""
import base64
import ctypes
import json
import os
import subprocess
from pathlib import Path

import winproc
from knowledge import BROWSERS, WINDOWS, in_windows
from paths import HERE, is_own

NO_WINDOW = subprocess.CREATE_NO_WINDOW
PROGRAM_DIRS = tuple(os.environ[v].lower() + "\\" for v in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(v))
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"


class Refused(Exception):
    """The action is not allowed or did not work. The text is shown to the user."""


def installed(path):
    return path.lower().startswith(PROGRAM_DIRS) or "\\appdata\\local\\programs\\" in path.lower()


def local_disk(path):
    drive = os.path.splitdrive(path)[0]
    return len(drive) == 2 and ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 3


def blocked_reason(action, item):
    """Why an action is unavailable for this item, or '' when it is allowed."""
    path, exe = item.get("path") or "", (item.get("name") or "").lower()
    windows = in_windows(path) or (not path and exe in WINDOWS)
    own = is_own(path)
    if action in ("startup_off", "startup_on"):
        if item.get("type") != "startup":
            return "This is not an auto-start item."
        if item["kind"] == "Startup" and "RunOnce" in item["where"]:
            return "It runs only once, so it cannot be switched."
        if item["kind"] == "Service" and (windows or "defender" in (path + item["name"]).lower()):
            return "Part of Windows. Turning it off could break this PC."
        if item["kind"] == "Scheduled task" and item["where"].lower().startswith("\\microsoft\\windows\\"):
            return "Part of Windows. Turning it off could break this PC."
        if item["enabled"] == (action == "startup_on"):
            return "Already on." if item["enabled"] else "Already off."
        return ""
    if not path:
        return "Windows hides where this file is."
    if action in ("end", "pause", "resume", "restart", "run", "needed_on", "needed_off"):
        if item.get("type") != "program":
            return "Use the Apps and memory tab for this."
        if windows:
            return "Part of Windows. Changing it could crash this PC."
        if item.get("self") or own:
            return "This is PC Watch. Use Stop monitoring instead."
        if action in ("end", "pause", "resume", "restart") and not item.get("running"):
            return "It is not running now."
        if action == "pause" and exe in BROWSERS:
            return "PC Watch's own window can run in a browser, so pausing could freeze it."
        if action == "pause" and item.get("paused"):
            return "Already paused."
        if action == "resume" and not item.get("paused"):
            return "It is not paused."
        if action in ("needed_on", "needed_off"):
            if bool(item.get("needed")) == (action == "needed_on"):
                return "Already on." if item.get("needed") else "Already off."
            return ""
        if action in ("run", "restart"):
            if action == "run" and item.get("running"):
                return "It is already running."
            if "\\windowsapps\\" in path.lower():
                return "This is a Store app. Open it from the Start menu."
            if not item.get("launchable"):
                return "Another program started it with its own settings. Restart that program instead."
            if item.get("risky"):
                return "PC Watch will not start this file, because it looks unsafe."
            if not os.path.isfile(path):
                return "The file is no longer there."
        return ""
    if not os.path.isfile(path):
        return "The file is no longer there."
    if action in ("block", "unblock"):
        if windows:
            return "Part of Windows. Blocking it could break your internet or updates."
        if bool(item.get("blocked")) == (action == "block"):
            return "Already blocked." if item.get("blocked") else "Not blocked by PC Watch."
    if action == "recycle":
        if windows:
            return "Part of Windows. Deleting it could break this PC."
        if own:
            return "This file belongs to PC Watch."
        if installed(path):
            return "It is an installed program. Use Uninstall instead."
        if not local_disk(path):
            return "It is not on a local disk, so it could not go to the Recycle Bin."
        if item.get("running"):
            return "It is running. End it first."
    if action == "uninstall" and not (installed(path) or "\\appdata\\local\\" in path.lower()):
        return "It does not look like an installed program."
    return ""


def run_script(data, elevate=False):
    encoded = base64.b64encode(json.dumps(data).encode()).decode()
    cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "action.ps1"),
           "-Data", encoded]
    done = subprocess.run(cmd + (["-Elevate"] if elevate else []), capture_output=True, encoding="utf-8", errors="replace",
                          creationflags=NO_WINDOW, timeout=180)
    if done.returncode == 5 and not elevate:
        return run_script(data, elevate=True)
    if done.returncode == 6:
        raise Refused("Nothing changed, because the administrator prompt was not accepted.")
    if done.returncode:
        raise Refused("Windows did not allow it. " + (done.stdout.strip()[:300] or "It may be protected."))


def scan(path):
    """Ask Microsoft Defender to scan one file. It reports only and does not remove anything."""
    exe = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Windows Defender" / "MpCmdRun.exe"
    if not exe.is_file():
        raise Refused("Microsoft Defender was not found on this PC.")
    done = subprocess.run([str(exe), "-Scan", "-ScanType", "3", "-File", path, "-DisableRemediation"],
                          capture_output=True, text=True, errors="replace", creationflags=NO_WINDOW, timeout=600)
    if done.returncode == 0:
        return "Microsoft Defender found no threat in this file."
    if done.returncode == 2 and "threat" in done.stdout.lower() and "failed" not in done.stdout.lower():
        return "WARNING: Microsoft Defender says this file is a threat. Do not open it."
    raise Refused("Defender could not finish the scan. " + done.stdout.strip()[-200:])


def launch(item):
    # Explorer starts it the same way a double-click does, with normal rights.
    subprocess.Popen(f'explorer.exe "{item.get("link") or item["path"]}"')


def startup_request(item, enable, old_mode):
    if item["kind"] == "Scheduled task":
        return {"op": "task", "name": item["name"], "where": item["where"], "enable": enable}
    if item["kind"] == "Service":
        return {"op": "service", "name": item["key"], "enable": enable, "mode": old_mode or "Manual"}
    where = item["where"]
    hive = where[:5] if where.startswith("HK") else ("HKCU:" if "\\users\\" in where.lower() else "HKLM:")
    sub = "StartupFolder" if not where.startswith("HK") else "Run32" if "WOW6432Node" in where else "Run"
    return {"op": "startup", "key": f"{hive}\\{APPROVED}\\{sub}", "name": item["key"], "enable": enable}


def perform(action, item, old_mode=""):
    """Do it, and return a sentence that says what happened."""
    reason = blocked_reason(action, item)
    if reason:
        raise Refused(reason)
    path, name = item.get("path") or "", item["name"]
    if action == "open":
        subprocess.Popen(f'explorer.exe /select,"{path}"')
        return "Opened the folder."
    if action == "scan":
        return scan(path)
    if action == "uninstall":
        os.startfile("ms-settings:appsfeatures")
        return f"Opened Installed apps. Find {name} there to uninstall it."
    if action == "end":
        run_script({"op": "end", "targets": item["targets"]})
        return f"Stopped {name}."
    if action in ("pause", "resume"):
        targets = item["targets"] if action == "pause" else item["paused"]
        changed = []
        try:
            for t in targets:
                if winproc.set_paused(t["pid"], t["started"], action == "pause"):
                    changed.append(t)
        except OSError as e:
            if action == "pause":  # do not leave an app half paused
                for t in changed:
                    winproc.set_paused(t["pid"], t["started"], False)
            raise Refused(f"Windows did not allow it. It may run as administrator. ({e.strerror or e})")
        item["changed"] = changed
        return f"Paused {name}. It keeps its memory and will not respond until you resume it." if action == "pause" else f"Resumed {name}."
    if action == "run":
        launch(item)
        return f"Asked Windows to start {name}."
    if action == "restart":
        run_script({"op": "end", "targets": item["targets"]})
        launch(item)
        return f"Restarted {name}."
    if action == "recycle":
        problem = winproc.bin_problem(path)
        if problem:
            raise Refused(problem)
        winproc.recycle(path)
        return f"Moved {os.path.basename(path)} to the Recycle Bin."
    if action in ("block", "unblock"):
        run_script({"op": action, "path": path}, elevate=True)
        return f"{name} can no longer use the network." if action == "block" else f"{name} can use the network again."
    if action in ("startup_off", "startup_on"):
        enable = action == "startup_on"
        run_script(startup_request(item, enable, old_mode), elevate=item["kind"] == "Service")
        return f"{name} will {'start by itself again' if enable else 'no longer start by itself'}."
    raise Refused("Unknown action.")
