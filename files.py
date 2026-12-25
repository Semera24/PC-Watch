"""Finds large files and duplicate files. It only reads; removal is a separate, confirmed step."""
import hashlib
import os
import threading
import time
from pathlib import Path

import actions
import winproc
from knowledge import WINDIR
from paths import is_own

LARGE = 100 * 1024 * 1024
DUPLICATE = 1024 * 1024
SKIP_ALWAYS = {"$recycle.bin", "system volume information", "$windows.~bt", "$windows.~ws", "windows.old"}
# Copies inside these belong to programs and code tools. Removing them would break things.
SKIP_DUPLICATES = {"appdata", "node_modules", "site-packages", "venv", "program files", "program files (x86)", "programdata",
                   "windowsapps", "build", "target", "dist"}
PROGRAM_PARTS = (".dll", ".pyd", ".so", ".sys", ".lib", ".pdb", ".jar")
ONLINE_ONLY = 0x1000 | 0x40000 | 0x400000  # reading these would download them from the cloud


def stamp(path):
    st = os.stat(path)
    return (st.st_size, st.st_mtime_ns)


def digest(path, stop, whole):
    h = hashlib.blake2b(digest_size=20)
    with open(path, "rb") as f:
        if not whole:
            h.update(f.read(65536))
            return h.digest()
        while chunk := f.read(4 * 1024 * 1024):
            if stop.is_set():
                raise InterruptedError
            h.update(chunk)
    return h.digest()


KINDS = {
    "Video": "mp4 mkv avi mov wmv webm m4v", "Picture": "jpg jpeg png gif bmp tif tiff heic psd webp", "Sound": "mp3 wav flac m4a aac ogg",
    "Compressed files": "zip rar 7z gz tar xz tgz bz2", "Installer or program": "exe msi msix appx", "Android app": "apk aab",
    "Disk image": "iso img vhd vhdx vmdk qcow2 wim", "3D model or CNC file": "stl obj blend 3dm step stp crv3d crv 3mf ply fbx glb",
    "Document": "pdf doc docx ppt pptx xls xlsx", "Backup copy of a 3D file": "blend1 blend2", "Database": "db sqlite mdf ldf bak",
    "Program part": "dll lib pdb so jar dill bin"}


def what_is(path):
    low = path.lower()
    if "\\.android\\" in low or "\\android\\sdk\\" in low:
        return "Android phone emulator"
    if "\\.ollama\\" in low:
        return "AI model for Ollama"
    ext = low.rsplit(".", 1)[-1]
    return next((k for k, v in KINDS.items() if ext in v.split()), "Other file")


class Finder:
    def __init__(self):
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.running = False
        self.message = ""
        self.items = {}
        self.large, self.groups = [], []
        self.skipped = 0
        self.finished = ""

    @staticmethod
    def places():
        home = str(Path.home())
        return [{"path": home, "name": f"My files ({home})"}] + [{"path": d, "name": f"Whole disk {d[:2]}"} for d in winproc.fixed_drives()]

    def start(self, root):
        with self.lock:
            if self.running:
                return "A search is already running."
            if root not in [p["path"] for p in self.places()]:
                return "Choose a place from the list."
            self.running, self.message, self.skipped = True, "Starting…", 0
            self.items, self.large, self.groups, self.finished = {}, [], [], ""
            self.stop.clear()
        threading.Thread(target=self.run, args=(root,), daemon=True).start()
        return ""

    def run(self, root):
        try:
            large, sizes = self.walk(root)
            with self.lock:
                self.large = [self.add(p, s) for s, p in sorted(large, reverse=True)[:300]]
            self.find_duplicates(sizes)
            self.message = "Finished."
        except InterruptedError:
            self.message = "Stopped. The lists may be incomplete."
        except Exception as e:
            self.message = f"The search failed: {e}"
        finally:
            self.finished = time.strftime("%Y-%m-%d %H:%M")
            self.running = False

    def walk(self, root):
        large, sizes, seen, stack = [], {}, 0, [(root, True)]
        while stack:
            if self.stop.is_set():
                raise InterruptedError
            folder, dup_ok = stack.pop()
            try:
                with os.scandir(folder) as it:
                    entries = list(it)
            except OSError:
                self.skipped += 1
                continue
            # Code projects (.git) and folders that hold a program (.dll and so on) need their own copies.
            dup_ok = dup_ok and not any(e.name.lower() in (".git", "_internal") or e.name.lower().endswith(PROGRAM_PARTS) for e in entries)
            for e in entries:
                try:
                    low = e.name.lower()
                    if e.is_symlink() or e.is_junction():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if low not in SKIP_ALWAYS and e.path.lower() != WINDIR:
                            stack.append((e.path, dup_ok and low not in SKIP_DUPLICATES and not low.startswith(".")))
                        continue
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    self.skipped += 1
                    continue
                seen += 1
                if st.st_file_attributes & ONLINE_ONLY:
                    continue
                if st.st_size >= LARGE:
                    large.append((st.st_size, e.path))
                if dup_ok and st.st_size >= DUPLICATE:
                    sizes.setdefault(st.st_size, []).append(e.path)
            self.message = f"Looked at {seen:,} files…"
        return large, sizes

    def find_duplicates(self, sizes):
        todo = sorted(((s, p) for s, p in sizes.items() if len(p) > 1), reverse=True)
        for n, (size, paths) in enumerate(todo, 1):
            self.message = f"Comparing files that have the same size: {n:,} of {len(todo):,}…"
            for same_start in self.split(paths, whole=False):
                for same in self.split(same_start, whole=True):
                    with self.lock:
                        gid = hashlib.sha256(same[0].encode("utf-8", "replace")).hexdigest()[:16]
                        self.groups.append({"id": gid, "size": size, "files": [self.add(p, size, gid) for p in same]})
        with self.lock:
            self.groups.sort(key=lambda g: g["size"] * (len(g["files"]) - 1), reverse=True)

    def split(self, paths, whole):
        """Group paths by content. Two names for one file on disk (hard links) count once."""
        by, ids = {}, set()
        for p in paths:
            if self.stop.is_set():
                raise InterruptedError
            try:
                st = os.stat(p)
                if (st.st_dev, st.st_ino) in ids:
                    continue
                ids.add((st.st_dev, st.st_ino))
                by.setdefault(digest(p, self.stop, whole), []).append(p)
            except InterruptedError:
                raise
            except OSError:
                self.skipped += 1
        return [g for g in by.values() if len(g) > 1]

    def add(self, path, size, group=""):
        fid = hashlib.sha256(path.lower().encode("utf-8", "replace")).hexdigest()[:20]
        try:
            mark = stamp(path)
        except OSError:
            mark = None
        item = self.items.setdefault(fid, {"id": fid, "name": os.path.basename(path), "path": path, "size": size, "what": what_is(path), "stamp": mark, "group": "",
                                           "changed": time.strftime("%Y-%m-%d", time.localtime(mark[1] / 1e9)) if mark else ""})
        item["group"] = group or item["group"]
        return fid

    def snapshot(self):
        with self.lock:
            return {"running": self.running, "message": self.message, "finished": self.finished, "skipped": self.skipped, "places": self.places(),
                    "items": {k: {a: b for a, b in v.items() if a != "stamp"} | {"why": self.locked_reason(v["path"])} for k, v in self.items.items()},
                    "large": list(self.large), "groups": [dict(g) for g in self.groups[:300]], "groupCount": len(self.groups)}

    @staticmethod
    def locked_reason(path):
        low = path.lower()
        if actions.installed(path) or "\\windowsapps\\" in low:
            return "Belongs to an installed program. Uninstall the program instead."
        if "\\appdata\\" in low or "\\programdata\\" in low:
            return "Belongs to a program's own data. Clean it from inside that program."
        if "\\.android\\avd\\" in low:
            return "Part of an Android virtual phone. Use Clean up to delete that phone."
        if "\\.ollama\\" in low:
            return "An AI model. Remove it with Ollama instead (ollama rm)."
        if any(part.startswith(".") for part in low.split("\\")[1:-1]):
            return "Belongs to a program's hidden settings folder. Clean it from that program."
        if low.count("\\") == 1 and low.endswith(".sys"):
            return "Windows needs this file."
        if is_own(path):
            return "Belongs to PC Watch."
        return ""

    def unchanged(self, item):
        try:
            return item["stamp"] is not None and stamp(item["path"]) == item["stamp"]
        except OSError:
            return False

    def remove(self, fid):
        """Move one file to the Recycle Bin."""
        with self.lock:
            item = self.items.get(fid)
            if not item:
                raise actions.Refused("This file is not in the list any more. Search again.")
            reason = self.locked_reason(item["path"])
            if not reason and not self.unchanged(item):
                reason = "The file changed or moved after the search. Search again."
            reason = reason or winproc.bin_problem(item["path"])
            if reason:
                raise actions.Refused(reason)
            winproc.recycle(item["path"])
            del self.items[fid]
            self.large = [i for i in self.large if i != fid]
            for g in self.groups:
                g["files"] = [i for i in g["files"] if i != fid]
            self.groups = [g for g in self.groups if len(g["files"]) > 1]
            return item

    def keep_only(self, fid):
        """Keep this copy and move the other identical copies to the Recycle Bin."""
        with self.lock:
            keep = self.items.get(fid)
            group = next((g for g in self.groups if fid in g["files"]), None)
            if not keep or not group:
                raise actions.Refused("These copies are not in the list any more. Search again.")
            if not self.unchanged(keep):
                raise actions.Refused("The copy you want to keep changed or moved after the search. Search again.")
            done, failed = [], []
            for other in [i for i in group["files"] if i != fid]:
                name = self.items[other]["path"]
                try:
                    done.append(self.remove(other))
                except (actions.Refused, OSError) as e:
                    failed.append(f"{name}: {e}")
            return keep, done, failed
