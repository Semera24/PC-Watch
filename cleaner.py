"""Finds space that can be freed, and frees the parts the user ticked.

Looking and cleaning are separate steps. The window sends only ids; the paths
come from the latest look, and are worked out again just before cleaning.
"""
import ctypes
import hashlib
import os
import re
import shutil
import stat
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path

import actions
import winproc

HOME, LOCAL = str(Path.home()), os.environ.get("LOCALAPPDATA", "")
WINDIR = os.environ.get("SystemRoot", r"C:\Windows")
DAY = 86400
TEMP_AGE = 2 * DAY
OLD = ".pcwatch-old"      # a folder is renamed to this first; Windows refuses if something in it is in use
SMALL = 1024 * 1024       # do not list anything smaller
BROWSERS = {"Microsoft Edge": r"Microsoft\Edge\User Data", "Google Chrome": r"Google\Chrome\User Data",
            "Brave": r"BraveSoftware\Brave-Browser\User Data"}
CACHES = ("Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache")
SKIP = {"appdata", "node_modules", "site-packages", "venv", "$recycle.bin", "onedrivetemp"}
FINISHED = (".apk", ".aab", ".msix", ".msi", ".exe")


def long(path):
    return path if path.startswith("\\\\") else "\\\\?\\" + path


def is_link(path):
    return os.path.islink(path) or os.path.isjunction(path)


def children(folder):
    try:
        return [e.path for e in os.scandir(folder)]
    except OSError:
        return []


def measure(path, stop=None, links=False):
    """Size, newest change and finished apps inside. links=True leaves out files that other folders share."""
    size, newest, apps, stack = 0, 0, [], [path]
    if is_link(path):
        return 0, time.time(), []
    if os.path.isfile(path):
        st = os.stat(path)
        return st.st_size, max(st.st_mtime, st.st_ctime), []
    while stack:
        if stop and stop.is_set():
            raise InterruptedError
        try:
            for e in os.scandir(long(stack.pop())):
                if e.is_symlink() or e.is_junction():
                    continue
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                    continue
                st = os.stat(e.path) if links else e.stat(follow_symlinks=False)
                newest = max(newest, st.st_mtime, st.st_ctime)
                if not links or st.st_nlink < 2:
                    size += st.st_size
                if e.name.lower().endswith(FINISHED):
                    apps.append(e.name)
        except OSError:
            pass
    return size, newest, apps


def destroy(path):
    """Delete one file or folder for good. Returns False and leaves it alone if it is in use."""
    path = long(path)
    if is_link(path) or not os.path.lexists(path):
        return False
    try:
        if os.path.isfile(path):
            os.chmod(path, stat.S_IWRITE)
            os.remove(path)
            return True
        gone = path if path.endswith(OLD) else path + OLD
        if gone != path:
            os.rename(path, gone)
    except OSError:
        return False

    def retry(func, name, _):
        try:
            os.chmod(name, stat.S_IWRITE)
            func(name)
        except OSError:
            pass
    shutil.rmtree(gone, onexc=retry)
    return not os.path.lexists(gone)


class BinInfo(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("size", ctypes.c_longlong), ("count", ctypes.c_longlong)]


def bin_size():
    info = BinInfo()
    info.cb = ctypes.sizeof(info)
    return (info.size, info.count) if winproc.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0 else (0, 0)


def empty_bin():
    # No question, no progress window, no sound: the user already confirmed in PC Watch.
    return winproc.shell32.SHEmptyRecycleBinW(None, None, 1 | 2 | 4) == 0


# ---- what can be cleaned ----------------------------------------------------
def old_temp(folder, age=TEMP_AGE):
    """Things in a temporary folder in which nothing changed for a while."""
    for path in children(folder):
        try:
            if time.time() - max(os.stat(path).st_ctime, measure(path)[1]) > age:
                yield path
        except OSError:
            pass


def windows_leftovers():
    update, temp = os.path.join(WINDIR, "SoftwareDistribution", "Download"), os.path.join(WINDIR, "Temp")
    return sum(measure(p)[0] for p in [*old_temp(update, 10 * DAY), *old_temp(temp)])


def browser_caches(base):
    out = [os.path.join(base, n) for n in ("ShaderCache", "GrShaderCache", "GraphiteDawnCache")]
    for profile in children(base):
        if os.path.basename(profile) == "Default" or os.path.basename(profile).startswith("Profile "):
            out += [os.path.join(profile, n + end) for n in CACHES for end in ("", OLD)]
    return [p for p in out if os.path.isdir(p)]


def android_homes():
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or os.path.join(LOCAL, "Android", "Sdk")
    return os.path.join(HOME, ".android", "avd"), os.path.join(sdk, "system-images")


def phones(folder):
    """Android virtual phones: name, folder, .ini file and the system image each one uses."""
    out = []
    for ini in children(folder):
        avd = ini[:-4] + ".avd"
        if ini.lower().endswith(".ini") and os.path.isdir(avd):
            try:
                config = Path(avd, "config.ini").read_text("utf-8", "replace")
            except OSError:
                config = ""
            m = re.search(r"^image\.sysdir\.1\s*=\s*(.+)$", config, re.M)
            image = m.group(1).strip().replace("/", "\\").strip("\\").lower() if m else ""
            out.append({"name": os.path.basename(avd)[:-4], "avd": avd, "ini": ini, "image": image})
    return out


def in_git(project, name):
    """True when the project's own history contains this folder, so it is not just build output."""
    try:
        done = subprocess.run(["git", "-C", project, "ls-files", "--", name], capture_output=True, timeout=15, creationflags=actions.NO_WINDOW)
        return bool(done.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return False


def projects(root, stop):
    """Code projects with folders that the build tools make again."""
    stack = [(root, 0)]
    while stack:
        if stop.is_set():
            raise InterruptedError
        folder, depth = stack.pop()
        try:
            dirs, names = [], set()
            for e in os.scandir(folder):
                names.add(e.name.lower())
                if e.is_dir(follow_symlinks=False) and not e.is_junction():
                    dirs.append(e)
        except OSError:
            continue
        made = set()
        if "pubspec.yaml" in names:
            made |= {"build", ".dart_tool"}
        if names & {"build.gradle", "build.gradle.kts"}:
            made |= {"build"}
        if "cargo.toml" in names:
            made |= {"target"}
        found = [e.path for e in dirs if e.name.lower() in made or (e.name.endswith(OLD) and e.name[:-len(OLD)].lower() in made)]
        found = [p for p in found if not in_git(folder, os.path.basename(p))]
        if found:
            yield folder, found
        if depth < 9:
            stack += [(e.path, depth + 1) for e in dirs if e.path not in found and e.name.lower() not in SKIP and not e.name.startswith(".")]


class Cleaner:
    def __init__(self, used_paths=lambda: {}, log=lambda *a: None):
        self.used_paths, self.log = used_paths, log   # programs that run, or start, from somewhere: {path: name}
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.busy, self.message, self.finished = "", "", ""
        self.targets, self.result = {}, None

    # ---- looking ----
    def add(self, group, name, what, after, units, tick=False, detail="", size=None, links=False, special="", newest=0, apps=()):
        """units() gives the exact files and folders, worked out again when cleaning."""
        self.message = f"Looking at {name}…"
        found = []
        if size is None:
            size, found = 0, list(units())
            for u in found:
                s, n, a = measure(u, self.stop, links)
                size, newest, apps = size + s, max(newest, n), [*apps, *a]
        if size < (10 * SMALL if group == "Project builds" else SMALL):
            return
        if group == "Project builds" and apps:
            detail += f" Has finished app files such as {apps[0]}. Copy out any you still need."
        tid = hashlib.sha256(f"{group}|{name}".encode("utf-8", "replace")).hexdigest()[:16]
        target = {"id": tid, "group": group, "name": name, "what": what, "after": after, "detail": detail.strip(), "size": size, "tick": tick,
                  "changed": time.strftime("%Y-%m-%d", time.localtime(newest)) if newest else "", "units": units, "special": special}
        with self.lock:
            self.targets[tid] = target | {"why": self.locked(target, found)}

    def locked(self, target, units):
        if target["special"]:
            return ""
        used = self.used_paths()
        for unit in units:
            inside = unit.lower() + "\\"
            for path, name in used.items():
                if path.startswith(inside) and target["group"] == "Programming caches":
                    return f"{name} is running from here, so a build may be in progress. Close your programming tools, then look again."
                if path.startswith(inside):
                    return f"{name} runs from this folder, so cleaning it would remove that app."
        return ""

    def look(self):
        folder = "Everyday cleanup"
        temp = os.path.join(LOCAL, "Temp")
        self.add(folder, "Temporary files", "Files that programs left behind and did not change for 2 days.", "Anything in use is skipped.",
                 lambda: list(old_temp(temp)), tick=True)
        junk = [os.path.join(LOCAL, *p) for p in (("CrashDumps",), ("D3DSCache",), ("NVIDIA", "DXCache"), ("Microsoft", "Windows", "WER"))]
        self.add(folder, "Crash reports and graphics cache", "Records of crashes, and picture data that Windows makes again.", "Games may start slower once.",
                 lambda: [c for j in junk for c in children(j)], tick=True)
        for name, sub in BROWSERS.items():
            base = os.path.join(LOCAL, sub)
            self.add(folder, f"{name} cache", "Copies of web pages and pictures. Passwords, history, bookmarks and sign-ins stay.",
                     f"Close {name} first. Websites load slower once and use some internet.", lambda b=base: browser_caches(b), tick=True)
        size, count = bin_size()
        self.add(folder, "Recycle Bin", f"{count:,} deleted item{'s' if count != 1 else ''} you can still restore now.", "You can no longer restore them.", list, size=size, special="bin")
        self.add(folder, "Windows update leftovers", "Old update downloads and Windows' own temporary files.", "Asks for administrator approval.", list,
                 size=windows_leftovers(), special="windows")

        folder, again = "Programming caches", "Tools download what they need again, which uses internet."
        self.add(folder, "Python packages (uv)", "Downloads kept by uv.", again, lambda: children(os.path.join(LOCAL, "uv", "cache")), links=True)
        self.add(folder, "Python packages (pip)", "Downloads kept by pip.", again, lambda: children(os.path.join(LOCAL, "pip", "Cache")))
        self.add(folder, "Android build cache (Gradle)", "Libraries and build results shared by Android projects.", again + " The next Android build is slow.",
                 lambda: children(os.path.join(HOME, ".gradle", "caches")) + children(os.path.join(HOME, ".gradle", "daemon")))
        self.add(folder, "Flutter packages", "Packages shared by Flutter and Dart projects.", "Run \"flutter pub get\" in each project before the next build. This uses internet.",
                 lambda: [p for n in ("hosted", "hosted-hashes") if os.path.isdir(p := os.path.join(LOCAL, "Pub", "Cache", n))])
        self.add(folder, "JavaScript packages (npm)", "Downloads kept by npm.", again, lambda: [p for p in children(os.path.join(LOCAL, "npm-cache")) if os.path.basename(p).startswith("_")])
        self.add(folder, "Rust packages", "Downloads kept by Cargo.", again,
                 lambda: [c for n in ("cache", "src") for c in children(os.path.join(HOME, ".cargo", "registry", n))])

        avds, images = android_homes()
        have = phones(avds)
        for p in have:
            self.add("Android virtual phones", p["name"], "A pretend phone for testing apps, with everything saved in it.",
                     "The phone and its data are gone. You can create a new one in Android Studio.", lambda p=p: [p["avd"], p["ini"]])
        for path in (i for a in children(images) for b in children(a) for i in children(b) if os.path.isdir(i)):
            short = os.path.relpath(path, images)
            users = [p["name"] for p in have if p["image"].endswith(short.lower())]
            if not users:
                self.add("Android virtual phones", f"Android system {short}", "The Android version that virtual phones start from. No phone on this PC uses it.",
                         "Android Studio downloads it again if you need it.", lambda path=path: [path])

        for model in children(os.path.join(HOME, ".cache", "huggingface", "hub")):
            if os.path.basename(model).startswith("models--"):
                self.add("AI models", os.path.basename(model)[8:].replace("--", " / "), "An AI model downloaded from Hugging Face.",
                         "Apps that use it download it again.", lambda m=model: [m])

        for project, made in projects(HOME, self.stop):
            self.add("Project builds", os.path.relpath(project, HOME), "Build results. Your source code is not touched.",
                     "The next build takes longer.", lambda made=made: [p for p in made if os.path.isdir(p)])

    # ---- background work ----
    def start(self, work, name):
        with self.lock:
            if self.busy:
                return "It is already working. Wait until it finishes."
            self.busy, self.message = name, "Starting…"
            self.stop.clear()

        def body():
            try:
                work()
            except InterruptedError:
                self.message = "Stopped."
            except Exception as e:
                self.message = f"It did not finish: {e}"
            finally:
                self.busy = ""
        threading.Thread(target=body, daemon=True).start()
        return ""

    def scan(self):
        def work():
            with self.lock:
                self.targets, self.finished = {}, ""
            self.look()
            self.finished, self.message = time.strftime("%Y-%m-%d %H:%M"), ""
        return self.start(work, "look")

    def clean(self, ids):
        with self.lock:
            todo = [self.targets[i] for i in dict.fromkeys(ids) if i in self.targets]
        if not todo:
            return "Tick something to clean first."

        def work():
            self.result = None
            done, notes, freed = [], [], 0
            for t in todo:
                if self.stop.is_set():
                    notes.append("You stopped it before the end.")
                    break
                self.message = f"Cleaning {t['name']}…"
                got, note = self.clean_one(t)
                freed += got
                done += [t["name"]] if got else []
                notes += [f"{t['name']}: {note}"] if note else []
            self.message = ""
            self.result = {"freed": freed, "done": done, "notes": notes}
            if done:
                self.log("Your action", f"Cleaned {len(done)} item{'s' if len(done) != 1 else ''} and freed {freed / 2**30:.2f} GB.", ", ".join(done))
        return self.start(work, "clean")

    def clean_one(self, t):
        """Returns bytes freed and a sentence if something was left."""
        units = [] if t["special"] else list(t["units"]())
        why = self.locked(t, units)
        if why:
            return 0, why
        if t["special"]:
            left = 0
            try:
                if t["special"] == "windows":
                    actions.run_script({"op": "cleanup"}, elevate=True)
                    left = windows_leftovers()
                elif not empty_bin():
                    return 0, "Windows did not empty it."
            except (actions.Refused, OSError, subprocess.SubprocessError) as e:
                return 0, str(e)
            with self.lock:
                self.targets.pop(t["id"], None)
            return max(0, t["size"] - left), "Some files were in use, so Windows kept them." if left else ""
        freed, left, links = 0, 0, "uv" in t["name"]
        for unit in units:
            if self.stop.is_set():
                break
            size = measure(unit, links=links)[0]
            if destroy(unit):
                freed += size
            else:
                left += 1
                if t["group"] == "Android virtual phones":
                    break  # keep the .ini file when the phone itself is in use
        with self.lock:
            if left:
                t["size"] = max(0, t["size"] - freed)
                self.targets[t["id"]] = self.targets[t["id"]] | {"size": t["size"]}
            else:
                self.targets.pop(t["id"], None)
        return freed, f"{left} part{'s' if left != 1 else ''} in use, so left alone. Close the program and try again." if left else ""

    def snapshot(self):
        with self.lock:
            return {"busy": self.busy, "message": self.message, "finished": self.finished, "result": self.result,
                    "targets": [{k: v for k, v in t.items() if k not in ("units", "special")} for t in self.targets.values()]}
