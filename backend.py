# -*- coding: utf-8 -*-
"""MultiProfile Browser Hub v2.5 - Cross-Platform Isolated Browser Workspace
===========================================================================
Open-source multi-profile Chromium workspace manager (Windows / macOS / Linux):
- Portable relative-path storage for easy cross-machine migration
- Isolated User-Data-Dir sandboxes with independent remote debugging ports
- Optional master-password local vault encryption (PBKDF2-HMAC-SHA256 + CTR-HMAC)
- Native CDP protocol overrides (User-Agent/Client Hints, Timezone, Locale)
- Enhanced deterministic JS environment overrides (Canvas getImageData + export,
  cohesive WebGL1/2 params, AudioBuffer, MediaDevices, ClientRects, toString masking)
- Per-profile custom Chromium/Edge/Brave binary selection for distinct engine/TLS profiles
- Built-in offline Environment Self-Test dashboard (/test-env)
- Local TOTP (2FA) token generator vault & standard HTTP/HTTPS/SOCKS5 proxy tester
"""

import asyncio
import hmac
import json
import math
import os
import platform
import random
import re
import secrets
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from cdp_helper import (
    AsyncCDPClient,
    check_locale_geo_consistency,
    close_browser_via_cdp,
    export_cookies_via_cdp,
    fetch_exit_geo,
    http_get_json_local,
    human_click,
    human_mouse_move,
    human_scroll,
    human_type,
    human_action_via_cdp,
    import_cookies_via_cdp,
    maintain_cdp_environment,
    parse_proxy_auth,
    test_proxy_connectivity,
    tile_browser_window_via_cdp,
    trigger_bot_detector_checks,
)
from vault_crypto import LocalVault, MIN_MASTER_PASSWORD_LEN

try:
    import pyotp
except ImportError:
    pyotp = None

# ----------------- Paths -----------------
APP_VERSION = "2.5.0"
APP_DIR = Path(__file__).parent.resolve()
DATA_DIR = APP_DIR / "data"
PROFILES_DIR = DATA_DIR / "profiles"
STATIC_DIR = APP_DIR / "static"
LOGS_DIR = DATA_DIR / "logs"
PROFILES_FILE = DATA_DIR / "profiles.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
VAULT_META_FILE = DATA_DIR / "vault.meta.json"

DATA_DIR.mkdir(parents=True, exist_ok=True)
PROFILES_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)

vault = LocalVault(VAULT_META_FILE)

# Set when profiles.json exists but cannot be parsed as a JSON list. Once set,
# every profile write route refuses until the user restores/removes the file,
# and the original bytes are copied to profiles.json.corrupt-<timestamp>.
_PROFILES_CORRUPT_ERROR: Optional[str] = None

CATEGORY_DEFAULT_URLS = {
    "web": "https://example.com",
    "dev": "http://localhost:3000",
    "qa": "https://httpbin.org/headers",
    "work": "https://github.com",
    "custom": "about:blank",
}

TIMEZONE_PRESETS = [
    "Auto",
    "America/New_York",
    "America/Los_Angeles",
    "America/Chicago",
    "Europe/London",
    "Europe/Berlin",
    "Asia/Tokyo",
    "Asia/Singapore",
    "Asia/Hong_Kong",
    "Asia/Shanghai",
    "Australia/Sydney",
    "UTC",
]

TRANSIENT_PROFILE_KEYS = {
    "is_running",
    "pid",
    "port",
    "cookies_count",
    "has_data",
    "twofa_info",
    "geo_hint",
    "_password_locked",
    "_twofa_secret_locked",
    "_proxy_server_locked",
}

# ----------------- FastAPI Init -----------------
# docs/openapi/redoc are disabled: they are unauthenticated by default and not
# needed by the bundled UI (only expose schema, no data, but keep the surface 0).
app = FastAPI(
    title="MultiProfile Browser Hub",
    version=APP_VERSION,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

# Local API hardening:
# - No wildcard CORS: only the bundled UI (same origin, loopback host) is allowed.
# - Host header must be a loopback name (blocks DNS rebinding to 127.0.0.1).
# - Origin header, when present, must be a loopback http origin.
# - Every /api/* call except /api/health must carry the per-launch random token,
#   which is injected into the served index.html (see get_workbench).
API_TOKEN = os.environ.get("MPBH_API_TOKEN") or secrets.token_urlsafe(32)
_API_TOKEN_HEADER = "x-mpbh-token"
_LOOPBACK_HOSTNAMES = {"127.0.0.1", "localhost", "::1"}


def _is_loopback_host(host_header: str) -> bool:
    host = (host_header or "").strip()
    if not host:
        return False
    try:
        parsed = urllib.parse.urlsplit(f"//{host}")
    except ValueError:
        return False
    return (parsed.hostname or "").lower() in _LOOPBACK_HOSTNAMES


def _is_loopback_origin(origin: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(origin)
    except ValueError:
        return False
    return parsed.scheme == "http" and (parsed.hostname or "").lower() in _LOOPBACK_HOSTNAMES


def _request_token(request: Request) -> str:
    """Read the API token from X-MPBH-Token or `Authorization: Bearer <token>`."""
    token = request.headers.get(_API_TOKEN_HEADER, "")
    if token:
        return token
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


@app.middleware("http")
async def local_api_guard(request: Request, call_next):
    if not _is_loopback_host(request.headers.get("host", "")):
        return JSONResponse({"success": False, "error": "Forbidden host"}, status_code=403)
    origin = request.headers.get("origin")
    if origin and not _is_loopback_origin(origin):
        return JSONResponse({"success": False, "error": "Forbidden origin"}, status_code=403)
    path = request.url.path
    if path.startswith("/api/") and path != "/api/health":
        supplied = _request_token(request)
        if not hmac.compare_digest(supplied.encode("utf-8", "replace"), API_TOKEN.encode("utf-8")):
            return JSONResponse({"success": False, "error": "Missing or invalid API token"}, status_code=401)
    response = await call_next(request)
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    return response


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ----------------- Settings -----------------
DEFAULT_SETTINGS = {
    "port": 9720,
    "default_proxy_mode": "direct",  # direct | custom
    "default_proxy_server": "",
    "default_landing_page": "https://example.com",
    "auto_stagger_delay_ms": 1200,
    "theme": "dark",
    "browser_executable": "",
    "extensions_dir": "",
    "extra_launch_args": "",
    # Explicit opt-in to storing password / twofa_secret / proxy_server in
    # plaintext profiles.json when the vault is disabled (default: refuse).
    "allow_plaintext_secrets": False,
    # Show a yellow hint in the profile list when the exit IP country/timezone
    # disagrees with the profile's timezone/language (hint only, never auto-fixes).
    "geo_consistency_hint": True,
}


def load_settings() -> dict:
    if SETTINGS_FILE.exists():
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return {**DEFAULT_SETTINGS, **data}
        except Exception:
            pass
    return DEFAULT_SETTINGS.copy()


def _write_json_atomic(path: Path, data) -> None:
    """Write JSON atomically: temp file in same dir + fsync + os.replace.

    Prevents a crash/power loss from leaving a truncated profiles.json or
    settings.json (previously direct open(..., "w") overwrite).
    """
    import tempfile
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def save_settings(s: dict):
    merged = {**DEFAULT_SETTINGS, **(s or {})}
    _write_json_atomic(SETTINGS_FILE, merged)


# ----------------- Cross-Platform Browser Discovery -----------------
def _find_windows_registry_browser(exe_name: str) -> Optional[str]:
    if sys.platform != "win32":
        return None
    try:
        import winreg
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for sub in (
                rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}",
                rf"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}",
            ):
                try:
                    with winreg.OpenKey(root, sub) as k:
                        val, _ = winreg.QueryValueEx(k, "")
                        if val and os.path.exists(val):
                            return val
                except OSError:
                    pass
    except Exception:
        pass
    return None


def detect_installed_browsers() -> List[Dict[str, str]]:
    """Return all detected Chromium-family browsers on this host for per-profile engine binding."""
    found: List[Dict[str, str]] = []
    seen = set()

    def _add(label: str, path: Optional[str]):
        if not path or not os.path.exists(path):
            return
        norm = str(Path(path).resolve())
        key = norm.lower() if sys.platform == "win32" else norm
        if key not in seen:
            seen.add(key)
            found.append({"name": label, "path": norm})

    if sys.platform == "win32":
        win_candidates = [
            ("Google Chrome", os.path.expandvars(r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe")),
            ("Google Chrome", os.path.expandvars(r"%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe")),
            ("Google Chrome", os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")),
            ("Google Chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            ("Google Chrome", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
            ("Microsoft Edge", os.path.expandvars(r"%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe")),
            ("Microsoft Edge", os.path.expandvars(r"%PROGRAMFILES%\Microsoft\Edge\Application\msedge.exe")),
            ("Microsoft Edge", os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe")),
            ("Brave Browser", os.path.expandvars(r"%PROGRAMFILES%\BraveSoftware\Brave-Browser\Application\brave.exe")),
            ("Brave Browser", os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe")),
            ("Chromium", os.path.expandvars(r"%LOCALAPPDATA%\Chromium\Application\chrome.exe")),
            ("Vivaldi", os.path.expandvars(r"%LOCALAPPDATA%\Vivaldi\Application\vivaldi.exe")),
        ]
        for label, c in win_candidates:
            _add(label, c)
        for label, exe_name in (
            ("Google Chrome", "chrome.exe"),
            ("Microsoft Edge", "msedge.exe"),
            ("Brave Browser", "brave.exe"),
        ):
            _add(label, _find_windows_registry_browser(exe_name))
        for label, exe_name in (
            ("Google Chrome", "chrome"),
            ("Microsoft Edge", "msedge"),
            ("Chromium", "chromium"),
            ("Brave Browser", "brave"),
        ):
            _add(label, shutil.which(exe_name))
        return found

    if sys.platform == "darwin":
        home = str(Path.home())
        mac_candidates = [
            ("Google Chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            ("Google Chrome", f"{home}/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            ("Microsoft Edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            ("Microsoft Edge", f"{home}/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            ("Brave Browser", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
            ("Chromium", "/Applications/Chromium.app/Contents/MacOS/Chromium"),
            ("Arc", "/Applications/Arc.app/Contents/MacOS/Arc"),
        ]
        for label, c in mac_candidates:
            _add(label, c)
        for label, exe_name in (
            ("Google Chrome", "google-chrome"),
            ("Chromium", "chromium"),
            ("Microsoft Edge", "microsoft-edge"),
        ):
            _add(label, shutil.which(exe_name))
        return found

    for label, exe_name in (
        ("Google Chrome", "google-chrome"),
        ("Google Chrome", "google-chrome-stable"),
        ("Chromium", "chromium"),
        ("Chromium", "chromium-browser"),
        ("Microsoft Edge", "microsoft-edge"),
        ("Brave Browser", "brave-browser"),
    ):
        _add(label, shutil.which(exe_name))
    return found


_CHROMIUM_BINARY_NAMES = {
    "chrome",
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
    "google chrome",
    "msedge",
    "microsoft-edge",
    "microsoft-edge-stable",
    "microsoft edge",
    "brave",
    "brave-browser",
    "brave browser",
    "vivaldi",
    "vivaldi-stable",
    "arc",
}

_EXEC_MAGIC_MACHO = {
    b"\xcf\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xce",
    b"\xca\xfe\xba\xbe",
    b"\xbe\xba\xfe\xca",
}


def _is_binary_executable(p: Path) -> bool:
    """True when the file starts with a native executable magic (PE / ELF / Mach-O)."""
    try:
        with open(p, "rb") as f:
            head = f.read(4)
    except OSError:
        return False
    if head[:2] == b"MZ":
        return True
    if head == b"\x7fELF":
        return True
    return head in _EXEC_MAGIC_MACHO


def _resolve_linux_wrapper_script(p: Path, depth: int = 0) -> Optional[Path]:
    """Debian/Ubuntu ship /usr/bin/google-chrome as a shell wrapper exec'ing the real binary."""
    if depth > 3:
        return None
    try:
        text = p.read_text(encoding="utf-8", errors="ignore")[:8192]
    except OSError:
        return None
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("exec") or "chrome" not in line.lower():
            continue
        for tok in re.findall(r'"([^"]+)"', line) + line.split():
            tok = tok.strip('"\'')
            if not tok or tok.startswith("-") or tok in ("exec", "chrome"):
                continue
            cand = tok.replace("$HERE", str(p.parent)).replace("${HERE}", str(p.parent))
            cand = cand.replace("$DIR", str(p.parent)).replace("${DIR}", str(p.parent))
            cp = Path(cand)
            if not cp.is_absolute():
                cp = p.parent / cand
            if not cp.exists():
                continue
            if _is_binary_executable(cp):
                return cp
            nested = _resolve_linux_wrapper_script(cp, depth + 1)
            if nested is not None:
                return nested
    return None


def _has_browser_artifacts(exe: Path) -> bool:
    """Chromium installs ship resources.pak / icudtl.dat next to the exe or in a versioned child dir.

    macOS app bundles keep them inside Contents/Frameworks/*.framework instead.
    """
    markers = ("resources.pak", "icudtl.dat")
    try:
        base = exe.parent
        if all((base / m).exists() for m in markers):
            return True
        for sub in base.iterdir():
            if sub.is_dir() and all((sub / m).exists() for m in markers):
                return True
        # macOS .app bundle: .../Foo.app/Contents/MacOS/Foo
        if base.name == "MacOS" and base.parent.name == "Contents":
            fw = base.parent / "Frameworks"
            if (base.parent / "Info.plist").exists() and fw.is_dir():
                for sub in fw.iterdir():
                    if sub.is_dir() and sub.name.endswith(".framework"):
                        return True
    except OSError:
        return False
    return False


def _is_chromium_executable(path: str) -> bool:
    """Validate that a launch target is a real Chromium-family browser binary.

    Checks, in order: allowed executable name, native binary magic (PE/ELF/Mach-O;
    Linux shell wrappers are resolved to the binary they exec), and Chromium
    resource artifacts (resources.pak + icudtl.dat) next to the exe or in a
    versioned child directory. Rejects cmd.exe / python.exe / sh and any
    non-browser file merely named like chrome*.
    """
    try:
        p = Path(path)
        if not p.is_file():
            return False
        name = p.name.lower()
        if name.endswith(".exe"):
            name = name[:-4]
        if name not in _CHROMIUM_BINARY_NAMES and not name.startswith(
            ("chrome", "chromium", "msedge", "brave", "vivaldi")
        ):
            return False
        real = p
        if not _is_binary_executable(p):
            # Allow distro wrapper scripts only when they exec a real browser binary.
            if sys.platform == "win32":
                return False
            resolved = _resolve_linux_wrapper_script(p)
            if resolved is None:
                return False
            real = resolved
        return _has_browser_artifacts(real)
    except OSError:
        return False


def get_chrome_exe(custom_path: Optional[str] = None) -> str:
    """Detect installed Chromium-based browser across Windows, macOS, and Linux."""
    if not custom_path:
        custom_path = load_settings().get("browser_executable", "")
    if custom_path and os.path.exists(custom_path):
        return custom_path

    detected = detect_installed_browsers()
    return detected[0]["path"] if detected else ""


_BROWSER_VERSION_CACHE: Dict[str, tuple] = {}


def detect_browser_version(exe_path: str) -> str:
    """Return the real full version (e.g. 158.0.8127.108) of a Chromium binary.

    Runs `<exe> --version` once per binary mtime so generated UAs can match the
    kernel that actually sends the TLS ClientHello (UA-vs-TLS version mismatch
    is a known bot-detection signal).
    """
    if not exe_path:
        return ""
    try:
        mtime = os.path.getmtime(exe_path)
    except OSError:
        return ""
    cached = _BROWSER_VERSION_CACHE.get(exe_path)
    if cached and cached[0] == mtime:
        return cached[1]
    version = ""
    try:
        kwargs: Dict[str, Any] = {"capture_output": True, "text": True, "timeout": 5}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        res = subprocess.run([exe_path, "--version"], **kwargs)
        m = re.search(r"(\d+\.\d+\.\d+\.\d+)", (res.stdout or "") + " " + (res.stderr or ""))
        if m:
            version = m.group(1)
    except Exception:
        version = ""
    if not version:
        # Some builds (e.g. Clearcote) launch a full browser on --version and hang;
        # fall back to the versioned manifest shipped next to the executable.
        try:
            for entry in os.listdir(os.path.dirname(exe_path)):
                m = re.fullmatch(r"(\d+\.\d+\.\d+\.\d+)\.manifest", entry)
                if m:
                    version = m.group(1)
                    break
        except OSError:
            pass
    _BROWSER_VERSION_CACHE[exe_path] = (mtime, version)
    return version


def ua_for_kernel(os_type: str, version: str) -> str:
    """Build a UA string whose Chrome version equals the real kernel version."""
    if not version:
        return ""
    if os_type == "Mac":
        return (
            f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{version} Safari/537.36"
        )
    return (
        f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/{version} Safari/537.36"
    )


def host_build_number() -> str:
    """Windows build number (e.g. 26100) for UA-CH platformVersion; empty elsewhere."""
    if sys.platform != "win32":
        return ""
    try:
        return str(platform.win32_ver()[1]).split(".")[-1]
    except Exception:
        return ""


# ----------------- Models -----------------
class EnvironmentConfig(BaseModel):
    os: Optional[str] = "Windows"
    ua: Optional[str] = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    screen: Optional[str] = "1920x1080"
    lang: Optional[str] = "en-US,en;q=0.9"
    timezone: Optional[str] = "Auto"
    canvas_noise: Optional[bool] = True
    webgl_vendor: Optional[str] = "Google Inc. (NVIDIA)"
    audio_noise: Optional[bool] = True
    webrtc: Optional[str] = "disable_non_proxied_udp"
    hardware_concurrency: Optional[int] = 8
    device_memory: Optional[int] = 8


class ProfileItem(BaseModel):
    id: Optional[str] = None
    name: str
    group: Optional[str] = "默认"
    category: Optional[str] = "web"
    start_url: Optional[str] = "https://example.com"
    username: Optional[str] = ""
    password: Optional[str] = ""
    twofa_secret: Optional[str] = ""
    proxy_mode: Optional[str] = "direct"  # direct | custom
    proxy_server: Optional[str] = ""
    browser_executable: Optional[str] = ""
    extensions_dir: Optional[str] = ""
    extra_urls: Optional[str] = ""
    extra_args: Optional[str] = ""
    inject_js_fingerprint: Optional[bool] = True
    humanize_input: Optional[bool] = False
    environment: Optional[EnvironmentConfig] = None
    user_data_dir: Optional[str] = ""
    notes: Optional[str] = ""


class BatchGenerateRequest(BaseModel):
    count: int = 5
    group: Optional[str] = "批量生成"
    category: Optional[str] = "web"
    start_url: Optional[str] = "https://example.com"
    os_type: Optional[str] = "Auto"


@app.post("/api/profiles/batch-generate")
async def batch_generate_profiles(req: BatchGenerateRequest):
    """Generate N profiles with unique (os, screen, lang, timezone, ua) combos."""
    err = _profiles_corrupt_error()
    if err:
        return err
    if vault.status()["locked"]:
        return _locked_error()
    n = max(1, min(int(req.count or 1), 200))
    combos = set()
    async with profiles_lock:
        profiles = load_profiles()
        for p in profiles:
            e = p.get("environment") or {}
            combos.add((e.get("os"), e.get("screen"), e.get("lang"), e.get("timezone"), e.get("ua")))
        created = []
        attempts = 0
        while len(created) < n and attempts < n * 50:
            attempts += 1
            env = generate_random_environment(req.os_type or "Auto")
            key = (env.os, env.screen, env.lang, env.timezone, env.ua)
            if key in combos:
                # vary timezone/screen to avoid collision
                env.screen = random.choice(["1920x1080", "1440x900", "1536x864", "1680x1050", "2560x1440"])
                env.timezone = random.choice(TIMEZONE_PRESETS[1:])
                key = (env.os, env.screen, env.lang, env.timezone, env.ua)
                if key in combos:
                    continue
            combos.add(key)
            new_id = generate_next_id(profiles)
            rel_dir = _portable_rel_path(new_id)
            (APP_DIR / rel_dir).mkdir(parents=True, exist_ok=True)
            item = {
                "id": new_id,
                "name": f"Gen-{new_id}",
                "group": req.group or "批量生成",
                "category": req.category or "web",
                "start_url": req.start_url or "https://example.com",
                "username": "", "password": "", "twofa_secret": "",
                "proxy_mode": "direct", "proxy_server": "",
                "browser_executable": "", "extensions_dir": "", "extra_urls": "", "extra_args": "",
                "environment": env.model_dump(),
                "user_data_dir": rel_dir,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "last_used": None, "notes": "批量生成",
            }
            profiles.append(item)
            created.append(item)
        save_profiles(profiles)
    return {"success": True, "count": len(created), "profiles": created}


class BatchImportRequest(BaseModel):
    raw_text: str
    group: Optional[str] = "批量导入"
    category: Optional[str] = "web"
    start_url: Optional[str] = "https://example.com"
    proxy_mode: Optional[str] = "direct"
    proxy_server: Optional[str] = ""
    proxy_pool_text: Optional[str] = ""
    skip_duplicates: Optional[bool] = True
    os_type: Optional[str] = "Auto"


class BatchActionRequest(BaseModel):
    ids: List[str]
    purge_data: Optional[bool] = False


class BatchUpdateRequest(BaseModel):
    ids: List[str]
    group: Optional[str] = None
    category: Optional[str] = None
    proxy_mode: Optional[str] = None
    proxy_server: Optional[str] = None
    start_url: Optional[str] = None
    timezone: Optional[str] = None
    browser_executable: Optional[str] = None
    randomize_environment: Optional[bool] = False


class ActionRequest(BaseModel):
    id: str
    url: Optional[str] = ""


class HumanInputRequest(BaseModel):
    action: str  # click | type | scroll | move
    x: Optional[float] = None
    y: Optional[float] = None
    x0: Optional[float] = None
    y0: Optional[float] = None
    text: Optional[str] = ""
    delta_y: Optional[float] = 0
    humanize: Optional[bool] = None


class GeoCheckRequest(BaseModel):
    proxy_server: Optional[str] = ""
    lang: Optional[str] = ""
    timezone: Optional[str] = "Auto"


class ProxyTestRequest(BaseModel):
    proxy_server: str


class ExportRequest(BaseModel):
    ids: Optional[List[str]] = None
    format: Optional[str] = "text"


class ImportJsonRequest(BaseModel):
    profiles: List[dict]
    overwrite_existing: Optional[bool] = False


class VaultPasswordRequest(BaseModel):
    password: str


class VaultChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class TileWindowsRequest(BaseModel):
    cols: Optional[int] = 0
    screen_width: Optional[int] = 1920
    screen_height: Optional[int] = 1040


class CookieImportRequest(BaseModel):
    cookies: List[dict]


# ----------------- Runtime Tracking -----------------
running_processes: Dict[str, Dict[str, Any]] = {}
RUNNING_FILE = DATA_DIR / "running.json"


def _save_running_registry() -> None:
    try:
        data = {pid: {"pid": info.get("pid"), "port": info.get("port"), "profile_dir": info.get("profile_dir"),
                      "start_time": info.get("start_time"), "browser_executable": info.get("browser_executable")}
                for pid, info in running_processes.items() if info.get("pid")}
        _write_json_atomic(RUNNING_FILE, data)
    except Exception:
        pass


def _pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return False
            ctypes.windll.kernel32.CloseHandle(h)
            return True
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _restore_running_registry() -> None:
    """After a backend restart, re-adopt browser windows that are still alive."""
    if not RUNNING_FILE.exists():
        return
    try:
        data = json.loads(RUNNING_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return
    except Exception:
        return
    for pid_str, info in data.items():
        try:
            pid = int(info.get("pid") or 0)
            port = int(info.get("port") or 0)
        except (TypeError, ValueError):
            continue
        if pid and port and _pid_alive(pid):
            # CDP port must also answer; if not, the pid was reused by another process.
            version = http_get_json_local(f"http://127.0.0.1:{port}/json/version", 0.8)
            if not version:
                continue
            running_processes[pid_str] = {
                "proc": None,
                "pid": pid,
                "port": port,
                "profile_dir": info.get("profile_dir", ""),
                "start_time": info.get("start_time", time.time()),
                "browser_executable": info.get("browser_executable", ""),
            }
last_ui_heartbeat: float = time.time()
profiles_lock = asyncio.Lock()
_COOKIE_CACHE: Dict[str, Dict[str, Any]] = {}
_SUMMARY_CACHE: Dict[str, Dict[str, Any]] = {}
_SUMMARY_TTL = 15.0  # seconds; /api/profiles is polled every 3s by the UI


def _profile_cookies_summary_cached(profile_id: str, profile_dir: Path) -> Dict[str, Any]:
    now = time.time()
    cached = _SUMMARY_CACHE.get(profile_id)
    if cached and now - cached["at"] < _SUMMARY_TTL:
        return cached["value"]
    value = get_profile_cookies_summary(profile_dir)
    _SUMMARY_CACHE[profile_id] = {"at": now, "value": value}
    return value


# ----------------- Helpers -----------------
def _resolve_extension_dirs(raw_paths: str) -> List[str]:
    if not raw_paths or not raw_paths.strip():
        return []
    out: List[str] = []
    seen = set()
    tokens = [t.strip() for t in raw_paths.replace("\n", ",").replace(";", ",").split(",") if t.strip()]
    for tok in tokens:
        p = Path(tok)
        if not p.is_absolute():
            p = (APP_DIR / tok).resolve()
        if not p.exists() or not p.is_dir():
            continue
        if (p / "manifest.json").exists():
            s = str(p.resolve())
            if s not in seen:
                seen.add(s)
                out.append(s)
        else:
            for sub in sorted(p.iterdir()):
                if sub.is_dir() and (sub / "manifest.json").exists():
                    s = str(sub.resolve())
                    if s not in seen:
                        seen.add(s)
                        out.append(s)
    return out


def default_os_for_host() -> str:
    return "Mac" if sys.platform == "darwin" else "Windows"


def _default_kernel_version() -> str:
    """Version of the default browser kernel, used to keep generated UAs coherent."""
    try:
        exe = get_chrome_exe("")
        return detect_browser_version(exe) if exe else ""
    except Exception:
        return ""


def generate_random_environment(os_type: str = "Auto", browser_version: str = "") -> EnvironmentConfig:
    if os_type in ("Auto", "", None):
        os_type = default_os_for_host()
    elif os_type == "Random":
        os_type = random.choice(["Windows", "Mac"])

    screens = ["1920x1080", "1920x1080", "1440x900", "1536x864", "1680x1050", "2560x1440"]
    # Prefer the real kernel version so UA / UA-CH / TLS ClientHello agree on one version.
    if not browser_version:
        browser_version = _default_kernel_version()
    if browser_version:
        ver = browser_version
    else:
        chrome_versions = [
            "129.0.6668.100",
            "130.0.6723.92",
            "131.0.6778.86",
            "132.0.6834.110",
            "133.0.6943.54",
        ]
        ver = random.choice(chrome_versions)

    if os_type == "Mac":
        ua = (
            f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{ver} Safari/537.36"
        )
        webgl_vendors = [
            "Google Inc. (Apple M1)",
            "Google Inc. (Apple M2)",
            "Google Inc. (Apple M3)",
        ]
    else:
        os_type = "Windows"
        ua = (
            f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{ver} Safari/537.36"
        )
        webgl_vendors = [
            "Google Inc. (NVIDIA)",
            "Google Inc. (Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0)",
            "Google Inc. (AMD Radeon RX 6700 XT Direct3D11 vs_5_0 ps_5_0)",
            "Google Inc. (NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0)",
        ]

    return EnvironmentConfig(
        os=os_type,
        ua=ua,
        screen=random.choice(screens),
        lang="en-US,en;q=0.9",
        timezone="Auto",
        canvas_noise=True,
        webgl_vendor=random.choice(webgl_vendors),
        audio_noise=True,
        webrtc="disable_non_proxied_udp",
        hardware_concurrency=random.choice([4, 8, 8, 12, 16]),
        device_memory=random.choice([8, 8, 16]),
    )


def _portable_rel_path(profile_id: str) -> str:
    return f"data/profiles/profile_{profile_id}"


def _is_abs_path(raw_path: str) -> bool:
    if not raw_path:
        return False
    if raw_path.startswith("/") or raw_path.startswith("\\"):
        return True
    if len(raw_path) >= 3 and raw_path[1] == ":" and raw_path[2] in ("\\", "/"):
        return True
    return False


def get_profile_data_dir(profile_id: str, custom_path: Optional[str] = "") -> Path:
    if custom_path:
        norm = custom_path.replace("\\", "/")
        if not _is_abs_path(custom_path):
            p = (APP_DIR / norm).resolve()
            p.mkdir(parents=True, exist_ok=True)
            return p
        p = Path(custom_path)
        if p.exists():
            return p
    target = (PROFILES_DIR / f"profile_{profile_id}").resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target


def clean_profile_locks(profile_dir: Path):
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket", "lockfile"):
        f = profile_dir / name
        if f.exists() or f.is_symlink():
            try:
                f.unlink()
            except Exception:
                pass


def _is_port_free(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", port))
            return True
    except OSError:
        return False


def allocate_debug_port(preferred_base: int = 9400) -> int:
    used_ports = {
        info.get("port")
        for info in running_processes.values()
        if info.get("proc") and info["proc"].poll() is None
    }
    for candidate in range(preferred_base, preferred_base + 500):
        if candidate not in used_ports and _is_port_free(candidate):
            return candidate
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get_profile_cookies_summary(profile_dir: Path) -> Dict[str, Any]:
    """Read local SQLite cookie counts and domains with fast lock pre-check and mtime cache."""
    total = 0
    domains: Dict[str, int] = {}

    for sub in ["Default", ""]:
        for name in ["Cookies", "Network/Cookies"]:
            p = profile_dir / sub / name if sub else profile_dir / name
            if not p.exists():
                continue
            try:
                st = p.stat()
                cache_key = str(p)
                sig = (st.st_mtime_ns, st.st_size)
                cached = _COOKIE_CACHE.get(cache_key)
                if cached and cached["sig"] == sig:
                    total += cached["total"]
                    for k, v in cached["domains"].items():
                        domains[k] = domains.get(k, 0) + v
                    continue

                try:
                    with open(p, "rb") as test_f:
                        test_f.read(1)
                except PermissionError:
                    if cached:
                        total += cached["total"]
                        for k, v in cached["domains"].items():
                            domains[k] = domains.get(k, 0) + v
                    continue

                file_total = 0
                file_domains: Dict[str, int] = {}
                conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=0.15)
                cur = conn.cursor()
                cur.execute("SELECT host_key, count(*) FROM cookies GROUP BY host_key ORDER BY count(*) DESC LIMIT 40")
                for host, cnt in cur.fetchall():
                    file_domains[host] = file_domains.get(host, 0) + cnt
                    file_total += cnt
                conn.close()

                _COOKIE_CACHE[cache_key] = {"sig": sig, "total": file_total, "domains": file_domains}
                total += file_total
                for k, v in file_domains.items():
                    domains[k] = domains.get(k, 0) + v
            except Exception:
                pass

    return {"total": total, "domains": domains}


def _strip_transient_fields(prof: dict) -> dict:
    return {k: v for k, v in prof.items() if k not in TRANSIENT_PROFILE_KEYS}


def _normalize_profile_paths(profiles: List[dict]) -> bool:
    changed = False
    for p in profiles:
        pid_str = str(p.get("id", ""))
        if not pid_str:
            continue
        raw_dir = p.get("user_data_dir", "") or ""
        if not raw_dir or (_is_abs_path(raw_dir) and not Path(raw_dir).exists()):
            rel = _portable_rel_path(pid_str)
            (APP_DIR / rel).mkdir(parents=True, exist_ok=True)
            p["user_data_dir"] = rel
            changed = True
        env = p.get("environment")
        if isinstance(env, dict) and "timezone" not in env:
            env["timezone"] = "Auto"
            changed = True
        if "browser_executable" not in p:
            p["browser_executable"] = ""
            changed = True
    return changed


def _mark_profiles_corrupt(reason: str) -> None:
    global _PROFILES_CORRUPT_ERROR
    backup = None
    try:
        if PROFILES_FILE.exists():
            backup = PROFILES_FILE.with_name(f"profiles.json.corrupt-{datetime.now().strftime('%Y%m%d%H%M%S')}")
            shutil.copy2(PROFILES_FILE, backup)
    except OSError:
        backup = None
    _PROFILES_CORRUPT_ERROR = (
        f"profiles.json 无法解析（{reason}）。原文件已备份为 {backup.name if backup else '（备份失败）'}，"
        "在修复或移走该文件前拒绝读写配置，以免覆盖原数据。"
    )


def _profiles_corrupt_error() -> Optional[dict]:
    if _PROFILES_CORRUPT_ERROR:
        return {"success": False, "error": _PROFILES_CORRUPT_ERROR}
    return None


def load_raw_profiles() -> List[dict]:
    global _PROFILES_CORRUPT_ERROR
    if not PROFILES_FILE.exists():
        save_raw_profiles([])
        return []
    try:
        with open(PROFILES_FILE, "r", encoding="utf-8") as f:
            profiles = json.load(f)
    except Exception as e:
        _mark_profiles_corrupt(f"JSON 解析失败: {e}")
        return []
    if not isinstance(profiles, list):
        _mark_profiles_corrupt("顶层不是数组")
        return []
    _PROFILES_CORRUPT_ERROR = None
    if _normalize_profile_paths(profiles):
        save_raw_profiles(profiles)
    return profiles


def save_raw_profiles(profiles: List[dict]):
    if _PROFILES_CORRUPT_ERROR:
        raise PermissionError(_PROFILES_CORRUPT_ERROR)
    cleaned = [_strip_transient_fields(p) for p in profiles]
    _write_json_atomic(PROFILES_FILE, cleaned)


def load_profiles() -> List[dict]:
    raw = load_raw_profiles()
    return [vault.decrypt_profile(p) for p in raw]


def save_profiles(profiles: List[dict]):
    if _PROFILES_CORRUPT_ERROR:
        raise PermissionError(_PROFILES_CORRUPT_ERROR)
    if vault.is_enabled() and not vault.is_unlocked():
        raise PermissionError("本地保险库已锁定，请先解锁后再保存修改")
    cleaned = [_strip_transient_fields(p) for p in profiles]
    if vault.is_enabled() and vault.is_unlocked():
        cleaned = [vault.encrypt_profile(p) for p in cleaned]
    elif not _plaintext_secrets_allowed():
        if any(_has_secret_fields(p) for p in cleaned):
            raise PermissionError("保险库未启用且未允许明文保存敏感字段，已拒绝写入 profiles.json")
    _write_json_atomic(PROFILES_FILE, cleaned)


_EXTRA_ARGS_BLOCKED_PREFIXES = (
    "--user-data-dir",
    "--remote-debugging-port",
    "--remote-debugging-address",
    "--remote-debugging-pipe",
    "--proxy-server",
    "--load-extension",
    "--disable-extensions",
    "--profile-directory",
    "--headless",
)


def _validate_extra_args(raw: str) -> Optional[str]:
    """Return an error message if extra_args tries to override core launch flags."""
    try:
        toks = shlex.split(raw or "", posix=(sys.platform != "win32"))
    except Exception as e:
        return f"附加启动参数解析失败: {e}"
    for tok in toks:
        if not tok.startswith("--"):
            continue
        key = tok.split("=", 1)[0].lower()
        if key in _EXTRA_ARGS_BLOCKED_PREFIXES:
            return f"附加启动参数不允许覆盖核心参数: {key}"
    return None


def _augment_extra_args(tokens: List[str]) -> List[str]:
    """Append `--disable-spoofing=canvas` when an external kernel fingerprint engine is on.

    fingerprint-chromium v150 (Windows, tested 2026-12-22/23) hangs on
    toDataURL/getImageData when its canvas spoofing is active on this host —
    the hang reproduces with the kernel's `--fingerprint` flag alone (no CDP
    injection), and disappears with `--disable-spoofing=canvas`. Unknown
    switches are ignored by other Chromium builds, so this is safe for
    Clearcote-style flags too.
    """
    if not any(t.split("=", 1)[0].lower() == "--fingerprint" for t in tokens):
        return list(tokens)
    out: List[str] = []
    saw_disable = False
    for t in tokens:
        if t.split("=", 1)[0].lower() == "--disable-spoofing":
            saw_disable = True
            vals = [v for v in t.split("=", 1)[1].split(",") if v]
            if "canvas" not in vals:
                vals.append("canvas")
            t = "--disable-spoofing=" + ",".join(vals)
        out.append(t)
    if not saw_disable:
        out.append("--disable-spoofing=canvas")
    return out


def _locked_error() -> dict:
    return {"success": False, "error": "本地保险库已锁定，请先在侧边栏输入主密码解锁后再执行此操作"}


def _plaintext_secrets_allowed() -> bool:
    return bool(load_settings().get("allow_plaintext_secrets", False))


def _plaintext_blocked_error() -> dict:
    return {
        "success": False,
        "error": "保险库未启用：明文保存密码/2FA/代理凭据已被默认禁止。请先开启主密码加密（侧边栏「本地保险库」），或在设置中显式勾选「允许明文保存敏感字段」。",
    }


def _has_secret_fields(p: dict) -> bool:
    return any(str(p.get(f) or "").strip() for f in ("password", "twofa_secret", "proxy_server"))


def generate_next_id(profiles: List[dict]) -> str:
    existing = {str(p.get("id")) for p in profiles}
    max_num = 0
    for eid in existing:
        if eid.isdigit():
            max_num = max(max_num, int(eid))
    candidate = max_num + 1
    while str(candidate) in existing:
        candidate += 1
    return str(candidate)


def calculate_totp(secret: str) -> dict:
    clean_secret = (secret or "").strip().replace(" ", "").upper()
    if not clean_secret:
        return {"code": "", "remaining": 0, "error": "密钥为空"}
    try:
        remaining = 30 - (int(time.time()) % 30)
        if pyotp:
            code = pyotp.TOTP(clean_secret).now()
            return {"code": code, "remaining": remaining}
        import base64
        import hashlib
        import hmac
        import struct

        padding = len(clean_secret) % 8
        if padding:
            clean_secret += "=" * (8 - padding)
        key = base64.b32decode(clean_secret, casefold=True)
        t = int(time.time() // 30)
        msg = struct.pack(">Q", t)
        h = hmac.new(key, msg, hashlib.sha1).digest()
        o = h[19] & 15
        token = (struct.unpack(">I", h[o : o + 4])[0] & 0x7FFFFFFF) % 1000000
        return {"code": f"{token:06d}", "remaining": remaining}
    except Exception as e:
        return {"code": "", "remaining": 0, "error": str(e)}


def _refresh_process_states(profiles: List[dict]) -> int:
    active_count = 0
    for p in profiles:
        pid_str = str(p.get("id"))
        if pid_str in running_processes:
            info = running_processes[pid_str]
            proc: subprocess.Popen = info.get("proc")
            if proc and proc.poll() is None:
                p["is_running"] = True
                p["pid"] = proc.pid
                p["port"] = info.get("port")
                active_count += 1
            elif proc is None and _pid_alive(int(info.get("pid") or 0)):
                p["is_running"] = True
                p["pid"] = info.get("pid")
                p["port"] = info.get("port")
                active_count += 1
            else:
                running_processes.pop(pid_str, None)
                p["is_running"] = False
        else:
            p["is_running"] = False
    return active_count


# Exit-IP geo consistency hints (cache only; never blocks /api/profiles, never mutates profiles).
_GEO_HINT_CACHE: Dict[str, Dict[str, Any]] = {}
_GEO_HINT_LOCK = threading.Lock()
_GEO_HINT_TTL = 600.0


def _compute_geo_hint(profile: dict) -> Optional[dict]:
    """Query exit IP geo for a profile and compare with its timezone/language."""
    try:
        proxy = (profile.get("proxy_server") or "").strip() if profile.get("proxy_mode") == "custom" else ""
        geo = fetch_exit_geo(proxy)
        if not geo.get("success"):
            return None
        env = profile.get("environment") or {}
        res = check_locale_geo_consistency(env.get("lang", ""), env.get("timezone", "Auto"), geo)
        res["at"] = time.time()
        return res
    except Exception:
        return None


def _refresh_geo_hint_async(profile_id: str, profile_snapshot: dict) -> None:
    res = _compute_geo_hint(profile_snapshot)
    if res is not None:
        with _GEO_HINT_LOCK:
            _GEO_HINT_CACHE[str(profile_id)] = res


def _get_geo_hint(profile_id: str) -> Optional[dict]:
    with _GEO_HINT_LOCK:
        cached = _GEO_HINT_CACHE.get(str(profile_id))
    if cached and time.time() - cached.get("at", 0) < _GEO_HINT_TTL:
        return {k: v for k, v in cached.items() if k != "at"}
    return None


def _spawn_cdp_env_task(port: int, pid_str: str, env_cfg: dict, proc: subprocess.Popen):
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(maintain_cdp_environment(port, pid_str, env_cfg, proc))
    except RuntimeError:
        def _runner():
            asyncio.run(maintain_cdp_environment(port, pid_str, env_cfg, proc))
        threading.Thread(target=_runner, daemon=True).start()


async def _open_tab_via_cdp(port: int, url: str) -> bool:
    info = await asyncio.to_thread(http_get_json_local, f"http://127.0.0.1:{port}/json/version", 0.8)
    ws_url = info.get("webSocketDebuggerUrl") if info else None
    if not ws_url:
        return False
    client = AsyncCDPClient(ws_url)
    try:
        await client.connect(timeout=2.0)
        await client.call("Target.createTarget", {"url": url}, timeout=2.0)
        return True
    except Exception:
        return False
    finally:
        await client.close()


_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}


# ----------------- Pages & Health -----------------
@app.get("/")
def get_workbench():
    index_path = STATIC_DIR / "index.html"
    if index_path.exists():
        # Inject the per-launch API token into the UI shell so every /api/* fetch can authenticate.
        html = index_path.read_text(encoding="utf-8")
        html = html.replace("__MPBH_API_TOKEN__", json.dumps(API_TOKEN)[1:-1])
        return HTMLResponse(html, headers=_NO_CACHE_HEADERS)
    return HTMLResponse("<h2>MultiProfile Browser Hub v2.5 is ready.</h2>")


@app.get("/test-env")
def get_test_env_page():
    page_path = STATIC_DIR / "test_env.html"
    if page_path.exists():
        return FileResponse(page_path, headers=_NO_CACHE_HEADERS)
    return HTMLResponse("<h2>Environment Self-Test page not found.</h2>", status_code=404)


@app.get("/api/health")
def health_check():
    return {
        "success": True,
        "app_id": "multiprofile-browser-hub",
        "version": APP_VERSION,
        "vault": vault.status(),
    }


@app.post("/api/ui/heartbeat")
def ui_heartbeat():
    global last_ui_heartbeat
    last_ui_heartbeat = time.time()
    return {"success": True}


# ----------------- Vault Encryption Routes -----------------
@app.get("/api/vault/status")
def get_vault_status():
    return {"success": True, **vault.status()}


@app.post("/api/vault/setup")
async def setup_vault(req: VaultPasswordRequest):
    if vault.is_enabled():
        return {"success": False, "error": "本地保险库已启用加密，如需重设请先关闭加密"}
    async with profiles_lock:
        raw = load_raw_profiles()
        try:
            vault.setup(req.password)
        except ValueError as e:
            return {"success": False, "error": str(e)}
        save_profiles(raw)
    return {"success": True, "vault": vault.status(), "message": "已启用主密码加密，所有敏感字段已自动加密落盘"}


@app.post("/api/vault/unlock")
def unlock_vault(req: VaultPasswordRequest):
    if not vault.is_enabled():
        return {"success": True, "vault": vault.status()}
    if not vault.unlock(req.password):
        return {"success": False, "error": "主密码不正确，请重试"}
    return {"success": True, "vault": vault.status(), "message": "保险库已解锁"}


@app.post("/api/vault/lock")
def lock_vault():
    if not vault.is_enabled():
        return {"success": False, "error": "尚未启用保险库加密"}
    vault.lock()
    return {"success": True, "vault": vault.status(), "message": "保险库已锁定"}


@app.post("/api/vault/disable")
async def disable_vault(req: VaultPasswordRequest):
    if not vault.is_enabled():
        return {"success": True, "vault": vault.status()}
    if not vault.unlock(req.password):
        return {"success": False, "error": "主密码不正确，无法关闭加密"}
    async with profiles_lock:
        decrypted = load_profiles()
        if any(_has_secret_fields(p) for p in decrypted) and not _plaintext_secrets_allowed():
            return {"success": False, "error": "profiles 中仍有密码/2FA/代理凭据：关闭加密会明文落盘。请先在设置中显式允许明文保存敏感字段，或先清空这些字段再关闭加密。"}
        vault.disable()
        save_raw_profiles(decrypted)
    return {"success": True, "vault": vault.status(), "message": "已关闭主密码加密并恢复明文存储"}


@app.post("/api/vault/change-password")
async def change_vault_password(req: VaultChangePasswordRequest):
    if not vault.is_enabled():
        return {"success": False, "error": "尚未启用保险库加密，请先开启主密码加密"}
    if len(req.new_password or "") < MIN_MASTER_PASSWORD_LEN:
        return {"success": False, "error": f"新主密码长度至少需要 {MIN_MASTER_PASSWORD_LEN} 个字符"}
    if not vault.unlock(req.old_password):
        return {"success": False, "error": "原主密码不正确"}
    async with profiles_lock:
        decrypted = load_profiles()
        try:
            vault.setup(req.new_password)
        except ValueError as e:
            return {"success": False, "error": str(e)}
        save_profiles(decrypted)
    return {"success": True, "vault": vault.status(), "message": "主密码已更换并重新加密所有敏感凭据"}


# ----------------- System & Browser Discovery -----------------
def _extensions_allowed_roots() -> List[str]:
    """Trusted roots for extension scanning: configured extensions_dir + APP_DIR/extensions."""
    roots = []
    configured = (load_settings().get("extensions_dir") or "").strip()
    if configured:
        p = Path(configured)
        if not p.is_absolute():
            p = APP_DIR / p
        roots.append(os.path.realpath(str(p)))
    roots.append(os.path.realpath(str(APP_DIR / "extensions")))
    return roots


def _is_within(path_real: str, root_real: str) -> bool:
    try:
        return os.path.commonpath([path_real, root_real]) == root_real
    except ValueError:
        return False


@app.get("/api/extensions/scan")
def scan_extensions(dir_path: str = Query("")):
    """List unpacked Chromium extensions (manifest.json) under a trusted root.

    dir_path is constrained to the configured extensions_dir (or APP_DIR/extensions
    when no dir_path given); absolute paths and symlink escapes outside those
    roots are rejected.
    """
    raw = (dir_path or "").strip()
    roots = _extensions_allowed_roots()
    if raw:
        candidate = Path(raw)
        if candidate.is_absolute():
            real = os.path.realpath(str(candidate))
            if not any(_is_within(real, r) for r in roots):
                return {"success": False, "error": "目录不在允许的扩展根目录内"}
        else:
            base_dir = roots[0] if roots else os.path.realpath(str(APP_DIR / "extensions"))
            real = os.path.realpath(str(Path(base_dir) / raw))
            if not any(_is_within(real, r) for r in roots):
                return {"success": False, "error": "目录不在允许的扩展根目录内"}
    else:
        configured = (load_settings().get("extensions_dir") or "").strip()
        if not configured:
            return {"success": False, "error": "未指定扩展目录（可设置全局 extensions_dir 或传入 dir_path）"}
        real = os.path.realpath(configured if os.path.isabs(configured) else str(APP_DIR / configured))
        if not any(_is_within(real, r) for r in roots):
            return {"success": False, "error": "目录不在允许的扩展根目录内"}
    base = Path(real)
    if not base.exists() or not base.is_dir():
        return {"success": False, "error": f"目录不存在: {base}"}
    found = []
    candidates = [base] if (base / "manifest.json").exists() else sorted(p for p in base.iterdir() if p.is_dir())
    for d in candidates:
        d_real = os.path.realpath(str(d))
        if not any(_is_within(d_real, r) for r in roots):
            continue
        mf = Path(d_real) / "manifest.json"
        if not mf.exists():
            continue
        try:
            data = json.loads(mf.read_text(encoding="utf-8"))
            found.append({
                "path": d_real,
                "name": data.get("name", d.name),
                "version": data.get("version", ""),
                "manifest_version": data.get("manifest_version", 0),
                "permissions": data.get("permissions", [])[:20],
            })
        except Exception as e:
            found.append({"path": d_real, "name": d.name, "error": str(e)})
    return {"success": True, "extensions": found}


@app.get("/api/proxies/health")
def proxy_health(ids: str = Query("")):
    """Quick proxy connectivity check for profiles with custom proxy (no auto-switch)."""
    profiles = load_profiles()
    id_set = {x.strip() for x in ids.split(",") if x.strip()} if ids else None
    results = []
    for p in profiles:
        if id_set and str(p.get("id")) not in id_set:
            continue
        if (p.get("proxy_mode") or "direct") != "custom" or not (p.get("proxy_server") or "").strip():
            continue
        if p.get("_proxy_server_locked"):
            results.append({"id": p.get("id"), "name": p.get("name"), "success": False, "error": "代理凭据已加密锁定"})
            continue
        res = test_proxy_connectivity(p.get("proxy_server"))
        results.append({"id": p.get("id"), "name": p.get("name"), **res})
    return {"success": True, "results": results}


@app.get("/api/browsers/detected")
def get_detected_browsers():
    return {
        "success": True,
        "browsers": detect_installed_browsers(),
        "timezones": TIMEZONE_PRESETS,
    }


@app.get("/api/status")
def get_system_status():
    profiles = load_raw_profiles()
    active_count = _refresh_process_states(profiles)
    settings = load_settings()
    detected = detect_installed_browsers()
    chrome_exe = get_chrome_exe(settings.get("browser_executable"))
    return {
        "success": True,
        "app_id": "multiprofile-browser-hub",
        "version": APP_VERSION,
        "os": platform.system(),
        "os_release": platform.release(),
        "arch": platform.machine(),
        "python_version": platform.python_version(),
        "total_profiles": len(profiles),
        "profiles_corrupt": bool(_PROFILES_CORRUPT_ERROR),
        "profiles_corrupt_error": _PROFILES_CORRUPT_ERROR or "",
        "active_windows": active_count,
        "chrome_exe": chrome_exe,
        "chrome_available": bool(chrome_exe),
        "chrome_version": detect_browser_version(chrome_exe) if chrome_exe else "",
        "detected_browsers": detected,
        "timezones": TIMEZONE_PRESETS,
        "profiles_dir": str(PROFILES_DIR.resolve()),
        "app_dir": str(APP_DIR),
        "settings": settings,
        "vault": vault.status(),
    }


@app.get("/api/system/diagnostics")
def get_system_diagnostics():
    settings = load_settings()
    chrome_exe = get_chrome_exe(settings.get("browser_executable"))
    return {
        "success": True,
        "version": APP_VERSION,
        "os": platform.system(),
        "platform": sys.platform,
        "machine": platform.machine(),
        "python": sys.executable,
        "python_version": platform.python_version(),
        "app_dir": str(APP_DIR),
        "profiles_dir": str(PROFILES_DIR.resolve()),
        "logs_dir": str(LOGS_DIR.resolve()),
        "chrome_exe": chrome_exe or "未检测到 Chrome / Edge / Chromium",
        "chrome_available": bool(chrome_exe),
        "chrome_version": detect_browser_version(chrome_exe) if chrome_exe else "",
        "detected_browsers": detect_installed_browsers(),
        "pyotp_mode": "pyotp" if pyotp else "builtin-hmac",
        "vault": vault.status(),
    }


# ----------------- Profile CRUD -----------------
@app.get("/api/profiles")
def list_profiles():
    profiles = load_profiles()
    err = _profiles_corrupt_error()
    if err:
        return err
    _refresh_process_states(profiles)
    geo_enabled = bool(load_settings().get("geo_consistency_hint", True))
    for p in profiles:
        pid_str = str(p["id"])
        p_dir = get_profile_data_dir(pid_str, p.get("user_data_dir"))
        summary = _profile_cookies_summary_cached(pid_str, p_dir)
        p["cookies_count"] = summary["total"]
        p["has_data"] = summary["total"] > 0
        sec = p.get("twofa_secret", "")
        p["twofa_info"] = calculate_totp(sec) if sec else None
        p["geo_hint"] = _get_geo_hint(pid_str) if geo_enabled else None
    return {"success": True, "profiles": profiles, "vault": vault.status()}


@app.post("/api/profiles/add")
async def add_profile(req: ProfileItem):
    err = _profiles_corrupt_error()
    if err:
        return err
    if vault.status()["locked"]:
        return _locked_error()
    if not vault.is_enabled() and not _plaintext_secrets_allowed() and any(
        str(getattr(req, f) or "").strip() for f in ("password", "twofa_secret", "proxy_server")
    ):
        return _plaintext_blocked_error()
    err_args = _validate_extra_args(req.extra_args or "")
    if err_args:
        return {"success": False, "error": err_args}
    async with profiles_lock:
        profiles = load_profiles()
        new_id = generate_next_id(profiles)
        rel_dir = _portable_rel_path(new_id)
        (APP_DIR / rel_dir).mkdir(parents=True, exist_ok=True)

        env_cfg = (
            req.environment.model_dump()
            if req.environment
            else generate_random_environment().model_dump()
        )
        default_url = CATEGORY_DEFAULT_URLS.get(req.category or "web", "https://example.com")
        settings = load_settings()

        new_profile = {
            "id": new_id,
            "name": req.name or f"Profile-{new_id}",
            "group": req.group or "默认",
            "category": req.category or "web",
            "start_url": req.start_url or default_url,
            "username": req.username or "",
            "password": req.password or "",
            "twofa_secret": req.twofa_secret or "",
            "proxy_mode": req.proxy_mode or settings.get("default_proxy_mode", "direct"),
            "proxy_server": req.proxy_server or settings.get("default_proxy_server", ""),
            "browser_executable": (req.browser_executable or "").strip(),
            "extensions_dir": (req.extensions_dir or "").strip(),
            "extra_urls": (req.extra_urls or "").strip(),
            "extra_args": (req.extra_args or "").strip(),
            "inject_js_fingerprint": bool(req.inject_js_fingerprint) if req.inject_js_fingerprint is not None else True,
            "humanize_input": bool(req.humanize_input) if req.humanize_input is not None else False,
            "environment": env_cfg,
            "user_data_dir": rel_dir,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "last_used": None,
            "notes": req.notes or "",
        }
        profiles.append(new_profile)
        save_profiles(profiles)
        return {"success": True, "profile": new_profile}


@app.post("/api/profiles/clone")
async def clone_profile(req: ActionRequest):
    err = _profiles_corrupt_error()
    if err:
        return err
    if vault.status()["locked"]:
        return _locked_error()
    async with profiles_lock:
        profiles = load_profiles()
        src = next((p for p in profiles if str(p["id"]) == str(req.id)), None)
        if not src:
            return {"success": False, "error": "源配置不存在"}
        if not vault.is_enabled() and not _plaintext_secrets_allowed() and _has_secret_fields(src):
            return _plaintext_blocked_error()

        new_id = generate_next_id(profiles)
        rel_dir = _portable_rel_path(new_id)
        (APP_DIR / rel_dir).mkdir(parents=True, exist_ok=True)
        os_type = (src.get("environment") or {}).get("os", "Auto")

        cloned = {
            **json.loads(json.dumps(_strip_transient_fields(src))),
            "id": new_id,
            "name": f"{src.get('name', 'Profile')}-Copy",
            "environment": generate_random_environment(os_type).model_dump(),
            "user_data_dir": rel_dir,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "last_used": None,
        }
        profiles.append(cloned)
        save_profiles(profiles)
        return {"success": True, "profile": cloned}


@app.post("/api/profiles/update")
async def update_profile(req: ProfileItem):
    err = _profiles_corrupt_error()
    if err:
        return err
    if vault.status()["locked"]:
        return _locked_error()
    if not req.id:
        return {"success": False, "error": "缺少 profile ID"}
    if not vault.is_enabled() and not _plaintext_secrets_allowed() and any(
        str(getattr(req, f) or "").strip() for f in ("password", "twofa_secret", "proxy_server")
    ):
        return _plaintext_blocked_error()
    err_args = _validate_extra_args(req.extra_args or "")
    if err_args:
        return {"success": False, "error": err_args}

    async with profiles_lock:
        profiles = load_profiles()
        found = False
        for p in profiles:
            if str(p["id"]) == str(req.id):
                p["name"] = req.name
                p["group"] = req.group or p.get("group", "默认")
                p["category"] = req.category or p.get("category", "web")
                p["start_url"] = req.start_url or p.get("start_url", "")
                p["username"] = req.username or ""
                p["password"] = req.password or ""
                p["twofa_secret"] = req.twofa_secret or ""
                p["proxy_mode"] = req.proxy_mode or "direct"
                p["proxy_server"] = req.proxy_server or ""
                p["browser_executable"] = (req.browser_executable or "").strip()
                p["extensions_dir"] = (req.extensions_dir or "").strip()
                p["extra_urls"] = (req.extra_urls or "").strip()
                p["extra_args"] = (req.extra_args or "").strip()
                p["inject_js_fingerprint"] = bool(req.inject_js_fingerprint) if req.inject_js_fingerprint is not None else True
                p["humanize_input"] = bool(req.humanize_input) if req.humanize_input is not None else False
                p["notes"] = req.notes or ""
                if req.environment:
                    p["environment"] = req.environment.model_dump()
                found = True
                break

        if not found:
            return {"success": False, "error": "未找到对应配置"}

        save_profiles(profiles)
        return {"success": True}


@app.post("/api/profiles/batch-update")
async def batch_update_profiles(req: BatchUpdateRequest):
    err = _profiles_corrupt_error()
    if err:
        return err
    if vault.status()["locked"]:
        return _locked_error()
    id_set = {str(x) for x in req.ids}
    async with profiles_lock:
        profiles = load_profiles()
        updated = 0
        for p in profiles:
            if str(p.get("id")) in id_set:
                if req.group is not None and req.group.strip():
                    p["group"] = req.group.strip()
                if req.category is not None and req.category.strip():
                    p["category"] = req.category.strip()
                if req.proxy_mode is not None and req.proxy_mode.strip():
                    p["proxy_mode"] = req.proxy_mode.strip()
                if req.proxy_server is not None:
                    p["proxy_server"] = req.proxy_server.strip()
                if req.start_url is not None and req.start_url.strip():
                    u = req.start_url.strip()
                    if "://" not in u and not u.startswith("about:"):
                        u = f"https://{u}"
                    p["start_url"] = u
                if req.browser_executable is not None:
                    be = req.browser_executable.strip()
                    p["browser_executable"] = "" if be == "__DEFAULT__" else be
                if req.randomize_environment:
                    cur_os = (p.get("environment") or {}).get("os", "Auto")
                    cur_tz = (p.get("environment") or {}).get("timezone", "Auto")
                    new_env = generate_random_environment(cur_os).model_dump()
                    new_env["timezone"] = (req.timezone.strip() if (req.timezone and req.timezone.strip()) else cur_tz)
                    p["environment"] = new_env
                elif req.timezone is not None and req.timezone.strip():
                    if not isinstance(p.get("environment"), dict):
                        p["environment"] = generate_random_environment().model_dump()
                    p["environment"]["timezone"] = req.timezone.strip()
                updated += 1
        save_profiles(profiles)
        return {"success": True, "updated": updated}


@app.get("/api/profiles/{profile_id}/cookies/export")
async def export_profile_cookies_live(profile_id: str):
    info = running_processes.get(str(profile_id))
    if not info or not info.get("proc") or info["proc"].poll() is not None or not info.get("port"):
        return {"success": False, "error": "请先启动该浏览器窗口后再导出实时 Cookies"}
    cookies = await export_cookies_via_cdp(info["port"])
    if cookies is None:
        return {"success": False, "error": "无法连接到浏览器 CDP 接口读取 Cookies"}
    return {"success": True, "count": len(cookies), "cookies": cookies}


@app.post("/api/profiles/{profile_id}/cookies/import")
async def import_profile_cookies_live(profile_id: str, req: CookieImportRequest):
    info = running_processes.get(str(profile_id))
    if not info or not info.get("proc") or info["proc"].poll() is not None or not info.get("port"):
        return {"success": False, "error": "请先启动该浏览器窗口后再导入 Cookies"}
    ok, count, err = await import_cookies_via_cdp(info["port"], req.cookies)
    if not ok:
        return {"success": False, "error": err}
    return {"success": True, "count": count, "message": f"已成功注入 {count} 条 Cookies，刷新目标网页即可生效"}


@app.get("/api/profiles/{profile_id}/cookies")
def get_profile_cookies_info(profile_id: str):
    profiles = load_raw_profiles()
    prof = next((p for p in profiles if str(p["id"]) == str(profile_id)), None)
    if not prof:
        return {"success": False, "error": "配置不存在"}
    p_dir = get_profile_data_dir(profile_id, prof.get("user_data_dir"))
    summary = get_profile_cookies_summary(p_dir)
    return {"success": True, "id": profile_id, "name": prof.get("name"), **summary}


@app.post("/api/profiles/{profile_id}/clear-cache")
async def clear_profile_cache(profile_id: str):
    if profile_id in running_processes:
        await close_browser_profile(ActionRequest(id=profile_id))

    profiles = load_raw_profiles()
    prof = next((p for p in profiles if str(p["id"]) == str(profile_id)), None)
    if not prof:
        return {"success": False, "error": "配置不存在"}
    p_dir = get_profile_data_dir(profile_id, prof.get("user_data_dir"))
    if p_dir.exists():
        shutil.rmtree(p_dir, ignore_errors=True)
        p_dir.mkdir(parents=True, exist_ok=True)
    return {"success": True, "message": f"已清空 {prof.get('name')} 的本地浏览器缓存"}


@app.post("/api/profiles/delete")
async def delete_profile(req: ActionRequest, purge_data: bool = False):
    return await _delete_profiles_impl([str(req.id)], purge_data=purge_data)


@app.post("/api/profiles/batch-delete")
async def batch_delete_profiles(req: BatchActionRequest):
    return await _delete_profiles_impl([str(i) for i in req.ids], purge_data=bool(req.purge_data))


async def _delete_profiles_impl(ids: List[str], purge_data: bool = False):
    err = _profiles_corrupt_error()
    if err:
        return err
    if vault.status()["locked"]:
        return _locked_error()
    id_set = set(ids)
    async with profiles_lock:
        for pid_str in id_set:
            if pid_str in running_processes:
                info = running_processes.pop(pid_str, None)
                _save_running_registry()
                proc = info.get("proc") if info else None
                if proc:
                    try:
                        proc.terminate()
                    except Exception:
                        pass

        profiles = load_profiles()
        deleted_items = []
        new_list = []
        for p in profiles:
            if str(p["id"]) in id_set:
                deleted_items.append(p)
            else:
                new_list.append(p)
        save_profiles(new_list)

        if purge_data:
            for d in deleted_items:
                p_dir = get_profile_data_dir(str(d["id"]), d.get("user_data_dir"))
                if p_dir.exists():
                    shutil.rmtree(p_dir, ignore_errors=True)

        return {"success": True, "deleted_count": len(deleted_items)}


@app.post("/api/profiles/batch-import")
async def batch_import(req: BatchImportRequest):
    err = _profiles_corrupt_error()
    if err:
        return err
    if vault.status()["locked"]:
        return _locked_error()
    lines = [l.strip() for l in req.raw_text.splitlines() if l.strip()]
    if not lines:
        return {"success": False, "error": "输入内容为空"}
    if not vault.is_enabled() and not _plaintext_secrets_allowed():
        # Multi-column lines carry passwords/2FA; any proxy (row or pool) is also a secret.
        if any(any(sep in line for sep in ("----", "\t", ",")) or (":" in line and not line.startswith("http")) for line in lines) or (req.proxy_pool_text or "").strip() or (req.proxy_server or "").strip():
            return _plaintext_blocked_error()

    cat = req.category or "web"
    raw_url = (req.start_url or "").strip()
    if raw_url and "://" not in raw_url and not raw_url.startswith("about:"):
        raw_url = f"https://{raw_url}"
    start_url = raw_url or CATEGORY_DEFAULT_URLS.get(cat, "https://example.com")
    proxy_pool = [l.strip() for l in (req.proxy_pool_text or "").splitlines() if l.strip()]
    imported = []
    skipped_duplicates = 0

    async with profiles_lock:
        profiles = load_profiles()
        existing_users = {
            (p.get("username") or "").strip().lower()
            for p in profiles
            if (p.get("username") or "").strip()
        }
        pool_idx = 0
        for line in lines:
            username, password, twofa_secret, row_proxy = "", "", "", ""
            if "----" in line:
                parts = [p.strip() for p in line.split("----")]
            elif "\t" in line:
                parts = [p.strip() for p in line.split("\t")]
            elif "," in line:
                parts = [p.strip() for p in line.split(",")]
            elif ":" in line and not line.startswith("http"):
                parts = [p.strip() for p in line.split(":")]
            else:
                parts = [line]

            if len(parts) >= 1:
                username = parts[0]
            if len(parts) >= 2:
                password = parts[1]
            if len(parts) >= 3:
                twofa_secret = parts[2]
            if len(parts) >= 4:
                row_proxy = parts[3]

            user_key = username.strip().lower()
            if req.skip_duplicates and user_key and user_key in existing_users:
                skipped_duplicates += 1
                continue

            item_proxy_mode = req.proxy_mode or "direct"
            item_proxy_server = req.proxy_server or ""
            if row_proxy:
                item_proxy_mode = "custom"
                item_proxy_server = row_proxy if "://" in row_proxy else f"http://{row_proxy}"
            elif proxy_pool:
                assigned = proxy_pool[pool_idx % len(proxy_pool)]
                pool_idx += 1
                item_proxy_mode = "custom"
                item_proxy_server = assigned if "://" in assigned else f"http://{assigned}"

            new_id = generate_next_id(profiles)
            rel_dir = _portable_rel_path(new_id)
            (APP_DIR / rel_dir).mkdir(parents=True, exist_ok=True)
            pname = username.split("@")[0] if "@" in username else (username or f"Profile-{new_id}")

            item = {
                "id": new_id,
                "name": pname,
                "group": req.group or "批量导入",
                "category": cat,
                "start_url": start_url,
                "username": username,
                "password": password,
                "twofa_secret": twofa_secret,
                "proxy_mode": item_proxy_mode,
                "proxy_server": item_proxy_server,
                "browser_executable": "",
                "extensions_dir": "",
                "extra_urls": "",
                "extra_args": "",
                "environment": generate_random_environment(req.os_type or "Auto").model_dump(),
                "user_data_dir": rel_dir,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "last_used": None,
                "notes": "批量导入创建",
            }
            profiles.append(item)
            imported.append(item)
            if user_key:
                existing_users.add(user_key)

        save_profiles(profiles)
        return {"success": True, "count": len(imported), "skipped_duplicates": skipped_duplicates, "profiles": imported}


@app.post("/api/profiles/export")
def export_profiles(req: ExportRequest):
    err = _profiles_corrupt_error()
    if err:
        return err
    if vault.status()["locked"]:
        return _locked_error()
    profiles = load_profiles()
    if req.ids:
        id_set = {str(x) for x in req.ids}
        selected = [p for p in profiles if str(p.get("id")) in id_set]
    else:
        selected = profiles

    if req.format == "json":
        return {"success": True, "format": "json", "count": len(selected), "content": json.dumps(selected, ensure_ascii=False, indent=2)}

    lines = []
    for p in selected:
        u = p.get("username", "")
        pw = p.get("password", "")
        sec = p.get("twofa_secret", "")
        if sec:
            lines.append(f"{u}----{pw}----{sec}")
        elif pw:
            lines.append(f"{u}----{pw}")
        elif u:
            lines.append(u)
        else:
            lines.append(p.get("name", ""))
    return {"success": True, "format": "text", "count": len(lines), "content": "\n".join(lines)}


class EncryptedBackupRequest(BaseModel):
    ids: Optional[List[str]] = None
    password: str


@app.post("/api/profiles/export-encrypted")
def export_profiles_encrypted(req: EncryptedBackupRequest):
    """Export selected profiles as an AES-less authenticated backup encrypted with a password."""
    if len(req.password or "") < MIN_MASTER_PASSWORD_LEN:
        return {"success": False, "error": f"备份密码至少 {MIN_MASTER_PASSWORD_LEN} 位"}
    profiles = load_profiles()
    if req.ids:
        id_set = {str(x) for x in req.ids}
        selected = [p for p in profiles if str(p.get("id")) in id_set]
    else:
        selected = profiles
    from vault_crypto import _derive_keys, encrypt_value
    salt = os.urandom(16)
    enc_key, mac_key, _ = _derive_keys(req.password, salt)
    import base64 as _b64
    blob = encrypt_value(json.dumps(selected, ensure_ascii=False), enc_key, mac_key)
    payload = {
        "format": "mpbh-encrypted-backup-v1",
        "salt": _b64.b64encode(salt).decode("ascii"),
        "ciphertext": blob,
    }
    return {"success": True, "count": len(selected), "content": json.dumps(payload, ensure_ascii=False)}


class EncryptedBackupImportRequest(BaseModel):
    content: str
    password: str
    overwrite_existing: Optional[bool] = False


@app.post("/api/profiles/import-encrypted")
async def import_profiles_encrypted(req: EncryptedBackupImportRequest):
    err = _profiles_corrupt_error()
    if err:
        return err
    if vault.status()["locked"]:
        return _locked_error()
    try:
        payload = json.loads(req.content)
        if payload.get("format") != "mpbh-encrypted-backup-v1":
            return {"success": False, "error": "不是受支持的加密备份格式"}
        import base64 as _b64
        from vault_crypto import _derive_keys, decrypt_value
        salt = _b64.b64decode(payload["salt"])
        enc_key, mac_key, _ = _derive_keys(req.password, salt)
        profiles = json.loads(decrypt_value(payload["ciphertext"], enc_key, mac_key))
        if not isinstance(profiles, list):
            return {"success": False, "error": "备份内容不是配置列表"}
    except Exception:
        return {"success": False, "error": "解密失败：密码错误或备份损坏"}
    if not vault.is_enabled() and not _plaintext_secrets_allowed():
        if any(isinstance(x, dict) and _has_secret_fields(x) for x in profiles):
            return _plaintext_blocked_error()
    async with profiles_lock:
        current = load_profiles()
        existing_by_id = {str(p["id"]): i for i, p in enumerate(current)}
        added = updated = 0
        for item in profiles:
            if not isinstance(item, dict):
                continue
            item = _strip_transient_fields(dict(item))
            pid = str(item.get("id") or "")
            if pid and pid in existing_by_id and req.overwrite_existing:
                current[existing_by_id[pid]] = item
                updated += 1
            else:
                if not pid or pid in existing_by_id:
                    pid = generate_next_id(current)
                    item["id"] = pid
                item["user_data_dir"] = _portable_rel_path(pid)
                (APP_DIR / item["user_data_dir"]).mkdir(parents=True, exist_ok=True)
                current.append(item)
                existing_by_id[pid] = len(current) - 1
                added += 1
        save_profiles(current)
    return {"success": True, "added": added, "updated": updated}


@app.post("/api/profiles/import-json")
async def import_profiles_json(req: ImportJsonRequest):
    err = _profiles_corrupt_error()
    if err:
        return err
    if vault.status()["locked"]:
        return _locked_error()
    if not vault.is_enabled() and not _plaintext_secrets_allowed():
        if any(isinstance(raw, dict) and _has_secret_fields(raw) for raw in req.profiles):
            return _plaintext_blocked_error()
    async with profiles_lock:
        profiles = load_profiles()
        existing_by_id = {str(p["id"]): i for i, p in enumerate(profiles)}
        added = 0
        updated = 0
        for raw in req.profiles:
            if not isinstance(raw, dict):
                continue
            item = _strip_transient_fields(dict(raw))
            pid = str(item.get("id") or "")
            if pid and pid in existing_by_id:
                if req.overwrite_existing:
                    profiles[existing_by_id[pid]] = item
                    updated += 1
                else:
                    pid = generate_next_id(profiles)
                    item["id"] = pid
                    item["user_data_dir"] = _portable_rel_path(pid)
                    (APP_DIR / item["user_data_dir"]).mkdir(parents=True, exist_ok=True)
                    profiles.append(item)
                    added += 1
            else:
                if not pid:
                    pid = generate_next_id(profiles)
                    item["id"] = pid
                item["user_data_dir"] = _portable_rel_path(pid)
                (APP_DIR / item["user_data_dir"]).mkdir(parents=True, exist_ok=True)
                profiles.append(item)
                existing_by_id[pid] = len(profiles) - 1
                added += 1

        _normalize_profile_paths(profiles)
        save_profiles(profiles)
        return {"success": True, "added": added, "updated": updated}


# ----------------- Browser Launch & Control -----------------
@app.post("/api/browser/launch")
async def launch_browser_profile(req: ActionRequest, request: Request):
    base_url = str(request.base_url).rstrip("/")
    return await _launch_browser_profile_impl(req, base_url=base_url)


async def _launch_browser_profile_impl(req: ActionRequest, base_url: str = ""):
    err = _profiles_corrupt_error()
    if err:
        return err
    profiles = load_profiles()
    profile = next((p for p in profiles if str(p["id"]) == str(req.id)), None)
    if not profile:
        return {"success": False, "error": "配置不存在"}

    override_url = (req.url or "").strip()
    if override_url.startswith("/") and base_url:
        override_url = f"{base_url}{override_url}"

    pid_str = str(req.id)
    if pid_str in running_processes:
        info = running_processes[pid_str]
        proc = info.get("proc")
        if proc and proc.poll() is None:
            if override_url and info.get("port"):
                await _open_tab_via_cdp(info["port"], override_url)
                return {
                    "success": True,
                    "message": f"已在运行中的窗口打开：{override_url}",
                    "pid": proc.pid,
                    "port": info.get("port"),
                    "user_data_dir": info.get("profile_dir"),
                }
            return {
                "success": True,
                "message": "该浏览器窗口已处于打开状态",
                "pid": proc.pid,
                "port": info.get("port"),
                "user_data_dir": info.get("profile_dir"),
            }

    if profile.get("_proxy_server_locked") and profile.get("proxy_mode") == "custom":
        return {"success": False, "error": "该环境的代理配置已加密锁定，请先解锁本地保险库后再启动"}

    settings = load_settings()
    preferred_exe = (profile.get("browser_executable") or "").strip() or settings.get("browser_executable")
    chrome_exe = get_chrome_exe(preferred_exe)
    if not chrome_exe:
        return {
            "success": False,
            "error": "未检测到 Chrome / Edge / Chromium 浏览器，请在全局设置中指定浏览器路径或先安装 Chrome / Edge。",
        }
    if not _is_chromium_executable(chrome_exe):
        return {"success": False, "error": f"浏览器路径无效（不是 Chrome / Edge / Chromium 可执行文件）: {chrome_exe}"}

    p_dir = get_profile_data_dir(pid_str, profile.get("user_data_dir"))
    clean_profile_locks(p_dir)
    port = allocate_debug_port(9400)

    env_cfg: dict = dict(profile.get("environment") or {})
    # Coherence: the UA version must equal the real kernel version, otherwise
    # the TLS ClientHello / UA-CH reveal a version mismatch.
    kernel_version = detect_browser_version(chrome_exe)
    if kernel_version and env_cfg.get("ua"):
        env_cfg["ua"] = re.sub(r"Chrome/[\d.]+", f"Chrome/{kernel_version}", env_cfg["ua"])
    env_cfg["host_build"] = host_build_number()
    inject_js = profile.get("inject_js_fingerprint", True) is not False
    env_cfg["inject_js_fingerprint"] = inject_js
    cmd = [
        chrome_exe,
        f"--user-data-dir={p_dir}",
        f"--remote-debugging-port={port}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-blink-features=AutomationControlled",
    ]

    screen_size = env_cfg.get("screen", "1920x1080")
    if "x" in str(screen_size).lower():
        try:
            w, h = str(screen_size).lower().split("x")[:2]
            cmd.append(f"--window-size={int(w)},{int(h)}")
        except Exception:
            pass

    if env_cfg.get("ua"):
        cmd.append(f"--user-agent={env_cfg['ua']}")

    if env_cfg.get("lang"):
        primary_lang = env_cfg["lang"].split(",")[0].strip()
        if primary_lang:
            cmd.append(f"--lang={primary_lang}")

    if env_cfg.get("webrtc", "disable_non_proxied_udp") != "default":
        cmd.append("--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
        cmd.append("--webrtc-ip-handling-policy=disable_non_proxied_udp")

    proxy_mode = profile.get("proxy_mode", settings.get("default_proxy_mode", "direct"))
    proxy_server = (profile.get("proxy_server") or "").strip()
    if proxy_mode == "custom" and proxy_server:
        # Chromium rejects inline user:pass@ in --proxy-server (ERR_NO_SUPPORTED_PROXIES);
        # strip credentials here and answer the auth challenge over CDP Fetch instead.
        proxy_host, proxy_creds = parse_proxy_auth(proxy_server)
        if proxy_host:
            cmd.append(f"--proxy-server={proxy_host}")
        if proxy_creds:
            env_cfg["proxy_auth"] = {"username": proxy_creds[0], "password": proxy_creds[1]}

    ext_raw = (profile.get("extensions_dir") or "").strip() or (settings.get("extensions_dir") or "").strip()
    ext_dirs = _resolve_extension_dirs(ext_raw)
    if ext_dirs:
        cmd.append(f"--load-extension={','.join(ext_dirs)}")

    extra_args_raw = (settings.get("extra_launch_args") or "").strip()
    if extra_args_raw:
        try:
            for tok in shlex.split(extra_args_raw, posix=(sys.platform != "win32")):
                if tok.startswith("--"):
                    cmd.append(tok)
        except Exception:
            pass

    # Per-profile extra args (e.g. Clearcote/Moltskin switches such as
    # --fingerprint=<seed> --fingerprint-tls-profile=chrome-151). Same rule:
    # only tokens starting with "--" are forwarded.
    profile_extra_args = (profile.get("extra_args") or "").strip()
    extra_tokens: List[str] = []
    if profile_extra_args:
        err_args = _validate_extra_args(profile_extra_args)
        if err_args:
            return {"success": False, "error": err_args}
        try:
            extra_tokens = [t for t in shlex.split(profile_extra_args, posix=(sys.platform != "win32")) if t.startswith("--")]
        except Exception:
            extra_tokens = []
    cmd.extend(_augment_extra_args(extra_tokens))

    landing_url = override_url or profile.get("start_url") or settings.get("default_landing_page") or "https://example.com"
    cmd.append(landing_url)

    if not override_url:
        extra_urls_raw = (profile.get("extra_urls") or "").strip()
        if extra_urls_raw:
            for u in extra_urls_raw.replace(",", "\n").splitlines():
                u = u.strip()
                if u:
                    cmd.append(u if "://" in u else f"https://{u}")

    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        running_processes[pid_str] = {
            "proc": proc,
            "pid": proc.pid,
            "port": port,
            "profile_dir": str(p_dir),
            "start_time": time.time(),
            "browser_executable": chrome_exe,
        }
        _save_running_registry()

        _spawn_cdp_env_task(port, pid_str, env_cfg, proc)
        if settings.get("geo_consistency_hint", True):
            # Background hint only: resolve exit IP geo and cache it for the profile list.
            try:
                threading.Thread(target=_refresh_geo_hint_async, args=(pid_str, dict(profile)), daemon=True).start()
            except Exception:
                pass

        # Update last_used directly on raw profiles so locked encrypted secrets are never disturbed
        async with profiles_lock:
            raw_profiles = load_raw_profiles()
            for p in raw_profiles:
                if str(p["id"]) == pid_str:
                    p["last_used"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    break
            save_raw_profiles(raw_profiles)

        return {
            "success": True,
            "pid": proc.pid,
            "port": port,
            "browser": Path(chrome_exe).name,
            "user_data_dir": str(p_dir),
            "message": f"已启动独立窗口：{profile['name']} ({Path(chrome_exe).name})",
        }
    except Exception as e:
        return {"success": False, "error": f"启动失败: {str(e)}"}


@app.post("/api/browser/close")
async def close_browser_profile(req: ActionRequest):
    pid_str = str(req.id)
    info = running_processes.pop(pid_str, None)
    if not info:
        return {"success": True, "message": "窗口未运行"}
    _save_running_registry()

    proc: subprocess.Popen = info.get("proc")
    port = info.get("port")
    restored_pid = int(info.get("pid") or 0) if proc is None else 0

    if port and (proc is None or proc.poll() is None):
        try:
            await close_browser_via_cdp(port, timeout=1.8)
            for _ in range(15):
                if proc is not None:
                    if proc.poll() is not None:
                        break
                elif not _pid_alive(restored_pid):
                    break
                await asyncio.sleep(0.15)
        except Exception:
            pass
    if proc is None and restored_pid and _pid_alive(restored_pid):
        # We only have a PID for a window started before restart; terminate that PID.
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(restored_pid), "/T", "/F"],
                               capture_output=True, timeout=5)
            else:
                os.kill(restored_pid, 15)
        except Exception:
            pass

    if proc and proc.poll() is None:
        try:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except Exception:
                proc.kill()
        except Exception:
            pass

    return {"success": True, "message": "窗口已安全关闭"}


@app.post("/api/browser/batch-launch")
async def batch_launch_browsers(req: BatchActionRequest, request: Request):
    launched = []
    settings = load_settings()
    delay = max(0.2, settings.get("auto_stagger_delay_ms", 1200) / 1000.0)
    base_url = str(request.base_url).rstrip("/")
    for idx, aid in enumerate(req.ids):
        res = await _launch_browser_profile_impl(ActionRequest(id=aid), base_url=base_url)
        launched.append({"id": aid, "result": res})
        if idx < len(req.ids) - 1:
            await asyncio.sleep(delay)
    return {"success": True, "launched": launched}


@app.post("/api/browser/batch-close")
async def batch_close_browsers(req: BatchActionRequest):
    closed = []
    for aid in req.ids:
        res = await close_browser_profile(ActionRequest(id=aid))
        closed.append({"id": aid, "result": res})
    return {"success": True, "closed": closed}


@app.post("/api/browser/close-all")
async def close_all_browsers():
    running_ids = [
        pid for pid, info in list(running_processes.items())
        if info.get("proc") and info["proc"].poll() is None
    ]
    for pid in running_ids:
        await close_browser_profile(ActionRequest(id=pid))
    return {"success": True, "closed_count": len(running_ids), "message": f"已关闭全部 {len(running_ids)} 个运行中窗口"}


@app.post("/api/browser/tile")
async def tile_running_browsers(req: TileWindowsRequest):
    active = [
        (pid, info)
        for pid, info in list(running_processes.items())
        if info.get("proc") and info["proc"].poll() is None and info.get("port")
    ]
    n = len(active)
    if n == 0:
        return {"success": False, "error": "当前没有正在运行的浏览器窗口"}

    cols = req.cols if (req.cols and req.cols > 0) else (1 if n == 1 else (2 if n <= 4 else (3 if n <= 9 else 4)))
    rows = max(1, math.ceil(n / cols))
    sw = max(800, int(req.screen_width or 1920))
    sh = max(600, int(req.screen_height or 1040))
    cell_w = sw // cols
    cell_h = sh // rows

    tasks = []
    for idx, (_pid, info) in enumerate(active):
        r_idx = idx // cols
        c_idx = idx % cols
        tasks.append(
            tile_browser_window_via_cdp(
                info["port"],
                left=c_idx * cell_w,
                top=r_idx * cell_h,
                width=cell_w,
                height=cell_h,
            )
        )
    results = await asyncio.gather(*tasks, return_exceptions=True)
    tiled = sum(1 for r in results if r is True)
    return {"success": True, "tiled": tiled, "total": n, "grid": f"{cols}x{rows}", "message": f"已将 {tiled}/{n} 个窗口按 {cols}×{rows} 网格平铺"}


# ----------------- Thin Human-like Input (optional, default off per profile) -----------------
@app.post("/api/profiles/{profile_id}/input")
async def profile_human_input(profile_id: str, req: HumanInputRequest):
    """Optional thin wrapper for human-like mouse/keyboard input on a running profile window.

    Off by default (profile.humanize_input must be true) unless the request passes humanize=true.
    Never dispatched automatically by the app; only explicit API callers trigger it.
    """
    profiles = load_raw_profiles()
    prof = next((p for p in profiles if str(p["id"]) == str(profile_id)), None)
    if not prof:
        return {"success": False, "error": "配置不存在"}
    info = running_processes.get(str(profile_id))
    if not info or not info.get("port"):
        return {"success": False, "error": "请先启动该浏览器窗口后再执行输入操作"}
    proc = info.get("proc")
    if proc is not None and proc.poll() is not None:
        return {"success": False, "error": "浏览器窗口已退出"}
    if proc is None and not _pid_alive(int(info.get("pid") or 0)):
        return {"success": False, "error": "浏览器窗口已退出"}
    humanize = bool(req.humanize) if req.humanize is not None else bool(prof.get("humanize_input"))
    if req.action not in ("move", "click", "type", "scroll"):
        return {"success": False, "error": "action 仅支持 move / click / type / scroll"}
    params = {"x": req.x, "y": req.y, "x0": req.x0, "y0": req.y0, "text": req.text or "", "delta_y": req.delta_y or 0}
    return await human_action_via_cdp(int(info["port"]), req.action, params, humanize=humanize)


# ----------------- Exit IP Geo Consistency (hint only, never auto-fixes) -----------------
@app.post("/api/profiles/{profile_id}/geo-check")
def profile_geo_check(profile_id: str):
    """Check a profile's timezone/language against its exit IP geo; returns warnings only."""
    profiles = load_raw_profiles()
    prof = next((p for p in profiles if str(p["id"]) == str(profile_id)), None)
    if not prof:
        return {"success": False, "error": "配置不存在"}
    proxy = (prof.get("proxy_server") or "").strip() if prof.get("proxy_mode") == "custom" else ""
    if prof.get("_proxy_server_locked"):
        return {"success": False, "error": "代理凭据已加密锁定，无法检测出口归属地"}
    geo = fetch_exit_geo(proxy)
    if not geo.get("success"):
        return {"success": False, "error": geo.get("error") or "无法获取出口 IP 归属地"}
    env = prof.get("environment") or {}
    res = check_locale_geo_consistency(env.get("lang", ""), env.get("timezone", "Auto"), geo)
    res["id"] = profile_id
    res["name"] = prof.get("name")
    res["proxy"] = proxy
    return res


@app.post("/api/geo/check")
def geo_check_values(req: GeoCheckRequest):
    """Stateless geo consistency check for edit-form values (before saving)."""
    geo = fetch_exit_geo(req.proxy_server or "")
    if not geo.get("success"):
        return {"success": False, "error": geo.get("error") or "无法获取出口 IP 归属地"}
    res = check_locale_geo_consistency(req.lang or "", req.timezone or "Auto", geo)
    res["proxy"] = (req.proxy_server or "").strip()
    return res


@app.post("/api/profiles/{profile_id}/bot-detector")
async def profile_bot_detector(profile_id: str):
    """Actively trigger the bot-detector.rebrowser.net placeholder checks on the running profile page."""
    info = running_processes.get(str(profile_id))
    if not info or not info.get("port"):
        return {"success": False, "error": "请先在该配置窗口中打开 https://bot-detector.rebrowser.net/ 后再触发"}
    proc = info.get("proc")
    if proc is not None and proc.poll() is not None:
        return {"success": False, "error": "浏览器窗口已退出"}
    if proc is None and not _pid_alive(int(info.get("pid") or 0)):
        return {"success": False, "error": "浏览器窗口已退出"}
    return await trigger_bot_detector_checks(int(info["port"]))


# ----------------- TOTP, Proxy & Folder Utilities -----------------
@app.post("/api/2fa/calculate")
def calc_totp_direct(secret: str = Query(...)):
    return calculate_totp(secret)


@app.post("/api/proxy/test")
def test_proxy(req: ProxyTestRequest):
    return test_proxy_connectivity(req.proxy_server)


@app.post("/api/open-folder")
def open_folder(path: Optional[str] = None, profile_id: Optional[str] = None, kind: Optional[str] = None):
    if kind == "logs":
        target = LOGS_DIR
    elif profile_id:
        profiles = load_raw_profiles()
        prof = next((p for p in profiles if str(p["id"]) == str(profile_id)), None)
        target = get_profile_data_dir(profile_id, prof.get("user_data_dir") if prof else "")
    elif path:
        # Only allow opening directories inside the app directory; reject arbitrary absolute paths.
        raw = path.replace("\\", "/")
        candidate = Path(raw) if _is_abs_path(raw) else (APP_DIR / raw)
        resolved = candidate.resolve()
        if resolved != APP_DIR and APP_DIR not in resolved.parents:
            return {"success": False, "error": "只允许打开应用目录内的文件夹"}
        target = resolved if resolved.exists() else PROFILES_DIR
    else:
        target = PROFILES_DIR

    target.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform == "win32":
            os.startfile(str(target))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return {"success": True, "path": str(target)}
    except Exception as e:
        return {"success": False, "error": f"打开目录失败: {e}"}


@app.post("/api/settings/update")
def update_settings(settings: dict):
    if isinstance(settings, dict):
        if "allow_plaintext_secrets" in settings:
            settings = {**settings, "allow_plaintext_secrets": bool(settings.get("allow_plaintext_secrets"))}
        if "geo_consistency_hint" in settings:
            settings = {**settings, "geo_consistency_hint": bool(settings.get("geo_consistency_hint"))}
    save_settings(settings)
    return {"success": True, "settings": load_settings()}


# Probe profiles.json at import so a corrupt file is flagged before the first
# request (routes check _profiles_corrupt_error() before loading).
try:
    load_raw_profiles()
except Exception:
    pass

try:
    _restore_running_registry()
except Exception:
    pass


if __name__ == "__main__":
    import uvicorn

    cfg = load_settings()
    port = int(os.environ.get("PORT", cfg.get("port", 9720)))
    uvicorn.run("backend:app", host="127.0.0.1", port=port, log_level="info")
