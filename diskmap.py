"""Measures which folders use the space on a disk. It only reads."""
import os
import subprocess
import threading
import time

import actions
import files
import winproc

SMALLEST = 20 * 1024 * 1024   # smaller things are added together as "Smaller items"
ABOUT = {
    "windows": "Windows itself. Do not delete anything in here.", "winsxs": "Windows parts. The real size is smaller than shown, because files are shared.",
    "program files": "Installed programs. Use Uninstall to remove them.", "program files (x86)": "Installed programs. Use Uninstall to remove them.",
    "programdata": "Data shared by installed programs.", "appdata": "Settings, data and caches of your programs. Use Clean up for the safe parts.",
    "users": "Everything that belongs to the people using this PC.", "downloads": "Files you downloaded.", "documents": "Your documents.", "videos": "Your videos.",
    "pictures": "Your pictures.", "music": "Your music.", "desktop": "What is on your desktop.", "onedrive": "Files kept in sync with OneDrive.",
    "node_modules": "JavaScript packages of a project.", "build": "Often build results of a project.", ".git": "The history of a code project. Keep it.",
    ".android": "Android virtual phones. See Clean up.", ".gradle": "Android build cache. See Clean up.", ".ollama": "AI models for Ollama.",
    "temp": "Temporary files. See Clean up.", "$recycle.bin": "The Recycle Bin. See Clean up.", "pagefile.sys": "Extra memory for Windows. Keep it.",
    "hiberfil.sys": "Saves your work when the PC hibernates. Keep it.", "swapfile.sys": "Extra memory for Windows. Keep it.",
}


class DiskMap:
    def __init__(self):
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.running, self.message, self.finished, self.root = False, "", "", ""
        self.nodes, self.seen, self.skipped = {}, 0, 0

    def start(self, root):
        with self.lock:
            if self.running:
                return "It is already measuring."
            if root not in winproc.fixed_drives():
                return "Choose a disk from the list."
            self.running, self.message, self.finished, self.nodes = True, "Starting…", "", {}
            self.root, self.seen, self.skipped = root, 0, 0
            self.stop.clear()
        threading.Thread(target=self.run, args=(root,), daemon=True).start()
        return ""

    def run(self, root):
        nodes = {}
        try:
            self.walk(root, nodes)
            with self.lock:
                self.nodes, self.root = nodes, root
            self.finished = time.strftime("%Y-%m-%d %H:%M")
            self.message = f"Measured {self.seen:,} files. Some files are shared between folders, so the total can be higher than the space really used."
            if self.skipped:
                self.message += f" Windows did not let PC Watch look into {self.skipped:,} folders."
        except InterruptedError:
            self.message = "Stopped."
        except Exception as e:
            self.message = f"It did not finish: {e}"
        finally:
            self.running = False

    def walk(self, folder, nodes):
        if self.stop.is_set():
            raise InterruptedError
        total, count, kids, rest = 0, 0, [], 0
        try:
            entries = list(os.scandir(folder))
        except OSError:
            self.skipped += 1
            entries = []
        for e in entries:
            try:
                if e.is_symlink() or e.is_junction():
                    continue
                is_dir = e.is_dir(follow_symlinks=False)
                if is_dir:
                    size, n = self.walk(e.path, nodes)
                else:
                    st = e.stat(follow_symlinks=False)
                    # Files that are only in the cloud take no space here.
                    size, n = (0 if st.st_file_attributes & files.ONLINE_ONLY else st.st_size), 1
                    self.seen += 1
            except OSError:
                continue
            total, count = total + size, count + n
            if size >= SMALLEST:
                kids.append({"name": e.name, "path": e.path, "size": size, "files": n, "dir": is_dir, "about": self.about(e.name, is_dir)})
            else:
                rest += size
        if total >= SMALLEST:
            nodes[folder.lower()] = {"path": folder, "size": total, "files": count, "rest": rest, "kids": sorted(kids, key=lambda k: -k["size"])}
        self.message = f"Measured {self.seen:,} files…"
        return total, count

    @staticmethod
    def about(name, is_dir):
        return ABOUT.get(name.lower(), "" if is_dir else files.what_is(name))

    def view(self, path):
        with self.lock:
            node = self.nodes.get((path or self.root).lower())
            return {"running": self.running, "message": self.message, "finished": self.finished, "drives": winproc.fixed_drives(), "root": self.root, "node": node}

    def open(self, path):
        with self.lock:
            node = self.nodes.get(os.path.dirname(path).lower()) or self.nodes.get(path.lower())
            known = path.lower() in self.nodes or (node and any(k["path"] == path for k in node["kids"]))
        if not known or not os.path.exists(path):
            raise actions.Refused("That is not there any more. Measure the disk again.")
        subprocess.Popen(f'explorer.exe /select,"{path}"')
        return "Opened the folder."
