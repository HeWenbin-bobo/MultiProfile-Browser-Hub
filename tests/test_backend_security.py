# -*- coding: utf-8 -*-
"""Isolated backend smoke tests: auth, plaintext guard, corrupt profiles, atomic writes.

Starts a real uvicorn subprocess in a temp copy of the app (never touches repo
data/), then exercises the HTTP API with urllib (no httpx dependency needed).
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "test-token-123"


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class BackendFixture:
    def __init__(self, corrupt_profiles=False):
        self.work = Path(tempfile.mkdtemp(prefix="mpbh-test-"))
        for f in ("backend.py", "cdp_helper.py", "vault_crypto.py", "app_runner.py"):
            shutil.copy2(ROOT / f, self.work / f)
        shutil.copytree(ROOT / "static", self.work / "static")
        if corrupt_profiles:
            (self.work / "data").mkdir()
            (self.work / "data" / "profiles.json").write_text("{broken", encoding="utf-8")
        self.port = _free_port()
        env = os.environ.copy()
        env["PORT"] = str(self.port)
        env["PYTHONIOENCODING"] = "utf-8"
        env["MPBH_API_TOKEN"] = TOKEN
        self.proc = subprocess.Popen(
            [sys.executable, str(self.work / "backend.py")], cwd=str(self.work), env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.base = f"http://127.0.0.1:{self.port}"
        for _ in range(80):
            try:
                if self.request("/api/health")[0] == 200:
                    return
            except Exception:
                time.sleep(0.15)
        raise RuntimeError("backend did not start")

    def request(self, path, method="GET", headers=None, data=None):
        r = urllib.request.Request(
            self.base + path, method=method, headers=headers or {},
            data=(json.dumps(data).encode() if data is not None else None),
        )
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, resp.read().decode("utf-8", "ignore")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "ignore")

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=3)
        except Exception:
            self.proc.kill()
        shutil.rmtree(self.work, ignore_errors=True)


class TestBackendSecurity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = BackendFixture()

    @classmethod
    def tearDownClass(cls):
        cls.fx.close()

    def h(self):
        return {"X-MPBH-Token": TOKEN, "Content-Type": "application/json"}

    def test_health_open_and_profiles_requires_token(self):
        self.assertEqual(self.fx.request("/api/health")[0], 200)
        self.assertEqual(self.fx.request("/api/profiles")[0], 401)
        self.assertEqual(self.fx.request("/api/profiles", headers={"X-MPBH-Token": "bad"})[0], 401)
        self.assertEqual(self.fx.request("/api/profiles", headers={"X-MPBH-Token": TOKEN})[0], 200)
        self.assertEqual(self.fx.request("/api/profiles", headers={"Authorization": f"Bearer {TOKEN}"})[0], 200)

    def test_evil_origin_and_host_blocked(self):
        st, _ = self.fx.request("/api/profiles", headers={"Origin": "https://evil.example", "X-MPBH-Token": TOKEN})
        self.assertEqual(st, 403)
        st, _ = self.fx.request("/api/health", headers={"Host": "evil.example"})
        self.assertEqual(st, 403)

    def test_docs_disabled(self):
        for p in ("/docs", "/redoc", "/openapi.json"):
            self.assertEqual(self.fx.request(p)[0], 404, p)

    def test_plaintext_secret_guard(self):
        st, body = self.fx.request("/api/profiles/add", "POST", self.h(), {"name": "p", "password": "secret"})
        self.assertFalse(json.loads(body)["success"])
        st, body = self.fx.request("/api/profiles/add", "POST", self.h(), {"name": "ok"})
        self.assertTrue(json.loads(body)["success"])

    def test_vault_min_password(self):
        st, body = self.fx.request("/api/vault/setup", "POST", self.h(), {"password": "1234567"})
        self.assertFalse(json.loads(body)["success"])

    def test_open_folder_escape_blocked(self):
        st, body = self.fx.request("/api/open-folder?path=" + urllib.parse.quote("/etc"), "POST", self.h())
        self.assertFalse(json.loads(body)["success"])

    def test_extra_args_blocks_headless_and_allows_fingerprint_preset(self):
        st, body = self.fx.request("/api/profiles/add", "POST", self.h(),
                                   {"name": "headless", "extra_args": "--headless=new"})
        data = json.loads(body)
        self.assertFalse(data["success"])
        self.assertIn("--headless", data["error"])
        st, body = self.fx.request("/api/profiles/add", "POST", self.h(),
                                   {"name": "fp", "extra_args": "--fingerprint=mpbh-1 --fingerprint-brand=Chrome --fingerprint-platform=windows"})
        self.assertTrue(json.loads(body)["success"])

    def test_webgl_profile_defaults_are_realistic(self):
        import cdp_helper
        wg = cdp_helper._build_webgl_profile("Google Inc. (NVIDIA)", 0)
        self.assertEqual(wg["vendor"], "Google Inc. (NVIDIA)")
        self.assertIn("Direct3D11", wg["renderer"])

    def test_augment_extra_args_disables_kernel_canvas_spoofing(self):
        import backend
        # no --fingerprint engine -> untouched
        self.assertEqual(backend._augment_extra_args(["--lang=en-US"]), ["--lang=en-US"])
        # fingerprint engine -> canvas spoofing disabled once
        out = backend._augment_extra_args(["--fingerprint=1", "--fingerprint-brand=Chrome"])
        self.assertIn("--disable-spoofing=canvas", out)
        self.assertEqual(out.count("--disable-spoofing=canvas"), 1)
        # existing --disable-spoofing list gets canvas merged, not duplicated
        out2 = backend._augment_extra_args(["--fingerprint=1", "--disable-spoofing=gpu"])
        self.assertIn("--disable-spoofing=gpu,canvas", out2)
        out3 = backend._augment_extra_args(["--fingerprint=1", "--disable-spoofing=canvas"])
        self.assertEqual(out3.count("--disable-spoofing=canvas"), 1)

    def test_inject_js_fingerprint_toggle_persists(self):
        # default on when omitted
        st, body = self.fx.request("/api/profiles/add", "POST", self.h(), {"name": "js-on"})
        data = json.loads(body)
        self.assertTrue(data["success"])
        self.assertTrue(data["profile"]["inject_js_fingerprint"])
        # explicit off survives add + update + list
        st, body = self.fx.request("/api/profiles/add", "POST", self.h(),
                                   {"name": "js-off", "inject_js_fingerprint": False})
        data = json.loads(body)
        self.assertTrue(data["success"])
        pid = str(data["profile"]["id"])
        self.assertFalse(data["profile"]["inject_js_fingerprint"])
        st, body = self.fx.request("/api/profiles", headers={"X-MPBH-Token": TOKEN})
        listed = next(p for p in json.loads(body)["profiles"] if str(p["id"]) == pid)
        self.assertFalse(listed["inject_js_fingerprint"])
        upd = {k: listed.get(k, "") for k in ("id", "name", "group", "category", "start_url", "username",
                                              "password", "twofa_secret", "proxy_mode", "proxy_server",
                                              "browser_executable", "extensions_dir", "extra_urls", "extra_args", "notes")}
        upd["inject_js_fingerprint"] = True
        st, body = self.fx.request("/api/profiles/update", "POST", self.h(), upd)
        self.assertTrue(json.loads(body)["success"])
        st, body = self.fx.request("/api/profiles", headers={"X-MPBH-Token": TOKEN})
        listed = next(p for p in json.loads(body)["profiles"] if str(p["id"]) == pid)
        self.assertTrue(listed["inject_js_fingerprint"])

    def test_humanize_input_default_false_and_persists(self):
        st, body = self.fx.request("/api/profiles/add", "POST", self.h(), {"name": "h-default"})
        data = json.loads(body)
        self.assertTrue(data["success"])
        self.assertFalse(data["profile"]["humanize_input"])
        st, body = self.fx.request("/api/profiles/add", "POST", self.h(), {"name": "h-on", "humanize_input": True})
        data = json.loads(body)
        self.assertTrue(data["profile"]["humanize_input"])
        pid = str(data["profile"]["id"])
        st, body = self.fx.request("/api/profiles", headers={"X-MPBH-Token": TOKEN})
        listed = next(p for p in json.loads(body)["profiles"] if str(p["id"]) == pid)
        self.assertTrue(listed["humanize_input"])

    def test_human_input_requires_running_window(self):
        st, body = self.fx.request("/api/profiles/add", "POST", self.h(), {"name": "h-run", "humanize_input": True})
        pid = str(json.loads(body)["profile"]["id"])
        st, body = self.fx.request(f"/api/profiles/{pid}/input", "POST", self.h(), {"action": "click", "x": 10, "y": 10})
        data = json.loads(body)
        self.assertFalse(data["success"])
        self.assertIn("启动", data["error"])

    def test_geo_hint_never_persisted(self):
        # geo_hint is a transient field; it must not be written into profiles.json
        st, body = self.fx.request("/api/profiles/add", "POST", self.h(), {"name": "geo-t", "timezone": "Asia/Tokyo"})
        self.assertTrue(json.loads(body)["success"])
        data = self.fx.work / "data" / "profiles.json"
        for p in json.loads(data.read_text(encoding="utf-8")):
            self.assertNotIn("geo_hint", p)

    def test_geo_consistency_hint_setting_roundtrip(self):
        st, body = self.fx.request("/api/settings/update", "POST", self.h(), {"geo_consistency_hint": False})
        data = json.loads(body)
        self.assertTrue(data["success"])
        self.assertFalse(data["settings"]["geo_consistency_hint"])
        st, body = self.fx.request("/api/settings/update", "POST", self.h(), {"geo_consistency_hint": True})
        self.assertTrue(json.loads(body)["settings"]["geo_consistency_hint"])

    def test_geo_check_route_rejects_unknown_profile(self):
        st, body = self.fx.request("/api/profiles/99999/geo-check", "POST", self.h())
        self.assertFalse(json.loads(body)["success"])


class TestCorruptProfiles(unittest.TestCase):
    def test_corrupt_profiles_refused_and_backed_up(self):
        fx = BackendFixture(corrupt_profiles=True)
        try:
            st, body = fx.request("/api/profiles", headers={"X-MPBH-Token": TOKEN})
            data = json.loads(body)
            self.assertFalse(data["success"])
            self.assertIn("profiles.json", data["error"])
            backups = [p.name for p in (fx.work / "data").iterdir() if "corrupt" in p.name]
            self.assertTrue(backups, "corrupt backup missing")
            st, body = fx.request("/api/profiles/add", "POST",
                                  {"X-MPBH-Token": TOKEN, "Content-Type": "application/json"}, {"name": "x"})
            self.assertFalse(json.loads(body)["success"])
            st, body = fx.request("/api/status", headers={"X-MPBH-Token": TOKEN})
            self.assertTrue(json.loads(body)["profiles_corrupt"])
        finally:
            fx.close()


class TestAtomicWrites(unittest.TestCase):
    def test_no_tmp_leftovers(self):
        fx = BackendFixture()
        try:
            h = {"X-MPBH-Token": TOKEN, "Content-Type": "application/json"}
            fx.request("/api/settings/update", "POST", h, {"allow_plaintext_secrets": True})
            fx.request("/api/profiles/add", "POST", h, {"name": "a", "password": "p"})
            fx.request("/api/vault/setup", "POST", h, {"password": "12345678"})
            data = fx.work / "data"
            self.assertEqual([p.name for p in data.iterdir() if p.name.endswith(".tmp")], [])
            for name in ("profiles.json", "settings.json", "vault.meta.json"):
                self.assertIsInstance(json.loads((data / name).read_text(encoding="utf-8")), (list, dict), name)
        finally:
            fx.close()


if __name__ == "__main__":
    unittest.main()
