"""Health score out of 100, and what lowers it. Every point lost has a reason the user can act on."""
import subprocess
import time

ZONES = {"CPUZ": "Processor", "GFXZ": "Graphics area", "BATZ": "Battery", "PCHZ": "Main chip"}
HOT = {"Battery": 50}      # degrees; everything else is hot at 95
GB = 2 ** 30


def temperatures(zones, before=()):
    """Readable sensors only. PC makers name them differently, and some always report zero.
    before holds earlier readings, so one short peak does not count as hot."""
    past = {}
    for reading in before:
        for z in reading or []:
            past.setdefault(z["name"], []).append((z["k10"] or 0) / 10 - 273.15)
    out = []
    for z in zones or []:
        degrees = round((z["k10"] or 0) / 10 - 273.15)
        if 5 <= degrees <= 125:
            name = z["name"].rsplit(".", 1)[-1].upper()
            out.append({"name": ZONES.get(name, f"Sensor {name}"), "degrees": degrees, "known": name in ZONES,
                        "average": round(sum(past[z["name"]]) / len(past[z["name"]])) if z["name"] in past else degrees})
    return sorted(out, key=lambda t: (not t["known"], -t["degrees"]))


_gpu = {"at": 0, "value": []}


def graphics():
    """NVIDIA graphics temperature. Asked only while the Health page is open, because asking wakes the chip."""
    if time.time() - _gpu["at"] > 8:
        _gpu["at"], _gpu["value"] = time.time(), []
        try:
            done = subprocess.run(["nvidia-smi", "--query-gpu=name,temperature.gpu", "--format=csv,noheader"], capture_output=True, text=True,
                                  timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
            for line in done.stdout.splitlines():
                name, _, degrees = line.rpartition(",")
                if degrees.strip().isdigit():
                    _gpu["value"].append({"name": name.strip(), "degrees": int(degrees), "known": True})
        except (OSError, subprocess.SubprocessError):
            pass
    return _gpu["value"]


def battery(power, slow):
    if not power:
        return None
    full, design = slow.get("full") or 0, slow.get("design") or 0
    return power | {"cycles": slow.get("cycles") or 0, "health": min(100, round(full / design * 100)) if full and design else None}


def days_since(text):
    try:
        return (time.time() - time.mktime(time.strptime(text[:10], "%Y-%m-%d"))) / 86400
    except (TypeError, ValueError):
        return None


def score(findings, security, memory, disks, startup_on, hardware):
    issues = []

    def lose(points, title, why, fix, label):
        issues.append({"points": points, "title": title, "why": why, "fix": fix, "label": label})

    high = [f for f in findings if f["level"] == "high" and not f["trusted"]]
    if high:
        lose(min(50, 25 * len(high)), f"{len(high)} security warning{'s' if len(high) > 1 else ''}", high[0]["title"] + ".", "overview", "Open Security")
    d = security.get("defender")
    if d and d["realtime"]:
        age = days_since(d["full"])
        if age is None or age > 30:
            lose(5, "No full virus scan" + (" in the last 30 days" if age else " recorded"), "Run one while you do not need the PC. It can take hours.", "win:security", "Open Windows Security")
    for disk in disks:
        free = disk["free"] / disk["total"] * 100
        if free < 15:
            lose(20 if free < 5 else 12 if free < 10 else 6, f"Disk {disk['name']} is almost full", f"Only {disk['free'] / GB:.0f} GB is free. Windows needs room to update and work well.", "clean", "Clean up")
    used, reserved = memory["ramUsed"] / memory["ram"], memory["commitUsed"] / memory["commit"]
    if max(used, reserved) > .8 and not any("memory" in f["title"].lower() for f in high):
        lose(15 if max(used, reserved) > .9 else 7, "Memory is almost full", "Close apps you do not need now.", "boost", "Open Boost")
    if startup_on > 10:
        lose(5, f"{startup_on} apps start with Windows", "Each one slows down starting the PC.", "startup", "Open Auto-start")
    for d in hardware["disks"]:
        if d["health"] not in ("Healthy", "Unknown", ""):
            lose(35, f"Windows says {d['name']} may be failing", "Copy your important files to another disk now.", "", "")
    for t in hardware["temperatures"]:
        if t.get("average", t["degrees"]) >= HOT.get(t["name"], 95):
            lose(10, f"{t['name']} is very hot: about {t.get('average', t['degrees'])} °C", "Check that the air openings are free and clean, and close heavy apps.", "programs", "See what is busy")
            break
    b = hardware["battery"]
    if b and b["health"] is not None and b["health"] < 60:
        lose(5, f"The battery holds {b['health']}% of what it held when new", "Expect a shorter time without the charger. A new battery fixes this.", "", "")
    if hardware["days"] > 14:
        lose(4, f"The PC has been on for {hardware['days']:.0f} days", "Restart it when you can. This also finishes updates.", "", "")
    issues.sort(key=lambda i: -i["points"])
    return {"score": max(0, 100 - sum(i["points"] for i in issues)), "issues": issues}
