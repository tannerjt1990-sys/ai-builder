"""Thin Windows launcher for the local AI Builder control panel."""

from __future__ import annotations

import ctypes
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path


HERE = Path(__file__).resolve().parent
URL = "http://127.0.0.1:8765/"
RUNTIME_PYTHON = HERE.parent / "ai_builder_foreman" / ".venv" / "Scripts" / "pythonw.exe"


def ready() -> bool:
    try:
        with urllib.request.urlopen(URL + "health", timeout=1) as response:
            return response.status == 200
    except OSError:
        return False


def main() -> None:
    if not ready():
        subprocess.Popen(
            [str(RUNTIME_PYTHON if RUNTIME_PYTHON.exists() else Path(sys.executable)), str(HERE / "panel.py"), "--port", "8765"],
            cwd=HERE, creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
            close_fds=True,
        )
        for _ in range(30):
            if ready():
                break
            time.sleep(0.25)
        else:
            ctypes.windll.user32.MessageBoxW(0, "AI Builder could not start its local server. Check panel logs in .builder_state.", "AI Builder", 0x10)
            return
    webbrowser.open(URL, new=1)


if __name__ == "__main__":
    main()
