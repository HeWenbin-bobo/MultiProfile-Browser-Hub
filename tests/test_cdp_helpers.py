# -*- coding: utf-8 -*-
"""Unit tests for cdp_helper pure functions (no Chrome required)."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cdp_helper  # noqa: E402


class TestChromiumBrandList(unittest.TestCase):
    def test_major_158_matches_stock_chrome(self):
        brands = cdp_helper.chromium_brand_list(158, "158.0.8127.108")
        self.assertEqual([b["brand"] for b in brands], ["Chromium", "Not.A/Brand", "Google Chrome"])
        self.assertEqual([b["version"] for b in brands], ["158", "24", "158"])
        self.assertEqual(brands[0]["full"], "158.0.8127.108")

    def test_major_131_ordering(self):
        brands = cdp_helper.chromium_brand_list(131, "131.0.0.0")
        self.assertEqual([b["brand"] for b in brands], ["Google Chrome", "Chromium", "Not_A Brand"])
        self.assertEqual(brands[2]["version"], "24")

    def test_major_159_ordering(self):
        brands = cdp_helper.chromium_brand_list(159, "159.0.0.0")
        self.assertEqual([b["brand"] for b in brands], ["Google Chrome", "Not/A)Brand", "Chromium"])
        self.assertEqual(brands[1]["version"], "8")


class TestPlatformVersion(unittest.TestCase):
    def test_windows_build_mapping(self):
        self.assertEqual(cdp_helper.platform_version_for("Windows", "26100"), "19.0.0")
        self.assertEqual(cdp_helper.platform_version_for("Windows", "22631"), "15.0.0")
        self.assertEqual(cdp_helper.platform_version_for("Windows", "22621"), "14.0.0")
        self.assertEqual(cdp_helper.platform_version_for("Windows", "22000"), "13.0.0")
        self.assertEqual(cdp_helper.platform_version_for("Windows", "19045"), "10.0.0")
        self.assertEqual(cdp_helper.platform_version_for("Mac", ""), "15.0.0")


class TestParseProxyAuth(unittest.TestCase):
    def test_inline_credentials_stripped(self):
        server, creds = cdp_helper.parse_proxy_auth("http://u1:p1@127.0.0.1:8080")
        self.assertEqual(server, "http://127.0.0.1:8080")
        self.assertEqual(creds, ("u1", "p1"))

    def test_no_credentials(self):
        server, creds = cdp_helper.parse_proxy_auth("socks5://10.0.0.1:1080")
        self.assertEqual(server, "socks5://10.0.0.1:1080")
        self.assertIsNone(creds)

    def test_encoded_credentials(self):
        server, creds = cdp_helper.parse_proxy_auth("http://u%40x:p%3A1@h:3128")
        self.assertEqual(server, "http://h:3128")
        self.assertEqual(creds, ("u@x", "p:1"))

    def test_scheme_added(self):
        server, creds = cdp_helper.parse_proxy_auth("u:p@127.0.0.1:8080")
        self.assertEqual(server, "http://127.0.0.1:8080")
        self.assertEqual(creds, ("u", "p"))


class TestScriptsSyntax(unittest.TestCase):
    def test_environment_scripts_are_valid_js(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        fp = {"os": "Windows", "screen": "1280x720", "lang": "en-US,en;q=0.9",
              "webgl_vendor": "Google Inc. (NVIDIA)", "canvas_noise": True,
              "audio_noise": True, "timezone": "Auto", "dpr": 1.25}
        scripts = {
            "env": cdp_helper.build_environment_script("1", fp),
            "worker": cdp_helper.build_worker_environment_script("1", fp),
        }
        d = pathlib.Path(tempfile.mkdtemp())
        try:
            for name, src in scripts.items():
                p = d / f"{name}.js"
                p.write_text(src, encoding="utf-8")
                r = subprocess.run([node, "--check", str(p)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{name}: {r.stderr[:300]}")
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_environment_script_has_expected_markers(self):
        fp = {"os": "Windows", "screen": "1280x720", "lang": "en-US,en;q=0.9",
              "webgl_vendor": "Google Inc. (NVIDIA)", "canvas_noise": True,
              "audio_noise": True, "timezone": "Auto", "dpr": 1.25}
        s = cdp_helper.build_environment_script("1", fp)
        for marker in ("devicePixelRatio", "matchMedia", "WEBGL_debug_renderer_info",
                       "sampleRate", "getVoices", "requestAdapter"):
            self.assertIn(marker, s)


class TestWebglProfile(unittest.TestCase):
    def test_nvidia_vendor_and_angle_renderer_shape(self):
        wg = cdp_helper._build_webgl_profile("Google Inc. (NVIDIA)", 0)
        self.assertEqual(wg["vendor"], "Google Inc. (NVIDIA)")
        self.assertTrue(wg["renderer"].startswith("ANGLE (NVIDIA, NVIDIA GeForce"))
        self.assertIn("Direct3D11 vs_5_0 ps_5_0, D3D11)", wg["renderer"])
        self.assertEqual(wg["maxVertexUniformVectors"], 4095)

    def test_intel_amd_apple_vendors(self):
        intel = cdp_helper._build_webgl_profile("Google Inc. (Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0)", 0)
        self.assertEqual(intel["vendor"], "Google Inc. (Intel)")
        self.assertTrue(intel["renderer"].startswith("ANGLE (Intel, Intel(R) Iris(R) Xe Graphics"))
        amd = cdp_helper._build_webgl_profile("Google Inc. (AMD Radeon RX 6700 XT Direct3D11 vs_5_0 ps_5_0)", 0)
        self.assertEqual(amd["vendor"], "Google Inc. (AMD)")
        apple = cdp_helper._build_webgl_profile("Google Inc. (Apple M2)", 0)
        self.assertEqual(apple["vendor"], "Google Inc. (Apple)")
        self.assertTrue(apple["renderer"].startswith("ANGLE (Apple, ANGLE Metal Renderer: Apple M2"))
        self.assertEqual(apple["maxVertexUniformVectors"], 4095)

    def test_explicit_angle_string_kept_verbatim(self):
        raw = "ANGLE (NVIDIA, NVIDIA GeForce RTX 5090 D (0x00002B87) Direct3D11 vs_5_0 ps_5_0, D3D11)"
        wg = cdp_helper._build_webgl_profile(raw, 0)
        self.assertEqual(wg["renderer"], raw)
        self.assertEqual(wg["vendor"], "Google Inc. (NVIDIA)")


class TestTamperResistanceMarkers(unittest.TestCase):
    def test_script_keeps_native_brand_checks_and_identity(self):
        fp = {"os": "Windows", "screen": "1280x720", "lang": "en-US,en;q=0.9",
              "webgl_vendor": "Google Inc. (NVIDIA)", "canvas_noise": True,
              "audio_noise": True, "timezone": "Auto", "dpr": 1.25}
        s = cdp_helper.build_environment_script("1", fp)
        # getter wrapper calls the original getter first (Illegal invocation for wrong this)
        self.assertIn("if (origGet) origGet.call(this);", s)
        # matchMedia is a method-shorthand wrapper, no `function matchMedia(`
        self.assertNotIn("function matchMedia(", s)
        self.assertIn("matchMedia(query) {", s)
        # debug renderer extension cached per context via WeakMap
        self.assertIn("debugExtByContext = new WeakMap()", s)
        # voices cached on prototype getters via WeakMap
        self.assertIn("voiceData = new WeakMap()", s)
        # native brand checks run before spoofed WebGL values
        self.assertIn("const nativeResult = orig.apply(this, arguments);", s)

    def test_round2_markers_native_shapes(self):
        fp = {"os": "Windows", "screen": "1280x720", "lang": "en-US,en;q=0.9",
              "webgl_vendor": "Google Inc. (NVIDIA)", "canvas_noise": True,
              "audio_noise": True, "timezone": "Auto", "dpr": 1.25}
        s = cdp_helper.build_environment_script("1", fp)
        # languages returns the same frozen array each call
        self.assertIn("const langsArr = Object.freeze([...cfg.langs]);", s)
        self.assertIn("defGetter(Navigator.prototype, 'languages', () => langsArr);", s)
        # GLSL ES 3.00 (OpenGL ES GLSL ES 3.0 Chromium) matches stock Chrome
        self.assertIn("WebGL GLSL ES 3.00 (OpenGL ES GLSL ES 3.0 Chromium)", s)
        # promise-returning wrappers brand-check through the original method
        self.assertIn("const brandChecked = (orig, thisArg, args, produce)", s)
        self.assertIn("brandChecked(orig, self, args,", s)
        self.assertIn("brandChecked(orig, this, arguments, () => null)", s)
        # devices live on MediaDeviceInfo.prototype / InputDeviceInfo.prototype (no own props)
        self.assertIn("typeof MediaDeviceInfo !== 'undefined' ? MediaDeviceInfo.prototype : Object.prototype", s)
        self.assertIn("Object.create(d.kind === 'videoinput' ? inputProto : deviceProto)", s)
        self.assertIn("getCapabilities()", s)
        # battery is a BatteryManager instance with no own properties
        self.assertIn("batteryProto = typeof BatteryManager !== 'undefined' && BatteryManager.prototype", s)
        self.assertIn("batteryInstance = Object.create(batteryProto);", s)


class TestInjectJsSwitch(unittest.TestCase):
    def test_script_only_built_when_switch_on(self):
        import inspect
        src = inspect.getsource(cdp_helper.maintain_cdp_environment)
        # switch defaults to on; when off no script is built/injected and no worker auto-attach
        self.assertIn('inject_js = fp.get("inject_js_fingerprint", True) is not False', src)
        self.assertIn('build_environment_script(profile_id, fp) if inject_js else ""', src)
        self.assertIn('build_worker_environment_script(profile_id, fp) if inject_js else ""', src)
        self.assertIn('if inject_js:', src)
        # protocol-level overrides are not gated by inject_js (they sit outside the guarded blocks)
        gated = ['await safe_call("Page.addScriptToEvaluateOnNewDocument"',
                 'await safe_call("Runtime.evaluate", {"expression": script}',
                 'await safe_call("Target.setAutoAttach"']
        for call in gated:
            idx = src.index(call)
            # the nearest preceding "if inject_js:" must be closer than the nearest preceding unguarded marker
            before = src[:idx]
            self.assertIn("if inject_js:", before, call)
            last_guard = before.rindex("if inject_js:")
            # guard must belong to this statement: no "async def"/"if ua_params"/"if tz_id"/"if locale_id" in between
            between = before[last_guard + len("if inject_js:"):]
            for marker in ("async def", "if ua_params", "if tz_id", "if locale_id", "if proxy_auth"):
                self.assertNotIn(marker, between, f"{call} guard crossed {marker}")

    def test_off_switch_does_not_touch_script_builders(self):
        fp = {"os": "Windows", "screen": "1280x720", "lang": "en-US,en;q=0.9",
              "webgl_vendor": "Google Inc. (NVIDIA)", "canvas_noise": True,
              "audio_noise": True, "timezone": "Asia/Tokyo", "dpr": 1, "inject_js_fingerprint": False}
        # build_environment_script ignores the flag (maintain_cdp_environment decides); script still valid
        s = cdp_helper.build_environment_script("1", fp)
        self.assertIn("devicePixelRatio", s)


class TestHumanInputHelpers(unittest.TestCase):
    def test_mouse_path_is_bezier_and_reaches_target(self):
        import random
        rng = random.Random(7)
        pts = cdp_helper.human_mouse_path(100, 100, 500, 300, rng)
        self.assertGreaterEqual(len(pts), 8)
        self.assertAlmostEqual(pts[-1][0], 500, delta=0.5)
        self.assertAlmostEqual(pts[-1][1], 300, delta=0.5)
        # path should not be a straight line: some intermediate point has non-zero deviation from the chord
        (x0, y0), (x1, y1) = (100, 100), (500, 300)
        dx, dy = x1 - x0, y1 - y0
        dev = max(abs((p[0] - x0) * dy - (p[1] - y0) * dx) / (dx * dx + dy * dy) ** 0.5 for p in pts[:-1])
        self.assertGreater(dev, 1.0)

    def test_short_move_single_step(self):
        import random
        self.assertEqual(cdp_helper.human_mouse_path(10, 10, 11, 10, random.Random(1)), [(11, 10)])

    def test_helpers_are_async_callables(self):
        import inspect
        for fn in (cdp_helper.human_mouse_move, cdp_helper.human_click, cdp_helper.human_type,
                   cdp_helper.human_scroll, cdp_helper.human_action_via_cdp):
            self.assertTrue(inspect.iscoroutinefunction(fn), fn.__name__)


class TestGeoConsistency(unittest.TestCase):
    GEO_CN = {"ip": "112.91.153.82", "country": "China", "countryCode": "CN", "timezone": "Asia/Shanghai"}
    GEO_US = {"ip": "1.2.3.4", "country": "United States", "countryCode": "US", "timezone": "America/New_York"}

    def test_mismatch_warns(self):
        res = cdp_helper.check_locale_geo_consistency("en-US,en;q=0.9", "Asia/Tokyo", self.GEO_CN)
        self.assertFalse(res["timezone_match"])
        self.assertFalse(res["lang_match"])
        self.assertEqual(len(res["warnings"]), 2)

    def test_match_no_warnings(self):
        res = cdp_helper.check_locale_geo_consistency("zh-CN,zh;q=0.9", "Asia/Shanghai", self.GEO_CN)
        self.assertTrue(res["timezone_match"])
        self.assertTrue(res["lang_match"])
        self.assertEqual(res["warnings"], [])

    def test_auto_timezone_skips_timezone_check(self):
        res = cdp_helper.check_locale_geo_consistency("en-US", "Auto", self.GEO_US)
        self.assertIsNone(res["timezone_match"])
        self.assertTrue(res["lang_match"])
        self.assertEqual(res["warnings"], [])

    def test_unknown_country_skips_language_check(self):
        geo = {"ip": "5.6.7.8", "country": "Atlantis", "countryCode": "ZZ", "timezone": "UTC"}
        res = cdp_helper.check_locale_geo_consistency("en-US", "UTC", geo)
        self.assertIsNone(res["lang_match"])
        self.assertTrue(res["timezone_match"])
        self.assertEqual(res["warnings"], [])


if __name__ == "__main__":
    unittest.main()
