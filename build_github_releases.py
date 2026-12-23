# -*- coding: utf-8 -*-
"""Build portable GitHub Release ZIP packages for Windows, macOS, and Linux.

Outputs to `../releases/`:
1. MultiProfile-Browser-Hub-Windows-Portable.zip  (includes slimmed portable Python 3.12 runtime)
2. MultiProfile-Browser-Hub-macOS-Portable.zip    (preserves Unix 0755 permissions on .command/.sh)
3. MultiProfile-Browser-Hub-Linux-Portable.zip    (preserves Unix 0755 permissions on .sh)
"""

import json
import shutil
import stat
import zipfile
from pathlib import Path

REPO_DIR = Path(__file__).parent.resolve()
OUT_DIR = REPO_DIR.parent / "releases"

# Optional source of Windows portable Python runtime (for building the Windows-Portable zip)
SOURCE_WIN_RUNTIME = REPO_DIR.parent.parent / "runtime"

CORE_FILES = [
    "app_runner.py",
    "backend.py",
    "cdp_helper.py",
    "vault_crypto.py",
    "requirements.txt",
    "README.md",
    "LICENSE",
]

WINDOWS_ONLY = [
    "install_windows.bat",
    "start_windows.bat",
    "start_silent.vbs",
    "create_desktop_shortcut.vbs",
    "logo.ico",
]

MAC_ONLY = [
    "Mac_Install_and_Start.command",
    "start_mac.sh",
]

LINUX_ONLY = [
    "start_linux.sh",
]

# Heavy dev-only packages not needed by MultiProfile Browser Hub in Windows portable zip
EXCLUDE_SITE_PACKAGES = {
    "patchright",
    "patchright-1.64.3.dist-info",
    "PyInstaller",
    "pyinstaller-6.22.3.dist-info",
    "pyinstaller_hooks_contrib-2026.9.dist-info",
    "_pyinstaller_hooks_contrib",
    "PIL",
    "pillow-13.0.0.dist-info",
    "altgraph",
    "altgraph-0.17.5.dist-info",
    "pefile-2024.8.26.dist-info",
    "pefile.py",
    "peutils.py",
    "ordlookup",
    "pywin32_ctypes-0.2.3.dist-info",
    "win32ctypes",
}

CLEAN_SETTINGS = {
    "port": 9720,
    "default_proxy_mode": "direct",
    "default_proxy_server": "",
    "default_landing_page": "https://example.com",
    "auto_stagger_delay_ms": 1200,
    "theme": "dark",
    "browser_executable": "",
    "extensions_dir": "",
    "extra_launch_args": "",
    "allow_plaintext_secrets": False,
    "geo_consistency_hint": True,
}


def _add_file(zf: zipfile.ZipFile, src: Path, arcname: str, executable: bool = False):
    zi = zipfile.ZipInfo(arcname)
    zi.create_system = 3  # Unix permissions preserved by macOS Archive Utility & unzip
    mode = 0o755 if executable else 0o644
    zi.external_attr = (stat.S_IFREG | mode) << 16
    zi.compress_type = zipfile.ZIP_DEFLATED
    data = src.read_bytes()
    # Windows checkouts (core.autocrlf=true) turn .sh/.command into CRLF; a CRLF
    # shebang breaks bash on Linux/macOS ("\r: command not found"). Always ship LF.
    if src.suffix in (".sh", ".command"):
        data = data.replace(b"\r\n", b"\n")
    zf.writestr(zi, data)


def _add_bytes(zf: zipfile.ZipFile, data: bytes, arcname: str):
    zi = zipfile.ZipInfo(arcname)
    zi.create_system = 3
    zi.external_attr = (stat.S_IFREG | 0o644) << 16
    zi.compress_type = zipfile.ZIP_DEFLATED
    zf.writestr(zi, data)


def _add_dir(zf: zipfile.ZipFile, arcname: str):
    if not arcname.endswith("/"):
        arcname += "/"
    zi = zipfile.ZipInfo(arcname)
    zi.create_system = 3
    zi.external_attr = (stat.S_IFDIR | 0o755) << 16
    zf.writestr(zi, b"")


def _add_common_and_data(zf: zipfile.ZipFile, prefix: str, extra_files: list, exec_names: set):
    _add_dir(zf, prefix)
    for fname in CORE_FILES + extra_files:
        src = REPO_DIR / fname
        if src.exists():
            _add_file(zf, src, f"{prefix}/{fname}", executable=(fname in exec_names))

    # static/
    _add_dir(zf, f"{prefix}/static")
    for sf in sorted((REPO_DIR / "static").rglob("*")):
        if sf.is_file():
            rel = sf.relative_to(REPO_DIR).as_posix()
            _add_file(zf, sf, f"{prefix}/{rel}")

    # clean empty data/
    _add_dir(zf, f"{prefix}/data")
    _add_dir(zf, f"{prefix}/data/profiles")
    _add_dir(zf, f"{prefix}/data/logs")
    _add_bytes(zf, b"[]\n", f"{prefix}/data/profiles.json")
    _add_bytes(zf, json.dumps(CLEAN_SETTINGS, ensure_ascii=False, indent=2).encode("utf-8"), f"{prefix}/data/settings.json")


def build_windows_zip() -> Path:
    prefix = "MultiProfile-Browser-Hub-Windows"
    zip_path = OUT_DIR / "MultiProfile-Browser-Hub-Windows-Portable.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        _add_common_and_data(zf, prefix, WINDOWS_ONLY, set())

        if SOURCE_WIN_RUNTIME.exists():
            site_pkg_root = SOURCE_WIN_RUNTIME / "Lib" / "site-packages"
            for item in sorted(SOURCE_WIN_RUNTIME.rglob("*")):
                if "__pycache__" in item.parts or item.suffix == ".pyc":
                    continue
                # Skip heavy unused packages in site-packages
                try:
                    rel_sp = item.relative_to(site_pkg_root)
                    if rel_sp.parts and rel_sp.parts[0] in EXCLUDE_SITE_PACKAGES:
                        continue
                except ValueError:
                    pass
                # Skip stdlib test suites to keep portable zip slim
                if "Lib" in item.parts and "test" in item.parts:
                    continue
                if item.is_file():
                    rel = item.relative_to(SOURCE_WIN_RUNTIME).as_posix()
                    _add_file(zf, item, f"{prefix}/runtime/{rel}")
    return zip_path


def build_macos_zip() -> Path:
    prefix = "MultiProfile-Browser-Hub-macOS"
    zip_path = OUT_DIR / "MultiProfile-Browser-Hub-macOS-Portable.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        _add_common_and_data(zf, prefix, MAC_ONLY, set(MAC_ONLY))
    return zip_path


def build_linux_zip() -> Path:
    prefix = "MultiProfile-Browser-Hub-Linux"
    zip_path = OUT_DIR / "MultiProfile-Browser-Hub-Linux-Portable.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        _add_common_and_data(zf, prefix, LINUX_ONLY, set(LINUX_ONLY))
    return zip_path


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    w = build_windows_zip()
    m = build_macos_zip()
    l = build_linux_zip()
    for p in (w, m, l):
        print(f"[OK] {p.name:48s}  {p.stat().st_size / (1024 * 1024):6.2f} MB")


if __name__ == "__main__":
    main()
