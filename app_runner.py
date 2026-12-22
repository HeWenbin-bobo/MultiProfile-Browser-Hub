# -*- coding: utf-8 -*-
"""MultiProfile Browser Hub - Cross-Platform Desktop App Launcher (Windows / macOS / Linux)
=========================================================================================
1. Auto-detects portable runtime / virtualenv / system Python interpreter
2. Reuses healthy existing instance or dynamically allocates a free port
3. Starts FastAPI backend and logs stdout/stderr to data/logs/
4. Cleans stale Chromium lockfiles in data/app_ui_profile and opens native app window
5. Safely handles browser process handoff and clean shutdown
"""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).parent.resolve()
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = DATA_DIR / "logs"
SETTINGS_FILE = DATA_DIR / "settings.json"
LAUNCHER_LOG = LOGS_DIR / "launcher.log"
BACKEND_LOG = LOGS_DIR / "backend.log"

DATA_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def log(msg: str):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        print(line)
    except Exception:
        pass
    try:
        with open(LAUNCHER_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def show_error_dialog(title: str, message: str):
    log(f"[ERROR] {title}: {message}")
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
            return
        except Exception:
            pass
    elif sys.platform == "darwin":
        try:
            esc_msg = message.replace('"', '\\"')
            esc_title = title.replace('"', '\\"')
            subprocess.run(
                ["osascript", "-e", f'display dialog "{esc_msg}" with title "{esc_title}" buttons {{"OK"}} with icon stop'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except Exception:
            pass
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(title, message)
        root.destroy()
    except Exception:
        pass


def load_settings() -> dict:
    data = {}
    if SETTINGS_FILE.exists():
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    data = loaded
        except Exception:
            pass
    # Share defaults with backend.DEFAULT_SETTINGS so new keys never drift.
    try:
        sys.path.insert(0, str(BASE_DIR))
        from backend import DEFAULT_SETTINGS as _DEFAULTS
        return {**_DEFAULTS, **data}
    except Exception:
        return data


def get_python_exe() -> str:
    if sys.platform == "win32":
        for c in (
            BASE_DIR / "runtime" / "python.exe",
            BASE_DIR / ".venv" / "Scripts" / "python.exe",
        ):
            if c.exists():
                return str(c)
        exe = Path(sys.executable)
        if exe.name.lower() == "pythonw.exe":
            sibling = exe.with_name("python.exe")
            if sibling.exists():
                return str(sibling)
        return sys.executable

    for c in (
        BASE_DIR / "runtime_mac" / "bin" / "python3",
        BASE_DIR / ".venv" / "bin" / "python3",
        BASE_DIR / "runtime" / "bin" / "python3",
    ):
        if c.exists():
            return str(c)
    if sys.executable and os.path.exists(sys.executable):
        return sys.executable
    return shutil.which("python3") or "python3"


def is_our_backend_alive(port: int, timeout: float = 2.0) -> bool:
    for ep in ("/api/health", "/api/status"):
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{port}{ep}")
            with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    if data.get("app_id") == "multiprofile-browser-hub" or "total_profiles" in data:
                        return True
        except Exception:
            continue
    return False


def can_bind_port(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", port))
            return True
    except OSError:
        return False


def pick_available_port(preferred: int = 9720) -> int:
    for p in range(preferred, preferred + 50):
        if can_bind_port(p):
            return p
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def clean_profile_locks(profile_dir: Path):
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket", "lockfile"):
        f = profile_dir / name
        if f.exists() or f.is_symlink():
            try:
                f.unlink()
            except Exception:
                pass


def get_chrome_exe(custom_path: str = "") -> str:
    if custom_path and os.path.exists(custom_path):
        return custom_path
    try:
        sys.path.insert(0, str(BASE_DIR))
        from backend import get_chrome_exe as backend_get_chrome
        found = backend_get_chrome(custom_path)
        if found:
            return found
    except Exception:
        pass
    return ""


def _read_log_tail(path: Path, lines: int = 15) -> str:
    if not path.exists():
        return ""
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except Exception:
        return ""


def main():
    parser = argparse.ArgumentParser(description="MultiProfile Browser Hub Launcher")
    parser.add_argument("--port", type=int, default=0, help="Override listen port")
    parser.add_argument("--no-browser", action="store_true", help="Run backend only")
    args = parser.parse_args()

    if BACKEND_LOG.exists() and BACKEND_LOG.stat().st_size > 2 * 1024 * 1024:
        BACKEND_LOG.write_text("", encoding="utf-8")

    settings = load_settings()
    preferred_port = args.port or int(settings.get("port", 9720))

    log("=" * 56)
    log(f"Starting MultiProfile Browser Hub (OS: {sys.platform})")

    backend_proc: Optional[subprocess.Popen] = None
    backend_log_fp = None
    port = preferred_port

    if is_our_backend_alive(preferred_port):
        log(f"Backend already running on port {preferred_port}, opening UI...")
    else:
        port = pick_available_port(preferred_port)
        python_exe = get_python_exe()
        log(f"Interpreter: {python_exe} | Port: {port}")

        env = os.environ.copy()
        env["PORT"] = str(port)
        env["PYTHONIOENCODING"] = "utf-8"

        popen_kwargs = {"cwd": str(BASE_DIR), "env": env}
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        try:
            backend_log_fp = open(BACKEND_LOG, "a", encoding="utf-8")
            popen_kwargs["stdout"] = backend_log_fp
            popen_kwargs["stderr"] = backend_log_fp
            backend_proc = subprocess.Popen([python_exe, str(BASE_DIR / "backend.py")], **popen_kwargs)
        except Exception as e:
            if backend_log_fp:
                backend_log_fp.close()
            show_error_dialog("Startup Failed", f"Unable to launch backend process:\n{e}\n\nPython: {python_exe}")
            sys.exit(1)

        ready = False
        for _ in range(50):
            if backend_proc.poll() is not None:
                tail = _read_log_tail(BACKEND_LOG)
                if backend_log_fp:
                    backend_log_fp.close()
                show_error_dialog("Backend Exited", f"Backend exited with code {backend_proc.returncode}.\n\nLogs:\n{tail}")
                sys.exit(1)
            if is_our_backend_alive(port, timeout=2.0):
                ready = True
                log(f"Backend ready at http://127.0.0.1:{port}")
                break
            time.sleep(0.3)

        if not ready:
            tail = _read_log_tail(BACKEND_LOG)
            if backend_proc and backend_proc.poll() is None:
                try:
                    backend_proc.terminate()
                    backend_proc.wait(timeout=2)
                except Exception:
                    try:
                        backend_proc.kill()
                    except Exception:
                        pass
            if backend_log_fp:
                backend_log_fp.close()
            show_error_dialog("Startup Timeout", f"Backend did not respond on port {port}.\n\nLogs:\n{tail}")
            sys.exit(1)

    index_file = BASE_DIR / "static" / "index.html"
    ui_ver = int(index_file.stat().st_mtime) if index_file.exists() else int(time.time())
    url = f"http://127.0.0.1:{port}/?v={ui_ver}"
    if args.no_browser:
        log(f"Headless mode running at {url}")
        try:
            if backend_proc:
                backend_proc.wait()
        except KeyboardInterrupt:
            pass
        return

    chrome = get_chrome_exe(settings.get("browser_executable", ""))
    app_window: Optional[subprocess.Popen] = None
    launch_time = time.time()

    if chrome:
        app_profile = DATA_DIR / "app_ui_profile"
        app_profile.mkdir(parents=True, exist_ok=True)
        clean_profile_locks(app_profile)
        app_cmd = [
            chrome,
            f"--app={url}",
            f"--user-data-dir={app_profile}",
            "--window-size=1440,900",
            "--window-position=100,50",
            "--no-first-run",
            "--no-default-browser-check",
            "--disk-cache-size=1",
        ]
        log(f"Launching desktop window ({Path(chrome).name}): {url}")
        try:
            app_window = subprocess.Popen(app_cmd)
        except Exception as e:
            log(f"App window launch failed, falling back to default browser: {e}")
            webbrowser.open(url)
    else:
        log("No Chromium browser detected, opening in system default browser...")
        webbrowser.open(url)

    try:
        if app_window is not None:
            app_window.wait()
            if time.time() - launch_time < 4.0 and backend_proc is not None:
                log("Browser window handed off to existing browser process; keeping backend alive.")
                backend_proc.wait()
        elif backend_proc is not None:
            backend_proc.wait()
    except KeyboardInterrupt:
        pass
    finally:
        log("Shutting down workspace...")
        if backend_proc is not None and backend_proc.poll() is None:
            try:
                backend_proc.terminate()
                backend_proc.wait(timeout=3)
            except Exception:
                try:
                    backend_proc.kill()
                except Exception:
                    pass
        if backend_log_fp:
            try:
                backend_log_fp.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
