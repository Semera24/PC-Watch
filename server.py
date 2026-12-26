"""PC Watch: a local security monitor for Windows.

Uses only the Python standard library. It listens on 127.0.0.1 only and sends
nothing to the internet. It changes something only when the user picks an
action in the window (see actions.py).
"""
import ctypes
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
import winreg
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import actions
import boost
import cleaner
import desktop
import diskmap
import files
import health
import knowledge
import uninstaller
import winproc
from paths import DATA, EXE, HERE, is_own

PORT = 8765
FAST_EVERY = 10    # seconds between process/network checks
IDLE_CLOSE = 120   # seconds without a window before an "only when I need it" app is closed
SLOW_EVERY = 300   # seconds between startup/security-setting checks
TOKEN = secrets.token_urlsafe(24)
WINDIR = os.environ.get("SystemRoot", r"C:\Windows").lower()
STORE_DIR = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "WindowsApps").lower() + "\\"

RISKY_DIRS = ("\\temp\\", "\\downloads\\", "\\users\\public\\", "\\$recycle.bin\\", "\\perflogs\\")
SYSTEM_NAMES = {"svchost.exe", "lsass.exe", "csrss.exe", "winlogon.exe", "services.exe", "smss.exe",
                "wininit.exe", "spoolsv.exe", "taskhostw.exe", "dwm.exe", "conhost.exe", "explorer.exe",
                "runtimebroker.exe", "sihost.exe"}
REMOTE_TOOLS = ("anydesk", "teamviewer", "rustdesk", "ultraviewer", "screenconnect", "ammyy", "tvnserver",
                "winvnc", "vncserver", "supremo", "remoteutilities", "rutserv", "atera", "splashtop", "logmein",
                "remoting_host", "dwagent", "meshagent")
OFFICE = {"winword.exe", "excel.exe", "powerpnt.exe", "outlook.exe"}
SHELLS = {"powershell.exe", "pwsh.exe", "cmd.exe", "wscript.exe", "cscript.exe", "mshta.exe"}
ENCODED = re.compile(r"\s-e(c|nc|nco|ncod\w*)?\s+[A-Za-z0-9+/=]{40,}", re.I)
DOWNLOAD = re.compile(r"downloadstring|downloadfile|frombase64string|\biex\b|invoke-expression", re.I)
ACTIONS = ("run", "end", "pause", "resume", "restart", "needed_on", "needed_off", "open", "scan", "block", "unblock", "startup_off", "startup_on", "recycle", "uninstall")
BAD_SIG = {"HashMismatch", "NotTrusted"}


class Worker:
    """A hidden PowerShell process that answers one JSON request at a time."""

    def __init__(self):
        self.proc = None
        self.lock = threading.Lock()

    def ask(self, timeout=180, **req):
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self.proc = subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                     "-File", str(HERE / "collector.ps1")],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
            timer = threading.Timer(timeout, self.proc.kill)
            timer.daemon = True
            timer.start()
            try:
                self.proc.stdin.write(json.dumps(req) + "\n")
                self.proc.stdin.flush()
                line = self.proc.stdout.readline()
            finally:
                timer.cancel()
            if not line:
                raise RuntimeError("the Windows data collector stopped or timed out")
            return json.loads(line)


def clean(text):
    """Drop descriptions such as "$(@%SystemRoot%...)": they are references, not text."""
    return "" if text.startswith(("$(", "@")) else text[:300]


def make_id(*parts):
    return hashlib.sha256("|".join(str(p or "") for p in parts).lower().encode()).hexdigest()[:20]


def load(name, default):
    try:
        return json.loads((DATA / name).read_text("utf-8"))
    except (OSError, ValueError):
        return default


def save(name, value):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = DATA / (name + ".tmp")
    tmp.write_text(json.dumps(value, indent=1), "utf-8")
    os.replace(tmp, DATA / name)


def exe_from_command(cmd):
    """Best-effort program path from a startup command line."""
    cmd = os.path.expandvars(cmd or "").strip()
    cmd = re.sub(r"^\\\?\?\\", "", cmd)
    cmd = re.sub(r"^\\systemroot", lambda _: WINDIR, cmd, flags=re.I)
    if cmd.startswith('"'):
        path = cmd[1:].split('"', 1)[0]
    else:
        m = re.match(r"(.+?\.(exe|com|bat|cmd|vbs|js|ps1|sys))(\s|$)", cmd, re.I)
        path = m.group(1) if m else cmd.split(" ", 1)[0]
    path = path.strip()
    if path and "\\" not in path:
        for name in (path, path + ".exe"):
            candidate = os.path.join(WINDIR, "System32", name)
            if os.path.isfile(candidate):
                return candidate
    return path


def is_public(ip):
    try:
        return ipaddress.ip_address(ip.split("%")[0]).is_global
    except ValueError:
        return False


def is_loopback(ip):
    try:
        return ipaddress.ip_address(ip.split("%")[0]).is_loopback
    except ValueError:
        return False


def file_stamp(path):
    try:
        st = os.stat(path)
        return f"{st.st_mtime_ns}:{st.st_size}"
    except OSError:
        return ""


class Monitor:
    def __init__(self):
        self.lock = threading.RLock()
        self.fast_worker, self.slow_worker = Worker(), Worker()
        self.fast, self.slow = {}, {}
        self.fast_at = self.slow_at = 0
        self.sigs = {}
        self.dns = {}
        self.failures = {}
        self.findings = []
        self.notified = set()
        self.trusted = load("trusted.json", {})
        self.notes = load("notes.json", {})
        self.old_modes = load("service_modes.json", {})
        self.items, self.blocked = {}, set()
        self.rules = load("rules.json", {})
        self.limits, self.over, self.warned = load("limits.json", {}), {}, set()
        self.heat = []
        self.desktop, self.goto, self.quick = None, {"tab": "", "at": 0}, (None, None)
        self.paused = load("paused.json", [])
        self.idle_since, self.cpu_last = {}, {}
        self.finder = files.Finder()
        self.cleaner = cleaner.Cleaner(self.used_paths, self.log)
        self.diskmap = diskmap.DiskMap()
        self.uninstaller = uninstaller.Uninstaller(load, save, self.used_paths, self.log)
        self.boost = boost.Boost(load, save, self.fresh_items, self.log)
        self.baseline = load("baseline.json", {})
        self.events = self.read_events()
        self.wake_slow = threading.Event()

    # ---- activity log -------------------------------------------------
    @staticmethod
    def read_events():
        out = []
        try:
            with open(DATA / "events.jsonl", encoding="utf-8") as f:
                for line in f:
                    try:
                        out.append({"id": secrets.token_hex(6)} | json.loads(line))
                    except ValueError:
                        pass
        except OSError:
            pass
        return out[-1000:]

    def log(self, kind, text, detail=""):
        event = {"id": secrets.token_hex(6), "time": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "text": text, "detail": detail}
        self.events = (self.events + [event])[-1000:]
        DATA.mkdir(exist_ok=True)
        with open(DATA / "events.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(event) + "\n")

    def delete_events(self, event_id=None):
        """Delete one entry, or all of them."""
        with self.lock:
            self.events = [e for e in self.events if event_id and e["id"] != event_id]
            DATA.mkdir(exist_ok=True)
            tmp = DATA / "events.tmp"
            tmp.write_text("".join(json.dumps(e) + "\n" for e in self.events), "utf-8")
            os.replace(tmp, DATA / "events.jsonl")

    def compare(self, group, items):
        """Log anything not seen before. The first run only records what is normal."""
        first = group not in self.baseline
        known = set(self.baseline.get(group, []))
        new = {k: v for k, v in items.items() if k not in known}
        if not new and not first:
            return
        if not first:
            for text, detail in new.values():
                self.log(group, text, detail)
        self.baseline[group] = sorted(known | set(new))
        save("baseline.json", self.baseline)

    # ---- signatures ---------------------------------------------------
    def check_signatures(self, worker, paths):
        todo = []
        for path in {p for p in paths if p}:
            stamp = file_stamp(path)
            if stamp and self.sigs.get(path.lower(), {}).get("stamp") != stamp:
                todo.append((path, stamp))
        for i in range(0, len(todo), 25):
            chunk = todo[i:i + 25]
            res = worker.ask(op="sig", paths=[p for p, _ in chunk])
            stamps = dict(chunk)
            for s in res.get("sigs", []):
                self.sigs[s["path"].lower()] = {"stamp": stamps.get(s["path"], ""), "status": s["status"],
                                                "publisher": s["publisher"], "desc": s["desc"], "product": s["product"]}

    def sig(self, path):
        low = (path or "").lower()
        s = self.sigs.get(low, {"status": "Unknown", "publisher": ""})
        # Store apps are signed as a package, not per file, and Windows write-protects this folder.
        if s["status"] == "NotSigned" and low.startswith(STORE_DIR):
            return s | {"status": "Valid", "publisher": "Microsoft Store app"}
        return s

    # ---- collection loops ---------------------------------------------
    def fast_loop(self):
        while True:
            try:
                data = self.fast_worker.ask(op="fast")
                windows, at = winproc.pids_with_window(), time.time()
                for p in data["procs"]:
                    p["window"] = p["pid"] in windows
                self.measure_cpu(data["procs"], at)
                self.check_signatures(self.fast_worker, [p["path"] for p in data["procs"]])
                with self.lock:
                    self.fast, self.fast_at = data, time.time()
                    self.heat = (self.heat + [data.get("heat")])[-6:]   # about one minute
                    for d in data["dns"]:
                        self.dns[d["ip"]] = d["name"]
                    self.failures.pop("fast", None)
                    self.link()
                    self.watch_fast()
                self.evaluate()
                self.close_idle()
                self.check_limits()
                if self.desktop and self.desktop.mini.visible:
                    self.snapshot()   # keeps its temperature and score fresh
            except Exception as e:  # keep monitoring, and show the failure in the window
                self.failures["fast"] = f"Program and network check failed: {e}"
            time.sleep(FAST_EVERY)

    def slow_loop(self):
        while True:
            self.wake_slow.clear()
            try:
                data = self.slow_worker.ask(op="slow")
                for s in data["startup"]:
                    s["path"] = exe_from_command(s["cmd"])
                self.check_signatures(self.slow_worker, [s["path"] for s in data["startup"] + data["apps"]])
                with self.lock:
                    self.slow, self.slow_at = data, time.time()
                    self.failures.pop("slow", None)
                    self.compare("Auto-start added", {
                        f'{s["kind"]}|{s["where"] if s["kind"] != "Service" else ""}|{s["name"]}|{s["path"]}'.lower():
                        (f'{s["kind"]}: {s["name"]}', s["path"]) for s in data["startup"] if s["enabled"]})
                self.evaluate()
            except Exception as e:
                self.failures["slow"] = f"Startup and settings check failed: {e}"
            self.wake_slow.wait(SLOW_EVERY)

    def measure_cpu(self, procs, at):
        now = {}
        for p in procs:
            key = (p["pid"], p["started"])
            now[key] = (p["cpu"] or 0, at)
            used, before = self.cpu_last.get(key, (None, 0))
            # cpu is in 100-nanosecond units over all processor cores
            p["percent"] = 0 if used is None else max(0, (now[key][0] - used) / 1e7 / max(at - before, 1) / (os.cpu_count() or 1) * 100)
        self.cpu_last = now

    def close_idle(self):
        """Close "only when I need it" apps that have had no window and no transfer for a while."""
        if not self.rules:
            return
        self.snapshot()
        with self.lock:
            busy = {(c["path"] or "").lower() for c in self.fast["conns"] if c["state"] != "Listen" and not is_loopback(c["raddr"])}
            due = []
            for item_id in self.rules:
                item = self.items.get(item_id)
                if not item or not item["running"] or item["window"] or item["paused"] or item["path"].lower() in busy:
                    self.idle_since.pop(item_id, None)
                elif time.time() - self.idle_since.setdefault(item_id, time.time()) >= IDLE_CLOSE:
                    due.append(dict(item))
        for item in due:
            self.idle_since.pop(item["id"], None)
            try:
                actions.perform("end", item)
                with self.lock:
                    self.log("Closed for you", f'{item["title"]} had no window open, so PC Watch closed it.', item["path"])
            except (actions.Refused, OSError, subprocess.SubprocessError) as e:
                self.failures["idle"] = f'Could not close {item["title"]}: {e}'

    def check_limits(self):
        """Warn about, or close, apps that use more RAM than the user allows. Two checks in a row must agree."""
        if not self.limits:
            return
        self.snapshot()
        due = []
        with self.lock:
            for item_id, limit in self.limits.items():
                item = self.items.get(item_id)
                if not item or not item.get("running") or item["ram"] <= limit["gb"] * 2**30:
                    self.over.pop(item_id, None)
                    self.warned.discard(item_id)
                    continue
                self.over[item_id] = self.over.get(item_id, 0) + 1
                if self.over[item_id] >= 2 and item_id not in self.warned:
                    self.warned.add(item_id)
                    due.append((dict(item), limit))
        for item, limit in due:
            text = f'{item["title"]} used {item["ram"] / 2**30:.1f} GB of RAM. Your limit is {limit["gb"]:g} GB.'
            if limit["close"]:
                try:
                    actions.perform("end", item)
                    text += " PC Watch closed it."
                except (actions.Refused, OSError, subprocess.SubprocessError) as e:
                    text += f" PC Watch could not close it: {e}"
            with self.lock:
                self.log("RAM limit", text, item["path"])
            self.alert(text)

    def set_limit(self, item_id, gb, close):
        """Set, change or (with 0) remove a RAM limit."""
        if not gb:
            with self.lock:
                self.limits.pop(item_id, None)
                self.over.pop(item_id, None)
                save("limits.json", self.limits)
            return "Limit removed."
        item = self.fresh_items().get(item_id)
        if not item or item["type"] != "program":
            raise actions.Refused("This app is gone. It may have closed.")
        reason = actions.blocked_reason("end", item | {"running": True})
        if reason:
            raise actions.Refused(reason)
        if not 0.1 <= gb <= 1024:
            raise actions.Refused("Choose a limit of at least 0.1 GB.")
        with self.lock:
            self.limits[item_id] = {"path": item["path"], "name": item["title"], "gb": round(gb, 1), "close": close}
            self.over.pop(item_id, None)
            self.warned.discard(item_id)
            save("limits.json", self.limits)
        return f'PC Watch will {"close" if close else "warn you about"} {item["title"]} when it uses more than {round(gb, 1):g} GB of RAM.'

    def quick_info(self):
        """Temperature and health score for the small window."""
        return self.quick

    def quick_boost(self):
        """Boost from the tray icon or the small window: (sentence, worked)."""
        try:
            return (self.boost.finish(True) if self.boost.at else self.boost.start()), True
        except actions.Refused as e:
            return str(e), False

    def hardware(self, graphics=False):
        boot = self.slow.get("boot", "")
        try:
            days = (time.time() - time.mktime(time.strptime(boot, "%Y-%m-%d %H:%M"))) / 86400
        except ValueError:
            days = 0
        return {"temperatures": (health.graphics() if graphics else []) + health.temperatures(self.fast.get("heat"), self.heat), "battery": health.battery(winproc.power(), self.slow.get("battery") or {}),
                "disks": self.slow.get("drives", []), "days": days, "boot": boot}

    def link(self):
        procs = {p["pid"]: p for p in self.fast["procs"]}
        for p in procs.values():
            p["net"] = p["listen"] = 0
            parent = procs.get(p["ppid"])
            # Windows reuses process ids, so a "parent" that started later is not the parent.
            if parent and (parent["started"] or "") > (p["started"] or ""):
                parent = None
            p["parent"] = parent["name"] if parent else ""
        for c in self.fast["conns"]:
            p = procs.get(c["pid"], {})
            c["name"], c["path"] = p.get("name") or f'PID {c["pid"]}', p.get("path")
            c["public"] = c["state"] != "Listen" and is_public(c["raddr"])
            c["exposed"] = c["state"] == "Listen" and not is_loopback(c["laddr"])
            c["host"] = self.dns.get(c["raddr"], "")
            if p and c["public"]:
                p["net"] += 1
            if p and c["exposed"]:
                p["listen"] += 1

    def watch_fast(self):
        procs, conns = self.fast["procs"], self.fast["conns"]
        self.compare("New program", {p["path"].lower(): (p["name"], p["path"]) for p in procs if p["path"]})
        self.compare("First internet use", {
            (c["path"] or c["name"]).lower(): (f'{c["name"]} connected to {c["host"] or c["raddr"]}', c["path"] or "")
            for c in conns if c["public"]})
        self.compare("New open port", {
            f'{c["name"]}:{c["lport"]}'.lower(): (f'{c["name"]} is accepting connections on port {c["lport"]}', c["path"] or "")
            for c in conns if c["exposed"] and c["lport"] < 49152})

    # ---- rules --------------------------------------------------------
    def evaluate(self):
        with self.lock:
            found = {}

            def add(level, title, why, subject, path=""):
                # The file stamp is part of the key: a replaced file loses its trust.
                key = "|".join((title, subject, path or "", file_stamp(path) if path else "")).lower()
                found.setdefault(key, {"key": key, "level": level, "title": title, "why": why,
                                       "subject": subject, "path": path or ""})

            for p in self.fast.get("procs", []):
                if is_own(p["path"]):
                    continue
                name, path, cmd = (p["name"] or "").lower(), p["path"] or "", p["cmd"] or ""
                low, status = path.lower(), self.sig(path)["status"]
                risky = any(d in low for d in RISKY_DIRS)
                if name in SYSTEM_NAMES and path and not low.startswith(WINDIR + "\\"):
                    add("high", "Program using a Windows system name",
                        "It has the name of a Windows component but runs from a different folder. Malware often hides this way.",
                        p["name"], path)
                if path and status in BAD_SIG:
                    add("high", "Program with a broken signature",
                        "The file was changed after it was signed, or its signer is not trusted.", p["name"], path)
                if path and status == "NotSigned":
                    if risky:
                        add("high", "Unsigned program running from a temporary or download folder",
                            "Nobody has signed this file and it runs from a place malware commonly uses.", p["name"], path)
                    elif p.get("net"):
                        add("check", "Unsigned program using the internet",
                            "Common for small or developer tools. Make sure you recognise it.", p["name"], path)
                    elif p.get("listen"):
                        add("check", "Unsigned program accepting connections",
                            "Other devices may be able to reach it if the firewall allows it.", p["name"], path)
                if name in ("powershell.exe", "pwsh.exe") and (ENCODED.search(cmd) or DOWNLOAD.search(cmd)):
                    add("check", "PowerShell running a hidden or downloaded command",
                        f"Developer tools do this too, and so does malware. Started by {p['parent'] or 'an unknown program'}.",
                        f"{p['name']} from {p['parent'] or 'unknown'}", path)
                if name in SHELLS and p["parent"].lower() in OFFICE:
                    add("high", "Office document started a script",
                        "Documents rarely need this. It is a common way for malware to get in.",
                        f"{p['parent']} started {p['name']}", path)
                if any(t in low.rsplit("\\", 1)[-1] or t in name for t in REMOTE_TOOLS):
                    add("check", "Remote-control software is running",
                        "Someone could see or control this PC through it. Remove it if you did not install it.", p["name"], path)

            for s in self.slow.get("startup", []):
                if not s["enabled"] or is_own(s["path"]):
                    continue
                status, low = self.sig(s["path"])["status"], s["path"].lower()
                subject = f'{s["kind"]}: {s["name"]}'
                if status in BAD_SIG:
                    add("high", "Auto-start item with a broken signature",
                        "It starts by itself and its file was changed or is not trusted.", subject, s["path"])
                elif any(d in low for d in RISKY_DIRS):
                    add("high" if status == "NotSigned" else "check", "Auto-start item in a temporary or download folder",
                        "Normal software does not start itself from here.", subject, s["path"])
                elif ENCODED.search(s["cmd"]) or DOWNLOAD.search(s["cmd"]):
                    add("high", "Auto-start item runs a hidden or downloaded command",
                        "This is a common way for malware to survive a restart.", subject, s["path"])
                elif status == "NotSigned":
                    add("check", "Unsigned auto-start item",
                        "It starts by itself. Make sure you recognise it.", subject, s["path"])

            sec = self.slow.get("security", {})
            d = sec.get("defender")
            third_party = [a for a in sec.get("av") or [] if "defender" not in a.lower()]
            if d and not d["realtime"] and not third_party:
                add("high", "Real-time virus protection is off", "Turn it on in Windows Security.", "Microsoft Defender")
            if d and d["realtime"] and d["sigAge"] > 3:
                add("check", "Virus definitions are old", f"Last updated {d['sigAge']} days ago. Run Windows Update.", "Microsoft Defender")
            for f in sec.get("firewall") or []:
                if not f["on"]:
                    add("high", "Firewall is off", "Turn it on in Windows Security.", f'{f["name"]} network')
            past = {}
            for t in sec.get("threats") or []:
                for left in re.findall(r"file:_([^;]+)", t["what"]):
                    if os.path.isfile(left.strip()):
                        add("high", "File flagged by Defender is still on this PC",
                            "Do not open it. Delete it, then run a full scan in Windows Security.",
                            t["name"] or "Unknown threat", left.strip())
                if t["ok"]:
                    past.setdefault(t["name"] or "Unknown threat", t)  # newest first
                else:
                    add("high", "Defender found a threat it may not have removed",
                        f'Open Protection history in Windows Security. Found {t["time"]}.', t["name"] or t["what"][:120])
            for name, t in past.items():
                add("check", "Defender blocked a threat here before",
                    f'Last seen {t["time"]}. Defender reports it dealt with it. Delete the download it came from, and run a full scan if you opened it.',
                    name, re.sub(r"^\w+:_", "", t["what"].split(";")[0]))
            if sec.get("rdp"):
                add("check", "Remote Desktop is on", "Turn it off in Settings if you do not use it.", "Windows")
            if sec.get("proxy") or sec.get("pac"):
                add("check", "Web traffic goes through a proxy", "Whoever runs the proxy can watch or redirect browsing. Some VPN and developer tools set one.",
                    sec.get("proxy") or sec.get("pac"))
            for h in sec.get("hosts") or []:
                add("check", "Website address overridden in the hosts file",
                    "Developer tools such as Docker add these, and malware can too.", h)

            memory = winproc.memory()
            usage = {}
            for p in self.fast.get("procs", []):
                key = p["path"] or p["name"]
                usage[key] = usage.get(key, 0) + (p.get("commit") or 0)
            for key, size in usage.items():
                if size > max(8 * 2**30, memory["ram"] * 0.3):
                    add("high", "App using a very large amount of memory",
                        "It may have a fault. If it keeps growing, the PC can freeze or show errors. Save your work in it, then stop or restart it.",
                        os.path.basename(key), key if "\\" in key else "")
            if memory["commitUsed"] > memory["commit"] * 0.92:
                add("high", "This PC is almost out of memory", "Close apps you do not need. The Apps and memory tab shows the largest first.", "Memory")
            # Warn again if a memory problem goes away and comes back.
            self.notified = {k for k in self.notified if k in found or "memory" not in k}

            self.findings = sorted(found.values(), key=lambda f: (f["level"] != "high", f["title"], f["subject"]))
            fresh = [f for f in self.findings
                     if f["level"] == "high" and f["key"] not in self.trusted and f["key"] not in self.notified]
            for f in fresh:
                self.notified.add(f["key"])
                self.log("Warning", f'{f["title"]}: {f["subject"]}', f["path"])
        if fresh:
            more = f" (and {len(fresh) - 1} more)" if len(fresh) > 1 else ""
            threading.Thread(target=self.alert, args=(f'{fresh[0]["title"]}: {fresh[0]["subject"]}{more}',), daemon=True).start()

    def alert(self, text):
        try:
            if self.desktop:
                self.desktop.tray.say(text)
            else:
                self.slow_worker.ask(op="notify", text=text[:250])
        except Exception as e:
            self.failures["alert"] = f"Could not show a Windows notification: {e}"

    def set_trust(self, key, trusted):
        with self.lock:
            if trusted and any(f["key"] == key for f in self.findings):
                self.trusted[key] = time.strftime("%Y-%m-%d %H:%M:%S")
            elif not trusted:
                self.trusted.pop(key, None)
            save("trusted.json", self.trusted)

    # ---- what the window sees -----------------------------------------
    def describe(self, item, info=""):
        """Add who made it, what it is for, the user's note, and which actions are possible."""
        sig = self.sig(item["path"])
        item |= {"status": sig["status"], "publisher": sig["publisher"],
                 "purpose": knowledge.purpose(item["name"], item["path"], sig, info),
                 "category": knowledge.category(item["name"], item["path"], sig),
                 "note": self.notes.get(item["id"], {}).get("text", ""),
                 "blocked": item["path"].lower() in self.blocked}
        item["can"] = {a: actions.blocked_reason(a, item) for a in ACTIONS}
        return item

    def snapshot(self):
        with self.lock:
            self.blocked = {b.lower() for b in self.slow.get("blocked", [])}
            programs = {}
            for p in self.fast.get("procs", []):
                k = (p["path"] or p["name"] or "").lower()
                g = programs.setdefault(k, {"id": make_id("file", k), "type": "program", "name": p["name"], "path": p["path"] or "",
                                            "count": 0, "net": 0, "listen": 0, "ram": 0, "commit": 0, "cpu": 0, "window": False, "started": p["started"], "parent": p["parent"],
                                            "running": True, "self": False, "targets": []})
                g["count"] += 1
                g["net"] += p["net"]
                g["listen"] += p["listen"]
                g["self"] = g["self"] or p["pid"] == os.getpid() or is_own(p["path"])
                g["ram"] += p.get("ram") or 0
                g["commit"] += p.get("commit") or 0
                g["cpu"] += p.get("percent") or 0
                g["window"] = g["window"] or p.get("window", False)
                g["targets"].append({"pid": p["pid"], "started": p["started"]})
            # Windows hides the path of protected programs, but the service list still says what they are for.
            services = {}
            for s in self.slow.get("startup", []):
                exe = os.path.basename(s["path"]).lower()
                if s["kind"] == "Service" and exe != "svchost.exe":
                    services.setdefault(exe, f'{s["name"]}. {clean(s["info"])}'.strip())
            shortcuts = {}
            for s in self.slow.get("apps", []):
                k = s["path"].lower()
                # Skip Windows tools and shortcuts that only pass options to a shared program.
                if knowledge.in_windows(k) or "unins" in k or (s["args"] and k not in programs):
                    continue
                if k not in shortcuts or (shortcuts[k]["args"] and not s["args"]):
                    shortcuts[k] = s
            alive = {(p["pid"], p["started"]) for p in self.fast.get("procs", [])}
            self.paused = [t for t in self.paused if not self.fast_at or (t["pid"], t["started"]) in alive]
            known = {r["path"].lower(): r["path"] for r in [*self.rules.values(), *self.limits.values()]} | {k: s["path"] for k, s in shortcuts.items()}
            for k, path in known.items():
                if k not in programs and os.path.isfile(path):
                    programs[k] = {"id": make_id("file", k), "type": "program", "name": os.path.basename(path), "path": path, "count": 0, "net": 0,
                                   "listen": 0, "ram": 0, "commit": 0, "cpu": 0, "window": False, "started": "", "parent": "", "running": False,
                                   "self": False, "targets": []}
            for k, g in programs.items():
                s = shortcuts.get(k)
                mine = {(t["pid"], t["started"]) for t in g["targets"]}
                g["title"] = s["title"] if s and not s["args"] else g["name"]
                g["link"] = s["link"] if s and not s["args"] else ""
                g["paused"] = [t for t in self.paused if (t["pid"], t["started"]) in mine]
                g["needed"] = g["id"] in self.rules
                g["limit"] = self.limits.get(g["id"])
                g["limitBlocked"] = actions.blocked_reason("end", g | {"running": True})
                g["launchable"] = bool(g["link"] or g["needed"] or g["window"] or g["parent"].lower() == "explorer.exe")
                g["risky"] = self.sig(g["path"])["status"] in BAD_SIG or (
                    self.sig(g["path"])["status"] != "Valid" and any(d in k for d in RISKY_DIRS))
                g["state"] = ("Paused" if g["paused"] else "Window open" if g["window"] else "In background") if g["running"] else "Not running"
                self.describe(g, "" if g["path"] else services.get(g["name"].lower(), ""))
            startup = []
            for s in self.slow.get("startup", []):
                sig = self.sig(s["path"])
                # Hide the hundreds of items that are part of Windows itself.
                # Keep other tasks even if they use a Windows tool, because malware can hide that way.
                builtin = s["kind"] == "Service" or s["where"].lower().startswith("\\microsoft\\")
                if (builtin and sig["status"] == "Valid" and sig["publisher"].startswith("Microsoft Windows")
                        and os.path.basename(s["path"]).lower() not in SHELLS):
                    continue
                place = "" if s["kind"] == "Service" else s["where"]
                item = {k: s[k] for k in ("kind", "name", "key", "path", "where", "enabled", "mode")}
                item |= {"id": make_id(s["kind"], place, s["key"], s["path"]), "type": "startup", "running": self.is_running(programs, s["path"])}
                startup.append(self.describe(item, clean(s["info"])))
            conns = []
            for c in self.fast.get("conns", []):
                owner = programs.get((c["path"] or c["name"]).lower())
                row = {k: c[k] for k in ("name", "path", "state", "laddr", "lport", "raddr", "rport", "host", "public", "exposed")}
                row["use"] = knowledge.port_purpose(c["lport"] if c["state"] == "Listen" else c["rport"])
                shared = ("id", "status", "publisher", "purpose", "category", "note", "blocked")
                conns.append(row | ({k: owner[k] for k in shared} if owner else
                                    {"id": "", "status": "Unknown", "publisher": "", "purpose": "It closed before it could be checked.",
                                     "category": "Details hidden by Windows", "note": "", "blocked": False}))
            self.items = {i["id"]: i for i in [*programs.values(), *startup]}
            findings = []
            for f in self.findings:
                out = f | {"trusted": f["key"] in self.trusted, "item": ""}
                if f["path"]:
                    fid = make_id("file", f["path"])
                    if fid not in self.items:
                        self.items[fid] = self.describe({"id": fid, "type": "file", "name": os.path.basename(f["path"]), "path": f["path"],
                                                         "running": self.is_running(programs, f["path"])})
                    out["item"] = fid
                findings.append(out)
            memory, disks, hardware, ready = winproc.memory(), winproc.disks(), self.hardware(), bool(self.fast_at and self.slow_at)
            starts = sum(s["enabled"] and s["kind"] == "Startup" for s in startup)
            score = health.score(findings, self.slow.get("security", {}), memory, disks, starts, hardware) if ready else None
            self.quick = (hardware["temperatures"][0]["degrees"] if hardware["temperatures"] else None, score and score["score"])
            return {
                "autostart": starts_with_windows(), "memory": memory, "disks": disks, "hardware": hardware, "health": score, "goto": self.goto, "limits": self.limits,
                "ready": ready, "fastAt": self.fast_at, "slowAt": self.slow_at, "now": time.time(),
                "findings": findings, "programs": [p["id"] for p in programs.values()], "startup": [s["id"] for s in startup],
                "items": {k: {a: b for a, b in v.items() if a != "targets"} for k, v in self.items.items()}, "conns": conns,
                "security": self.slow.get("security", {}), "events": self.events[::-1][:500],
                "problems": list(self.failures.values()) + self.fast.get("errors", []) + self.slow.get("errors", []),
            }

    @staticmethod
    def is_running(programs, path):
        return programs.get(path.lower(), {}).get("running", False)

    # ---- what the user can change -------------------------------------
    def set_note(self, item_id, text):
        """Create, change or (with empty text) delete the user's own note on an item."""
        with self.lock:
            if text.strip():
                if item_id not in self.items:
                    return False
                self.notes[item_id] = {"text": text.strip()[:1000], "name": self.items[item_id]["name"]}
            else:
                self.notes.pop(item_id, None)
            save("notes.json", self.notes)
            return True

    def set_needed(self, item, on):
        """Turn "only when I need it" on or off for an app."""
        reason = actions.blocked_reason("needed_on" if on else "needed_off", item)
        if reason:
            raise actions.Refused(reason)
        with self.lock:
            if on:
                self.rules[item["id"]] = {"path": item["path"], "name": item["title"]}
            else:
                self.rules.pop(item["id"], None)
            self.idle_since.pop(item["id"], None)
            save("rules.json", self.rules)
            starts = [dict(i) for i in self.items.values() if i["type"] == "startup" and i["enabled"] and i["path"].lower() == item["path"].lower()]
        if not on:
            return f'{item["title"]} may stay open in the background again.'
        extra = ""
        for s in starts:
            try:
                extra += " " + actions.perform("startup_off", s)
            except actions.Refused as e:
                extra += f' Its auto-start "{s["name"]}" is still on: {e}'
        return f'{item["title"]} will now be closed after about 2 minutes in the background with no window and no transfer.{extra}'

    def used_paths(self):
        """Programs that run, start by themselves or have a Start menu entry: {path in lower case: name}."""
        with self.lock:
            found = {s["path"].lower(): s.get("title") or s["name"] for s in [*self.slow.get("startup", []), *self.slow.get("apps", [])] if s["path"]}
            found |= {r["path"].lower(): r["name"] for r in [*self.rules.values(), *({"path": c["path"], "name": c["title"]} for c in self.boost.chosen.values())]}
            return found | {p["path"].lower(): found.get(p["path"].lower(), p["name"]) for p in self.fast.get("procs", []) if p["path"]}

    def fresh_items(self):
        self.snapshot()
        with self.lock:
            return dict(self.items)

    def tool(self, body):
        """Clean up, Boost, Uninstall and Disk map. Returns what the window should show."""
        name, op, item = (str(body.get(k) or "") for k in ("tool", "op", "id"))
        message, view = "", None
        if name == "clean":
            if op != "view" and not self.slow_at:
                raise actions.Refused("The first check of this PC is still running. Try again in a minute.")
            if op == "scan":
                message = self.cleaner.scan()
            elif op == "clean":
                message = self.cleaner.clean([str(i) for i in body.get("ids") or []])
            elif op == "stop":
                self.cleaner.stop.set()
            view = self.cleaner.snapshot
        elif name == "boost":
            if op == "choose":
                message = self.boost.choose(item, body.get("on") is True)
            elif op == "start":
                message = self.boost.start()
            elif op == "finish":
                message = self.boost.finish(body.get("reopen") is True)
            view = self.boost.snapshot
        elif name == "uninstall":
            if op == "start":
                message = self.uninstaller.uninstall(item)
            elif op == "recycle":
                message = self.uninstaller.remove_leftover(item, str(body.get("path") or ""))
            elif op == "forget":
                message = self.uninstaller.forget(item)
            elif op == "windows":
                os.startfile("ms-settings:appsfeatures")
            view = self.uninstaller.snapshot
        elif name == "health":
            if op == "security":
                os.startfile("windowsdefender:")
            return {"hardware": self.hardware(graphics=True)}
        elif name == "quick":
            if op == "limit":
                try:
                    gb = float(body.get("gb") or 0)
                except (TypeError, ValueError):
                    raise actions.Refused("Type the limit as a number, for example 2.")
                message = self.set_limit(item, gb, body.get("close") is True)
            elif op == "mini" and self.desktop:
                self.desktop.set_mini(body.get("on") is True)
            elif op == "hotkey" and self.desktop:
                message = self.desktop.set_hotkey(str(body.get("key") or ""))
            view = self.desktop.snapshot if self.desktop else dict
        elif name == "map":
            path = str(body.get("path") or "")
            if op == "start":
                message = self.diskmap.start(path)
            elif op == "stop":
                self.diskmap.stop.set()
            elif op == "open":
                message = self.diskmap.open(path)
            return {"say": message} if op == "open" else self.diskmap.view("" if op in ("start", "stop") else path) | {"say": message}
        if view is None:
            raise actions.Refused("Unknown tool.")
        return view() | {"say": message}

    def file_action(self, action, file_id):
        if action == "keep":
            keep, done, failed = self.finder.keep_only(file_id)
            size = sum(d["size"] for d in done)
            message = f'Kept {keep["path"]}. Moved {len(done)} other cop{"y" if len(done) == 1 else "ies"} ({size / 2**20:,.0f} MB) to the Recycle Bin.'
            if failed:
                message += " Not moved: " + "; ".join(failed[:3])
            done and self.log("Your action", message, "; ".join(d["path"] for d in done)[:2000])
            return message
        if action == "recycle":
            item = self.finder.remove(file_id)
            message = f'Moved {item["name"]} to the Recycle Bin.'
            self.log("Your action", message, item["path"])
            return message
        item = self.finder.items.get(file_id)
        if action == "open" and item and os.path.exists(item["path"]):
            subprocess.Popen(f'explorer.exe /select,"{item["path"]}"')
            return "Opened the folder."
        raise actions.Refused("That is not possible for this file.")

    def act(self, action, item_id):
        if action not in ACTIONS:
            raise actions.Refused("Unknown action.")
        self.snapshot()
        with self.lock:
            item = dict(self.items.get(item_id) or {})
        if not item:
            raise actions.Refused("This item is gone. It may have closed already.")
        if action == "startup_off" and item.get("kind") == "Service":
            # Remember how it started, so turning it back on restores the same setting.
            self.old_modes[item["key"]] = {"Auto": "Automatic"}.get(item["mode"], "Manual")
            save("service_modes.json", self.old_modes)
        if action in ("needed_on", "needed_off"):
            message = self.set_needed(item, action == "needed_on")
        else:
            message = actions.perform(action, item, self.old_modes.get(item.get("key"), ""))
        if action in ("pause", "resume"):
            with self.lock:
                self.paused = [t for t in self.paused if t not in item["changed"]] + (item["changed"] if action == "pause" else [])
                save("paused.json", self.paused)
        if action not in ("open", "uninstall"):
            with self.lock:
                self.log("Your action", message, item["path"])
        self.wake_slow.set()
        return message


PAGES = {"/": ("dashboard.html", "text/html; charset=utf-8"), "/tools.js": ("tools.js", "text/javascript; charset=utf-8"),
         "/style.css": ("style.css", "text/css; charset=utf-8"), "/icon.ico": ("icon.ico", "image/x-icon")}


class Handler(BaseHTTPRequestHandler):
    monitor = None

    def log_message(self, *args):
        pass

    def reply(self, code, body=b"", ctype="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; "
                         "img-src 'self' data:; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        # The Host check stops websites from reaching this server through DNS tricks.
        return (self.headers.get("Host") == f"127.0.0.1:{PORT}"
                and hmac.compare_digest(self.headers.get("X-Token", "").encode(), TOKEN.encode()))

    def do_GET(self):
        if self.path in PAGES:
            name, kind = PAGES[self.path]
            self.reply(200, (HERE / name).read_bytes(), kind)
        elif not self.allowed():
            self.reply(403, {"error": "forbidden"})
        elif self.path == "/api/state":
            self.reply(200, self.monitor.snapshot())
        elif self.path == "/api/files":
            self.reply(200, self.monitor.finder.snapshot())
        else:
            self.reply(404, {"error": "not found"})

    def do_POST(self):
        if not self.allowed():
            return self.reply(403, {"error": "forbidden"})
        try:
            size = min(int(self.headers.get("Content-Length") or 0), 20000)
            body = json.loads(self.rfile.read(size) or b"{}")
        except ValueError:
            return self.reply(400, {"error": "bad request"})
        if self.path == "/api/trust":
            self.monitor.set_trust(str(body.get("key", "")), bool(body.get("trusted")))
            self.reply(200, {"ok": True})
        elif self.path == "/api/note":
            ok = self.monitor.set_note(str(body.get("id", "")), str(body.get("text", "")))
            self.reply(200, {"ok": ok})
        elif self.path == "/api/events/delete":
            event_id = body.get("id")
            if event_id or body.get("all") is True:
                self.monitor.delete_events(None if body.get("all") is True else str(event_id))
            self.reply(200, {"ok": True})
        elif self.path == "/api/files/start":
            problem = self.monitor.finder.start(str(body.get("place", "")))
            self.reply(200, {"ok": not problem, "message": problem})
        elif self.path == "/api/files/stop":
            self.monitor.finder.stop.set()
            self.reply(200, {"ok": True})
        elif self.path == "/api/tool":
            try:
                self.reply(200, {"ok": True} | self.monitor.tool(body))
            except actions.Refused as e:
                self.reply(200, {"ok": False, "say": str(e)})
            except (OSError, subprocess.SubprocessError) as e:
                self.reply(200, {"ok": False, "say": f"It did not work: {e}"})
        elif self.path in ("/api/action", "/api/files/action"):
            try:
                run = self.monitor.act if self.path == "/api/action" else self.monitor.file_action
                message = run(str(body.get("action", "")), str(body.get("id", "")))
                self.reply(200, {"ok": True, "message": message})
            except actions.Refused as e:
                self.reply(200, {"ok": False, "message": str(e)})
            except (OSError, subprocess.SubprocessError) as e:
                self.reply(200, {"ok": False, "message": f"It did not work: {e}"})
        elif self.path == "/api/autostart":
            try:
                set_start_with_windows(body.get("on") is True)
                self.monitor.wake_slow.set()
            except OSError:
                pass  # the reply below reports the real state
            self.reply(200, {"on": starts_with_windows()})
        elif self.path == "/api/rescan":
            self.monitor.wake_slow.set()
            self.reply(200, {"ok": True})
        elif self.path == "/api/quit":
            self.reply(200, {"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        else:
            self.reply(404, {"error": "not found"})


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows, reuse would let a second copy share the port
    daemon_threads = True


def open_window(token, tab=""):
    """Show the open window, or open a new one."""
    if winproc.focus_window("PC Watch", "Chrome_WidgetWin_1"):
        return
    url = f"http://127.0.0.1:{PORT}/#{token}" + (f"|{tab}" if tab else "")
    for base in ("ProgramFiles(x86)", "ProgramFiles"):
        edge = Path(os.environ.get(base, "")) / "Microsoft/Edge/Application/msedge.exe"
        if edge.is_file():
            # Its own profile keeps this window apart from the user's Edge, so closing Edge does not close PC Watch.
            subprocess.Popen([str(edge), f"--app={url}", "--window-size=1280,880", f"--user-data-dir={DATA / 'window'}", "--no-first-run",
                              "--no-default-browser-check", "--disable-extensions", "--disable-sync"])
            return
    webbrowser.open(url)


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
RUN_NAME = "PC Watch"


def read_value(key, name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def start_command():
    if EXE:
        return f'"{EXE}" --no-window'
    python = Path(sys.executable).with_name("pythonw.exe")
    return f'"{python}" "{HERE / "server.py"}" --no-window'


def starts_with_windows():
    switch = read_value(APPROVED_KEY, RUN_NAME)  # Task Manager's on/off switch; odd means off
    return read_value(RUN_KEY, RUN_NAME) == start_command() and not (switch and switch[0] & 1)


def set_start_with_windows(on):
    for key in (RUN_KEY, APPROVED_KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, RUN_NAME)
        except FileNotFoundError:
            pass
    if on:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, start_command())


def show_error(text):
    ctypes.windll.user32.MessageBoxW(None, text, "PC Watch", 0x10)


def main():
    show = "--no-window" not in sys.argv
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        # Already running: open its window instead of starting a second copy.
        token = load("session.json", {}).get("token", "")
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/state", headers={"X-Token": token})
            urllib.request.urlopen(req, timeout=10).close()
        except (OSError, ValueError):
            show_error(f"PC Watch could not start because another program is using port {PORT}.")
            return
        if show:
            open_window(token)
        return
    save("session.json", {"token": TOKEN})
    Handler.monitor = monitor = Monitor()

    def show_window(tab=""):
        monitor.goto = {"tab": tab, "at": time.time()}
        open_window(TOKEN, tab)
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)   # sharp text in the small window
    except (AttributeError, OSError):
        pass
    try:
        monitor.desktop = desktop.Desktop(HERE / "icon.ico", monitor, show_window, server.shutdown, load, save)
    except Exception as e:
        monitor.failures["desktop"] = f"The icon near the clock could not start: {e}"
    threading.Thread(target=Handler.monitor.fast_loop, daemon=True).start()
    threading.Thread(target=Handler.monitor.slow_loop, daemon=True).start()
    if show:
        show_window()
    server.serve_forever()
    if monitor.desktop:
        monitor.desktop.tray.close()
    for worker in (monitor.fast_worker, monitor.slow_worker):
        if worker.proc:
            worker.proc.kill()
    os._exit(0)   # the small window has its own thread, which cannot be ended politely from here


if __name__ == "__main__":
    main()
