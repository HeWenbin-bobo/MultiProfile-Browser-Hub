# -*- coding: utf-8 -*-
"""Lightweight pure-Python CDP (Chrome DevTools Protocol) & proxy helper (v2.5).

Provides:
1. Minimal RFC-6455 WebSocket client over asyncio (zero third-party dependencies).
2. Native CDP protocol overrides (User-Agent + Client Hints, Timezone via
   Emulation.setTimezoneOverride, Locale via Emulation.setLocaleOverride).
3. Deterministic per-profile JS environment isolation script with:
   - Native-code Function.prototype.toString masking (no global window flag leak)
   - Canvas getImageData + non-mutating toDataURL / toBlob / OffscreenCanvas noise
   - Cohesive WebGL1/WebGL2 parameter & extension profile
   - AudioBuffer channel noise
   - Deterministic MediaDevices enumerateDevices() IDs
   - Subtle deterministic ClientRects micro-jitter & Battery normalization
4. Graceful Browser.close over CDP so Chromium flushes SQLite storage before exit.
5. Standard HTTP(S) and SOCKS5 proxy connectivity testing.
"""

import asyncio
import base64
import hashlib
import json
import math
import os
import random
import re
import socket
import struct
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_get_json_local(url: str, timeout: float = 1.5) -> Optional[Any]:
    """Fetch JSON from localhost without routing through system HTTP proxy."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "MultiProfile-Browser-Hub/2.5"})
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return None


class AsyncCDPClient:
    """Minimal pure-Python RFC 6455 WebSocket client for Chrome DevTools Protocol."""

    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None
        self._msg_id = 0
        self._pending: Dict[int, asyncio.Future] = {}
        self._recv_task: Optional[asyncio.Task] = None
        self._event_callbacks = []
        self._closed = False

    async def connect(self, timeout: float = 5.0):
        parsed = urllib.parse.urlparse(self.ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        self.reader, self.writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )

        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.writer.write(handshake.encode("ascii"))
        await self.writer.drain()

        header_bytes = await asyncio.wait_for(self.reader.readuntil(b"\r\n\r\n"), timeout=timeout)
        status_line = header_bytes.split(b"\r\n", 1)[0]
        if b"101" not in status_line:
            raise ConnectionError(f"WebSocket handshake failed: {status_line!r}")

        self._recv_task = asyncio.create_task(self._recv_loop())

    def on_event(self, cb):
        self._event_callbacks.append(cb)

    async def _send_frame(self, opcode: int, payload: bytes):
        if self._closed or not self.writer:
            return
        header = bytearray()
        header.append(0x80 | (opcode & 0x0F))
        length = len(payload)
        mask_bit = 0x80
        if length < 126:
            header.append(mask_bit | length)
        elif length < 65536:
            header.append(mask_bit | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(mask_bit | 127)
            header.extend(struct.pack("!Q", length))

        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.writer.write(bytes(header) + masked)
        await self.writer.drain()

    async def _read_frame(self) -> Tuple[int, bytes]:
        assert self.reader is not None
        first_two = await self.reader.readexactly(2)
        b1, b2 = first_two[0], first_two[1]
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", await self.reader.readexactly(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", await self.reader.readexactly(8))[0]
        mask = await self.reader.readexactly(4) if masked else b""
        data = await self.reader.readexactly(length) if length else b""
        if masked and data:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        return opcode, data

    async def _recv_loop(self):
        try:
            while not self._closed:
                opcode, data = await self._read_frame()
                if opcode == 0x8:
                    break
                if opcode == 0x9:
                    await self._send_frame(0xA, data)
                    continue
                if opcode in (0x1, 0x2):
                    try:
                        msg = json.loads(data.decode("utf-8", errors="ignore"))
                    except Exception:
                        continue
                    msg_id = msg.get("id")
                    if msg_id is not None and msg_id in self._pending:
                        fut = self._pending.pop(msg_id)
                        if not fut.done():
                            fut.set_result(msg)
                    elif "method" in msg:
                        for cb in self._event_callbacks:
                            try:
                                cb(msg)
                            except Exception:
                                pass
        except Exception:
            pass
        finally:
            self._closed = True
            for fut in self._pending.values():
                if not fut.done():
                    fut.cancel()
            self._pending.clear()

    async def call(self, method: str, params: Optional[dict] = None, session_id: Optional[str] = None, timeout: float = 5.0) -> dict:
        if self._closed:
            raise ConnectionError("CDP WebSocket closed")
        self._msg_id += 1
        cid = self._msg_id
        payload: Dict[str, Any] = {"id": cid, "method": method, "params": params or {}}
        if session_id:
            payload["sessionId"] = session_id
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self._pending[cid] = fut
        await self._send_frame(0x1, json.dumps(payload).encode("utf-8"))
        return await asyncio.wait_for(fut, timeout=timeout)

    async def close(self):
        self._closed = True
        if self._recv_task and not self._recv_task.done():
            self._recv_task.cancel()
        if self.writer:
            try:
                self.writer.close()
                await self.writer.wait_closed()
            except Exception:
                pass


def _derive_hex(profile_id: str, label: str) -> str:
    return hashlib.sha256(f"mpbh-v2-{profile_id}-{label}".encode("utf-8")).hexdigest()


def _build_webgl_profile(webgl_raw: str, seed_int: int) -> Dict[str, Any]:
    """Build a realistic WebGL vendor/renderer pair from the configured GPU label.

    Chrome on Windows reports UNMASKED_VENDOR_WEBGL as "Google Inc. (<vendor>)"
    and UNMASKED_RENDERER_WEBGL as
    "ANGLE (<vendor>, <GPU model> (0x<device id>) Direct3D11 vs_5_0 ps_5_0, D3D11)".
    Accepts both the UI presets ("Google Inc. (NVIDIA)", "Google Inc. (Apple M2)")
    and an explicit ANGLE renderer string (used verbatim, vendor inferred).
    """
    raw = (webgl_raw or "").strip()
    low = raw.lower()

    def _renderer_for(vendor_key: str, fallback: str) -> str:
        if raw.lower().startswith("angle ("):
            return raw
        if vendor_key == "apple":
            model = "Apple M3" if "m3" in low else "Apple M2"
            return f"ANGLE (Apple, ANGLE Metal Renderer: {model}, Unspecified Version)"
        if vendor_key == "intel":
            return "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x0000A7A0) Direct3D11 vs_5_0 ps_5_0, D3D11)"
        if vendor_key == "amd":
            return "ANGLE (AMD, AMD Radeon RX 6700 XT (0x000073DF) Direct3D11 vs_5_0 ps_5_0, D3D11)"
        return fallback

    if "apple" in low:
        key = "apple"
        vendor = "Google Inc. (Apple)"
        renderer = _renderer_for(key, "")
    elif "intel" in low:
        key = "intel"
        vendor = "Google Inc. (Intel)"
        renderer = _renderer_for(key, "")
    elif "amd" in low or "radeon" in low:
        key = "amd"
        vendor = "Google Inc. (AMD)"
        renderer = _renderer_for(key, "")
    else:
        key = "nvidia"
        vendor = "Google Inc. (NVIDIA)"
        renderer = _renderer_for(
            key,
            "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 (0x00002504) Direct3D11 vs_5_0 ps_5_0, D3D11)",
        )

    if key == "apple":
        max_vp = 16384
        max_varying = 31
    elif key == "nvidia":
        max_vp = 32767 if (seed_int % 2 == 0) else 16384
        max_varying = 30
    else:
        max_vp = 16384
        max_varying = 30

    max_tex = 16384
    return {
        "vendor": vendor,
        "renderer": renderer,
        "maxTextureSize": max_tex,
        "maxRenderbufferSize": max_tex,
        "maxCubeMapTextureSize": max_tex,
        "maxVertexAttribs": 16,
        "maxVaryingVectors": max_varying,
        "maxVertexUniformVectors": 4095,
        "maxFragmentUniformVectors": 1024,
        "maxTextureImageUnits": 16,
        "maxCombinedTextureImageUnits": 32,
        "maxViewportDims": [max_vp, max_vp],
        "aliasedLineWidthRange": [1, 1],
        "aliasedPointSizeRange": [1, 1024],
    }


def _build_voices(os_type: str, primary_lang: str, langs: list) -> list:
    """Deterministic SpeechSynthesis voice list coherent with the spoofed OS/lang."""
    if os_type == "Mac":
        base = [
            ("Samantha", "en-US"), ("Alex", "en-US"), ("Daniel", "en-GB"),
            ("Ting-Ting", "zh-CN"), ("Kyoko", "ja-JP"),
        ]
    else:
        base = [
            ("Microsoft David - English (United States)", "en-US"),
            ("Microsoft Zira - English (United States)", "en-US"),
            ("Microsoft Hazel - English (United Kingdom)", "en-GB"),
            ("Microsoft Huihui - Chinese (Simplified, PRC)", "zh-CN"),
            ("Microsoft Haruka - Japanese (Japan)", "ja-JP"),
        ]
    want = {primary_lang.lower()} | {l.lower() for l in langs}
    out = []
    for name, lang in base:
        if lang.lower() in want or lang.lower().split("-")[0] in {w.split("-")[0] for w in want}:
            out.append({"voiceURI": name, "name": name, "lang": lang, "localService": True, "default": not out})
    if not out:
        out = [{"voiceURI": base[0][0], "name": base[0][0], "lang": base[0][1], "localService": True, "default": True}]
    return out


def build_environment_script(profile_id: str, fp: Dict[str, Any]) -> str:
    """Build deterministic per-profile JS environment override payload (v2.5)."""
    seed_bytes = hashlib.sha256(f"mpbh-env-{profile_id}".encode("utf-8")).digest()
    seed_int = int.from_bytes(seed_bytes[:4], "big")

    os_type = fp.get("os", "Windows")
    platform_str = "MacIntel" if os_type == "Mac" else "Win32"
    screen_str = fp.get("screen", "1920x1080")
    try:
        sw, sh = [int(x) for x in screen_str.lower().split("x")]
    except Exception:
        sw, sh = 1920, 1080

    lang_raw = fp.get("lang", "en-US,en;q=0.9")
    primary_lang = lang_raw.split(",")[0].strip() or "en-US"
    langs = [x.split(";")[0].strip() for x in lang_raw.split(",") if x.split(";")[0].strip()] or ["en-US", "en"]

    webgl_raw = fp.get("webgl_vendor", "Google Inc. (NVIDIA)")
    webgl_cfg = _build_webgl_profile(webgl_raw, seed_int)

    hw_cores = fp.get("hardware_concurrency") or [4, 8, 8, 12, 16][seed_int % 5]
    dev_mem = fp.get("device_memory") or [8, 8, 16][seed_int % 3]
    canvas_noise = bool(fp.get("canvas_noise", True))
    audio_noise = bool(fp.get("audio_noise", True))
    rect_noise = ((seed_int % 9) - 4) * 1e-5
    if rect_noise == 0:
        rect_noise = 2e-5

    media_devices = [
        {
            "deviceId": "default",
            "kind": "audioinput",
            "label": "",
            "groupId": _derive_hex(profile_id, "audio-in-group"),
        },
        {
            "deviceId": _derive_hex(profile_id, "audio-in-1"),
            "kind": "audioinput",
            "label": "",
            "groupId": _derive_hex(profile_id, "audio-in-group"),
        },
        {
            "deviceId": "default",
            "kind": "audiooutput",
            "label": "",
            "groupId": _derive_hex(profile_id, "audio-out-group"),
        },
        {
            "deviceId": _derive_hex(profile_id, "video-in-1"),
            "kind": "videoinput",
            "label": "",
            "groupId": _derive_hex(profile_id, "video-in-group"),
        },
    ]

    config = {
        "seed": seed_int,
        "platform": platform_str,
        "sw": sw,
        "sh": sh,
        "lang": primary_lang,
        "langs": langs,
        "webgl": webgl_cfg,
        "cores": int(hw_cores),
        "memory": int(dev_mem),
        "canvasNoise": canvas_noise,
        "audioNoise": audio_noise,
        "rectNoise": rect_noise,
        "mediaDevices": media_devices,
        "dpr": float(fp.get("dpr") or 1),
        "audioSampleRate": int(fp.get("audio_sample_rate") or 48000),
        "voices": _build_voices(os_type, primary_lang, langs),
    }

    cfg_json = json.dumps(config, ensure_ascii=False)

    return rf"""
(() => {{
  const cfg = {cfg_json};
  const nativeMap = new WeakMap();
  const origToString = Function.prototype.toString;

  const maskFn = (fn, name, length) => {{
    try {{
      Object.defineProperty(fn, 'name', {{ value: name, configurable: true }});
      if (typeof length === 'number') {{
        Object.defineProperty(fn, 'length', {{ value: length, configurable: true }});
      }}
    }} catch (_) {{}}
    nativeMap.set(fn, 'function ' + name + '() {{ [native code] }}');
    return fn;
  }};

  // Method-shorthand wrapper: non-constructible and has no own "prototype",
  // matching the shape of native methods (a plain function wrapper would leak).
  const patchedToString = maskFn(({{
    toString() {{
      if (nativeMap.has(this)) return nativeMap.get(this);
      return origToString.call(this);
    }},
  }}).toString, 'toString', 0);

  try {{
    Object.defineProperty(Function.prototype, 'toString', {{
      value: patchedToString,
      writable: true,
      configurable: true,
      enumerable: false,
    }});
  }} catch (_) {{}}

  function mulberry32(a) {{
    return function() {{
      let t = a += 0x6D2B79F5;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    }};
  }}

  // Wrap a native accessor: call the original getter first so a wrong `this`
  // still throws TypeError: Illegal invocation exactly like the native getter.
  const defGetter = (obj, prop, getter) => {{
    try {{
      const desc = Object.getOwnPropertyDescriptor(obj, prop);
      const origGet = desc && typeof desc.get === 'function' ? desc.get : null;
      const holder = {{
        get [prop]() {{
          if (origGet) origGet.call(this);
          return getter.call(this);
        }},
      }};
      const fn = maskFn(Object.getOwnPropertyDescriptor(holder, prop).get, 'get ' + prop, 0);
      Object.defineProperty(obj, prop, {{
        get: fn,
        enumerable: desc ? desc.enumerable : true,
        configurable: true,
      }});
    }} catch (_) {{}}
  }};

  const patchMethod = (proto, prop, wrapperFactory) => {{
    try {{
      if (!proto || typeof proto[prop] !== 'function') return;
      const orig = proto[prop];
      const wrapped = maskFn(wrapperFactory(orig), orig.name || prop, orig.length);
      Object.defineProperty(proto, prop, {{
        value: wrapped,
        writable: true,
        configurable: true,
        enumerable: true,
      }});
    }} catch (_) {{}}
  }};

  // For promise-returning natives: call the original with the caller's `this`
  // so a wrong receiver rejects/throws TypeError exactly like the native method,
  // and only replace the resolved value.
  const brandChecked = (orig, thisArg, args, produce) => {{
    const res = orig.apply(thisArg, args);
    const settle = (err) => {{
      if (err instanceof TypeError) throw err;
      return produce();
    }};
    if (res && typeof res.then === 'function') return res.then(() => produce(), settle);
    return Promise.resolve(produce());
  }};

  // 1. Navigator & Screen properties
  // Native `navigator.languages` returns the same frozen array each call.
  const langsArr = Object.freeze([...cfg.langs]);
  defGetter(Navigator.prototype, 'platform', () => cfg.platform);
  defGetter(Navigator.prototype, 'language', () => cfg.lang);
  defGetter(Navigator.prototype, 'languages', () => langsArr);
  defGetter(Navigator.prototype, 'hardwareConcurrency', () => cfg.cores);
  defGetter(Navigator.prototype, 'deviceMemory', () => cfg.memory);

  defGetter(Screen.prototype, 'width', () => cfg.sw);
  defGetter(Screen.prototype, 'height', () => cfg.sh);
  defGetter(Screen.prototype, 'availWidth', () => cfg.sw);
  defGetter(Screen.prototype, 'availHeight', () => Math.max(400, cfg.sh - 40));
  defGetter(Screen.prototype, 'colorDepth', () => 24);
  defGetter(Screen.prototype, 'pixelDepth', () => 24);

  // 1b. DPR / screen orientation / matchMedia coherence with configured screen
  try {{
    const dprHolder = {{ get devicePixelRatio() {{ return cfg.dpr; }} }};
    Object.defineProperty(window, 'devicePixelRatio', {{
      get: maskFn(Object.getOwnPropertyDescriptor(dprHolder, 'devicePixelRatio').get, 'get devicePixelRatio', 0),
      enumerable: true,
      configurable: true,
    }});
  }} catch (_) {{}}
  if (typeof ScreenOrientation !== 'undefined') {{
    defGetter(ScreenOrientation.prototype, 'type', () => (cfg.sw >= cfg.sh ? 'landscape-primary' : 'portrait-primary'));
    defGetter(ScreenOrientation.prototype, 'angle', () => 0);
  }}
  if (typeof window !== 'undefined' && window.matchMedia) {{
    const origMatchMedia = window.matchMedia.bind(window);
    const isLandscape = cfg.sw >= cfg.sh;
    const evalFeature = (name, value) => {{
      const n = name.trim().toLowerCase();
      const v = String(value || '').trim().toLowerCase();
      const px = (s) => parseFloat(s) || 0;
      if (n === 'device-width') return px(v) === cfg.sw;
      if (n === 'device-height') return px(v) === cfg.sh;
      if (n === 'min-device-width') return cfg.sw >= px(v);
      if (n === 'max-device-width') return cfg.sw <= px(v);
      if (n === 'min-device-height') return cfg.sh >= px(v);
      if (n === 'max-device-height') return cfg.sh <= px(v);
      if (n === 'orientation') return v === (isLandscape ? 'landscape' : 'portrait');
      if (n === 'resolution' || n === 'min-resolution' || n === 'max-resolution') {{
        let d = px(v);
        if (v.endsWith('dppx') || v.endsWith('x')) d = px(v);
        else if (v.endsWith('dpi')) d = px(v) / 96;
        else if (v.endsWith('dpcm')) d = px(v) / 37.8;
        if (n === 'resolution') return Math.abs(d - cfg.dpr) < 0.01;
        if (n === 'min-resolution') return cfg.dpr >= d - 0.01;
        return cfg.dpr <= d + 0.01;
      }}
      return null;
    }};
    const evalQuery = (q) => {{
      const s = String(q || '').trim();
      const parts = s.split(/\s+and\s+/i);
      let allKnown = true;
      for (const part of parts) {{
        const m = part.match(/^\(\s*([a-z-]+)\s*:\s*([^)]+)\)$/i);
        if (!m) {{ allKnown = false; break; }}
        const r = evalFeature(m[1], m[2]);
        if (r === null) {{ allKnown = false; break; }}
        if (!r) return {{ known: true, matches: false }};
      }}
      return {{ known: allKnown, matches: allKnown }};
    }};
    try {{
      const mmHolder = {{
        matchMedia(query) {{
          // Native matchMedia throws Illegal invocation for a wrong `this` but
          // accepts undefined/null/window (probed in Chrome 158).
          if (this !== undefined && this !== null && this !== window) {{
            throw new TypeError('Illegal invocation');
          }}
          const res = evalQuery(query);
          if (res.known) {{
            try {{
              // Proxy the real MediaQueryList: keeps instanceof/prototype/media and
              // event methods, while overriding `matches` without own properties.
              const real = origMatchMedia(String(query));
              return new Proxy(real, {{
                get(target, prop) {{
                  if (prop === 'matches') return !!res.matches;
                  const value = Reflect.get(target, prop, target);
                  if (typeof value !== 'function') return value;
                  const bound = value.bind(target);
                  try {{ maskFn(bound, String(prop), value.length); }} catch (_) {{}}
                  return bound;
                }},
                set(target, prop, value) {{ return Reflect.set(target, prop, value, target); }},
              }});
            }} catch (_) {{}}
          }}
          return origMatchMedia(query);
        }},
      }};
      const patchedMM = maskFn(mmHolder.matchMedia, 'matchMedia', 1);
      window.matchMedia = patchedMM;
    }} catch (_) {{}}
  }}

  // 2. Cohesive WebGL1 & WebGL2 parameter spoofing
  const patchWebGL = (proto, isWebGL2) => {{
    if (!proto) return;
    const wg = cfg.webgl;
    patchMethod(proto, 'getParameter', (orig) => ({{
      getParameter(param) {{
        // Native brand check: throws TypeError: Illegal invocation for a wrong `this`.
        const nativeResult = orig.apply(this, arguments);
        switch (param) {{
          case 37445: return wg.vendor;
          case 37446: return wg.renderer;
          case 3379: return wg.maxTextureSize;
          case 34024: return wg.maxRenderbufferSize;
          case 34076: return wg.maxCubeMapTextureSize;
          case 34921: return wg.maxVertexAttribs;
          case 36348: return wg.maxVaryingVectors;
          case 36347: return wg.maxVertexUniformVectors;
          case 36349: return wg.maxFragmentUniformVectors;
          case 34930: return wg.maxTextureImageUnits;
          case 35661: return wg.maxCombinedTextureImageUnits;
          case 3386: return new Int32Array(wg.maxViewportDims);
          case 33902: return new Float32Array(wg.aliasedLineWidthRange);
          case 33901: return new Float32Array(wg.aliasedPointSizeRange);
          case 7938: return isWebGL2
            ? 'WebGL 2.0 (OpenGL ES 3.0 Chromium)'
            : 'WebGL 1.0 (OpenGL ES 2.0 Chromium)';
          case 35724: return isWebGL2
            ? 'WebGL GLSL ES 3.00 (OpenGL ES GLSL ES 3.0 Chromium)'
            : 'WebGL GLSL ES 1.0 (OpenGL ES GLSL ES 1.0 Chromium)';
          default: return nativeResult;
        }}
      }},
    }}).getParameter);
  }};
  const patchWebGLDebug = (proto) => {{
    if (!proto) return;
    // Native Chrome returns the same WEBGL_debug_renderer_info object for repeated
    // calls on one context (a fresh object with the same prototype per context);
    // the constants live on the prototype, not as own properties.
    const debugExtByContext = new WeakMap();
    patchMethod(proto, 'getExtension', (orig) => ({{
      getExtension(name) {{
        const ext = orig.apply(this, arguments);
        if (ext && String(name).toLowerCase() === 'webgl_debug_renderer_info') {{
          try {{
            let spoofed = debugExtByContext.get(this);
            if (!spoofed) {{
              spoofed = Object.create(Object.getPrototypeOf(ext));
              debugExtByContext.set(this, spoofed);
            }}
            return spoofed;
          }} catch (_) {{}}
        }}
        return ext;
      }},
    }}).getExtension);
    patchMethod(proto, 'getSupportedExtensions', (orig) => ({{
      getSupportedExtensions() {{
        const list = orig.apply(this, arguments);
        if (!Array.isArray(list)) return list;
        // Keep the host list but guarantee the debug extension is present (some
        // drivers hide it); dedupe to avoid doubling.
        return Array.from(new Set(list.concat(['WEBGL_debug_renderer_info'])));
      }},
    }}).getSupportedExtensions);
  }};
  if (typeof WebGLRenderingContext !== 'undefined') {{ patchWebGL(WebGLRenderingContext.prototype, false); patchWebGLDebug(WebGLRenderingContext.prototype); }}
  if (typeof WebGL2RenderingContext !== 'undefined') {{ patchWebGL(WebGL2RenderingContext.prototype, true); patchWebGLDebug(WebGL2RenderingContext.prototype); }}

  // 3. Canvas getImageData + non-mutating toDataURL / toBlob / OffscreenCanvas noise
  if (cfg.canvasNoise && typeof CanvasRenderingContext2D !== 'undefined') {{
    const origGetImageData = CanvasRenderingContext2D.prototype.getImageData;

    const perturbPixels = (data, w, h) => {{
      if (!data || !data.length) return;
      const rng = mulberry32((cfg.seed ^ Math.imul(w, 73856093) ^ Math.imul(h, 19349663)) >>> 0);
      const step = Math.max(4, Math.floor(data.length / 256) * 4);
      for (let i = 0; i < data.length; i += step) {{
        if (data[i + 3] === 0) continue;
        const ch = i + (Math.floor(rng() * 3));
        const delta = rng() > 0.5 ? 1 : -1;
        const v = data[ch] + delta;
        data[ch] = v < 0 ? 0 : (v > 255 ? 255 : v);
      }}
    }};

    patchMethod(CanvasRenderingContext2D.prototype, 'getImageData', (orig) => ({{
      getImageData(sx, sy, sw, sh) {{
        const img = orig.apply(this, arguments);
        try {{
          if (img && img.data && img.width <= 2048 && img.height <= 2048) {{
            perturbPixels(img.data, img.width, img.height);
          }}
        }} catch (_) {{}}
        return img;
      }},
    }}).getImageData);

    const cloneWithNoise = (sourceCanvas) => {{
      try {{
        const w = sourceCanvas.width;
        const h = sourceCanvas.height;
        if (!w || !h || w > 2048 || h > 2048) return null;
        const clone = document.createElement('canvas');
        clone.width = w;
        clone.height = h;
        const cctx = clone.getContext('2d');
        if (!cctx) return null;
        cctx.drawImage(sourceCanvas, 0, 0);
        const img = origGetImageData.call(cctx, 0, 0, w, h);
        perturbPixels(img.data, w, h);
        cctx.putImageData(img, 0, 0);
        return clone;
      }} catch (_) {{
        return null;
      }}
    }};

    if (typeof HTMLCanvasElement !== 'undefined') {{
      patchMethod(HTMLCanvasElement.prototype, 'toDataURL', (orig) => ({{
        toDataURL() {{
          const clone = cloneWithNoise(this);
          return orig.apply(clone || this, arguments);
        }},
      }}).toDataURL);
      patchMethod(HTMLCanvasElement.prototype, 'toBlob', (orig) => ({{
        toBlob() {{
          const clone = cloneWithNoise(this);
          return orig.apply(clone || this, arguments);
        }},
      }}).toBlob);
    }}

    if (typeof OffscreenCanvas !== 'undefined' && OffscreenCanvas.prototype.convertToBlob) {{
      patchMethod(OffscreenCanvas.prototype, 'convertToBlob', (orig) => ({{
        convertToBlob() {{
          try {{
            if (this.width > 0 && this.height > 0 && this.width <= 2048 && this.height <= 2048) {{
              const clone = new OffscreenCanvas(this.width, this.height);
              const cctx = clone.getContext('2d');
              if (cctx && typeof cctx.getImageData === 'function') {{
                cctx.drawImage(this, 0, 0);
                const img = cctx.getImageData(0, 0, this.width, this.height);
                perturbPixels(img.data, this.width, this.height);
                cctx.putImageData(img, 0, 0);
                return orig.apply(clone, arguments);
              }}
            }}
          }} catch (_) {{}}
          return orig.apply(this, arguments);
        }},
      }}).convertToBlob);
    }}
  }}

  // 3b. AudioContext scalars (sampleRate / baseLatency / outputLatency) coherent with cfg
  if (typeof BaseAudioContext !== 'undefined') {{
    defGetter(BaseAudioContext.prototype, 'sampleRate', () => cfg.audioSampleRate);
    defGetter(BaseAudioContext.prototype, 'baseLatency', () => 0.01);
    defGetter(BaseAudioContext.prototype, 'outputLatency', () => 0.02);
  }}
  if (typeof AudioContext !== 'undefined' && AudioContext.prototype) {{
    patchMethod(AudioContext.prototype, 'close', (orig) => ({{
      close() {{ return orig.apply(this, arguments); }},
    }}).close);
  }}

  // 4. AudioBuffer channel noise (WeakSet avoids setting visible property on Float32Array)
  if (cfg.audioNoise && typeof AudioBuffer !== 'undefined') {{
    const noisedBuffers = new WeakSet();
    patchMethod(AudioBuffer.prototype, 'getChannelData', (orig) => ({{
      getChannelData() {{
        const data = orig.apply(this, arguments);
        if (data && data.length > 0 && !noisedBuffers.has(data)) {{
          const rng = mulberry32((cfg.seed ^ data.length) >>> 0);
          const step = Math.max(1, Math.floor(data.length / 64));
          for (let i = 0; i < data.length; i += step) {{
            data[i] += (rng() - 0.5) * 1e-7;
          }}
          noisedBuffers.add(data);
        }}
        return data;
      }},
    }}).getChannelData);
  }}

  // 5. Deterministic MediaDevices enumerateDevices()
  // Shape matches native Chrome: MediaDeviceInfo.prototype carries the getters
  // (and Symbol.toStringTag), so instances have no own properties and
  // Object.prototype.toString.call(info) === '[object MediaDeviceInfo]'.
  if (typeof MediaDevices !== 'undefined' && MediaDevices.prototype.enumerateDevices) {{
    const deviceProto = typeof MediaDeviceInfo !== 'undefined' ? MediaDeviceInfo.prototype : Object.prototype;
    const inputProto = typeof InputDeviceInfo !== 'undefined' && InputDeviceInfo.prototype
      ? InputDeviceInfo.prototype : deviceProto;
    const rawByInfo = new WeakMap();
    if (deviceProto !== Object.prototype) {{
      for (const prop of ['deviceId', 'kind', 'label', 'groupId']) {{
        try {{
          const holder = {{
            get [prop]() {{
              const d = rawByInfo.get(this);
              if (!d) throw new TypeError('Illegal invocation');
              return d[prop];
            }},
          }};
          Object.defineProperty(deviceProto, prop, {{
            get: maskFn(Object.getOwnPropertyDescriptor(holder, prop).get, 'get ' + prop, 0),
            enumerable: true,
            configurable: true,
          }});
        }} catch (_) {{}}
      }}
      try {{
        const toJsonHolder = {{
          toJSON() {{
            const d = rawByInfo.get(this);
            if (!d) throw new TypeError('Illegal invocation');
            return {{ deviceId: d.deviceId, kind: d.kind, label: d.label, groupId: d.groupId }};
          }},
        }};
        Object.defineProperty(deviceProto, 'toJSON', {{
          value: maskFn(toJsonHolder.toJSON, 'toJSON', 0),
          enumerable: true,
          configurable: true,
          writable: true,
        }});
      }} catch (_) {{}}
    }}
    if (inputProto !== deviceProto) {{
      // Native InputDeviceInfo has getCapabilities() (no own props on the instance).
      try {{
        const capsHolder = {{
          getCapabilities() {{
            if (!rawByInfo.get(this)) throw new TypeError('Illegal invocation');
            return {{}};
          }},
        }};
        Object.defineProperty(inputProto, 'getCapabilities', {{
          value: maskFn(capsHolder.getCapabilities, 'getCapabilities', 0),
          enumerable: true,
          configurable: true,
          writable: true,
        }});
      }} catch (_) {{}}
    }}

    patchMethod(MediaDevices.prototype, 'enumerateDevices', (orig) => ({{
      enumerateDevices() {{
        const self = this, args = arguments;
        return brandChecked(orig, self, args, () => cfg.mediaDevices.map((d) => {{
          const info = Object.create(d.kind === 'videoinput' ? inputProto : deviceProto);
          rawByInfo.set(info, d);
          return info;
        }}));
      }},
    }}).enumerateDevices);
  }}

  // 6. Subtle deterministic ClientRects micro-jitter
  if (typeof Element !== 'undefined' && Element.prototype.getBoundingClientRect) {{
    const jitter = cfg.rectNoise;
    const adjustRect = (r) => {{
      if (!r || (!r.width && !r.height)) return r;
      try {{
        if (typeof DOMRect !== 'undefined') {{
          return new DOMRect(r.x + jitter, r.y, r.width + jitter, r.height);
        }}
      }} catch (_) {{}}
      return r;
    }};
    patchMethod(Element.prototype, 'getBoundingClientRect', (orig) => ({{
      getBoundingClientRect() {{
        return adjustRect(orig.apply(this, arguments));
      }},
    }}).getBoundingClientRect);
  }}

  // 6b. SpeechSynthesis voices + WebGPU adapter (avoid leaking host voices/GPU)
  if (typeof SpeechSynthesis !== 'undefined' && SpeechSynthesis.prototype.getVoices) {{
    const voiceProto = typeof SpeechSynthesisVoice !== 'undefined' ? SpeechSynthesisVoice.prototype : null;
    const voiceData = new WeakMap();
    let voices;
    if (voiceProto) {{
      // Native voices have no own properties: values come from prototype getters.
      for (const prop of ['voiceURI', 'name', 'lang', 'localService', 'default']) {{
        try {{
          const holder = {{
            get [prop]() {{
              const d = voiceData.get(this);
              if (!d) throw new TypeError('Illegal invocation');
              return d[prop];
            }},
          }};
          Object.defineProperty(voiceProto, prop, {{
            get: maskFn(Object.getOwnPropertyDescriptor(holder, prop).get, 'get ' + prop, 0),
            enumerable: true,
            configurable: true,
          }});
        }} catch (_) {{}}
      }}
      voices = cfg.voices.map((v) => {{
        const voice = Object.create(voiceProto);
        voiceData.set(voice, v);
        return voice;
      }});
    }} else {{
      voices = cfg.voices.map((v) => {{
        const voice = {{}};
        Object.defineProperties(voice, {{
          voiceURI: {{ value: v.voiceURI, enumerable: true }},
          name: {{ value: v.name, enumerable: true }},
          lang: {{ value: v.lang, enumerable: true }},
          localService: {{ value: !!v.localService, enumerable: true }},
          default: {{ value: !!v.default, enumerable: true }},
        }});
        return voice;
      }});
    }}
    patchMethod(SpeechSynthesis.prototype, 'getVoices', (orig) => ({{
      getVoices() {{
        orig.apply(this, arguments); // native brand check (Illegal invocation for wrong `this`)
        // Native returns a fresh array each call holding the same voice objects.
        return voices.slice();
      }},
    }}).getVoices);
  }}
  if (typeof GPU !== 'undefined' && GPU.prototype && GPU.prototype.requestAdapter) {{
    patchMethod(GPU.prototype, 'requestAdapter', (orig) => ({{
      requestAdapter() {{
        return brandChecked(orig, this, arguments, () => null);
      }},
    }}).requestAdapter);
  }}

  // 7. Normalized Battery status for desktop consistency
  // Shape matches native Chrome: a BatteryManager instance (no own properties;
  // values live on BatteryManager.prototype getters).
  if (typeof Navigator !== 'undefined' && Navigator.prototype.getBattery) {{
    let batteryInstance = null;
    patchMethod(Navigator.prototype, 'getBattery', (orig) => ({{
      getBattery() {{
        const ensureBattery = () => {{
          if (batteryInstance) return batteryInstance;
          const batteryProto = typeof BatteryManager !== 'undefined' && BatteryManager.prototype
            ? BatteryManager.prototype : Object.prototype;
          const batteryValues = {{ charging: true, chargingTime: 0, dischargingTime: Infinity, level: 1 }};
          const batteryData = new WeakMap();
          if (batteryProto !== Object.prototype) {{
            for (const prop of ['charging', 'chargingTime', 'dischargingTime', 'level']) {{
              try {{
                const holder = {{
                  get [prop]() {{
                    const d = batteryData.get(this);
                    if (!d) throw new TypeError('Illegal invocation');
                    return d[prop];
                  }},
                }};
                Object.defineProperty(batteryProto, prop, {{
                  get: maskFn(Object.getOwnPropertyDescriptor(holder, prop).get, 'get ' + prop, 0),
                  enumerable: true,
                  configurable: true,
                }});
              }} catch (_) {{}}
            }}
            for (const prop of ['onchargingchange', 'onchargingtimechange', 'ondischargingtimechange', 'onlevelchange']) {{
              try {{
                Object.defineProperty(batteryProto, prop, {{
                  get() {{ return null; }},
                  set(_v) {{}},
                  enumerable: true,
                  configurable: true,
                }});
              }} catch (_) {{}}
            }}
            for (const method of ['addEventListener', 'removeEventListener', 'dispatchEvent']) {{
              try {{
                if (typeof batteryProto[method] === 'function') {{
                  const holder = {{
                    [method]() {{
                      if (!batteryData.get(this)) throw new TypeError('Illegal invocation');
                      return method === 'dispatchEvent' ? false : undefined;
                    }},
                  }};
                  Object.defineProperty(batteryProto, method, {{
                    value: maskFn(holder[method], method, method === 'dispatchEvent' ? 1 : 2),
                    writable: true,
                    configurable: true,
                    enumerable: true,
                  }});
                }}
              }} catch (_) {{}}
            }}
          }}
          batteryInstance = Object.create(batteryProto);
          batteryData.set(batteryInstance, batteryValues);
          return batteryInstance;
        }};
        return brandChecked(orig, this, arguments, ensureBattery);
      }},
    }}).getBattery);
  }}
}})();
"""


_GREASE_CHARS = [" ", "(", ":", "-", ".", "/", ")", ";", "=", "?", "_"]
_GREASE_VERSIONS = ["8", "99", "24"]
_BRAND_ORDERS = [[0, 1, 2], [0, 2, 1], [1, 0, 2], [1, 2, 0], [2, 0, 1], [2, 1, 0]]


def chromium_brand_list(major: int, full_version: Optional[str] = None) -> list:
    """Reproduce Chromium's UA-CH brand list (GenerateBrandVersionList, updated GREASE).

    Brand order and the GREASE brand/version are deterministic from the major
    version, so a spoofed UA that matches the real kernel produces exactly the
    brand list real Chrome would send.
    """
    seed = int(major)
    order = _BRAND_ORDERS[seed % 6]
    grease_brand = "Not" + _GREASE_CHARS[seed % len(_GREASE_CHARS)] + "A" + _GREASE_CHARS[(seed + 1) % len(_GREASE_CHARS)] + "Brand"
    grease_ver = _GREASE_VERSIONS[seed % len(_GREASE_VERSIONS)]
    grease_full = f"{grease_ver}.0.0.0"
    ver = full_version or f"{major}.0.0.0"
    out: list = [None, None, None]
    out[order[0]] = {"brand": grease_brand, "version": grease_ver, "full": grease_full}
    out[order[1]] = {"brand": "Chromium", "version": str(major), "full": ver}
    out[order[2]] = {"brand": "Google Chrome", "version": str(major), "full": ver}
    return out


def platform_version_for(os_type: str, host_build: Optional[str] = None) -> str:
    """UA-CH platformVersion consistent with the spoofed OS (Windows 11 24H2 / macOS 15)."""
    if os_type == "Mac":
        return "15.0.0"
    build = host_build or ""
    try:
        b = int(build)
    except (TypeError, ValueError):
        b = 0
    if b >= 26100:
        return "19.0.0"
    if b >= 22631:
        return "15.0.0"
    if b >= 22621:
        return "14.0.0"
    if b >= 22000:
        return "13.0.0"
    return "10.0.0"


def build_ua_override_params(fp: Dict[str, Any]) -> dict:
    """Build Emulation.setUserAgentOverride parameters including Client Hints."""
    ua = fp.get("ua", "")
    os_type = fp.get("os", "Windows")
    lang_raw = fp.get("lang", "en-US,en;q=0.9")
    platform_name = "macOS" if os_type == "Mac" else "Windows"
    nav_platform = "MacIntel" if os_type == "Mac" else "Win32"
    m = re.search(r"Chrome/(\d+)\.", ua)
    major = int(m.group(1)) if m else 131
    full_ver = re.search(r"Chrome/([\d.]+)", ua)
    full_version = full_ver.group(1) if full_ver else f"{major}.0.0.0"
    brands = chromium_brand_list(major, full_version)

    return {
        "userAgent": ua,
        "acceptLanguage": lang_raw,
        "platform": nav_platform,
        "userAgentMetadata": {
            "brands": [{"brand": b["brand"], "version": b["version"]} for b in brands],
            "fullVersionList": [{"brand": b["brand"], "version": b["full"]} for b in brands],
            "fullVersion": full_version,
            "platform": platform_name,
            "platformVersion": platform_version_for(os_type, fp.get("host_build")),
            "architecture": "arm" if os_type == "Mac" else "x86",
            "model": "",
            "mobile": False,
            "bitness": "64",
            "wow64": False,
        },
    }


def build_worker_environment_script(profile_id: str, fp: Dict[str, Any]) -> str:
    """Build the Worker-context override script (WorkerNavigator has no Screen/Canvas/WebGL).

    Page-level addScriptToEvaluateOnNewDocument does not run in dedicated/shared
    workers, so WorkerNavigator would leak the real host hardwareConcurrency /
    language / languages / platform unless we patch the worker target directly
    (via Target.setAutoAttach filter on the page session, see maintain_cdp_environment).
    """
    seed_bytes = hashlib.sha256(f"mpbh-env-{profile_id}".encode("utf-8")).digest()
    seed_int = int.from_bytes(seed_bytes[:4], "big")
    os_type = fp.get("os", "Windows")
    platform_str = "MacIntel" if os_type == "Mac" else "Win32"
    lang_raw = fp.get("lang", "en-US,en;q=0.9")
    primary_lang = lang_raw.split(",")[0].strip() or "en-US"
    langs = [x.split(";")[0].strip() for x in lang_raw.split(",") if x.split(";")[0].strip()] or ["en-US", "en"]
    hw_cores = fp.get("hardware_concurrency") or [4, 8, 8, 12, 16][seed_int % 5]
    dev_mem = fp.get("device_memory") or [8, 8, 16][seed_int % 3]
    config = {
        "platform": platform_str,
        "lang": primary_lang,
        "langs": langs,
        "cores": int(hw_cores),
        "memory": int(dev_mem),
    }
    cfg_json = json.dumps(config, ensure_ascii=False)
    return rf"""
(() => {{
  const cfg = {cfg_json};
  if (typeof WorkerNavigator === 'undefined') return;
  const origToString = Function.prototype.toString;
  const nativeMap = new WeakMap();
  const maskFn = (fn, name, length) => {{
    try {{
      Object.defineProperty(fn, 'name', {{ value: name, configurable: true }});
      if (typeof length === 'number') {{
        Object.defineProperty(fn, 'length', {{ value: length, configurable: true }});
      }}
    }} catch (_) {{}}
    nativeMap.set(fn, 'function ' + name + '() {{ [native code] }}');
    return fn;
  }};
  const patchedToString = maskFn(({{
    toString() {{
      if (nativeMap.has(this)) return nativeMap.get(this);
      return origToString.call(this);
    }},
  }}).toString, 'toString', 0);
  try {{
    Object.defineProperty(Function.prototype, 'toString', {{
      value: patchedToString, writable: true, configurable: true, enumerable: false,
    }});
  }} catch (_) {{}}
  const defGetter = (obj, prop, getter) => {{
    try {{
      const desc = Object.getOwnPropertyDescriptor(obj, prop);
      const origGet = desc && typeof desc.get === 'function' ? desc.get : null;
      const holder = {{
        get [prop]() {{
          if (origGet) origGet.call(this);
          return getter.call(this);
        }},
      }};
      const fn = maskFn(Object.getOwnPropertyDescriptor(holder, prop).get, 'get ' + prop, 0);
      Object.defineProperty(obj, prop, {{
        get: fn,
        enumerable: desc ? desc.enumerable : true,
        configurable: true,
      }});
    }} catch (_) {{}}
  }};
  defGetter(WorkerNavigator.prototype, 'hardwareConcurrency', () => cfg.cores);
  defGetter(WorkerNavigator.prototype, 'deviceMemory', () => cfg.memory);
  defGetter(WorkerNavigator.prototype, 'language', () => cfg.lang);
  defGetter(WorkerNavigator.prototype, 'languages', (() => {{ const a = Object.freeze([...cfg.langs]); return () => a; }})());
  defGetter(WorkerNavigator.prototype, 'platform', () => cfg.platform);
}})();
"""


def parse_proxy_auth(proxy_server: str) -> Tuple[str, Optional[Tuple[str, str]]]:
    """Split inline `user:pass@` credentials out of a proxy URL.

    Chromium's --proxy-server flag rejects inline credentials
    (ERR_NO_SUPPORTED_PROXIES), so the URL must be passed without userinfo and
    credentials supplied through the CDP Fetch.authRequired handler instead.
    Returns (server_without_credentials, (username, password) or None).
    """
    raw = (proxy_server or "").strip()
    if not raw:
        return "", None
    if "://" not in raw:
        raw = f"http://{raw}"
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return raw, None
    if not parsed.username and not parsed.password:
        return raw, None
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = f":{parsed.port}" if parsed.port else ""
    server = urllib.parse.urlunsplit((parsed.scheme, f"{host}{port}", parsed.path, parsed.query, parsed.fragment))
    username = urllib.parse.unquote(parsed.username) if parsed.username is not None else ""
    password = urllib.parse.unquote(parsed.password) if parsed.password is not None else ""
    return server, (username, password)


async def maintain_cdp_environment(port: int, profile_id: str, fp: Dict[str, Any], proc):
    """Attach to browser CDP and apply per-profile protocol & JS overrides across tabs.

    fp["inject_js_fingerprint"] (default True): when False, only protocol-level
    overrides (UA/UA-CH, timezone, locale, proxy auth) are applied and no JS
    fingerprint script is injected — for kernels that spoof fingerprints
    natively (fingerprint-chromium / Clearcote) so the two layers don't fight.
    """
    inject_js = fp.get("inject_js_fingerprint", True) is not False
    script = build_environment_script(profile_id, fp) if inject_js else ""
    worker_script = build_worker_environment_script(profile_id, fp) if inject_js else ""
    ua_params = build_ua_override_params(fp)
    tz_id = (fp.get("timezone") or "").strip()
    lang_raw = (fp.get("lang") or "en-US").split(",")[0].strip()
    locale_id = lang_raw.replace("-", "_") if lang_raw else ""
    proxy_auth = fp.get("proxy_auth") or None
    if proxy_auth:
        pa_user = str(proxy_auth.get("username") or "")
        pa_pass = str(proxy_auth.get("password") or "")
    else:
        pa_user = pa_pass = ""

    browser_ws = None
    for _ in range(40):
        if proc.poll() is not None:
            return
        info = await asyncio.to_thread(http_get_json_local, f"http://127.0.0.1:{port}/json/version", 0.8)
        if info and info.get("webSocketDebuggerUrl"):
            browser_ws = info["webSocketDebuggerUrl"]
            break
        await asyncio.sleep(0.2)

    if not browser_ws:
        return

    client = AsyncCDPClient(browser_ws)
    attached_sessions = set()

    # The injected script runs before any page script at document start; it is
    # idempotent because it patches the same prototypes in place.
    async def safe_call(method: str, params: dict, sid: str):
        try:
            await client.call(method, params, session_id=sid)
        except Exception:
            pass

    async def apply_to_session(sid: str, evaluate: bool = True):
        if sid in attached_sessions:
            return
        attached_sessions.add(sid)
        # Runtime.enable is the classic CDP automation leak (rebrowser-patches / Patchright)
        # and is never sent here. Page.enable is required for addScriptToEvaluateOnNewDocument
        # to take effect on navigations; it does not expose the Runtime console hook.
        await safe_call("Page.enable", {}, sid)
        if inject_js:
            await safe_call("Page.addScriptToEvaluateOnNewDocument", {"source": script}, sid)
        if ua_params.get("userAgent"):
            await safe_call("Emulation.setUserAgentOverride", ua_params, sid)
        if tz_id and tz_id.lower() != "auto":
            await safe_call("Emulation.setTimezoneOverride", {"timezoneId": tz_id}, sid)
        if locale_id:
            await safe_call("Emulation.setLocaleOverride", {"locale": locale_id}, sid)
        if proxy_auth:
            # Chromium --proxy-server rejects inline user:pass@; proxy credentials are
            # answered here via CDP Fetch.authRequired (paused requests are continued
            # immediately so interception is transparent).
            await safe_call("Fetch.enable", {
                "patterns": [{"urlPattern": "*"}],
                "handleAuthRequests": True,
            }, sid)
        if inject_js:
            # Auto-attach dedicated/shared workers for this page so WorkerNavigator can
            # be patched before the worker script runs (page-level addScriptToEvaluate
            # OnNewDocument does not apply inside workers).
            await safe_call("Target.setAutoAttach", {
                "autoAttach": True,
                "waitForDebuggerOnStart": True,
                "flatten": True,
                "filter": [{"type": "worker", "exclude": False}],
            }, sid)
            if evaluate:
                await safe_call("Runtime.evaluate", {"expression": script}, sid)

    async def prepare_worker(sid: str):
        try:
            if inject_js:
                await safe_call("Runtime.evaluate", {"expression": worker_script}, sid)
        finally:
            try:
                await client.call("Runtime.runIfWaitingForDebugger", {}, session_id=sid)
            except Exception:
                pass

    async def prepare_target(sid: str):
        # New target paused on start: install overrides first, then let the page run.
        try:
            await apply_to_session(sid, evaluate=False)
        finally:
            try:
                await client.call("Runtime.runIfWaitingForDebugger", {}, session_id=sid)
            except Exception:
                pass
        if inject_js:
            # Also patch an already-loaded document (e.g. the initial tab); the script is idempotent.
            await safe_call("Runtime.evaluate", {"expression": script}, sid)

    def handle_event(msg: dict):
        method = msg.get("method")
        params = msg.get("params", {})
        ev_sid = msg.get("sessionId") or ""
        if method == "Target.attachedToTarget":
            sid = params.get("sessionId")
            tinfo = params.get("targetInfo", {})
            if sid and tinfo.get("type") in ("page", "iframe"):
                asyncio.create_task(prepare_target(sid))
            elif sid and tinfo.get("type") in ("worker", "shared_worker"):
                asyncio.create_task(prepare_worker(sid))
        elif method == "Target.targetCreated":
            tinfo = params.get("targetInfo", {})
            tid = tinfo.get("targetId")
            if tid and tinfo.get("type") == "page":
                asyncio.create_task(client.call("Target.attachToTarget", {"targetId": tid, "flatten": True}))
        elif method == "Fetch.requestPaused":
            if proxy_auth and ev_sid:
                rid = params.get("requestId")
                if rid:
                    asyncio.create_task(client.call("Fetch.continueRequest", {"requestId": rid}, session_id=ev_sid))
        elif method == "Fetch.authRequired":
            if proxy_auth and ev_sid:
                rid = params.get("requestId")
                if rid:
                    asyncio.create_task(client.call("Fetch.continueWithAuth", {
                        "requestId": rid,
                        "authChallengeResponse": {
                            "response": "ProvideCredentials",
                            "username": pa_user,
                            "password": pa_pass,
                        },
                    }, session_id=ev_sid))

    try:
        await client.connect(timeout=3.0)
        client.on_event(handle_event)
        # waitForDebuggerOnStart + Runtime.runIfWaitingForDebugger pauses each new target
        # until our overrides are installed, so page scripts never run before the patch.
        await client.call("Target.setAutoAttach", {
            "autoAttach": True,
            "waitForDebuggerOnStart": True,
            "flatten": True,
        })
        await client.call("Target.setDiscoverTargets", {"discover": True})

        targets_resp = await client.call("Target.getTargets")
        for t in targets_resp.get("result", {}).get("targetInfos", []):
            if t.get("type") == "page":
                try:
                    att = await client.call("Target.attachToTarget", {"targetId": t["targetId"], "flatten": True})
                    sid = att.get("result", {}).get("sessionId")
                    if sid:
                        await apply_to_session(sid)
                except Exception:
                    pass

        while proc.poll() is None and not client._closed:
            await asyncio.sleep(1.5)
    except Exception:
        pass
    finally:
        await client.close()


async def close_browser_via_cdp(port: int, timeout: float = 2.0) -> bool:
    """Ask Chromium to close gracefully via CDP Browser.close so storage flushes cleanly."""
    info = await asyncio.to_thread(http_get_json_local, f"http://127.0.0.1:{port}/json/version", 0.8)
    ws_url = info.get("webSocketDebuggerUrl") if info else None
    if not ws_url:
        return False
    client = AsyncCDPClient(ws_url)
    try:
        await client.connect(timeout=timeout)
        await client.call("Browser.close", {}, timeout=timeout)
        return True
    except Exception:
        return False
    finally:
        await client.close()


async def tile_browser_window_via_cdp(port: int, left: int, top: int, width: int, height: int, timeout: float = 2.5) -> bool:
    """Move and resize a running Chromium window cross-platform via CDP Browser.setWindowBounds."""
    info = await asyncio.to_thread(http_get_json_local, f"http://127.0.0.1:{port}/json/version", 0.8)
    ws_url = info.get("webSocketDebuggerUrl") if info else None
    if not ws_url:
        return False
    client = AsyncCDPClient(ws_url)
    try:
        await client.connect(timeout=timeout)
        targets = await client.call("Target.getTargets", {}, timeout=timeout)
        page_tid = None
        for t in targets.get("result", {}).get("targetInfos", []):
            if t.get("type") == "page":
                page_tid = t.get("targetId")
                break
        if not page_tid:
            return False
        win = await client.call("Browser.getWindowForTarget", {"targetId": page_tid}, timeout=timeout)
        wid = win.get("result", {}).get("windowId")
        if wid is None:
            return False
        await client.call("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "normal"}}, timeout=timeout)
        await client.call(
            "Browser.setWindowBounds",
            {
                "windowId": wid,
                "bounds": {
                    "left": int(left),
                    "top": int(top),
                    "width": max(360, int(width)),
                    "height": max(300, int(height)),
                },
            },
            timeout=timeout,
        )
        return True
    except Exception:
        return False
    finally:
        await client.close()


async def export_cookies_via_cdp(port: int, timeout: float = 3.5) -> Optional[list]:
    """Export live decrypted cookies from a running Chromium profile via CDP Storage.getCookies."""
    info = await asyncio.to_thread(http_get_json_local, f"http://127.0.0.1:{port}/json/version", 0.8)
    ws_url = info.get("webSocketDebuggerUrl") if info else None
    if not ws_url:
        return None
    client = AsyncCDPClient(ws_url)
    try:
        await client.connect(timeout=timeout)
        res = await client.call("Storage.getCookies", {}, timeout=timeout)
        cookies = res.get("result", {}).get("cookies")
        if isinstance(cookies, list):
            return cookies
        return []
    except Exception:
        return None
    finally:
        await client.close()


async def import_cookies_via_cdp(port: int, cookies: list, timeout: float = 4.0) -> Tuple[bool, int, str]:
    """Import standard JSON cookie objects into a running Chromium profile via CDP Storage.setCookies."""
    info = await asyncio.to_thread(http_get_json_local, f"http://127.0.0.1:{port}/json/version", 0.8)
    ws_url = info.get("webSocketDebuggerUrl") if info else None
    if not ws_url:
        return False, 0, "未连接到运行中的浏览器 CDP 端口"
    cleaned = []
    valid_samesite = {"Strict", "Lax", "None"}
    for raw in cookies or []:
        if not isinstance(raw, dict):
            continue
        name = raw.get("name")
        value = raw.get("value")
        if not name or value is None:
            continue
        item: Dict[str, Any] = {
            "name": str(name),
            "value": str(value),
            "path": str(raw.get("path") or "/"),
        }
        domain = raw.get("domain") or raw.get("host")
        if domain:
            item["domain"] = str(domain)
        elif raw.get("url"):
            item["url"] = str(raw["url"])
        else:
            continue
        if raw.get("secure") is not None:
            item["secure"] = bool(raw["secure"])
        if raw.get("httpOnly") is not None:
            item["httpOnly"] = bool(raw["httpOnly"])
        ss = raw.get("sameSite")
        if isinstance(ss, str) and ss.capitalize() in valid_samesite:
            item["sameSite"] = ss.capitalize()
        exp = raw.get("expires", raw.get("expirationDate"))
        if isinstance(exp, (int, float)) and exp > 0:
            item["expires"] = float(exp)
        cleaned.append(item)
    if not cleaned:
        return False, 0, "JSON 中未解析到有效的 Cookie 条目"

    client = AsyncCDPClient(ws_url)
    try:
        await client.connect(timeout=timeout)
        await client.call("Storage.setCookies", {"cookies": cleaned}, timeout=timeout)
        return True, len(cleaned), ""
    except Exception as e:
        return False, 0, f"CDP 注入 Cookie 失败: {e}"
    finally:
        await client.close()


def _test_socks5_proxy(host: str, port: int, username: Optional[str], password: Optional[str], timeout: float = 6.0) -> dict:
    """Minimal SOCKS5 handshake + HTTP GET http://api.ipify.org?format=json."""
    t0 = time.time()
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        if username is not None and password is not None:
            sock.sendall(b"\x05\x02\x00\x02")
        else:
            sock.sendall(b"\x05\x01\x00")
        resp = sock.recv(2)
        if len(resp) < 2 or resp[0] != 5:
            raise ValueError("非标准 SOCKS5 服务端响应")
        method = resp[1]
        if method == 0xFF:
            raise PermissionError("SOCKS5 代理拒绝认证方式")
        if method == 0x02:
            u_b = (username or "").encode("utf-8")
            p_b = (password or "").encode("utf-8")
            sock.sendall(bytes([1, len(u_b)]) + u_b + bytes([len(p_b)]) + p_b)
            auth_resp = sock.recv(2)
            if len(auth_resp) < 2 or auth_resp[1] != 0:
                raise PermissionError("SOCKS5 用户名或密码认证失败")

        target = b"api.ipify.org"
        req = b"\x05\x01\x00\x03" + bytes([len(target)]) + target + struct.pack("!H", 80)
        sock.sendall(req)
        rep = sock.recv(4)
        if len(rep) < 4 or rep[1] != 0:
            raise ConnectionError(f"SOCKS5 连接目标失败 (code={rep[1] if len(rep) > 1 else 'unknown'})")
        atyp = rep[3]
        if atyp == 1:
            sock.recv(4)
        elif atyp == 3:
            ln = sock.recv(1)[0]
            sock.recv(ln)
        elif atyp == 4:
            sock.recv(16)
        sock.recv(2)

        http_req = (
            b"GET /?format=json HTTP/1.1\r\n"
            b"Host: api.ipify.org\r\n"
            b"User-Agent: Mozilla/5.0\r\n"
            b"Connection: close\r\n\r\n"
        )
        sock.sendall(http_req)
        chunks = []
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            chunks.append(chunk)
        raw = b"".join(chunks).decode("utf-8", errors="ignore")
        body = raw.split("\r\n\r\n", 1)[-1].strip()
        m = re.search(r'\{.*"ip"\s*:\s*"([^"]+)"', body, re.S)
        if not m:
            raise ValueError(f"未能解析出口 IP: {body[:100]}")
        elapsed = round((time.time() - t0) * 1000)
        return {"success": True, "ip": m.group(1), "latency_ms": elapsed}


def test_proxy_connectivity(proxy_server: str) -> dict:
    """Test HTTP/HTTPS or SOCKS5 proxy connectivity and measure exit IP & latency."""
    proxy = (proxy_server or "").strip()
    if not proxy:
        return {"success": False, "error": "代理地址不能为空"}

    if "://" not in proxy:
        proxy = f"http://{proxy}"

    parsed = urllib.parse.urlparse(proxy)
    scheme = (parsed.scheme or "http").lower()

    try:
        if scheme in ("socks5", "socks5h"):
            if not parsed.hostname or not parsed.port:
                return {"success": False, "error": "SOCKS5 地址格式错误，应为 socks5://host:port"}
            res = _test_socks5_proxy(
                parsed.hostname,
                parsed.port,
                urllib.parse.unquote(parsed.username) if parsed.username else None,
                urllib.parse.unquote(parsed.password) if parsed.password else None,
            )
            res["proxy"] = proxy
            return res

        t0 = time.time()
        proxy_handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        opener = urllib.request.build_opener(proxy_handler)
        req_obj = urllib.request.Request(
            "http://api.ipify.org?format=json",
            headers={"User-Agent": "Mozilla/5.0"},
        )
        with opener.open(req_obj, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            elapsed = round((time.time() - t0) * 1000)
            return {
                "success": True,
                "ip": data.get("ip"),
                "latency_ms": elapsed,
                "proxy": proxy,
            }
    except Exception as e:
        return {"success": False, "error": f"代理无法连通: {str(e)}"}


# ----------------- Geo consistency (hint only) -----------------
_GEO_CACHE: Dict[str, Tuple[float, dict]] = {}
_GEO_TTL = 600.0
_GEO_FIELDS = "status,country,countryCode,timezone,query"

# Expected primary language prefix per country code (conservative; unknown -> None).
_COUNTRY_LANGS = {
    "CN": {"zh"}, "TW": {"zh"}, "HK": {"zh"}, "MO": {"zh"},
    "JP": {"ja"}, "KR": {"ko"},
    "US": {"en"}, "GB": {"en"}, "AU": {"en"}, "CA": {"en"}, "NZ": {"en"}, "IE": {"en"}, "SG": {"en"}, "IN": {"en"},
    "DE": {"de"}, "AT": {"de"}, "CH": {"de", "fr", "it"},
    "FR": {"fr"}, "BE": {"fr", "nl"}, "ES": {"es"}, "MX": {"es"}, "AR": {"es"},
    "IT": {"it"}, "RU": {"ru"}, "BR": {"pt"}, "PT": {"pt"}, "NL": {"nl"}, "SE": {"sv"},
}


def _geo_lookup_ip(ip: str) -> Optional[dict]:
    """Query ip-api.com for a specific IP (direct, bypassing system proxy)."""
    now = time.time()
    cached = _GEO_CACHE.get(ip)
    if cached and now - cached[0] < _GEO_TTL:
        return cached[1]
    try:
        url = f"http://ip-api.com/json/{urllib.parse.quote(ip)}?fields={_GEO_FIELDS}"
        req = urllib.request.Request(url, headers={"User-Agent": "MultiProfile-Browser-Hub/2.5"})
        with _NO_PROXY_OPENER.open(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if not isinstance(data, dict) or data.get("status") != "success":
            return None
        geo = {
            "ip": data.get("query") or ip,
            "country": data.get("country") or "",
            "countryCode": (data.get("countryCode") or "").upper(),
            "timezone": data.get("timezone") or "",
        }
        _GEO_CACHE[ip] = (now, geo)
        return geo
    except Exception:
        return None


def fetch_exit_geo(proxy_server: str = "") -> dict:
    """Resolve the exit IP (via proxy when configured, else direct) and its geo info."""
    proxy = (proxy_server or "").strip()
    if proxy:
        conn = test_proxy_connectivity(proxy)
        if not conn.get("success"):
            return {"success": False, "error": conn.get("error") or "代理无法连通"}
        ip = conn.get("ip") or ""
    else:
        geo = _geo_lookup_ip("")  # ip-api with empty query = caller's IP
        if not geo:
            return {"success": False, "error": "无法查询出口 IP 归属地"}
        return {"success": True, **geo, "proxy": ""}
    if not ip:
        return {"success": False, "error": "未能获取出口 IP"}
    geo = _geo_lookup_ip(ip)
    if not geo:
        return {"success": False, "error": "无法查询出口 IP 归属地", "ip": ip}
    return {"success": True, **geo, "proxy": proxy}


def check_locale_geo_consistency(profile_lang: str, profile_timezone: str, geo: dict) -> dict:
    """Compare a profile's timezone/language with the exit IP geo. Hint only, never mutates."""
    warnings: List[str] = []
    tz = (profile_timezone or "").strip()
    geo_tz = (geo.get("timezone") or "").strip()
    tz_match: Optional[bool] = None
    if tz and tz.lower() != "auto" and geo_tz:
        tz_match = tz == geo_tz
        if not tz_match:
            warnings.append(f"时区 {tz} 与出口 IP 归属地时区 {geo_tz} 不一致")
    primary_display = (profile_lang or "").split(",")[0].split(";")[0].strip()
    primary = primary_display.lower()
    prefix = primary.split("-")[0] if primary else ""
    expected = _COUNTRY_LANGS.get((geo.get("countryCode") or "").upper())
    lang_match: Optional[bool] = None
    if prefix and expected:
        lang_match = prefix in expected
        if not lang_match:
            warnings.append(f"语言 {primary_display} 与出口 IP 国家 {geo.get('countryCode')} 常用语言不一致")
    return {
        "success": True,
        "ip": geo.get("ip", ""),
        "country": geo.get("country", ""),
        "countryCode": geo.get("countryCode", ""),
        "geo_timezone": geo_tz,
        "profile_timezone": tz or "Auto",
        "timezone_match": tz_match,
        "profile_lang": primary_display,
        "lang_match": lang_match,
        "warnings": warnings,
    }


# ----------------- Human-like input (thin optional wrapper) -----------------
def _ease_in_out(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def human_mouse_path(x0: float, y0: float, x1: float, y1: float, rng: Optional[random.Random] = None) -> List[Tuple[float, float]]:
    """Cubic Bezier mouse path with random control points and a slight overshoot on long moves."""
    rng = rng or random.Random()
    dx, dy = x1 - x0, y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 2:
        return [(x1, y1)]
    # perpendicular offset for control points
    nx, ny = -dy / dist, dx / dist
    bend1 = rng.uniform(-0.18, 0.18) * dist
    bend2 = rng.uniform(-0.18, 0.18) * dist
    c1x, c1y = x0 + dx * 0.3 + nx * bend1, y0 + dy * 0.3 + ny * bend1
    c2x, c2y = x0 + dx * 0.7 + nx * bend2, y0 + dy * 0.7 + ny * bend2
    steps = max(8, min(60, int(dist / 18) + rng.randint(4, 10)))
    pts: List[Tuple[float, float]] = []
    for i in range(1, steps + 1):
        t = _ease_in_out(i / steps)
        mt = 1 - t
        x = mt**3 * x0 + 3 * mt**2 * t * c1x + 3 * mt * t**2 * c2x + t**3 * x1
        y = mt**3 * y0 + 3 * mt**2 * t * c1y + 3 * mt * t**2 * c2y + t**3 * y1
        pts.append((round(x, 1), round(y, 1)))
    if dist > 220 and rng.random() < 0.5:
        # small overshoot then settle back
        ox, oy = x1 + dx / dist * rng.uniform(3, 9), y1 + dy / dist * rng.uniform(3, 9)
        pts.append((round(ox, 1), round(oy, 1)))
        pts.append((round(x1, 1), round(y1, 1)))
    return pts


async def human_mouse_move(client, session_id: str, x0: float, y0: float, x1: float, y1: float,
                           rng: Optional[random.Random] = None, button: str = "none") -> int:
    """Dispatch a human-like mouse move via CDP Input.dispatchMouseEvent. Returns number of steps."""
    rng = rng or random.Random()
    pts = human_mouse_path(x0, y0, x1, y1, rng)
    for px, py in pts:
        await client.call("Input.dispatchMouseEvent", {
            "type": "mouseMoved", "x": px, "y": py, "button": button, "buttons": 0,
        }, session_id=session_id, timeout=5.0)
        await asyncio.sleep(rng.uniform(0.004, 0.018))
    return len(pts)


async def human_click(client, session_id: str, x: float, y: float,
                      x0: Optional[float] = None, y0: Optional[float] = None,
                      rng: Optional[random.Random] = None) -> None:
    """Move from (x0,y0) (or nearby random point) to (x,y), pause, press and release."""
    rng = rng or random.Random()
    if x0 is None or y0 is None:
        x0, y0 = x + rng.uniform(-120, 120), y + rng.uniform(-80, 80)
    await human_mouse_move(client, session_id, x0, y0, x, y, rng)
    await asyncio.sleep(rng.uniform(0.06, 0.22))
    await client.call("Input.dispatchMouseEvent", {
        "type": "mousePressed", "x": x, "y": y, "button": "left", "buttons": 1, "clickCount": 1,
    }, session_id=session_id, timeout=5.0)
    await asyncio.sleep(rng.uniform(0.04, 0.12))
    await client.call("Input.dispatchMouseEvent", {
        "type": "mouseReleased", "x": x, "y": y, "button": "left", "buttons": 0, "clickCount": 1,
    }, session_id=session_id, timeout=5.0)


async def human_type(client, session_id: str, text: str, rng: Optional[random.Random] = None) -> int:
    """Type text with per-character keyDown/keyUp and human-ish delays. Returns characters sent."""
    rng = rng or random.Random()
    sent = 0
    for ch in text or "":
        if ch == "\n":
            key, code, vk = "Enter", "Enter", 13
            text_val = "\r"
        else:
            key, code, vk = ch, "", 0
            text_val = ch
        params = {"type": "keyDown", "key": key, "text": text_val, "unmodifiedText": text_val}
        if code:
            params["code"] = code
        if vk:
            params["windowsVirtualKeyCode"] = vk
        await client.call("Input.dispatchKeyEvent", params, session_id=session_id, timeout=5.0)
        await asyncio.sleep(rng.uniform(0.035, 0.11))
        await client.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": key, "code": code} if code else {"type": "keyUp", "key": key}, session_id=session_id, timeout=5.0)
        await asyncio.sleep(rng.uniform(0.03, 0.13))
        if rng.random() < 0.08:
            await asyncio.sleep(rng.uniform(0.15, 0.45))  # occasional thinking pause
        sent += 1
    return sent


async def human_scroll(client, session_id: str, x: float, y: float, delta_y: float,
                       rng: Optional[random.Random] = None) -> int:
    """Scroll by delta_y in several wheel ticks with human-ish pauses. Returns tick count."""
    rng = rng or random.Random()
    total = float(delta_y or 0)
    if abs(total) < 1:
        return 0
    ticks = max(3, min(14, int(abs(total) / 90) + rng.randint(1, 3)))
    remaining = total
    for i in range(ticks):
        part = remaining if i == ticks - 1 else round(total / ticks * rng.uniform(0.75, 1.25), 1)
        remaining -= part
        await client.call("Input.dispatchMouseEvent", {
            "type": "mouseWheel", "x": x, "y": y, "deltaX": 0, "deltaY": part,
        }, session_id=session_id, timeout=5.0)
        await asyncio.sleep(rng.uniform(0.035, 0.12))
    return ticks


def _find_page_ws_url(port: int) -> Optional[str]:
    """Return the webSocketDebuggerUrl of the first page target on a local CDP port."""
    targets = http_get_json_local(f"http://127.0.0.1:{port}/json", 1.0)
    if not isinstance(targets, list):
        return None
    for t in targets:
        if isinstance(t, dict) and t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
            return t["webSocketDebuggerUrl"]
    return None


async def human_action_via_cdp(port: int, action: str, params: Optional[dict] = None,
                               humanize: bool = True, timeout: float = 8.0) -> dict:
    """Perform one thin, optional input action on the first page target of a running profile.

    action: move (x,y[,x0,y0]) | click (x,y[,x0,y0]) | type (text) | scroll (x,y,delta_y)
    humanize=False sends a single native CDP input event; True uses the human-like helpers.
    """
    params = params or {}
    ws_url = await asyncio.to_thread(_find_page_ws_url, port)
    if not ws_url:
        return {"success": False, "error": "未找到运行中的页面 target（CDP /json 不可达）"}
    client = AsyncCDPClient(ws_url)
    rng = random.Random()
    try:
        await client.connect(timeout=min(timeout, 4.0))
        if action == "move":
            x, y = float(params.get("x") or 0), float(params.get("y") or 0)
            x0, y0 = params.get("x0"), params.get("y0")
            if x0 is None or y0 is None:
                x0, y0 = x + rng.uniform(-60, 60), y + rng.uniform(-40, 40)
            if humanize:
                steps = await human_mouse_move(client, None, float(x0), float(y0), x, y, rng)
            else:
                await client.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y, "button": "none", "buttons": 0}, timeout=5.0)
                steps = 1
            return {"success": True, "action": action, "humanize": bool(humanize), "steps": steps, "x": x, "y": y}
        if action == "click":
            x, y = float(params.get("x") or 0), float(params.get("y") or 0)
            x0, y0 = params.get("x0"), params.get("y0")
            if humanize:
                await human_click(client, None, x, y, float(x0) if x0 is not None else None, float(y0) if y0 is not None else None, rng)
            else:
                await client.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "buttons": 1, "clickCount": 1}, timeout=5.0)
                await client.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "buttons": 0, "clickCount": 1}, timeout=5.0)
            return {"success": True, "action": action, "humanize": bool(humanize), "x": x, "y": y}
        if action == "type":
            text = str(params.get("text") or "")
            if humanize:
                n = await human_type(client, None, text, rng)
            else:
                await client.call("Input.insertText", {"text": text}, timeout=5.0)
                n = len(text)
            return {"success": True, "action": action, "humanize": bool(humanize), "chars": n}
        if action == "scroll":
            x, y = float(params.get("x") or 0), float(params.get("y") or 0)
            delta_y = float(params.get("delta_y") or 0)
            if humanize:
                ticks = await human_scroll(client, None, x, y, delta_y, rng)
            else:
                await client.call("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": x, "y": y, "deltaX": 0, "deltaY": delta_y}, timeout=5.0)
                ticks = 1
            return {"success": True, "action": action, "humanize": bool(humanize), "ticks": ticks, "delta_y": delta_y}
        return {"success": False, "error": f"未知 action: {action}（支持 move / click / type / scroll）"}
    except Exception as e:
        return {"success": False, "error": f"输入操作失败: {e}"}
    finally:
        await client.close()


async def trigger_bot_detector_checks(port: int, timeout: float = 12.0) -> dict:
    """Actively trigger the harmless placeholder checks on bot-detector.rebrowser.net.

    Runs only on the page's own origin (returns error otherwise). Uses main-world
    Runtime.evaluate for dummyFn() and document.getElementById('detections-json')
    (sourceUrlLeak): plain page calls that carry no automation fingerprint (no
    sourceURL / UtilityScript frames).

    The other two placeholders are deliberately NOT triggered:
    - mainWorldExecution fires whenever any script calls getElementsByClassName in
      the main world — triggering it from CDP would itself trip the probe and
      produce a false red; this app has no automation library running page calls.
    - exposeFunctionLeak fires on page.exposeFunction / Runtime.addBinding, which
      this app never uses.
    """
    ws_url = await asyncio.to_thread(_find_page_ws_url, port)
    if not ws_url:
        return {"success": False, "error": "未找到页面 target（CDP /json 不可达）"}
    client = AsyncCDPClient(ws_url)
    try:
        await client.connect(timeout=min(timeout, 5.0))
        info = await client.call("Runtime.evaluate", {
            "expression": "JSON.stringify({origin: location.origin, href: location.href, title: document.title})",
            "returnByValue": True,
        }, timeout=5.0)
        meta = json.loads(info.get("result", {}).get("result", {}).get("value") or "{}")
        if "bot-detector.rebrowser.net" not in (meta.get("origin") or ""):
            return {"success": False, "error": "当前页面不是 bot-detector.rebrowser.net，未触发检测"}
        trig = await client.call("Runtime.evaluate", {
            "expression": "JSON.stringify({dummy: typeof window.dummyFn === 'function' ? window.dummyFn() : 'missing', id: !!document.getElementById('detections-json')})",
            "returnByValue": True,
        }, timeout=5.0)
        await asyncio.sleep(1.5)
        det = await client.call("Runtime.evaluate", {
            "expression": "JSON.stringify((window.detections||[]).map(d=>({type:d.type, rating:d.rating, note:String(d.note||'').replace(/<[^>]+>/g,' ').replace(/\\s+/g,' ').trim().slice(0,200)})))",
            "returnByValue": True,
        }, timeout=5.0)
        detections = json.loads(det.get("result", {}).get("result", {}).get("value") or "[]")
        triggered = json.loads(trig.get("result", {}).get("result", {}).get("value") or "{}")
        reds = [d for d in detections if isinstance(d, dict) and d.get("rating", 0) > 0]
        return {
            "success": True,
            "triggered": triggered,
            "detections": detections,
            "total": len(detections),
            "red_count": len(reds),
            "reds": reds,
            "note": "已主动触发 dummyFn 与 sourceUrlLeak；mainWorldExecution（主世界调用页面函数即会触发，从 CDP 触发本身就会造成假红）与 exposeFunctionLeak（需 page.exposeFunction / Runtime.addBinding，本应用不使用）保持占位未触发。",
        }
    except Exception as e:
        return {"success": False, "error": f"触发检测失败: {e}"}
    finally:
        await client.close()
