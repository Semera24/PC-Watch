"""Checks Clean up, Boost, Uninstall and Disk map on made-up files and apps. Run: python test_tools.py"""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import actions
import boost
import cleaner
import diskmap
import health
import server
import uninstaller
import winproc

MB = 1024 * 1024


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="pcwatch-tools-"))
        self.addCleanup(shutil.rmtree, self.root, True)

    def put(self, name, size=10, age=0):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * size)
        if age:
            os.utime(p, (time.time() - age,) * 2)
        return p

    def swap(self, where, name, value):
        self.addCleanup(setattr, where, name, getattr(where, name))
        setattr(where, name, value)


class CleanUp(Base):
    def wait(self, c):
        while c.busy:
            time.sleep(0.02)

    def test_folder_in_use_is_left_whole(self):
        a, b = self.put("d/a.txt"), self.put("d/b.txt")
        with open(b):
            self.assertFalse(cleaner.destroy(str(self.root / "d")))
        self.assertTrue(a.exists() and b.exists())
        self.assertTrue(cleaner.destroy(str(self.root / "d")))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_read_only_files_are_removed(self):
        os.chmod(self.put("d/a.txt"), 0o444)
        self.assertTrue(cleaner.destroy(str(self.root / "d")))

    def test_links_are_never_followed(self):
        keep = self.put("keep/a.txt", MB)
        (self.root / "d").mkdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.root / "d" / "link"), str(self.root / "keep")], check=True, capture_output=True)
        self.assertEqual(cleaner.measure(str(self.root / "d"))[0], 0)
        self.assertFalse(cleaner.destroy(str(self.root / "d" / "link")))
        self.assertTrue(cleaner.destroy(str(self.root / "d")))
        self.assertTrue(keep.exists())

    def test_only_old_temporary_items(self):
        self.put("new/a"), self.put("old/a"), self.put("mixed/a"), self.put("mixed/b")
        real = cleaner.measure
        self.swap(cleaner, "measure", lambda p, *a, **k: (0, 0 if p.endswith("old") else real(p)[1], []))
        self.assertEqual(list(cleaner.old_temp(str(self.root))), [])   # created today, even if the files look old
        self.assertEqual([Path(p).name for p in cleaner.old_temp(str(self.root), age=-1)], [p.name for p in self.root.iterdir()])

    def test_projects_need_a_marker_and_skip_folders_kept_in_git(self):
        self.put("app/pubspec.yaml"), self.put("app/build/x"), self.put("app/lib/x"), self.put("other/build/x")
        self.put("kept/build.gradle"), self.put("kept/build/x")
        subprocess.run("git init -q && git add -f build", shell=True, cwd=self.root / "kept", check=True, capture_output=True)
        found = {Path(p).name: [Path(f).name for f in made] for p, made in cleaner.projects(str(self.root), cleaner.threading.Event())}
        self.assertEqual(found, {"app": ["build"]})

    def test_cleans_only_ticked_and_never_a_running_app(self):
        for n in ("a", "b", "c"):
            self.put(f"{n}/x.exe", 2 * MB)
        used = {str(self.root / "c" / "x.exe").lower(): "My app"}
        c = cleaner.Cleaner(lambda: used)
        for n in ("a", "b", "c"):
            c.add("G", n, "", "", lambda n=n: [str(self.root / n)])
        ids = {t["name"]: t["id"] for t in c.snapshot()["targets"]}
        self.assertIn("My app", c.targets[ids["c"]]["why"])
        self.assertEqual(c.clean([ids["a"], ids["c"], "made-up"]), "")
        self.wait(c)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["b", "c"])
        self.assertEqual((c.result["freed"], c.result["done"]), (2 * MB, ["a"]))
        used[str(self.root / "b" / "x.exe").lower()] = "Started later"
        c.clean([ids["b"]])
        self.wait(c)
        self.assertTrue((self.root / "b" / "x.exe").exists())

    def test_phone_in_use_keeps_its_ini(self):
        img, ini = self.put("p.avd/data.img", 2 * MB), self.put("p.ini")
        c = cleaner.Cleaner()
        c.add("Android virtual phones", "p", "", "", lambda: [str(self.root / "p.avd"), str(ini)])
        with open(img):
            c.clean(list(c.targets))
            self.wait(c)
        self.assertTrue(img.exists() and ini.exists())
        self.assertEqual(c.result["done"], [])


class BoostMode(Base):
    def make(self):
        exe = str(self.put("a.exe"))
        self.items = {i: {"id": i, "type": "program", "name": i + ".exe", "title": i, "path": exe, "link": "", "running": True, "window": w, "launchable": True, "targets": []}
                      for i, w in (("back", False), ("open", True))}
        self.items["msedge"] = self.items["back"] | {"name": "msedge.exe"}
        self.items["child"] = self.items["back"] | {"launchable": False}
        self.did = []
        self.swap(actions, "perform", lambda a, i, *_: self.did.append((a, i["title"])))
        self.swap(actions, "launch", lambda i: self.did.append(("launch", i["title"])))
        self.swap(boost.time, "sleep", lambda s: None)
        return boost.Boost(lambda n, d: d, lambda *a: None, lambda: self.items)

    def test_closes_background_only_then_reopens(self):
        b = self.make()
        b.choose("back", True), b.choose("open", True)
        self.assertIn("open has a window open", b.start())
        self.assertEqual(self.did, [("end", "back")])
        for i in self.items.values():
            i["running"] = False
        b.finish(True)
        self.assertEqual(self.did[1:], [("launch", "back")])
        self.assertFalse(b.snapshot()["on"])

    def test_refuses_apps_it_cannot_reopen(self):
        b = self.make()
        for i in ("msedge", "child", "gone"):
            with self.assertRaises(actions.Refused):
                b.choose(i, True)
        with self.assertRaises(actions.Refused):
            b.start()


class Uninstall(Base):
    def app(self, name, location="", publisher=""):
        return {"name": name, "publisher": publisher, "location": location, "at": ""}

    def test_commands(self):
        exe, args = uninstaller.split_command("MsiExec.exe /I{585C109D-9729-4B98-A2B8-EACD8885D115}")
        self.assertEqual((os.path.basename(exe), args), ("msiexec.exe", "/X{585C109D-9729-4B98-A2B8-EACD8885D115}"))
        self.assertEqual(uninstaller.split_command(r'"C:\A b\u.exe" /x'), (r"C:\A b\u.exe", "/x"))
        self.assertEqual(uninstaller.split_command(r"C:\A b\uninst.exe"), (r"C:\A b\uninst.exe", ""))

    def test_leftovers_need_the_exact_name(self):
        for n in ("Cool App/x", "Cool App Pro/x", "Maker/CoolApp/x", "Maker/Other/x", "Microsoft/x"):
            self.put(n)
        self.swap(uninstaller, "roots", lambda: [str(self.root)])
        used = {}
        u = uninstaller.Uninstaller(lambda n, d: d, lambda *a: None, lambda: used)
        gone = self.app("Cool App 2.1 (x64)", publisher="Maker")
        names = lambda apps: sorted(os.path.relpath(f["path"], self.root) for f in u.leftovers(gone, apps))
        self.assertEqual(names({}), ["Cool App", "Maker\\CoolApp"])
        self.assertEqual(names({"k": self.app("Cool App 3.0")}), [])   # a newer version is still there
        self.assertEqual(names({"k": self.app("Else", str(self.root / "Cool App" / "in"))}), ["Maker\\CoolApp"])
        used[str(self.root / "Maker/CoolApp/x").lower().replace("/", "\\")] = "x"
        self.assertEqual(names({}), ["Cool App"])
        self.assertEqual(u.leftovers(self.app("Microsoft"), {}), [])

    def test_only_listed_leftovers_can_be_recycled(self):
        self.put("Cool App/x"), self.put("Private/x")
        self.swap(uninstaller, "roots", lambda: [str(self.root)])
        self.swap(uninstaller, "read_apps", lambda: {})
        moved = []
        self.swap(winproc, "recycle", moved.append)
        self.swap(winproc, "bin_problem", lambda *a: "")
        u = uninstaller.Uninstaller(lambda n, d: d, lambda *a: None)
        u.started = {"k": self.app("Cool App")}
        with self.assertRaises(actions.Refused):
            u.remove_leftover("k", str(self.root / "Private"))
        u.remove_leftover("k", str(self.root / "Cool App"))
        self.assertEqual(moved, [str(self.root / "Cool App")])


class Map(Base):
    def test_sizes_add_up_and_unknown_paths_are_refused(self):
        self.swap(diskmap, "SMALLEST", 1000)
        self.put("a/big", 5000), self.put("a/b/deep", 3000), self.put("tiny", 10)
        m = diskmap.DiskMap()
        m.run(str(self.root))
        node = m.view("")["node"]
        self.assertEqual((node["size"], node["rest"], node["files"]), (8010, 10, 3))
        self.assertEqual([k["name"] for k in m.view(str(self.root / "a"))["node"]["kids"]], ["big", "b"])
        with self.assertRaises(actions.Refused):
            m.open(r"C:\Windows\notepad.exe")



class Limits(Base):
    def make(self, close, ram):
        self.swap(server, "DATA", self.root)
        m = server.Monitor()
        m.alert = lambda text: self.said.append(text)
        self.said, self.ended = [], []
        self.swap(actions, "perform", lambda a, i, *_: self.ended.append((a, i["name"])))
        self.path = r"C:\Apps\a.exe"
        self.fill_ram(m, ram)
        self.id = server.make_id("file", self.path)
        m.set_limit(self.id, 1, close)
        return m

    def fill_ram(self, m, ram):
        m.fast = {"procs": [{"pid": 1, "ppid": 0, "name": "a.exe", "path": self.path, "cmd": "", "started": "2026-01-01 00:00:00", "ram": ram}], "conns": [], "dns": []}
        m.link()

    def test_warns_once_after_two_checks_then_again_after_recovery(self):
        m = self.make(False, 2 * 2**30)
        m.check_limits()
        self.assertEqual(self.said, [])
        for _ in range(4):
            m.check_limits()
        self.assertEqual((len(self.said), self.ended), (1, []))
        self.fill_ram(m, MB), m.check_limits()
        self.fill_ram(m, 2 * 2**30), m.check_limits(), m.check_limits()
        self.assertEqual(len(self.said), 2)

    def test_closes_only_above_the_limit(self):
        m = self.make(True, MB)
        m.check_limits(), m.check_limits()
        self.assertEqual(self.ended, [])
        self.fill_ram(m, 2 * 2**30), m.check_limits(), m.check_limits()
        self.assertEqual(self.ended, [("end", "a.exe")])
        m.set_limit(self.id, 0, False)
        self.assertEqual(m.limits, {})

    def test_windows_and_bad_numbers_are_refused(self):
        m = self.make(True, MB)
        for item, gb in ((self.id, -1), (self.id, float("nan")), ("gone", 1)):
            with self.assertRaises(actions.Refused):
                m.set_limit(item, gb, True)
        self.path = os.path.join(os.environ["SystemRoot"], "explorer.exe")
        self.fill_ram(m, MB)
        with self.assertRaises(actions.Refused):
            m.set_limit(server.make_id("file", self.path), 1, True)


class Health(Base):
    GOOD = dict(findings=[], security={"defender": {"realtime": True, "full": time.strftime("%Y-%m-%d")}}, memory={"ram": 100, "ramUsed": 50, "commit": 100, "commitUsed": 50},
                disks=[{"name": "C:", "total": 100, "free": 50}], startup_on=3, hardware={"temperatures": [], "battery": None, "disks": [{"name": "x", "health": "Healthy"}], "days": 1})

    def test_healthy_pc_is_100_and_each_problem_costs_points(self):
        self.assertEqual(health.score(**self.GOOD), {"score": 100, "issues": []})
        warning = {"level": "high", "trusted": False, "title": "Bad"}
        for change in ({"findings": [warning]}, {"disks": [{"name": "C:", "total": 100, "free": 3}]}, {"startup_on": 11}, {"security": {"defender": {"realtime": True, "full": ""}}},
                       {"hardware": self.GOOD["hardware"] | {"disks": [{"name": "x", "health": "Warning"}]}}):
            self.assertLess(health.score(**self.GOOD | change)["score"], 100, change)
        self.assertEqual(health.score(**self.GOOD | {"findings": [warning | {"trusted": True}]})["score"], 100)
        self.assertGreaterEqual(health.score(**self.GOOD | {"findings": [warning] * 9})["score"], 0)

    def test_unusable_sensors_are_left_out(self):
        zones = [{"name": r"\_TZ.PCHZ", "k10": 2732}, {"name": r"\_TZ.CPUZ", "k10": 3602}, {"name": "x", "k10": None}]
        self.assertEqual([(t["name"], t["degrees"]) for t in health.temperatures(zones)], [("Processor", 87)])

    def test_one_short_peak_is_not_hot(self):
        cool, peak = [{"name": "CPUZ", "k10": 3400}], [{"name": "CPUZ", "k10": 3750}]
        for before, issues in (([cool] * 5 + [peak], 0), ([peak] * 6, 1)):
            hardware = self.GOOD["hardware"] | {"temperatures": health.temperatures(peak, before)}
            self.assertEqual(len(health.score(**self.GOOD | {"hardware": hardware})["issues"]), issues)


if __name__ == "__main__":
    unittest.main()
