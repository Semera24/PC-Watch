"""Where PC Watch keeps its parts and its data, as a script or as "PC Watch.exe"."""
import os
import sys
from pathlib import Path

VERSION = "1.1.0"
FROZEN = bool(getattr(sys, "frozen", False))
HERE = Path(__file__).resolve().parent                    # the app's own files (a temporary folder for the .exe)
EXE = sys.executable if FROZEN else ""                    # the .exe the user started
DATA = Path(os.environ["LOCALAPPDATA"], "PC Watch") if FROZEN else HERE / "data"


def is_own(path):
    """True for PC Watch's own files."""
    low = (path or "").lower()
    return low.startswith(str(HERE).lower() + "\\") or bool(EXE and low == EXE.lower())
