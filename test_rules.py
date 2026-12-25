"""Checks the warning rules with made-up data. Run: python test_rules.py"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import actions
import files
import knowledge
import paths
import server
import winproc

server.DATA = Path(tempfile.mkdtemp())
WIN = server.WINDIR


def proc(pid, name, path, cmd="", ppid=0):
    return {"pid": pid, "ppid": ppid, "name": name, "path": path, "cmd": cmd, "started": "2026-01-01 00:00:00"}


class Rules(unittest.TestCase):
    def run_rules(self, procs=(), conns=(), sigs=None, startup=(), security=None):
        m = server.Monitor()
        m.alert = lambda text: None
        m.sigs = {k.lower(): {"stamp": "", "status": v, "publisher": ""} for k, v in (sigs or {}).items()}
        m.fast = {"procs": list(procs), "conns": list(conns), "dns": []}
        m.slow = {"startup": [{"enabled": True} | s | {"path": server.exe_from_command(s["cmd"])} for s in startup], "security": security or {}}
        m.link()
        m.evaluate()
        self.m = m
        return [(f["level"], f["title"]) for f in m.findings]

    def test_normal_pc_is_quiet(self):
        svc = WIN + r"\system32\svchost.exe"
        self.assertEqual(self.run_rules([proc(1, "svchost.exe", svc)], sigs={svc: "Valid"}), [])

    def test_fake_system_name(self):
        self.assertIn(("high", "Program using a Windows system name"),
                      self.run_rules([proc(1, "svchost.exe", r"C:\Users\x\svchost.exe")]))

    def test_unsigned_in_temp(self):
        p = r"C:\Users\x\AppData\Local\Temp\a.exe"
        self.assertEqual(self.run_rules([proc(1, "a.exe", p)], sigs={p: "NotSigned"})[0][0], "high")

    def test_unsigned_with_internet(self):
        p = r"C:\Tools\a.exe"
        c = {"pid": 1, "state": "Established", "laddr": "192.168.1.2", "lport": 50000, "raddr": "8.8.8.8", "rport": 443}
        self.assertEqual(self.run_rules([proc(1, "a.exe", p)], [c], {p: "NotSigned"}), [("check", "Unsigned program using the internet")])

    def test_office_starts_encoded_powershell(self):
        found = self.run_rules([proc(1, "WINWORD.EXE", r"C:\Office\WINWORD.EXE"),
                                proc(2, "powershell.exe", WIN + r"\ps.exe", "powershell -enc " + "A" * 60, 1)])
        self.assertIn(("high", "Office document started a script"), found)
        self.assertIn(("check", "PowerShell running a hidden or downloaded command"), found)

    def test_startup_and_settings(self):
        found = self.run_rules(
            startup=[{"kind": "Startup", "name": "x", "cmd": "powershell -w hidden -enc " + "A" * 60, "where": ""}],
            security={"av": ["Windows Defender"], "defender": {"realtime": False, "sigAge": 0}, "firewall": [{"name": "Public", "on": False}],
                      "threats": [{"ok": False, "time": "t", "name": "Bad", "what": ""}]})
        self.assertEqual([level for level, _ in found], ["high"] * 4)

    def test_flagged_file_still_on_disk(self):
        threat = {"ok": True, "time": "t", "name": "Bad", "what": "file:_C:\\gone.exe; file:_" + __file__}
        found = self.run_rules(security={"threats": [threat]})
        self.assertEqual(found, [("high", "File flagged by Defender is still on this PC"), ("check", "Defender blocked a threat here before")])

    def test_trust_silences_only_that_item(self):
        self.run_rules([proc(1, "svchost.exe", r"C:\x\svchost.exe")])
        key = self.m.findings[0]["key"]
        self.m.set_trust(key, True)
        self.assertTrue(self.m.snapshot()["findings"][0]["trusted"])
        self.m.set_trust(key, False)
        self.assertFalse(self.m.snapshot()["findings"][0]["trusted"])

    def test_first_run_is_baseline_then_logs_new(self):
        m = server.Monitor()
        m.baseline, m.events = {}, []
        m.compare("New program", {"a": ("a", "")})
        self.assertEqual(m.events, [])
        m.compare("New program", {"a": ("a", ""), "b": ("b", "")})
        self.assertEqual([e["text"] for e in m.events], ["b"])

    def test_command_parsing(self):
        for cmd, want in [(r'"C:\Program Files\a b\c.exe" -x', r"C:\Program Files\a b\c.exe"),
                          (r"C:\Program Files\a b\c.exe /s", r"C:\Program Files\a b\c.exe"),
                          (r"\??\C:\d\e.sys", r"C:\d\e.sys")]:
            self.assertEqual(server.exe_from_command(cmd), want)

    def test_turned_off_startup_is_not_a_warning(self):
        item = {"kind": "Startup", "name": "x", "cmd": "powershell -enc " + "A" * 60, "where": "", "enabled": False}
        self.assertEqual(self.run_rules(startup=[item]), [])


class ActionRules(unittest.TestCase):
    def item(_, path, **extra):
        return {"type": "program", "name": path.rsplit("\\", 1)[-1], "path": path, "running": True} | extra

    def test_windows_is_protected(self):
        i = self.item(WIN + r"\explorer.exe")
        for a in ("end", "recycle", "block"):
            self.assertIn("Part of Windows", actions.blocked_reason(a, i))
        service = {"type": "startup", "kind": "Service", "name": "x", "path": WIN + r"\system32\x.exe", "where": "", "enabled": True}
        self.assertIn("Part of Windows", actions.blocked_reason("startup_off", service))

    def test_hidden_path_and_self_are_protected(self):
        self.assertTrue(actions.blocked_reason("end", {"type": "program", "name": "lsass.exe", "path": ""}))
        self.assertTrue(actions.blocked_reason("end", self.item(r"C:\py\pythonw.exe", self=True)))
        self.assertIn("belongs to PC Watch", actions.blocked_reason("recycle", self.item(server.__file__, running=False)))

    def test_exe_version_does_not_warn_about_itself(self):
        exe = r"C:\Users\x\Downloads\PC Watch.exe"
        real, paths.EXE = paths.EXE, exe
        try:
            m = server.Monitor()
            m.alert = lambda text: None
            m.sigs = {p.lower(): {"stamp": "", "status": "NotSigned", "publisher": ""} for p in (exe, exe + "x.exe")}
            m.fast = {"procs": [proc(1, "PC Watch.exe", exe), proc(2, "x.exe", exe + "x.exe")], "conns": [], "dns": []}
            m.link(), m.evaluate()
            self.assertEqual([f["path"] for f in m.findings], [exe + "x.exe"])
            self.assertTrue(paths.is_own(exe))
            for a in ("end", "pause"):
                self.assertIn("PC Watch", actions.blocked_reason(a, self.item(exe)))
        finally:
            paths.EXE = real

    def test_task_using_windows_tool_is_listed(self):
        cmd = WIN + r"\system32\cmd.exe"
        m = server.Monitor()
        m.sigs = {cmd: {"stamp": "", "status": "Valid", "publisher": "Microsoft Windows"}}
        base = {"kind": "Scheduled task", "name": "x", "key": "x", "path": cmd, "cmd": cmd, "info": "", "mode": "", "enabled": True}
        m.slow = {"startup": [base | {"where": "\\"}], "security": {}}
        self.assertEqual(len(m.snapshot()["startup"]), 1)

    def test_refused_action_never_runs(self):
        actions_run, actions.run_script = actions.run_script, lambda *a, **k: self.fail("must not run")
        try:
            with self.assertRaises(actions.Refused):
                actions.perform("recycle", self.item(WIN + r"\explorer.exe"))
        finally:
            actions.run_script = actions_run

    def test_fake_system_program_can_be_ended_and_is_not_described_as_windows(self):
        path = r"C:\Users\x\svchost.exe"
        self.assertEqual(actions.blocked_reason("end", self.item(path)), "")
        text = knowledge.purpose("svchost.exe", path, {"status": "NotSigned", "publisher": ""})
        self.assertNotIn("Windows", text)

    def test_pause_run_restart_rules(self):
        path = r"C:\Apps\a.exe"
        self.assertEqual(actions.blocked_reason("pause", self.item(path)), "")
        self.assertIn("Already paused", actions.blocked_reason("pause", self.item(path, paused=[1])))
        self.assertIn("window", actions.blocked_reason("pause", self.item(r"C:\Edge\msedge.exe")))
        self.assertIn("Part of Windows", actions.blocked_reason("pause", self.item(WIN + r"\explorer.exe")))
        self.assertIn("own settings", actions.blocked_reason("restart", self.item(r"C:\Apps\b.exe")))
        self.assertIn("unsafe", actions.blocked_reason("run", self.item(path, running=False, launchable=True, risky=True)))

    def test_only_when_needed_closes_idle_app_only(self):
        path = r"C:\Apps\a.exe"
        for window, remote, closes in ((False, None, True), (True, None, False), (False, "192.168.1.9", False)):
            m = server.Monitor()
            c = [{"pid": 1, "state": "Established", "laddr": "192.168.1.2", "lport": 1, "raddr": remote, "rport": 2}] if remote else []
            m.fast = {"procs": [proc(1, "a.exe", path) | {"window": window}], "conns": c, "dns": []}
            m.link()
            key = server.make_id("file", path)
            m.rules = {key: {"path": path, "name": "a"}}
            ended, real = [], actions.perform
            actions.perform = lambda action, item, *a: ended.append((action, item["path"]))
            try:
                m.close_idle()
                self.assertEqual(ended, [])  # never at once
                if key in m.idle_since:
                    m.idle_since[key] -= server.IDLE_CLOSE + 1
                m.close_idle()
            finally:
                actions.perform = real
            self.assertEqual(ended, [("end", path)] if closes else [])

    def test_huge_memory_is_a_warning(self):
        m = server.Monitor()
        m.alert = lambda text: None
        m.fast = {"procs": [proc(1, "a.exe", r"C:\Apps\a.exe") | {"commit": 50 * 2**30}], "conns": [], "dns": []}
        m.link()
        m.evaluate()
        self.assertIn("App using a very large amount of memory", [f["title"] for f in m.findings])

    def test_notes_create_change_delete(self):
        m = server.Monitor()
        m.items = {"i": {"name": "n"}}
        self.assertFalse(m.set_note("unknown", "x"))
        for text in ("one", "two"):
            m.set_note("i", text)
            self.assertEqual(server.load("notes.json", {})["i"]["text"], text)
        m.set_note("i", "")
        self.assertEqual(server.load("notes.json", {}), {})

    def test_delete_events(self):
        m = server.Monitor()
        m.delete_events()
        m.log("a", "1"), m.log("a", "2")
        m.delete_events(m.events[0]["id"])
        self.assertEqual([e["text"] for e in server.Monitor.read_events()], ["2"])


class FileFinder(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=Path(__file__).resolve().parent.parent, prefix="pcwatch-files-"))
        self.addCleanup(shutil.rmtree, self.root)
        self.recycled, real = [], winproc.recycle
        def fake(path):
            self.recycled.append(Path(path).name)
            os.remove(path)
        winproc.recycle = fake
        self.addCleanup(setattr, winproc, "recycle", real)
        mb = 1024 * 1024
        same, other = os.urandom(65536) + b"x" * mb, None
        other = same[:-1] + b"y"  # same size and same start, different end
        for name, data in {"a.bin": same, "b.bin": same, "c.bin": same, "d.bin": other}.items():
            (self.root / name).write_bytes(data)
        os.link(self.root / "a.bin", self.root / "a-link.bin")
        (self.root / "app/_internal/cv2").mkdir(parents=True)
        (self.root / "app/_internal/cv2/a.bin").write_bytes(same)
        (self.root / "tool").mkdir()
        (self.root / "tool/a.bin").write_bytes(same)
        (self.root / "tool/x.dll").write_bytes(b"x")
        for sub in ("proj/.git", "node_modules"):
            (self.root / sub).mkdir(parents=True)
        (self.root / "proj/a.bin").write_bytes(same)
        (self.root / "node_modules/a.bin").write_bytes(same)
        with open(self.root / "big.iso", "wb") as f:
            f.truncate(files.LARGE)
        self.f = files.Finder()
        self.f.run(str(self.root))

    def names(self, ids):
        return {self.f.items[i]["name"] for i in ids}

    def test_finds_only_real_duplicates_and_large_files(self):
        self.assertEqual(self.names(self.f.large), {"big.iso"})
        self.assertEqual(len(self.f.groups), 1)
        found = self.names(self.f.groups[0]["files"])
        self.assertEqual(len(found), 3)
        self.assertTrue({"b.bin", "c.bin"} < found)

    def test_program_data_is_locked(self):
        for path in (r"C:\Users\x\.android\avd\a.avd\userdata.img", r"C:\Users\x\.ollama\models\b", r"C:\Users\x\AppData\Local\a.bin", r"C:\pagefile.sys"):
            self.assertTrue(files.Finder.locked_reason(path), path)
        self.assertEqual(files.Finder.locked_reason(r"C:\Users\x\Videos\my.film.mp4"), "")

    def test_keep_one(self):
        ids = {self.f.items[i]["name"]: i for i in self.f.groups[0]["files"]}
        self.f.keep_only(ids["b.bin"])
        self.assertEqual(len(self.recycled), 2)
        self.assertTrue((self.root / "b.bin").exists())
        self.assertEqual(self.f.groups, [])

    def test_changed_files_are_never_removed(self):
        ids = {self.f.items[i]["name"]: i for i in self.f.groups[0]["files"]}
        (self.root / "b.bin").write_bytes(b"new work")
        with self.assertRaises(actions.Refused):
            self.f.keep_only(ids["b.bin"])
        with self.assertRaises(actions.Refused):
            self.f.remove(ids["b.bin"])
        self.assertEqual(self.recycled, [])


if __name__ == "__main__":
    unittest.main()
