"""Boost: closes the background apps the user chose, and opens them again afterwards."""
import os
import subprocess
import threading
import time

import actions
import winproc

RUNNERS = {"python.exe", "pythonw.exe", "py.exe", "node.exe", "java.exe", "javaw.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "bash.exe", "wscript.exe"}


def why_not(item):
    """Why an app cannot be chosen for Boost, or ''. It must be possible to open it again."""
    if item["name"].lower() in ("msedge.exe", "msedgewebview2.exe"):
        return "PC Watch's own window uses it."
    if item["name"].lower() in RUNNERS:
        return "It runs other programs, and Boost could not start those again."
    return actions.blocked_reason("restart", item | {"running": True})


class Boost:
    def __init__(self, load, save, items, log=lambda *a: None):
        self.save, self.items, self.log = save, items, log
        state = load("boost.json", {})
        self.chosen, self.closed, self.at = state.get("chosen", {}), state.get("closed", []), state.get("at", "")
        self.lock = threading.RLock()

    def store(self):
        self.save("boost.json", {"chosen": self.chosen, "closed": self.closed, "at": self.at})

    def snapshot(self):
        apps = []
        for i in self.items().values():
            if i["type"] == "program" and (i["id"] in self.chosen or (i["running"] and not why_not(i))):
                apps.append({"id": i["id"], "chosen": i["id"] in self.chosen})
        return {"on": bool(self.at), "at": self.at, "closed": [c["title"] for c in self.closed], "apps": apps}

    def choose(self, item_id, on):
        with self.lock:
            item = self.items().get(item_id)
            if on:
                if not item or item["type"] != "program":
                    raise actions.Refused("This app is gone. It may have closed.")
                if why_not(item):
                    raise actions.Refused(why_not(item))
                self.chosen[item_id] = {"title": item["title"], "path": item["path"]}
            else:
                self.chosen.pop(item_id, None)
            self.store()
        return ""

    def start(self):
        with self.lock:
            if self.at:
                raise actions.Refused("Boost is already on.")
            if not self.chosen:
                raise actions.Refused("Tick the apps Boost may close first.")
            before, left, items = winproc.memory()["ramUsed"], [], self.items()
            for item_id in self.chosen:
                item = items.get(item_id)
                if not item or not item["running"]:
                    continue
                if item["window"]:
                    left.append(f'{item["title"]} has a window open')
                elif why_not(item):
                    left.append(f'{item["title"]}: {why_not(item)}')
                else:
                    try:
                        actions.perform("end", dict(item))
                        self.closed.append({"title": item["title"], "path": item["path"], "link": item["link"]})
                    except (actions.Refused, OSError, subprocess.SubprocessError) as e:
                        left.append(f'{item["title"]}: {e}')
            note = f' Left alone: {"; ".join(left)}.' if left else ""
            if not self.closed:
                raise actions.Refused("None of your chosen apps is running in the background, so there is nothing to close." + note)
            self.at = time.strftime("%Y-%m-%d %H:%M")
            self.store()
            time.sleep(1)   # let Windows take the memory back before measuring
            freed = max(0, before - winproc.memory()["ramUsed"]) / 2**20
            names = ", ".join(c["title"] for c in self.closed)
            self.log("Your action", f"Boost closed {names}.")
            return f"Boost is on. Closed {names}. RAM in use went down by about {freed:,.0f} MB.{note}"

    def finish(self, reopen):
        with self.lock:
            if not self.at:
                raise actions.Refused("Boost is not on.")
            running = {i["path"].lower() for i in self.items().values() if i.get("running")}
            opened, missing = [], []
            for app in self.closed if reopen else []:
                if app["path"].lower() in running:
                    continue
                if os.path.isfile(app["path"]):
                    actions.launch(app)
                    opened.append(app["title"])
                else:
                    missing.append(app["title"])
            self.closed, self.at = [], ""
            self.store()
            self.log("Your action", "Boost turned off." + (f' Opened {", ".join(opened)}.' if opened else ""))
            return "Boost is off." + (f' Opened again: {", ".join(opened)}.' if opened else "") + (f' No longer on this PC: {", ".join(missing)}.' if missing else "")
