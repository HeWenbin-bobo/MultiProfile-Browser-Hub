# Cloudflare 反检测研究报告（2026-12-22）

> 状态：研究分支 `research/cloudflare-antidetection`；§4 的注入痕迹与 WebGL/UA-CH 偏差已按 §5 第 1–3 项完成修复（见 §7 实施记录），随 v2.4.0 发布。
> 范围：核对用户提供的社区调研清单与 Thunderbit 文章、补充 `zhaotoday/fingerprint-browser` 资源库中的开源项目、梳理 Cloudflare 检测层，并用本项目 v2.3.0 与真实 Chrome 158 在本机做了实测。所有仓库星标/许可/最近提交均于 2026-12-22 通过 GitHub API 实时查询。

## 1. 结论速览

| 层 | 现状（本项目 v2.3.0） | 实测/依据 | 结论 |
|---|---|---|---|
| CDP 自动化泄漏（`Runtime.enable`、`Console.enable`、启动 flag、binding 全局） | 不发 `Runtime.enable`，无 `Console.enable`，不注入 binding；`--disable-blink-features=AutomationControlled` | 真实 Chrome 158 打开 `bot-detector.rebrowser.net`，**20 项检测无红**：16 项 rating -1（绿），4 项需主动调用才触发的占位 rating 0（`dummyFn`、`sourceUrlLeak`、`mainWorldExecution`、`exposeFunctionLeak`），含 `runtimeEnableLeak`、`nativeTampering`、`workerConsistency`、`documentInterception`、`popupBlocking`、`ipcFloodingProtection`、`storagePartitioning`、`cdpBindingGlobals` | 已达到 rebrowser-patches / Patchright 的核心目标 |
| JS 注入的「可检测性」 | 用 `defineProperty` 覆写原型/实例，并用 `toString` 伪装 | 自测探针（见 §4）：`Navigator.prototype.platform` 等 getter 在 `Object.create(null)` 上**不再抛 `Illegal invocation`**、`matchMedia` 多了自有 `prototype`、`WebGL_debug_renderer_info` 扩展每次返回新对象且常量变成自有属性、`getVoices()` 每次返回新对象、`getParameter` 对错误 `this` 不抛错 | **可被定向检测**；rebrowser-bot-detector 的 `nativeTampering` 目前只查 `toString`/自有 `prototype`/`__proto__` 环/栈帧，所以没报，但更强检测能看到 |
| 指纹一致性（WebGL / DPR / screen / UA-CH / 时区 / 语言） | WebGL 渲染器字符串默认拼成 `ANGLE (Google Inc. (NVIDIA))`；默认 DPR 1；UA 版本已对齐内核；时区/语言走 CDP | 真实 Chrome 158 原生：`UNMASKED_VENDOR_WEBGL = "Google Inc. (NVIDIA)"`、`UNMASKED_RENDERER_WEBGL = "ANGLE (NVIDIA, NVIDIA GeForce RTX 5090 D (0x00002B87) Direct3D11 vs_5_0 ps_5_0, D3D11)"`、`MAX_VERTEX_UNIFORM_VECTORS = 4095`；本项目伪装值：`vendor="Google Inc."`、`renderer="ANGLE (Google Inc. (NVIDIA))"`、`MAX_VERTEX_UNIFORM_VECTORS=4096` | 伪装值**不符合真实 ANGLE 格式**，且常量与真实 GPU 有偏差（实测） |
| IP 声誉 / 行为 | 无 IP 代理时不处理；无鼠标/键盘行为模拟；无真人节奏 | 本机出口 IP `112.91.153.82`（广州联通，ipinfo.io）；同 IP 下真实 Chrome 158 与项目 profile 在 `nowsecure.nl` 都一次通过（`cf_clearance` 1092 字节）；在 `nopecha.com/demo/cloudflare` 两者都停在 Turnstile 页（Cloudflare 要求交互/评分，非项目独有） | **IP 与行为是 Cloudflare 综合评分的大头**，单靠 JS 层改不了 |
| TLS / HTTP2 指纹 | 不改内核；标准 Chrome/Edge 与版本天然一致；可绑 Clearcote / fingerprint-chromium 等带 TLS persona 的内核 | 之前实测 Clearcote `--fingerprint-tls-profile=chrome-120` 可切 ClientHello；但 Clearcote 不采纳 CDP `userAgentMetadata`（见 AGENTS.md 踩坑 22） | 想伪装其它 Chrome 大版本/TLS persona，只能换内核或用 MITM 代理 |
| 外部内核（Chromium 系） | 已支持每配置 `browser_executable` + `extra_args`；预设按钮填 Clearcote / fingerprint-chromium 参数 | fingerprint-chromium（adryfish，⭐3408，BSD-3-Clause）参数比预设更全：`--fingerprint-brand=Chrome`、`--fingerprint-brand-version`、`--fingerprint-platform-version`、`--timezone`、`--accept-lang`、`--fingerprint-hardware-concurrency`、`--disable-spoofing=...`；其内核自带 `Runtime.enable` 防检测与 Webdriver 关闭 | 比 Clearcote 更贴合本项目：同为 Chromium、参数更全、可补 UA-CH 品牌与语言/时区/核心数 |
| 换内核 / 现成求解器 | 不适用（本项目是 Chromium 多配置工作台） | Camoucat（原 Camoufox，⭐15007，MPL-2.0，Firefox C++ 补丁）、CloakBrowser（⭐36295，MIT 包装 + 需 license key 的二进制）、BotBrowser（⭐2694，MIT，profile 驱动）等 | 换 Firefox 内核会破坏现有架构；求解器（FlareSolverr / CloudflareBypassForScraping / cfsolve 等）属外部服务，且多数目标 ToS 不允许 |

**一句话**：CDP 泄漏这一层本项目已做对（真实 Chrome 158 实测 19/19 绿）；要继续提升过 Cloudflare 的概率，按性价比排序是：① 修掉 JS 注入的可检测痕迹（§4）；② 修 WebGL/UA-CH 等指纹一致性（§3）；③ 用带引擎级指纹/参数更全的 Chromium 内核（fingerprint-chromium）；④ 干净住宅 IP + 真人化行为节奏（非代码层）；⑤ 换 Firefox 内核或外部求解器属于另一套方案，不建议在本项目内做。

## 2. 社区清单核对（2026-12-22 GitHub API 实时）

用户粘贴的清单中星标/许可/活跃度基本属实，但有几处需要更正/补充：

| 项目 | 清单说法 | 实测（2026-12-22） | 备注 |
|---|---|---|---|
| Camoucat（原 Camoufox） | ⭐15006，MPL-2.0，今天更新 | `daijro/camoucat` ⭐15007，MPL-2.0，pushed 2026-12-22，C 语言为主 | 仓库已从 `camoufox` 重命名为 `camoucat`；README 明确「stock Firefox 不会做的 noise 本身就是指纹」，按声明设备生成原生值，Playwright 驱动 |
| Patchright | ⭐1628，Apache-2.0，12-17 | 主仓 `Kaliiiiiiiiii-Vinyzu/patchright` ⭐**5502**，Apache-2.0，pushed 2026-12-18（release v1.66.1）；Python 包 `patchright-python` ⭐1628 | 清单的 1628 是 Python 包，主驱动仓 5502 |
| invisible_playwright | ⭐2675 | `oss-invisible/playwright` ⭐2675，许可 NOASSERTION（非标准），pushed 2026-12-22 | 反检测 Firefox + 真人化轨迹 |
| rebrowser-patches | ⭐1512，MIT | `rebrowser/rebrowser-patches` ⭐1512，MIT，pushed 2026-11-02 | 覆盖 `Runtime.enable` 泄漏、栈帧库名、`navigator.webdriver`、启动 flag |
| nodriver | ⭐5185，AGPL-3.0 | 一致（pushed 2026-10-26） | — |
| SeleniumBase | ⭐13346，MIT | 一致（pushed 2026-12-19） | — |
| Botasaurus | ⭐5910，MIT | 一致（pushed 2026-12-21） | — |
| undetected-chromedriver | ⭐12936，2025-07 停更 | 一致（pushed 2025-07-05） | — |
| FlareSolverr | ⭐16543，v3.5.2 09-12 | ⭐16543，MIT，pushed 2026-10-24，最新 release v3.5.2（2026-09-12） | 内部是 Selenium + undetected-chromedriver |
| CloudflareBypassForScraping | ⭐2685，v3.0 | ⭐2685，MIT，pushed 2026-12-21 | README 确认 v3.0：无头 Brave 池 + DrissionPage + `/fetch` + 每请求代理 |
| cfsolve | ⭐1129，Rust，无浏览器 | ⭐1130，MIT，pushed 2026-12-15 | **GitHub 描述自己写明「currently broken, Cloudflare released major update」**，清单未提 |
| Theyka/Turnstile-Solver | ⭐1005 | ⭐1005，许可 CC BY-NC 4.0（NOASSERTION，**非商用**），pushed 2026-10-28 | 基于 Patchright 多线程 |
| CF-Clearance-Scraper | ⭐519 | ⭐519，MIT，pushed 2026-12-15 | 取 `cf_clearance`，要求 UA 与 IP 一致 |
| xKiian/cloudflare-jsd | ⭐393 | ⭐393，MIT，pushed 2026-05-10 | Go 实现 |
| proofofbots/cloudflare-challenge-solver | ⭐152 | ⭐152，无 license，pushed 2026-12-18 | V8 sandbox 求解 |
| curl_cffi | ⭐7042，MIT | `lexiforest/curl_cffi` ⭐7042，MIT，pushed 2026-12-16 | 仅 TLS/HTTP2 模拟，不执行 JS |

**Thunderbit 文章**（《如何在抓取时绕过 Cloudflare（2026 年仍然有效的方法）》，页面标注最后更新 2026-08-20，作者 Fawad Khan）的要点与核对：

- Cloudflare 是分层评分：IP 信誉、HTTP 头、TLS 指纹（JA3/JA4）、HTTP/2 指纹、JS 执行、浏览器指纹、行为；防护等级 Free / Pro / Business / Enterprise 难度递增；还提到 AI Labyrinth 诱饵页面。
- 优先级建议：内部 API → 真实浏览器会话 → `curl_cffi`（被动指纹）→ 隐身浏览器自动化 → FlareSolverr → 付费 API。
- 可靠性表（方向性估计，非实验室基准）：curl_cffi 70–85%、stealth 插件 70–90%、FlareSolverr 60–80%、付费 API 85–95%。
- 明确「如果已升级到主动挑战，纯 HTTP 客户端（含 curl_cffi）过不去」「没有永久方案」「IP 与指纹要讲同一个故事（UA、TLS、时区、语言、IP 地理位置一致）」。
- 注意：文章是 Thunderbit 的营销内容（推广其浏览器扩展与 API），数据为社区估计，仅作参考框架，不作为实测依据。

**`zhaotoday/fingerprint-browser`（⭐844，pushed 2026-12-21）补充的资源**（README 统计于 2026-12-21，星标已复核）：

- 开源 Chromium 指纹内核：`adryfish/fingerprint-chromium` ⭐3408 BSD-3-Clause（基于 Ungoogled Chromium，参数最全）；`CloakHQ/CloakBrowser` ⭐36295 MIT（108 个 C++ 补丁，但二进制需 license key）；`botswin/BotBrowser` ⭐2694 MIT（profile 驱动）；`Virtual-Browser/VirtualBrowser` ⭐3352 BSD-3-Clause；`black-ant/Ant-Browser` ⭐2380；`kameleo-io/kameleo` ⭐231（C#，引擎级）。
- 自动化/拟人化：`autoscrape-labs/pydoll` ⭐7185 MIT（无 WebDriver 的 Chromium 自动化）；`Xetera/ghost-cursor` ⭐1650 MIT（贝塞尔曲线鼠标 + 打字错字模拟）；`zhaotoday` 文档还收录了 `phantomwright`（隐身 Playwright + 拟人化 + Cloudflare 求解，npm 包；其 GitHub 仓库 `gim-home/phantomwright-ts` 本次 API 返回 404，未能核实）。
- 指纹生成/数据集：`apify/fingerprint-suite` ⭐2710 Apache-2.0、`daijro/browserforge` ⭐1366 Apache-2.0、`Vinyzu/chrome-fingerprints` ⭐305 GPL-3.0（1 万条 Windows Chrome 指纹，2024-12 后未更新）。
- 检测站点：rebrowser-bot-detector、CreepJS、BrowserScan、Whoer、IPPure、IPOK、Scamalytics、ipinfo 等。
- 该仓库本身是**资源汇总**（无 license），不是工具；其中的商业指纹浏览器价格表与本项目无关，未采用。

## 3. Cloudflare 检测层与本项目对照

### 3.1 被动层（请求到达前）

- **IP 信誉**：住宅/移动 IP 信任度高于机房/代理。本机出口 `112.91.153.82`（广州联通，ipinfo.io），同 IP 下真实 Chrome 158 与项目 profile 在 `nowsecure.nl` 都能一次拿到 `cf_clearance`。
- **TLS / HTTP2**：本项目不改内核；标准 Chrome 的 ClientHello 与 UA 版本天然一致（`detect_browser_version` 把 UA 重写为真实内核版本）。要伪装其它大版本只能换带 TLS persona 的内核（Clearcote `--fingerprint-tls-profile=chrome-<major>` 实测有效）或用 MITM 代理（本仓不内置 CA）。
- **请求头一致性**：UA-CH 品牌列表/平台/平台版本由 `chromium_brand_list` 与 `build_ua_override_params` 生成，标准 Chrome 完整采纳；Clearcote 只采纳 `userAgent` 字符串、忽略 `userAgentMetadata`（AGENTS.md 踩坑 22）。**推荐改用 fingerprint-chromium**：它原生支持 `--fingerprint-brand=Chrome`、`--fingerprint-brand-version`、`--fingerprint-platform-version`，可直接给出真实 Chrome 品牌 UA-CH。

### 3.2 主动层（JS 挑战 / Turnstile / JS Detections）

- Cloudflare JavaScript Detections（官方文档，2026-09-29 更新）：在 HTML 响应注入 `/cdn-cgi/challenge-platform/...` 轻量脚本，结果写入 `cf_clearance` 的 `cf.bot_management.js_detection.passed`；执行失败本身不拦截，由站点 WAF 规则决定。
- Turnstile 会采集鼠标/键盘行为、环境、TLS；Managed Challenge 页面是 `Just a moment...` + `_cf_chl_opt` + `challenges.cloudflare.com/turnstile/v0/.../api.js`。
- 实测（2026-12-22，本机）：
  - `nowsecure.nl`：真实 Chrome 158 与项目 profile（Windows / en-US / Asia/Tokyo / 1920x1080 / 8 核 / 8GB）都直接返回 `NOWSECURE BY NODRIVER` 并下发 `.nowsecure.nl cf_clearance`（1092 字节）。说明项目当前配置在被动/轻挑战站点可用。
  - `nopecha.com/demo/cloudflare`：真实 Chrome 158（带 `--remote-debugging-port`、无自动化 flag）与项目 profile 都停在 `Just a moment...` / Turnstile 页面，未拿到 `cf_clearance`；另一次用与 IP 一致的中文环境（zh-CN / Asia/Shanghai）测试也停在验证页。该演示站要求交互式 Turnstile 或更高评分，**不能归因于项目指纹**；同时说明在强挑战站点上「只做 JS 注入」不够。
  - 无头模式：真实 Chrome `--headless=new` 打开同页被直接挑战（`HeadlessChrome` UA 等），本项目启动参数是**有界面**模式（未加 `--headless`），符合 Thunderbit 建议。

### 3.3 行为层

- 本项目是「工作台」，用户手动操作窗口；没有自动化输入模拟。若将来给窗口加自动操作/脚本能力，需要拟人化轨迹（参考 `ghost-cursor` 的贝塞尔曲线 + 变速 + 过冲，或 `pydoll`/Patchright 的输入），且不要把操作间隔压到毫秒级。

## 4. 实测：CDP 泄漏 vs JS 注入可检测性

### 4.1 rebrowser-bot-detector（真实 Chrome 158 + 项目 CDP 注入）

用项目隔离后端启动 profile（`chrome.exe` 158.0.8127.108，`--disable-blink-features=AutomationControlled`，CDP 注入脚本），打开 `https://bot-detector.rebrowser.net/` 读取 `window.detections`：

- 全部 20 项检测无红（rating ≤ 0）：16 项绿（rating -1）：`runtimeEnableLeak`、`navigatorWebdriver`、`viewport`、`pwInitScripts`、`platformMismatch`、`mobileEmulation`、`documentInterception`、`popupBlocking`、`ipcFloodingProtection`、`cdpBindingGlobals`、`bypassCsp`、`headless`、`workerConsistency`、`nativeTampering`、`useragent`、`storagePartitioning`。
- 4 项 rating 0 是「需要主动调用才触发」的占位（`dummyFn`、`sourceUrlLeak`、`mainWorldExecution`、`exposeFunctionLeak`），未触发不算红。
- 结论：**CDP 协议层没有已知泄漏**，与 rebrowser-patches / Patchright 的公开清单对齐（它们主要修 `Runtime.enable`、`Console.enable`、`--enable-automation`、`--disable-popup-blocking`、`--disable-ipc-flooding-protection`、`--disable-component-update`、`--disable-default-apps`、`--disable-extensions`、`ThirdPartyStoragePartitioning`、栈帧库名、`Runtime.addBinding` 全局等；本项目本来就不发这些 flag / 命令）。

### 4.2 自写探针：当前注入脚本留下的可检测痕迹

在真实 Chrome 158 上只加载 `build_environment_script("1", fp)` 后对比 patch 前后（`cdp_helper.py` 行号对应 v2.3.0）：

| 探针 | 原生 Chrome | 当前注入后 | 位置 | 风险 |
|---|---|---|---|---|
| `Object.getOwnPropertyDescriptor(Navigator.prototype,'platform').get.call(Object.create(null))` | 抛 `TypeError: Illegal invocation` | 返回 `"Win32"` | `cdp_helper.py:381-390` `defGetter` / `maskFn` | 高：原生 getter 有 `this` 品牌检查，伪造 getter 没有 |
| `Screen.prototype.width` getter 在 `{}` 上调用 | 抛 `Illegal invocation` | 返回 `1920` | 同上 | 高 |
| `Object.prototype.hasOwnProperty.call(window.matchMedia, 'prototype')` | `false`（原生方法无自有 `prototype`） | `true`（包装函数是 `function matchMedia(){}`） | `cdp_helper.py:475` | 中：违反「method shorthand 无自有 prototype」原则 |
| `window.matchMedia.call({}, '(device-width: 1920px)').matches` | 抛 `Illegal invocation`（或原生语义） | 返回 `true` | `cdp_helper.py:475-484` | 中 |
| `matchMedia()` 返回对象的原型 | `MediaQueryList.prototype` | 普通 `Object` 字面量 | `cdp_helper.py:466-473` `fakeMQL` | 中 |
| `gl.getExtension('WEBGL_debug_renderer_info') === gl.getExtension('WEBGL_debug_renderer_info')` | `true` | `false`（每次 `Object.create` 新对象） | `cdp_helper.py:520-535` | 中：原生返回同一个对象 |
| 扩展对象自有属性 | `[]`（常量在原型上） | `['UNMASKED_VENDOR_WEBGL','UNMASKED_RENDERER_WEBGL']` 且 `configurable:false` | 同上 | 中：与原生形状不同 |
| `WebGLRenderingContext.prototype.getParameter.call({}, 37445)` | 抛 `Illegal invocation` | 返回 `"Google Inc."` | `cdp_helper.py:489-517` | 高 |
| `speechSynthesis.getVoices()` 多次调用 | 同一批对象（`v1[0] === v2[0]` 为 true） | 每次新建对象，`v1[0] !== v2[0]` | `cdp_helper.py:714-727` | 低-中 |
| `window.devicePixelRatio` 描述符 | 原生在 `Window.prototype` 上，实例无自有属性 | `window` 自有 getter（`enumerable:true, configurable:true`） | `cdp_helper.py:422` | 低-中 |
| `navigator.hardwareConcurrency` / `deviceMemory` / `language` 等 | 原生 getter | `defineProperty` 覆写原型 getter | `cdp_helper.py:407-411` | 中（`nativeTampering` 目前只看 toString/prototype，未查 `Illegal invocation`） |

> 说明：rebrowser-bot-detector 的 `nativeTampering` 检查只验证 `toString` 形态、自有 `prototype`、`__proto__` 环、错误栈帧；上面这些「原生 getter 的 `this` 品牌检查」「扩展对象身份」不在它的检查范围，所以 4.1 仍全绿。更强的站点可以自行加探针，风险真实存在。rebrowser README 也提醒：「the less you manipulate browser internals via JS injections, the better」。

### 4.3 指纹值一致性（实测值）

| 项 | 真实 Chrome 158（本机） | 项目当前伪装 | 问题 |
|---|---|---|---|
| `UNMASKED_VENDOR_WEBGL` | `Google Inc. (NVIDIA)` | `Google Inc.` | 项目把括号拆成 vendor，真实 vendor 含括号厂商名 |
| `UNMASKED_RENDERER_WEBGL` | `ANGLE (NVIDIA, NVIDIA GeForce RTX 5090 D (0x00002B87) Direct3D11 vs_5_0 ps_5_0, D3D11)` | `ANGLE (Google Inc. (NVIDIA))` | 不符合真实 ANGLE 渲染器格式；无具体 GPU 型号/DeviceId |
| `MAX_VERTEX_UNIFORM_VECTORS` | `4095` | `4096` | 常量与真实 GPU 不一致 |
| `MAX_TEXTURE_SIZE` / `MAX_VIEWPORT_DIMS` | 16384 / [32767,32767] | 16384 / [32767,32767]（seed 偶数） | 一致 |
| `devicePixelRatio` | 宿主（本机 1） | 默认 1 | 可接受 |
| UA-CH 品牌 | 含 `Google Chrome` | 标准 Chrome 含；Clearcote 不含 | 见 AGENTS.md 踩坑 22 |
| 时区/语言 | 宿主 | 可配置（Asia/Tokyo / en-US） | 与 IP 地理（广州）不一致时会被综合评分注意（Thunderbit 强调一致性） |

## 5. 建议路线（按性价比排序，供 v2.4 决策）

1. **修 JS 注入的可检测痕迹（应用层，改动小）**：
   - `defGetter` 改为原生 getter 语义：用 Proxy 包住或保持原生 getter、在 `toString` 里伪装；至少让「错误 `this` 调用」仍抛 `TypeError: Illegal invocation`（在 getter 内部判断 `this` 是否为目标原型实例）。`maskFn` 的 `patchedToString` 保留。
   - `matchMedia` 改为 method shorthand 包装（无自有 `prototype`），并在错误 `this` 上抛错；返回对象改用 `Object.create(MediaQueryList.prototype)` + 原型 getter，或仅在查询命中时返回原生 `MediaQueryList` 的副本。
   - `getExtension('WEBGL_debug_renderer_info')` 缓存同一对象（WeakMap/闭包），常量放原型；`getParameter` 校验 `this`。
   - `getVoices()` 缓存结果数组与对象，保持跨调用同一身份；`devicePixelRatio` 改到 `Window.prototype` 或保留实例自有但更接近原生描述符。
   - 验收：上述探针在 patch 后与原生行为一致；rebrowser-bot-detector 仍全绿。
2. **修 WebGL/UA-CH 指纹值（应用层）**：
   - `webgl_vendor` 语义改为完整 `vendor` + `renderer` 两段（或内置几组真实 Chrome 158 ANGLE 渲染器模板：Intel UHD / NVIDIA RTX / AMD Radeon / Apple M2），`renderer` 用 `ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 (0x00002504) Direct3D11 vs_5_0 ps_5_0, D3D11)` 格式；`MAX_VERTEX_UNIFORM_VECTORS` 改 4095 等真实常量（按 GPU 模板）。
   - 时区/语言与代理出口地理匹配：在 UI 提示「时区/语言应与代理 IP 国家一致」，或用 ipinfo 自动建议（不自动改，避免误判）。
3. **换/推荐 fingerprint-chromium 内核（不改代码，只改预设与文档）**：
   - `adryfish/fingerprint-chromium` 是 Chromium 系、有 Windows/macOS/Linux 构建、BSD-3-Clause、参数覆盖 UA-CH 品牌（`--fingerprint-brand=Chrome`）、品牌版本、平台版本、硬件并发、时区（`--timezone`）、语言（`--lang` / `--accept-lang`）、Canvas/WebGL/字体/音频/ClientRects 等；且内核层面处理了 `Runtime.enable` 检测与 `navigator.webdriver`。
   - 把「填入 fingerprint-chromium 预设」从当前单参数 `--fingerprint=<id>` 扩展为完整推荐参数，并在 README/AGENTS 中说明：下载 fingerprint-chromium 的 Windows zip、在配置里绑定 `chrome.exe`、选择预设即可；其 `--version` 行为与版本检测需实测（类似 Clearcote 的 manifest 回退）。
   - 注意：本项目自己的 CDP 注入仍会生效（UA/时区/语言/Canvas/WebGL 覆盖），绑定外部内核时可能与其内核级伪装叠加；建议绑定这类内核时提供「仅 CDP 时区/语言，不注入 JS 指纹脚本」或文档说明二选一（**待设计**；已在第三轮 §9 以 profile 字段 `inject_js_fingerprint` 实现）。
4. **IP 与行为（非代码或半自动）**：
   - 住宅/移动 IP；会话期间不换 IP；通过挑战后复用 `cf_clearance` 与 `user-data-dir`；避免 200ms 级操作间隔；低频访问。
   - 本项目可做：代理健康检查里显示出口 IP 的 ASN/国家（当前 `GET /api/proxies/health` 已有出口 IP/延迟，可加地理提示）；不自动换线（已有原则）。
5. **不推荐在本项目内做**：
   - 换 Firefox 内核（Camoucat / invisible_playwright）会破坏现有 Chromium 多配置架构与 CDP 逻辑。
   - 集成 FlareSolverr / CloudflareBypassForScraping / cfsolve / Turnstile-Solver 等求解器：属于外部服务/另一类工具，且多数目标站点 ToS 不允许；cfsolve 目前已自述 broken；Theyka/Turnstile-Solver 是 CC BY-NC（非商用）。
   - 继续加 JS 层 noise（作者共识与 rebrowser 都指出：stock 浏览器不会做的 noise 本身是指纹）。

## 6. 来源

- 用户提供清单（2026-12-22 核对）：Camoucat/Camoufox、invisible_playwright、Patchright、rebrowser-patches、nodriver、SeleniumBase、Botasaurus、undetected-chromedriver、FlareSolverr、CloudflareBypassForScraping、cfsolve、Theyka/Turnstile-Solver、CF-Clearance-Scraper、xKiian/cloudflare-jsd、proofofbots/cloudflare-challenge-solver、curl_cffi。
- Thunderbit：《如何在抓取时绕过 Cloudflare（2026 年仍然有效的方法）》，2026-08-20，Fawad Khan — https://thunderbit.com/zh-Hans/blog/how-to-bypass-cloudflare-scraping
- Cloudflare 官方文档：JavaScript Detections — https://developers.cloudflare.com/cloudflare-challenges/challenge-types/javascript-detections/
- rebrowser-patches README（含各补丁说明与限制）与 rebrowser-bot-detector `index.js`（检测项实现）。
- Patchright README 与 `driver_patches/chromiumSwitchesPatch.ts`、`patchright.patch`。
- Camoucat（daijro/camoucat）README「Fingerprint spoofing」表。
- CloakBrowser（CloakHQ/CloakBrowser）README。
- fingerprint-chromium（adryfish/fingerprint-chromium）README 参数表。
- BotBrowser（botswin/BotBrowser）README。
- zhaotoday/fingerprint-browser README（资源汇总，2026-12-21 统计）。
- 本机实测记录：真实 Chrome 158.0.8127.108（Windows 11），隔离后端临时目录，项目 v2.3.0；测试页面 `bot-detector.rebrowser.net`、`nowsecure.nl`、`nopecha.com/demo/cloudflare`；出口 IP `112.91.153.82`（广州联通，ipinfo.io）。

> 合规提示：本报告仅用于授权测试、隐私保护学习与自家站点的反检测评估；对第三方站点使用自动化/绕过手段可能违反其 ToS，风险自负。

## 7. 实施记录（2026-12-22，本分支）

按 §5 第 1–3 项完成代码修改并实测，随 v2.4.0 发布：

- **JS 注入可检测痕迹修复**（`cdp_helper.py`）：
  - `defGetter` 改为先调用原生 getter 再返回伪装值：错误 `this`（`Object.create(null)` / `{}` / `Object.create(Proto.prototype)`）现在与原生一致抛 `TypeError: Illegal invocation`；描述符的 `enumerable` 沿用原生。
  - `matchMedia` 改为 method-shorthand 包装（无自有 `prototype`、`toString` 为 `[object native code]`）；`this` 不是 `undefined`/`null`/`window` 时抛 `TypeError: Illegal invocation`（与 Chrome 158 实测一致）；命中查询时返回真实 `MediaQueryList` 的 `Proxy`（`instanceof`/原型/`media`/事件方法均原生，`matches` 被覆盖且无自有属性），未命中走原生。
  - `devicePixelRatio` getter 改 method shorthand（`name='get devicePixelRatio'`、`enumerable:true`）。
  - WebGL `getParameter` 先调原生（品牌检查）再返回伪装值；`getExtension('WEBGL_debug_renderer_info')` 按 context 用 `WeakMap` 缓存同一对象，常量留在原型（与原生一致：同 context 同对象、跨 context 不同对象、无自有属性）。
  - `getVoices()` 改为：语音值经 `SpeechSynthesisVoice.prototype` 原型 getter + `WeakMap` 数据（对象无自有属性），每次返回新数组但语音对象同一身份；先调原生做品牌检查。
  - Worker 脚本 `defGetter` 同样加入原生 getter 品牌检查。
- **WebGL 指纹值修复**（`cdp_helper.py` `_build_webgl_profile`）：
  - 默认 NVIDIA：`vendor = "Google Inc. (NVIDIA)"`，`renderer = "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 (0x00002504) Direct3D11 vs_5_0 ps_5_0, D3D11)"`；Intel：`Google Inc. (Intel)` + `ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x0000A7A0) Direct3D11 vs_5_0 ps_5_0, D3D11)`；AMD：`Google Inc. (AMD)` + `ANGLE (AMD, AMD Radeon RX 6700 XT (0x000073DF) ...)`；Apple：`Google Inc. (Apple)` + `ANGLE (Apple, ANGLE Metal Renderer: Apple M2/M3, Unspecified Version)`；传入 `ANGLE (...)` 字符串时原样使用。
  - `MAX_VERTEX_UNIFORM_VECTORS` 由 4096 改为真实值 4095。
- **预设与校验**（`backend.py` / `static/index.html`）：
  - `_EXTRA_ARGS_BLOCKED_PREFIXES` 增加 `--headless`（无头模式会被直接挑战）；`--fingerprint*` 仍允许（外部内核预设需要）。
  - fingerprint-chromium 预设扩展为：`--fingerprint=<id> --fingerprint-platform=<os> --fingerprint-brand=Chrome --fingerprint-hardware-concurrency=<n> --lang=<lang> --accept-lang=<list> [--timezone=<tz>]`；编辑页新增 AMD 选项与 NVIDIA 标签更新，并提示时区应与代理 IP 一致、内核级指纹与 CDP 注入建议二选一。
  - `generate_random_environment` 的 WebGL 选项去掉无型号的 "Google Inc. (NVIDIA)" 泛型（保留 RTX 3060 / Intel Iris Xe / AMD RX 6700 XT）。
- **测试**：`tests/test_cdp_helpers.py` 新增 `TestWebglProfile`（3 用例）与 `TestTamperResistanceMarkers`；`tests/test_backend_security.py` 新增 `extra_args` 拦截 `--headless` / 放行 fingerprint 预设与 WebGL 默认值校验，共 24 用例。
- **实测结果**（真实 Chrome 158 + 隔离后端）：
  - 探针：getter 错误 `this` 抛 TypeError、`matchMedia` 无自有 `prototype` 且错误 `this` 抛错、`MediaQueryList` 原型/instanceof 正确、WebGL 扩展同 context 同对象且无自有属性、`vendor="Google Inc. (NVIDIA)"`、`renderer="ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 (0x00002504) Direct3D11 vs_5_0 ps_5_0, D3D11)"`、`MAX_VERTEX_UNIFORM_VECTORS=4095`、voices 跨调用同对象/无自有属性、AudioContext `sampleRate` 错误 `this` 抛错、Worker 仍被覆盖。
  - `bot-detector.rebrowser.net`：20 项无红（`nativeTampering` 等仍绿）；`nowsecure.nl` 仍通过并下发 `cf_clearance`。
  - `extra_args="--headless=new"` 被拒；fingerprint-chromium 完整预设被接受；`/` 页面含新预设与提示。

## 8. 第二轮研究（2026-12-22，`research/cloudflare-antidetection-r2`）

在第一轮（v2.4.0）基础上继续用真实 Chrome 158 做 native vs patched 对比探针，并**实际下载运行 `adryfish/fingerprint-chromium` v150（Windows zip，193.7 MB）** 验证外部内核。

### 8.1 第二轮发现与修复

| 发现（真实 Chrome 158 对比） | 修复 |
|---|---|
| `navigator.languages` 原生每次返回**同一冻结数组**（`===` 为 true）；注入脚本每次 `Object.freeze([...])` 返回新数组 | 预创建 `langsArr` 并复用；Worker 脚本同样复用 |
| WebGL2 `SHADING_LANGUAGE_VERSION` 原生为 `WebGL GLSL ES 3.00 (OpenGL ES GLSL ES 3.0 Chromium)`（3.0 不是 3.00） | 修正字符串 |
| `enumerateDevices()` 原生返回 `MediaDeviceInfo.prototype` 实例（`toString` 为 `[object MediaDeviceInfo]`，`videoinput` 为 `InputDeviceInfo` 且有 `getCapabilities()`，实例无自有属性）；项目用自定义 `deviceProto` 导致 `Object.prototype.toString` 为 `[object Object]`、无 `getCapabilities` | 改为在原生 `MediaDeviceInfo.prototype` 上装 getter + `toJSON`，在 `InputDeviceInfo.prototype` 上装 `getCapabilities`；`videoinput` 用 `InputDeviceInfo.prototype` |
| `navigator.getBattery()` 原生返回 `BatteryManager` 实例（无自有属性，getter 在原型）；项目返回普通对象字面量（`[object Object]`、自有属性一堆） | 改为 `Object.create(BatteryManager.prototype)` + 原型 getter + WeakMap 数据，多次调用返回同一实例 |
| `enumerateDevices` / `getBattery` / `requestAdapter` 等 promise 方法在错误 `this` 上原生抛 `TypeError`；v2.4 包装只调 `orig.apply(this)` 后直接返回 `Promise.resolve(...)`，错误 `this` 不抛错（异步拒绝也没有） | 新增 `brandChecked(orig, thisArg, args, produce)`：用调用者 `this` 调原生方法，原生抛 `TypeError` 就同步抛；原生返回 Promise 时 `then` 后再给伪装值 |
| `fingerprint-chromium` v150（Windows）开 `--fingerprint` 内核 Canvas 伪装后，`toDataURL()`/`getImageData()` **卡住**（页面渲染线程卡住、CDP 无响应；第三轮复核：单跑内核不接 CDP 注入也会复现，非 CDP 注入导致） | ① 启动时若 `extra_args` 含 `--fingerprint*`，后端自动追加 `--disable-spoofing=canvas`（已有 `--disable-spoofing=...` 则合并 `canvas`）；② UI 的 fingerprint-chromium 预设也直接带上；③ 文档注明 Canvas 噪点由本项目 CDP 注入负责 |

### 8.2 fingerprint-chromium 实测（adryfish/fingerprint-chromium v150.0.7871.186，Windows zip）

- 下载 193.7 MB（单连接约 80 KB/s，改 16 线程分块 45 秒完成），解压 76 项；`_is_chromium_executable` 通过，`detect_browser_version` 返回 `150.0.7871.186`（`--version` 正常，无需 manifest 回退）。
- 用本项目隔离后端绑定 `chrome.exe` + 预设参数启动成功（`/test-env` 可读）：
  - UA：`Chrome/150.0.7871.186`（本项目把内核 `150.0.0.0` 重写为完整版本）；UA-CH 品牌：`Not;A=Brand 8`、`Chromium 150`、`Google Chrome 150`（`--fingerprint-brand=Chrome` 生效，补上了 Clearcote 缺的 `Google Chrome` 品牌）；`fullVersionList` 为 `150.0.7871.182`（内核自带，比 manifest 低几个补丁号，可接受）。
  - 语言 `en-US,en`、时区 `Asia/Tokyo`、`hardwareConcurrency=8`（`--fingerprint-hardware-concurrency=8`）、`deviceMemory=16`（内核生成，项目 CDP 覆盖为配置值 8）、`platform=Win32`、`webdriver=false`。
  - `--fingerprint-brand-version=150.0.7871.186` 实测可把 UA-CH `fullVersionList`/`uaFullVersion` 对齐到 manifest 版本；`--fingerprint-platform-version=15.0.0` 实测可改 `platformVersion`（默认 19.0.0）。
  - WebGL：`--fingerprint` 下内核自动选 GPU（本次 Intel `ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x0000A7A0) ...)`、`MAX_VERTEX_UNIFORM_VECTORS=4096`）；因本项目 CDP 注入后展示的是配置的 NVIDIA RTX 3060 模板（`MAX_VERTEX_UNIFORM_VECTORS=4095`）。若想保留内核 GPU 伪装，可设 `--disable-spoofing=gpu` 或在 UI 选 Intel 模板。
  - **冲突**：`--fingerprint` 的 Canvas 伪装会卡住 `toDataURL`/`getImageData`（第三轮复核：单跑内核也复现，与 CDP 注入无关）。加 `--disable-spoofing=canvas` 后页面正常、`toDataURL` 与 `getImageData` 正常返回、CDP 注入生效。
  - 无 `--fingerprint` 时内核不改指纹（UA 仍是 `150.0.0.0`、UA-CH 无 `Google Chrome`、语言/时区跟随宿主）。
- 预设参数最终形态：`--fingerprint=<id> --fingerprint-platform=<os> --fingerprint-brand=Chrome --fingerprint-hardware-concurrency=<n> --lang=<lang> --accept-lang=<list> --disable-spoofing=canvas [--timezone=<tz>]`；后端兜底自动追加/合并 `--disable-spoofing=canvas`。

### 8.3 回归实测（v2.4 + 第二轮修复）

- `bot-detector.rebrowser.net`：20 项检测无红（16 绿 + 4 项需主动调用占位）。
- `nowsecure.nl`：通过并下发 `cf_clearance`。
- 探针：`enumerateDevices`/`getBattery`/`requestAdapter`/`getVoices` 错误 `this` 均抛 `TypeError`；设备 `toString` 为 `[object MediaDeviceInfo]`/`[object InputDeviceInfo]`、实例无自有属性、`getCapabilities` 仅 `videoinput` 有；battery 为 `[object BatteryManager]`、无自有属性、同实例；`navigator.languages === navigator.languages` 为 true；GLSL 字符串对齐；WebGL 渲染器/4095 保持。
- 测试：`tests/` 增至 26 用例（新增第二轮标记与 `_augment_extra_args` 用例）。

### 8.4 仍未覆盖（诚实边界）

- `navigator.gpu.requestAdapter()` 仍返回 `null`（原生有 adapter，含 `info.vendor/architecture` 等）；`document.fonts`、插件列表、WebRTC 媒体设备标签等仍属内核级差异。
- 时区/语言与 IP 地理一致性、住宅 IP、真人行为节奏仍是非代码层建议。
- fingerprint-chromium 预设与我们的 CDP 注入同时开启时，部分内核级伪装（Canvas 已关闭；WebGL 以 CDP 为准）会由 CDP 覆盖，属「二选一」设计。

## 9. 第三轮：`inject_js_fingerprint` 开关、探针补齐与边界说明（2026-12-23，`feat/antidetect-v24x`）

落实用户评审中的第 1、5 项（以及第 4 项中不联网也能做的文案部分），不改版本号（仍 2.4.0）：

### 9.1 内核级指纹 vs CDP 注入「二选一」开关（报告 §5 第 3 项「待设计」→ 已实现）

- profile 新字段 `inject_js_fingerprint`（默认 `true`；`ProfileItem`、add/update 落盘、编辑页复选框；旧配置缺省视为 `true`）。
- 启动时 `env_cfg["inject_js_fingerprint"] = inject_js` 传给 `maintain_cdp_environment`；为 `False` 时：
  - 不构建/不注入页面脚本（`Page.addScriptToEvaluateOnNewDocument` 跳过）与 Worker 脚本，不对 page session 发 `Target.setAutoAttach`；
  - **仍保留**协议级覆盖：`Emulation.setUserAgentOverride`（UA/UA-CH）、`Emulation.setTimezoneOverride`、`Emulation.setLocaleOverride`、认证代理 `Fetch.enable`，以及 `Page.enable`（只为协议级设置生效）。
- 实测（真实 Chrome 158）：`inject_js_fingerprint=False` 时 `navigator.platform=Win32`（原生）、`hardwareConcurrency=32`（宿主）、`languages=zh-CN`（宿主）、WebGL 渲染器为宿主 RTX 5090 D、`deviceCount=2`、`voices=0`、`tz=Asia/Tokyo`（CDP 时区覆盖仍生效）；`True` 时恢复全部注入值（cores=8、RTX 3060 模板、devices=4、voices=3 等）。
- 与 `_augment_extra_args` 的关系：实测确认 fingerprint-chromium v150 的 `--fingerprint` Canvas 伪装在本机**即使不接 CDP 注入也会卡住** `toDataURL`/`getImageData`（单跑内核 `--fingerprint=1` 即复现，加 `--disable-spoofing=canvas` 即恢复），因此 `_augment_extra_args` 不再按 `inject_js` 跳过，始终对含 `--fingerprint*` 的配置追加/合并 `--disable-spoofing=canvas`。内核模式（`inject_js_fingerprint=False` + fingerprint-chromium 预设）实测：`/test-env` 可正常响应，UA 150.0.7871.186、UA-CH 含 `Google Chrome`、`hardwareConcurrency=8`、`langs=[en-US,en;q=0.9]`、`tz=Asia/Tokyo`、WebGL 为内核选的 Intel 模板（`Google Inc. (Intel)` / `ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x0000A7A0) ...)`）、`webdriver=false`、无 CDP 注入痕迹。

### 9.2 `/test-env` 自检页探针补齐（第 5 项）

- 品牌检查（错误 `this` 抛 `TypeError`，promise 方法按 reject 处理）：`Navigator.platform` / `Navigator.languages` getter、`WebGL.getParameter`、`Canvas.toDataURL`、`MediaDevices.enumerateDevices`、`Navigator.getBattery`、`GPU.requestAdapter`、`SpeechSynthesis.getVoices`、`AudioContext.sampleRate` getter。
- 身份/形状检查：`navigator.languages` 跨调用同一数组；WebGL2 GLSL 字符串含 `ES 3.0 Chromium`；`SpeechSynthesisVoice` 同对象/每次新数组/无自有属性；`MediaDeviceInfo`/`InputDeviceInfo` `toStringTag` 与 `getCapabilities`；`BatteryManager` `[object BatteryManager]` 且无自有属性。
- 边界项（INFO，不计入 ALL PASS）：`navigator.gpu.requestAdapter()` 返回 null；`document.fonts` 的 `size`（字体列表需内核级）。
- 报告 `lastReport.maskChecks` 记录每项检查；实测 `/test-env` 31 行全部 PASS、`kpi-mask=ALL PASS`。

### 9.3 仍未做（明确边界）

- 行为层拟人化输入（鼠标轨迹/打字节奏）：本项目无自动化输入通道（纯 CDP 启动/注入，不派发 `Input.*` 事件），未做；属第 3 项，若将来增加脚本化操作再考虑。
- 时区/语言与出口 IP 一致性校验：未新增联网查 IP 的接口；UI 已提示「时区应与代理 IP 所在国家/地区一致」，`/api/proxies/health` 仍只返回出口 IP 与延迟（不自动改配置）。
- rebrowser-bot-detector 的 4 项占位（`dummyFn`/`sourceUrlLeak`/`mainWorldExecution`/`exposeFunctionLeak`）需从自动化脚本主动调用，本项目无自动化调用通道，未主动触发；检测页已确认 20 项无红。
- `navigator.gpu.requestAdapter()` 仍返回 null、`document.fonts`/插件列表等内核级差异仍在（已在 `/test-env` 标 INFO）。

## 10. 第四轮：补齐评审剩余项（2026-12-23，`feat/antidetect-v24x`）

把上一轮评审中「未做」的四项全部落地（仍不升版本号，仍 2.4.0）：

### 10.1 行为层最小封装（可选、默认关）

- `cdp_helper.py`：`human_mouse_path`（三次贝塞尔 + 随机控制点 + 长距离偶尔过冲回正）、`human_mouse_move` / `human_click`（随机停顿 + 按下/抬起）、`human_type`（逐字符 keyDown/keyUp，随机 35–110ms + 偶发思考停顿）、`human_scroll`（分段滚轮 tick）、`human_action_via_cdp(port, action, params, humanize)`（对运行中窗口第一个 page target 执行；`humanize=False` 走单次原生 CDP 事件）。
- `backend.py`：profile 字段 `humanize_input`（默认 `false`，add/update 落盘，编辑页「拟人化输入」复选框）；`POST /api/profiles/{id}/input`（`action` = `move|click|type|scroll`，`humanize` 未传时取 profile 设置；窗口未运行/已退出返回明确错误）。应用自身**不会**自动派发任何输入事件，只有显式 API 调用才触发。
- 实测（隔离后端 + 真实 Chrome 158 + `/test-env` 窗口）：`move`（贝塞尔 10 步）、`click`、`scroll`（3 tick）、`type`（2 字符）均 `success=true`；`humanize=false` 走单步；未启动窗口调用返回「请先启动该浏览器窗口」。

### 10.2 时区/语言与出口 IP 一致性提示（只提示不自动改）

- `cdp_helper.py`：`fetch_exit_geo(proxy_server)`（直连或经代理取出口 IP，再查 ip-api.com `country/countryCode/timezone`，10 分钟缓存、`ProxyHandler({})` 直连本地）、`check_locale_geo_consistency(lang, timezone, geo)`（时区 `Auto` 跳过时区项；国家→常用语言保守映射，未知国家跳过语言项；只产出 `warnings` 列表）。
- `backend.py`：`POST /api/geo/check`（编辑页按当前表单值做无状态检查）、`POST /api/profiles/{id}/geo-check`（对已保存配置检查）、启动成功后后台线程写入 `_GEO_HINT_CACHE`（10 分钟 TTL），`/api/profiles` 附带瞬态字段 `geo_hint`（已加入 `TRANSIENT_PROFILE_KEYS`，不落盘）；全局设置新增 `geo_consistency_hint`（默认 `true`，`DEFAULT_SETTINGS` + `CLEAN_SETTINGS` + 设置页复选框）。
- `static/index.html`：编辑页时区旁新增「检查时区/语言与出口 IP 是否一致」按钮与结果框；列表/卡片视图在环境参数列显示黄色 ⚠️ 或灰色 ✓；设置页新增开关复选框。
- 实测：`/api/geo/check`（en-US + Asia/Tokyo）返回 2 条 warnings（出口 112.91.153.82 / CN / Asia/Shanghai）；zh-CN + Asia/Shanghai 无 warning；启动 profile 后 `/api/profiles` 的 `geo_hint` 自动出现；`profiles.json` 不含 `geo_hint`。

### 10.3 rebrowser-bot-detector 占位检测主动触发

- `cdp_helper.py`：`trigger_bot_detector_checks(port)`（仅当页面 origin 为 `bot-detector.rebrowser.net` 才执行）：主动调用 `window.dummyFn()` 与 `document.getElementById('detections-json')`（触发 `dummyFn`、`sourceUrlLeak`），等待后返回全部检测项与红项。
- 实测结论：`dummyFn` / `sourceUrlLeak` 触发后均为绿（-1）；`mainWorldExecution` **从 CDP 在主世界调用 `getElementsByClassName` 本身就会触发钩子并报红（rating 1）**——这是探针的预期语义（页面主世界被外部脚本调用），不是应用缺陷，因此不主动触发；`exposeFunctionLeak` 需 `page.exposeFunction` / `Runtime.addBinding`，本应用不使用，也不触发。最终结果：20 项无红。
- `backend.py`：`POST /api/profiles/{id}/bot-detector`（要求窗口运行中）；`static/index.html`：列表/卡片操作栏 🕵 按钮 + 结果面板（仅列出 4 个占位项与说明）。

### 10.4 边界项复核

- `/test-env` 已把 `navigator.gpu.requestAdapter()` 返回 null 与 `document.fonts` size 标为 INFO 边界项（第 9 节已加）；本机真实 Chrome 158 原生 `requestAdapter()` 返回 adapter（vendor nvidia/blackwell），`document.fonts.size=0`（无扩展字体）。这两项继续由内核级方案（fingerprint-chromium / Clearcote 等）或接受边界处理，不再叠 JS 伪造。

### 10.5 测试

- `tests/test_cdp_helpers.py` 新增 `TestHumanInputHelpers`（3）与 `TestGeoConsistency`（4）；`tests/test_backend_security.py` 新增 `humanize_input` 默认/持久化、未启动窗口拒绝、`geo_hint` 不落盘、`geo_consistency_hint` 设置往返、未知 profile geo-check 拒绝（5）；共 41 用例。

## 11. 拟人化轨迹对真实站点 Turnstile 的通过率实测（2026-12-23）

目标：用本项目 `POST /api/profiles/{id}/input`（`action=click`）在公开 Turnstile 演示页做 A/B 对比，验证 `humanize_input` 对真实站点 Turnstile 的通过率影响。隔离后端 + 真实 Chrome 158，本机出口 112.91.153.82（广州联通，CN）。所有页面均使用 Cloudflare 官方测试 sitekey，返回的 token 均为 `XXXX.DUMMY.TOKEN.XXXX`（21 字符，Cloudflare 测试 key 的固定值，不代表真实站点签发）。

### 11.1 页面与环境问题（先排除干扰）

- `nopecha.com/demo/turnstile` 与 `2captcha.com/demo/cloudflare-turnstile` 的 `data-sitekey` 均为 `3x00000000000000000000FF`（官方 interactive 测试 key）。
- 无头/后台窗口问题：本机在无交互的 RDP/后台会话中启动的 Chrome，页面 `document.visibilityState` 为 `hidden`，且 `Input.dispatchMouseEvent`（mouseMoved/mouseWheel）每次耗时恰好 5.0s（`Runtime.evaluate`/`mousePressed`/`mouseReleased` 为 0s）；Chrome 自身的 `--disable-backgrounding-occluded-windows --disable-renderer-backgrounding --disable-features=CalculateNativeWinOcclusion` 可让 `visibilityState` 变为 `visible` 并消除 5s 延迟。该现象在无任何项目注入的 stock Chrome 上同样存在，属本机桌面会话/窗口遮挡所致，与项目无关。
- 本地自建页面（`http://127.0.0.1:9781/`）加载同一 `3x...FF` key 时，Turnstile iframe 返回 `errCode 400070`（配置错误），无 token；改用公开站点 `2captcha.com` / `nopecha.com` 后可正常出 token。

### 11.2 结果（每次 trial 前 `Page.reload` + `Page.bringToFront`，等待 widget 可见后单击复选框，30s 内轮询 `input[name=cf-turnstile-response]` 非空记为通过）

| 站点 / 模式 | 通过 | 说明 |
|---|---|---|
| 2captcha `3x...FF`，no-click 基线 | 0/1 | 不点击 30s 无 token（interactive 模式需要点击） |
| 2captcha `3x...FF`，`humanize=true`（贝塞尔移动 + 停顿 + 按下/抬起） | **5/5** | 点击后约 1s 出 `XXXX.DUMMY.TOKEN.XXXX` |
| 2captcha `3x...FF`，`humanize=false`（单次原生 mousePressed/Released） | **5/5** | 同样约 1s 出 token |
| nopecha `3x...FF`（加遮挡 flags 让页面 visible），`humanize=true` | **3/3** | 约 1s 出 `XXXX.DUMMY.TOKEN.XXXX` |
| nopecha `3x...FF`（同上），`humanize=false` | **3/3** | 同样通过 |
| nopecha `3x...FF`（同上），no-click 基线 | 0/1 | 20s 无 token |
| 本地 always-pass `1x...AA` 对照 | 通过（无点击） | 自动 `PASS 21`，`XXXX.DUMMY.TOKEN.XXXX`（说明测试 key 的验证链路正常） |
| 本地 always-block `2x...AB` 对照 | 拒绝（`ERROR 600010`） | humanize 点击后仍 `ERROR 600010`，无 token（说明测试 key 的拒绝链路正常，点击不会伪造通过） |
| stock Chrome（无项目注入）nopecha/2captcha，原始 CDP 点击 | 0/5、0/5（因 `visibilityState=hidden` 时未点击成功） | 加遮挡 flags 后 stock Chrome 在 nopecha 上 raw 点击 3/3 通过（见 11.3） |

### 11.3 结论（诚实边界）

1. **对官方测试 sitekey（`3x...FF` interactive / `1x...AA` always-pass / `2x...AB` always-block），`humanize=true` 与 `humanize=false` 的通过率没有差异**：interactive 模式下两者都 100%（5/5 + 3/3 vs 5/5 + 3/3），always-block 在两者下都被拒绝。测试 key 只校验「是否点击 + 浏览器环境」，不评估鼠标轨迹质量。
2. **可见性/遮挡是决定性前置条件**：`visibilityState=hidden` 时（本机后台/RDP 会话常见），Turnstile 不会出 token，且 mouseMoved 每次 5s；需要窗口真正可见（真实桌面使用场景本身就是可见的；自动化场景可加 `--disable-backgrounding-occluded-windows --disable-renderer-backgrounding --disable-features=CalculateNativeWinOcclusion`，这些参数可经 `extra_args` 传入）。
3. **无法用公开页面测出「humanize 对真实站点 Turnstile 的通过率提升」**：公开演示页只用测试 key（恒返回 DUMMY token、不评分行为）；真实站点 Turnstile 需要真实 sitekey + 真实业务后端校验，且 Turnstile 的成功率主要由 IP 信誉、浏览器指纹、Cloudflare 内部评分决定，鼠标轨迹只是其中很小的行为信号。要获得真实数据只能在自有站点（自己申请的 sitekey + 后端 `siteverify`）上做 A/B，本实验未做（不应对第三方站点做自动化绕过）。
4. 本次只验证了 **测试 key 下 humanize 点击能正常通过、always-block 仍被拒、no-click 不出 token、可见性是前提**；**没有**证据表明 humanize 能提高真实站点 Turnstile 通过率，也没有证据表明会降低。

## 12. 「真实 sitekey + 后端校验」的 humanize A/B：可行性核查（2026-12-24）

结论先行：**本机没有 Cloudflare 账号/凭据，无法创建真实 Turnstile sitekey，因此「真实 sitekey + 后端 siteverify」的 A/B 没有在本机执行**。下面是核查过程、可用替代物与在自有站点上做该 A/B 的现成方法。

### 12.1 真实 sitekey 的必要条件（为什么本机做不了）

- 真实 sitekey（`0x4AAA...`）与配套 secret key 只能在 Cloudflare 账号的 Turnstile 后台创建，并需在 Hostname Management 里登记允许的域名；后端用真实 secret 调 `https://challenges.cloudflare.com/turnstile/v0/siteverify`，生产 secret 只接受真实 token、拒绝 `XXXX.DUMMY.TOKEN.XXXX`。
- 本机检查：`~/.wrangler`、`~/.cloudflared`、`~/.config/.wrangler`、`~/.cf`、`~/.turnstile` 均不存在；环境变量名中无 `CLOUDFLARE_*` / `TURNSTILE_*` / `CF_*`；仓库内也没有真实 sitekey。没有可用的真实凭据。
- 公开演示页全部使用官方测试 key（见 §12.2），真实 token 只在真实业务域名上签发，无法从公开页取得。

### 12.2 公开页/官方 demo 的 key 核查

| 来源 | sitekey | 后端 secret | 后端是否真调 siteverify | 备注 |
|---|---|---|---|---|
| 2captcha `demo/cloudflare-turnstile` | `3x00000000000000000000FF`（interactive） | 页面自带的演示后端，未知（按官方组合应为测试 secret） | 是（表单提交后才验证） | 页面 token 为 `XXXX.DUMMY.TOKEN.XXXX` |
| nopecha `demo/turnstile` | `3x00000000000000000000FF`（interactive） | 同上 | — | 同上 |
| 官方 demo `demo.turnstile.workers.dev`（源码 `cloudflare/turnstile-demo-workers`） | `1x00000000000000000000AA`（always-pass，可见） | 源码内硬编码 `1x0000000000000000000000000000000AA` | 是（`POST /handler` 调 `siteverify`，回显结果） | 官方 demo 也是测试 key，不是真实 sitekey；且本机 DNS 被污染（解析到 Facebook IP 31.13.x / `2a03:2880:face:b00c`），用 Google DoH 拿到的真实 Cloudflare 边缘 IP（104.21.37.198 / 172.67.212.178）在本网络 TLS 握手失败，无法直连；页面内容经 anysearch extract 核实 |

- 官方文档（developers.cloudflare.com/turnstile/troubleshooting/testing/，2026-11-05 更新）确认测试 key 共 5 个 sitekey + 3 个 secret：`1x…AA` always pass、`2x…AB` always fail、`1x…BB`/`2x…BB` invisible、`3x…FF` forces interactive；测试 secret `1x…AA` 只接受 dummy token，生产 secret 只接受真实 token。
- 实测 `siteverify`（直接 POST）：`secret=1x…AA` + `response=XXXX.DUMMY.TOKEN.XXXX` → `success:true`；`secret=1x…AA` + `response=not-a-token` → **`success:true`**（测试 secret 不校验 token 内容，只要求非空）；`secret=1x…AA` + 空 response → `missing-input-response`；`secret=2x…AA` + dummy token → `invalid-input-response`。因此「后端校验」在测试 secret 下无法区分 humanize 与 raw，也区分不了真 token 与伪造串。

### 12.3 在自有站点上做真实 A/B 的方法（需要用户提供 Cloudflare 账号）

1. 在 Cloudflare 控制台 → Turnstile → Add widget，添加自有域名（如 `test.example.com`），拿到真实 sitekey 与 secret key；模式选 Managed（含交互）或 Non-Interactive。
2. 部署一个最小后端：`POST /verify` 接收 `cf-turnstile-response`，用真实 secret 调 `siteverify`，记录 `success`、`error-codes`、`challenge_ts`、`hostname`、`action`、`cdata`，返回 JSON。
3. 前端放一个 `<div class="cf-turnstile" data-sitekey="<真实 sitekey>">` 和提交按钮；提交时把 token POST 给 `/verify`。
4. 用本项目隔离后端分别跑两组 profile：A 组 `humanize_input=true`（`POST /api/profiles/{id}/input` `action=click` 点复选框 + `action=type` 填表单 + `action=click` 点提交），B 组 `humanize_input=false`（同样步骤但单次原生事件）。每组建议 ≥30 次（每次 `Page.reload` 拿新 token，token 单次有效），同一出口 IP、同一时间段交替进行，避免 IP 信誉漂移干扰。
5. 统计指标：`/verify` 返回 `success:true` 的比例（主指标）、token 出现耗时、`error-codes` 分布（`invalid-input-response` / `timeout-or-duplicate` 等）。注意 Cloudflare 对真实站点的评分主要由 IP 信誉、浏览器环境与内部模型决定，鼠标轨迹只是弱信号，预期差异可能落在噪声内。

### 12.4 本轮未做与边界

- 未创建真实 sitekey（无 Cloudflare 凭据），未对任何第三方真实站点做自动化提交/绕过（只读取公开页面与官方 siteverify 的测试 secret 行为）。
- 未验证：真实 sitekey 下 `humanize_input` 对 `siteverify.success` 的影响（待用户提供自有站点后按 §12.3 执行）。
