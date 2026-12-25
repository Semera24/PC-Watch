"""Plain-language explanations of what programs and ports are for."""
import os

WINDIR = os.environ.get("SystemRoot", r"C:\Windows").lower()

# Used only when the file really is in the Windows folder, or Windows hides its path.
WINDOWS = {
    "system": "The core of Windows. It manages memory and hardware.",
    "system idle process": "Not a real program. It shows unused processor time.",
    "registry": "Keeps Windows settings in memory.",
    "memory compression": "Saves memory by compressing data that is not in use.",
    "secure system": "Protects passwords and keys from other programs.",
    "svchost.exe": "Runs Windows background services such as updates, network and sound. Many copies are normal.",
    "lsass.exe": "Checks your password when you sign in.",
    "lsaiso.exe": "Keeps sign-in secrets isolated from other programs.",
    "csrss.exe": "Core Windows process that programs need to run.",
    "smss.exe": "Starts Windows sessions when the PC boots.",
    "wininit.exe": "Starts core Windows services at boot.",
    "winlogon.exe": "Handles signing in and out.",
    "services.exe": "Starts and stops Windows services.",
    "explorer.exe": "The desktop, taskbar and file windows.",
    "dwm.exe": "Draws windows and visual effects on the screen.",
    "fontdrvhost.exe": "Handles fonts safely.",
    "conhost.exe": "Provides the window behind command-line programs.",
    "openconsole.exe": "Provides the window behind command-line programs.",
    "taskhostw.exe": "Runs small Windows background tasks.",
    "sihost.exe": "Runs parts of the desktop such as Start and notifications.",
    "ctfmon.exe": "Supports keyboard layouts, typing and handwriting.",
    "runtimebroker.exe": "Checks the permissions of Microsoft Store apps.",
    "dllhost.exe": "Runs shared Windows components for other programs.",
    "spoolsv.exe": "Manages printing.",
    "audiodg.exe": "Processes sound.",
    "searchindexer.exe": "Indexes files so that search is fast.",
    "searchprotocolhost.exe": "Helps Windows index files for search.",
    "searchfilterhost.exe": "Helps Windows index files for search.",
    "wmiprvse.exe": "Gives programs information about this PC. PC Watch uses it too.",
    "wudfhost.exe": "Runs device drivers safely.",
    "msmpeng.exe": "Microsoft Defender Antivirus. It protects this PC, so keep it running.",
    "nissrv.exe": "Microsoft Defender network protection. Keep it running.",
    "mpdefendercoreservice.exe": "Microsoft Defender core service. Keep it running.",
    "securityhealthservice.exe": "Windows Security status. Keep it running.",
    "securityhealthsystray.exe": "The Windows Security icon near the clock.",
    "smartscreen.exe": "Warns you about unsafe downloads and websites.",
    "powershell.exe": "Runs commands and scripts. Useful to developers, and sometimes misused by malware.",
    "cmd.exe": "Runs commands and scripts.",
    "rundll32.exe": "Runs a function from a Windows library file.",
    "wslservice.exe": "Runs Linux inside Windows.",
    "vmcompute.exe": "Runs virtual machines and containers.",
    "dashost.exe": "Connects wireless and network devices.",
    "unsecapp.exe": "Helps programs receive system information.",
    "wlanext.exe": "Supports the Wi-Fi driver.",
    "aggregatorhost.exe": "Windows component that collects diagnostic data.",
    "ngciso.exe": "Protects Windows Hello sign-in keys.",
    "ssh-agent.exe": "Keeps SSH login keys for developer tools.",
    "vmms.exe": "Manages Hyper-V virtual machines.",
}
APPS = {
    "msedge.exe": "Microsoft Edge web browser. Each tab can use its own copy.",
    "msedgewebview2.exe": "Shows web pages inside other apps.",
    "chrome.exe": "Google Chrome web browser. Each tab can use its own copy.",
    "firefox.exe": "Mozilla Firefox web browser.",
    "brave.exe": "Brave web browser.",
    "claude.exe": "Claude, the AI assistant app you use.",
    "code.exe": "Visual Studio Code, a code editor.",
    "node.exe": "Runs JavaScript programs. Used by developer tools.",
    "python.exe": "Runs Python programs.",
    "pythonw.exe": "Runs Python programs without a window. PC Watch uses it.",
    "git.exe": "Tracks versions of code.",
    "bash.exe": "Runs command-line scripts. Comes with Git.",
    "dart.exe": "Runs the Dart language, used by Flutter.",
    "dartvm.exe": "Runs the Dart language, used by Flutter.",
    "dartaotruntime.exe": "Runs Dart tools, used by Flutter.",
    "flutter_tester.exe": "Runs tests for Flutter apps.",
    "blender.exe": "Blender, a 3D design app.",
    "onedrive.exe": "Copies your files to Microsoft OneDrive.",
    "ms-teams.exe": "Microsoft Teams chat and meetings.",
    "sdxhelper.exe": "Background helper for Microsoft Office.",
    "officeclicktorun.exe": "Installs and updates Microsoft Office.",
    "windowsterminal.exe": "Windows Terminal, a window for typing commands.",
    "widgets.exe": "The Widgets panel on the taskbar.",
    "docker desktop.exe": "Docker Desktop, which runs software in containers.",
    "com.docker.backend.exe": "Background part of Docker Desktop.",
    "localsend_app.exe": "LocalSend, which sends files between your devices on the same network.",
    "java.exe": "Runs Java programs. Android and Flutter build tools use it.",
    "uv.exe": "Installs and runs Python tools.",
    "uvx.exe": "Installs and runs Python tools.",
    "blender-mcp.exe": "Lets an AI assistant control Blender.",
    "crashpad_handler.exe": "Sends crash reports for the app it came with.",
    "ollama.exe": "Runs AI models on this PC.",
    "ollama app.exe": "Runs AI models on this PC.",
    "postgres.exe": "PostgreSQL database server.",
    "pg_ctl.exe": "Starts and stops the PostgreSQL database.",
    "everything.exe": "Everything, a fast file search tool.",
    "keyman.exe": "Keyman, for typing in many languages.",
    "keymanx64.exe": "Keyman, for typing in many languages.",
    "igfxcuiservice.exe": "Intel graphics settings.",
    "nvdisplay.container.exe": "NVIDIA graphics driver.",
    "rtkauduservice64.exe": "Realtek sound driver.",
    "phoneexperiencehost.exe": "Phone Link, which connects your phone to this PC.",
}
BROWSERS = {"msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "msedgewebview2.exe"}
DEV = {"code.exe", "node.exe", "python.exe", "pythonw.exe", "py.exe", "git.exe", "bash.exe", "dart.exe", "dartvm.exe",
       "dartaotruntime.exe", "flutter_tester.exe", "uv.exe", "uvx.exe", "blender-mcp.exe", "com.docker.backend.exe",
       "docker desktop.exe", "adb.exe", "java.exe", "dotnet.exe", "tail.exe"}
PORTS = {20: "File transfer (FTP)", 21: "File transfer (FTP)", 22: "Secure remote login (SSH)", 23: "Old, unsafe remote login (Telnet)",
         25: "Sending email", 53: "Looking up website names (DNS)", 80: "Web traffic, not encrypted", 135: "Windows internal communication",
         139: "Windows file sharing", 443: "Secure web traffic", 445: "Windows file and printer sharing", 587: "Sending email", 993: "Reading email",
         1433: "SQL Server database", 3000: "Often a developer web server", 3306: "MySQL database", 3389: "Remote Desktop",
         5040: "Windows connected devices", 5228: "Google notifications", 5357: "Finding devices on the network", 5432: "PostgreSQL database",
         5900: "Remote screen control (VNC)", 6379: "Redis database", 7680: "Sharing Windows updates between PCs",
         8080: "Often a developer web server", 8765: "PC Watch, this app", 27017: "MongoDB database"}


def in_windows(path):
    return path.lower().startswith(WINDIR + "\\")


def purpose(name, path, sig, info=""):
    """What an item is for. File descriptions are written by the file's maker, so unsigned ones are worded as claims."""
    key, path = (name or "").lower(), path or ""
    exe = path.rsplit("\\", 1)[-1].lower() or key
    if (not path or in_windows(path)) and key in WINDOWS:
        return WINDOWS[key]
    if info:
        return info
    if (in_windows(path)) and exe in WINDOWS:
        return WINDOWS[exe]
    if exe in APPS and sig["status"] == "Valid":
        return APPS[exe]
    text = sig.get("desc") or ""
    product = sig.get("product") or ""
    if text and product and product.lower() not in text.lower() and text.lower() not in product.lower():
        text = f"{text} (part of {product})"
    text = text or product
    if sig["status"] != "Valid":
        if exe in APPS and "\\users\\public" not in path.lower() and "\\temp\\" not in path.lower():
            return f"The name matches: {APPS[exe]} The file is not signed, so this is not proven."
        if text:
            return f"Calls itself: {text}. Not proven, because it is not signed."
    if text:
        return text
    if not path and key in APPS:
        return f"The name matches: {APPS[key]} Windows hides the file, so this is not proven."
    if not path:
        return "Windows does not let PC Watch see details of this one."
    return "Unknown. The file does not say what it is."


def category(name, path, sig):
    exe = (path or name or "").rsplit("\\", 1)[-1].lower()
    if not path:
        return "Part of Windows" if exe in WINDOWS else "Details hidden by Windows"
    if in_windows(path) and sig["status"] in ("Valid", "Unknown"):
        return "Part of Windows"
    if exe in BROWSERS:
        return "Web browsers"
    if exe in DEV:
        return "Developer tools"
    if sig["status"] not in ("Valid", "Unknown", "UnknownError"):
        return "Not signed"
    if "microsoft" in sig["publisher"].lower():
        return "Microsoft and Store apps"
    return "Other apps"


def port_purpose(port):
    return PORTS.get(port, "Temporary Windows port" if port >= 49152 else "No common use known")
