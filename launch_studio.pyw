"""Silent zero-flash launcher for Ollama + Axon AI Studio (runs completely without CMD popups)."""

import ctypes
from ctypes import wintypes
import os
import socket
import subprocess
import sys
import time
import webbrowser

NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
SW_HIDE = 0
SW_MAXIMIZE = 3

OLLAMA_EXE = r"C:\Users\AKHILESH\AppData\Local\Programs\Ollama\ollama.exe"
VENV_PYTHONW = r"D:\Lab\.venv\Scripts\pythonw.exe"
SERVER_SCRIPT = r"D:\Lab\web_server.py"
BRAVE_EXE = r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"
STUDIO_URL = "http://127.0.0.8:8420"


def _hidden_startupinfo() -> subprocess.STARTUPINFO:
    """Build a hidden Win32 STARTUPINFO so background daemons never show console windows."""
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = SW_HIDE
    return si


def is_port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.6):
            return True
    except OSError:
        return False


def maximize_axon_window(timeout_sec: float = 8.0) -> bool:
    """Wait for the Axon AI Studio window and maximize it to full screen."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_windows_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    deadline = time.time() + timeout_sec

    while time.time() < deadline:
        matched: list[int] = []

        def _cb(hwnd, _lparam):
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    if "Axon AI Studio" in buf.value:
                        matched.append(hwnd)
            return True

        cb = enum_windows_proc(_cb)
        if not user32.EnumWindows(cb, 0):
            return False
        if matched:
            for hwnd in matched:
                user32.ShowWindow(hwnd, SW_MAXIMIZE)
                user32.SetForegroundWindow(hwnd)
            return True
        time.sleep(0.25)
    return False


def ensure_daemons() -> None:
    """Start Ollama and Axon AI Studio server silently without console flash if not running."""
    env = {
        **os.environ,
        "OLLAMA_MODELS": r"D:\OllamaModels",
        "OLLAMA_FLASH_ATTENTION": "1",
        "OLLAMA_KV_CACHE_TYPE": "q8_0",
        "OLLAMA_KEEP_ALIVE": "15m",
    }

    if not is_port_open("127.0.0.1", 11434) and os.path.exists(OLLAMA_EXE):
        subprocess.Popen(
            [OLLAMA_EXE, "serve"],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=NO_WIN,
            startupinfo=_hidden_startupinfo(),
        )
        for _ in range(15):
            if is_port_open("127.0.0.1", 11434):
                break
            time.sleep(0.3)

    if not is_port_open("127.0.0.8", 8420):
        subprocess.Popen(
            [VENV_PYTHONW, SERVER_SCRIPT],
            cwd=r"D:\Lab",
            env=env,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WIN,
            startupinfo=_hidden_startupinfo(),
        )
        for _ in range(15):
            if is_port_open("127.0.0.8", 8420):
                break
            time.sleep(0.25)


def main() -> None:
    ensure_daemons()
    if "--daemons-only" in sys.argv:
        return

    if os.path.exists(BRAVE_EXE):
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = SW_MAXIMIZE
        subprocess.Popen(
            [BRAVE_EXE, f"--app={STUDIO_URL}", "--start-maximized"],
            creationflags=DETACHED,
            startupinfo=si,
        )
    else:
        webbrowser.open(STUDIO_URL)

    maximize_axon_window()


if __name__ == "__main__":
    main()
