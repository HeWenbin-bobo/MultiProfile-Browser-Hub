# MultiProfile Browser Hub

<p align="center">
  <img src="static/app_icon.png" alt="MultiProfile Browser Hub" width="84" />
</p>

<p align="center">
  <strong>轻量、绿色便携、100% 本地离线的跨平台多配置 Chromium 浏览器隔离工作台（v2.5）</strong><br/>
  <sub>Lightweight · Portable · Local Vault Encryption · Native CDP Overrides · Windows / macOS / Linux</sub>
</p>

<p align="center">
  <img alt="Version" src="https://img.shields.io/badge/Release-v2.5.0-10b981?style=flat-square" />
  <img alt="License" src="https://img.shields.io/badge/License-MIT-3b82f6?style=flat-square" />
  <img alt="Platform" src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-6366f1?style=flat-square" />
  <img alt="Offline UI" src="https://img.shields.io/badge/UI-100%25%20Offline%20Zero%20CDN-0d9488?style=flat-square" />
</p>

[中文说明](#中文说明) | [v2.5 / v2.4 / v2.3 / v2.2 / v2.1 / v2.0 核心升级](#v25--v24--v23--v22--v21--v20-核心升级) | [架构说明与能力边界](#架构说明与能力边界诚实透明说明) | [界面预览](#界面预览) | [快速开始](#快速开始) | [English](#english)

---

## 中文说明

**MultiProfile Browser Hub** 是一款面向前端多环境调试、QA 联调测试、多工作区会话隔离与隐私保护学习的开源多配置浏览器管理工具。无需繁琐配置、无需注册云账号、无需付费订阅，解压即可在 **Windows / macOS (Apple Silicon & Intel) / Linux** 上独立运行多个完全隔离的 Chromium 浏览器实例。

---

## v2.5 / v2.4 / v2.3 / v2.2 / v2.1 / v2.0 核心升级

- **✨ v2.5.0 反检测注入二轮加固、内核模式开关、拟人化输入与地理提示**：
  - **原生形状二轮加固**：`navigator.languages` 跨调用同一冻结数组；WebGL2 GLSL 字符串对齐 `3.0 Chromium`；`enumerateDevices()` 返回原生 `MediaDeviceInfo`/`InputDeviceInfo` 原型实例（`getCapabilities` 仅视频设备、实例无自有属性）；`getBattery()` 返回 `BatteryManager` 实例（同实例、无自有属性）；`enumerateDevices`/`getBattery`/`requestAdapter` 等 promise 方法错误 `this` 恢复抛 `TypeError`。
  - **内核级指纹 vs CDP 注入开关**：配置新增「注入 JS 指纹脚本」复选框（`inject_js_fingerprint`，默认开启）。绑定 fingerprint-chromium / Clearcote 等自带内核级指纹的内核时取消勾选：只保留 CDP 的 UA/UA-CH、时区、语言与代理认证覆盖，不再注入页面/Worker 指纹脚本；实测内核模式（fingerprint-chromium + 预设）下 UA-CH 含 `Google Chrome`、内核 WebGL 模板生效、`/test-env` 正常。
  - **fingerprint-chromium 实测与 Canvas 冲突处理**：真实下载 v150.0.7871.186 Windows 二进制经后端启动验证，`--fingerprint-brand=Chrome` 生效（UA-CH 含 `Google Chrome`），`--fingerprint-brand-version` / `--fingerprint-platform-version` 可对齐版本；发现其 `--fingerprint` 的 Canvas 伪装在本机会卡住 `toDataURL`/`getImageData`（单跑内核也复现），后端 `_augment_extra_args` 对含 `--fingerprint*` 的配置自动追加/合并 `--disable-spoofing=canvas`，UI 预设也带上。
  - **`/test-env` 探针补齐**：新增品牌检查（错误 `this` 抛 `TypeError`，promise 方法按 reject）、`languages` 同数组、GLSL、voices 身份、`MediaDeviceInfo`/`InputDeviceInfo`、`BatteryManager` 形状检查，以及 `navigator.gpu.requestAdapter()` / `document.fonts` 的 INFO 边界项。
  - **行为层最小封装（可选、默认关）**：配置新增「拟人化输入」复选框（`humanize_input`，默认关闭）。开启后外部脚本调用 `POST /api/profiles/{id}/input`（`move` / `click` / `type` / `scroll`）走贝塞尔鼠标轨迹、随机停顿与逐字符打字节奏；应用自身不会自动派发任何输入事件，仅按显式 API 调用执行。实测公开 Turnstile 演示页（官方测试 key `3x…FF`）：`humanize=true` 5/5 + 3/3、`humanize=false` 5/5 + 3/3、no-click 0/1、always-block 恒拒绝——**两者通过率无差异**（测试 key 只校验是否点击与环境，不评分轨迹）；另注意后台/RDP 会话下页面 `visibilityState=hidden` 时 Turnstile 不出 token（stock Chrome 同样如此），需窗口可见或加 `--disable-backgrounding-occluded-windows --disable-renderer-backgrounding --disable-features=CalculateNativeWinOcclusion`。
  - **时区/语言与出口 IP 一致性提示**：启动配置后后台查询出口 IP 归属地（ip-api.com，可经代理）并与时区/语言比对，不一致时在列表/卡片显示黄色 ⚠️（仅提示，不自动修改）；编辑页时区旁可手动「检查时区/语言与出口 IP 是否一致」；全局设置可关闭（`geo_consistency_hint`）。
  - **bot-detector 占位检测主动触发**：运行中的配置窗口（已打开 `bot-detector.rebrowser.net`）可点 🕵 调用 `POST /api/profiles/{id}/bot-detector` 主动触发 `dummyFn` 与 `sourceUrlLeak` 两项占位检测（保持 0 红）；`mainWorldExecution`（从 CDP 主世界调用本身会触发假红）与 `exposeFunctionLeak`（需 exposeFunction）不触发。
  - **Cloudflare 反检测研究报告**：`docs/research/cloudflare-antidetection-2026-12.md` 扩展至 §12（社区项目核对、检测层梳理、真实 Chrome 158 实测、fingerprint-chromium 实测、Turnstile 拟人化 A/B 与真实 sitekey 可行性核查）。
  - **测试**：`tests/` 增至 41 个用例（新增 WebGL 配置、反检测脚本标记、`_augment_extra_args`、`inject_js_fingerprint` 开关与持久化、拟人化输入、地理一致性、`geo_hint` 瞬态与设置往返用例）。
- **✨ v2.4.0 反检测注入加固与 Cloudflare 研究**：
  - **关闭 JS 注入可检测痕迹**：`defGetter` 先调用原生 getter 再返回伪装值（错误 `this` 恢复抛 `TypeError: Illegal invocation`，Worker 脚本同步）；`matchMedia` 改 method-shorthand 包装（无自有 `prototype`）并返回真实 `MediaQueryList` 的 `Proxy`（保留 `instanceof`/原型/`media`/事件方法）；`devicePixelRatio` getter 改 method shorthand；WebGL `getParameter` 先做原生品牌检查、`WEBGL_debug_renderer_info` 扩展按 context `WeakMap` 缓存同一对象；`speechSynthesis.getVoices()` 改为原型 getter + `WeakMap` 数据、语音对象跨调用同一身份。
  - **WebGL 指纹值对齐真实 Chrome**：默认 NVIDIA `vendor="Google Inc. (NVIDIA)"`、`renderer="ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 (0x00002504) Direct3D11 vs_5_0 ps_5_0, D3D11)"`，Intel / AMD / Apple 同样生成真实 ANGLE 格式；`MAX_VERTEX_UNIFORM_VECTORS` 改为真实值 4095；`generate_random_environment` 去掉无型号泛型选项。
  - **外部内核预设增强**：fingerprint-chromium 预设扩展为 `--fingerprint-brand=Chrome` + 硬件并发 + `--lang` / `--accept-lang` + 可选 `--timezone` + `--disable-spoofing=canvas`；`_validate_extra_args` 新增拦截 `--headless`（无头模式会被直接挑战）；编辑页 WebGL 下拉新增 AMD。
  - **Cloudflare 反检测研究报告**：新增 `docs/research/cloudflare-antidetection-2026-12.md`（社区项目核对、检测层梳理、真实 Chrome 158 实测：rebrowser-bot-detector 20 项无红、`nowsecure.nl` 通过、`nopecha.com/demo/cloudflare` 交互式 Turnstile 未自动通过；诚实边界见报告）。
- **✨ v2.3.0 可靠性、反检测面与运维增强**：
  - **认证代理修复**：`--proxy-server` 不再内联 `user:pass@`（Chromium 会 `ERR_NO_SUPPORTED_PROXIES`），凭据经 CDP `Fetch.authRequired` 应答，带账号密码的 HTTP/SOCKS5 代理可用。
  - **Worker 上下文隔离**：通过 `Target.setAutoAttach` 的 worker filter 在 Worker 启动前 patch `WorkerNavigator`（`hardwareConcurrency` / `deviceMemory` / `language` / `languages` / `platform`），修复 Worker 泄漏真实宿主机参数。
  - **原子写盘与损坏保护**：`profiles.json` / `settings.json` / `vault.meta.json` / `running.json` 改为临时文件 + fsync + `os.replace`；`profiles.json` 解析失败时自动备份为 `.corrupt-<时间戳>` 并拒绝所有写入，不再静默覆盖原数据。
  - **指纹面补齐**：`devicePixelRatio` / `screen.orientation` / `matchMedia` 与配置 screen 一致；WebGL `WEBGL_debug_renderer_info` 常量与扩展列表一致；AudioContext `sampleRate` / `baseLatency` / `outputLatency` 确定性覆盖；`speechSynthesis.getVoices()` 与 `navigator.gpu.requestAdapter()` 伪装（`document.fonts` 仍需内核级，未覆盖）。
  - **重启后恢复运行态**：已启动窗口的 `pid/port` 写入 `data/running.json`，后端重启时经 PID + CDP 双校验恢复追踪，可继续关闭/平铺。
  - **批量生成 / 加密备份 / 代理健康 / 扩展扫描**：`POST /api/profiles/batch-generate` 生成互不重复环境模板；`export-encrypted` / `import-encrypted` 用备份密码加密导出/导入配置；`GET /api/proxies/health` 检测全部自定义代理出口；`GET /api/extensions/scan` 列出扩展 `manifest` 信息（限受信任扩展根目录）。
  - **外部内核预设与 `extra_args` 校验**：编辑页一键填入 Clearcote / fingerprint-chromium 预设参数；`_validate_extra_args` 拒绝覆盖 `--user-data-dir` / `--remote-debugging-port` / `--proxy-server` 等核心参数。
  - **自动化测试与 CI**：`tests/` 用例（CDP 纯函数 + 隔离后端安全冒烟；v2.5 起共 41 个）+ `.github/workflows/test.yml`（`py_compile` + `node --check` + `unittest`）。
  - **已知外部内核边界（实测 Clearcote v0.1.0-pre.25 / Chromium 151）**：`--fingerprint` / `--fingerprint-platform` / `--fingerprint-tls-profile` 生效；但 Clearcote 不采纳 CDP `userAgentMetadata`（UA-CH 品牌只有原生 `Chromium` + GREASE，无 `Google Chrome`），`--fingerprint-timezone` / `--fingerprint-locale` 不生效（时区/语言由本项目 CDP 覆盖 + `--lang` 生效）。
- **✨ v2.2.0 安全与版本一致性升级**：
  - **本地 API 安全加固**：移除通配 CORS；新增 Host/Origin 回环校验（防 DNS rebinding 与恶意网页跨域读取）与每次启动随机生成的 `X-MPBH-Token` / `Authorization: Bearer` 鉴权（设置页可复制 token 给外部脚本）；关闭 FastAPI 自带 `/docs`、`/redoc`、`/openapi.json`；浏览器可执行文件启动前做二进制魔数 + Chromium 资源文件校验；`/api/open-folder` 限制在应用目录内；主密码最短 8 位；**保险库未启用时默认禁止明文保存密码/2FA/代理凭据**（需设置页显式勾选「允许明文保存敏感字段」）。
  - **UA / Client Hints 与内核版本一致**：自动读取内核真实版本并重写 UA 与 UA-CH（品牌列表/GREASE/平台版本按 Chromium 算法生成），避免 UA 声称版本与 TLS/内核版本不一致。
  - **每配置独立启动参数 (`extra_args`)**：可为单个配置追加 `--fingerprint=<seed>`、`--fingerprint-tls-profile=chrome-<major>` 等参数，用于接入 Clearcote 等自带引擎级指纹/TLS persona 的 Chromium 内核。
  - **反检测注入加固**：去掉 `Function.prototype.toString` 上的自有 Symbol 守卫，所有包装函数改为无 `prototype` 的 method 形态，`enumerateDevices` 返回原型 getter，CDP 注入不再发送 `Runtime.enable`，并改为 `waitForDebuggerOnStart` 暂停后注入。
- **v2.1.0 效率与运维增强**：
  - **代理池 1 对 1 批量分配 & 自动去重**：批量导入支持行内第 4 列附独立代理或粘贴代理池按序自动分配，并自动跳过重复项。
  - **一键多窗口网格平铺 (`Browser.setWindowBounds`) + 一键关闭全部窗口**：跨平台自动按屏幕尺寸将多开窗口平铺成 `2×2 / 3×2 / 3×3` 网格。
  - **批量修改扩展**：支持批量修改目标网址、时区、浏览器内核以及一键重新随机生成环境参数。
  - **Chrome 扩展插件加载 (`--load-extension`) & 多标签页启动**：支持全局或单配置指定本地扩展目录、附加启动参数与附加默认打开网址。
  - **实时 CDP Cookies 导出/注入 (JSON) & 保险库更换主密码**：一键导出/注入运行中窗口的明文 Cookies，并支持安全更换主密码。
  - **卡片视图功能对齐**：卡片视图补齐自检页、克隆、打开目录与保险库锁定状态提示。

针对社区反馈与安全/隔离深度评测，**v2.0** 完成了以下重点工程升级：

1. **🛡️ 本地保险库主密码加密 (`vault_crypto.py`)**：
   - 新增可选主密码加密模式（纯标准库零依赖：**PBKDF2-HMAC-SHA256 200,000 次迭代 + SHA256-CTR + HMAC-SHA256 Encrypt-then-MAC**）。
   - 自动加密落盘 `profiles.json` 中的**密码、2FA (TOTP) 密钥、代理账密**；主密码永不写入硬盘，支持侧边栏一键锁定/解锁/关闭。
2. **🌍 CDP 协议原生级时区与语言覆盖**：
   - 通过原生 Chrome DevTools Protocol 下发 `Emulation.setTimezoneOverride` 与 `Emulation.setLocaleOverride`（浏览器 ICU 引擎层生效，而非易被检测的 JS `Date` 魔改），并配套 UA + Client Hints (`userAgentMetadata`)。
3. **🎨 Canvas 全路径加噪（修复直接读像素绕过）**：
   - 在 `CanvasRenderingContext2D.prototype.getImageData` 返回副本上注入确定性微扰，同时对 `toDataURL` / `toBlob` / `OffscreenCanvas.prototype.convertToBlob` 采用离屏克隆加噪，**不再污染原始画布**，且直接读取像素与导出图片均生效。
4. **🖥️ 扩展 WebGL / MediaDevices / ClientRects 一致性与 Native-Code 伪装**：
   - WebGL1/WebGL2 除 Vendor/Renderer 外，同步统一 `MAX_TEXTURE_SIZE`、`MAX_RENDERBUFFER_SIZE`、`MAX_VERTEX_ATTRIBS`、`MAX_VIEWPORT_DIMS`、`VERSION`、`SHADING_LANGUAGE_VERSION` 等参数。
   - 新增按配置确定性派生的 `navigator.mediaDevices.enumerateDevices()` 虚拟设备 ID、`ClientRects` 亚像素微扰与桌面电池状态归一化。
   - 使用 `WeakMap` + `Function.prototype.toString` 伪装所有覆写函数与 getter 为 `[native code]`，并移除 `window` 上的可见全局标志位（`Reflect.ownKeys(window)` 零残留）。
5. **🧩 单配置独立内核绑定（支持多浏览器 / 自编译 Chromium）**：
   - 自动探测本机已安装的 Chrome / Edge / Brave / Chromium / Vivaldi，允许**为每个配置单独指定浏览器内核路径**，便于在同一工作台下混用不同版本内核或自定义编译内核。
6. **🧪 内置离线环境隔离自检页 (`/test-env`)**：
   - 无需外网，一键在任意独立配置窗口中打开自检页，实时对比 UA/Client Hints、时区、语言、WebGL 参数、Canvas (`toDataURL` + `getImageData`) 哈希、Audio 哈希、MediaDevices 及 `Function.prototype.toString` 检测结果。

---

## 主要功能

- **多配置隔离**：每个配置独立 `--user-data-dir` 沙箱（Cookies / LocalStorage / IndexedDB / Cache / ServiceWorker 互不串联），可同时在线多个账号。
- **独立代理与 WebRTC**：每配置独立 HTTP / HTTPS / SOCKS5 代理，`disable_non_proxied_udp` 防止 WebRTC 泄漏；内置代理连通性测试（出口 IP + 延迟）。
- **协议级环境模拟**：CDP 原生 `Emulation.setTimezoneOverride` / `setLocaleOverride` / `setUserAgentOverride`（UA + Client Hints），UA 版本自动对齐所绑定的真实内核版本。
- **应用层指纹一致性**：按配置确定性微扰 Canvas / WebGL / Audio / MediaDevices / ClientRects，`Function.prototype.toString` 原生伪装、无 `window` 全局残留；`/test-env` 离线自检页可逐项对比。
- **单配置独立内核**：自动探测本机 Chrome / Edge / Brave / Chromium / Vivaldi，可为每个配置单独指定内核路径，支持 `extra_args` 传入 Clearcote 等内核的 `--fingerprint-*` / `--fingerprint-tls-profile` 参数。
- **本地保险库加密**：PBKDF2-HMAC-SHA256 (200,000 次) + SHA256-CTR + HMAC-SHA256 Encrypt-then-MAC；加密 `password` / `twofa_secret` / `proxy_server`，支持锁定/解锁/修改主密码；未启用时默认拒绝明文保存敏感字段。
- **2FA 令牌保险库**：纯本地离线 TOTP（pyotp 缺失时走内置 HMAC 兜底），列表实时倒计时、一键复制。
- **批量与运维**：批量导入（`账号----密码----2FA----代理`、代理池 1 对 1 分配、自动去重）、批量启动/关闭/改配置/删除、JSON/文本导出与恢复、多窗口网格平铺、一键关闭全部、Chrome 扩展加载、多标签页启动、实时 CDP Cookies 导出/注入。
- **本地 API 安全**：仅绑定 `127.0.0.1`；Host/Origin 回环校验；除 `/api/health` 外全部 `/api/*` 需 `X-MPBH-Token` 或 `Authorization: Bearer`（`MPBH_API_TOKEN` 可固定）；`/docs`、`/openapi.json` 关闭。
- **便携与跨平台**：相对路径存储、自愈启动器（端口顺延 / 清理 `SingletonLock`）、Windows 便携 Python 运行时、macOS `.app` 生成、Linux 启动脚本；前端 100% 离线零 CDN。

---

## 为什么选择 MultiProfile Browser Hub？

| 对比维度 | MultiProfile Browser Hub v2.5 | 传统商业多开浏览器 | 普通开源脚本 |
| :--- | :--- | :--- | :--- |
| **安装包体积** | **Windows 完整免安装便携包仅 ~18.6 MB** | 通常 300 MB ~ 1 GB+ | 需自行装 Python / Node 及上百 MB 驱动 |
| **隐私与数据安全** | **100% 本地离线 + 主密码加密保险库 + 明文敏感字段默认禁止 + 本地 API token 鉴权**，零云端上报 | 强制登录厂商账号，配置上传云端 | 多为明文 JSON，缺少保护 |
| **使用成本** | **MIT 协议永久免费开源**，无环境数量限制 | 按环境数/团队人数按月订阅收费 | 免费但功能零散 |
| **重装系统 / 跨机拷贝** | **全相对路径 + 自愈启动器**：自动修复路径、清理 `SingletonLock`、自动避开占用端口 | 依赖云端同步或重装客户端 | 拷到新电脑或重装系统后常报错 |
| **底层 CDP 引擎** | **自研纯 Python 轻量 RFC-6455 CDP 引擎**，零 Playwright/Selenium 驱动依赖 | 私有魔改内核，更新慢、内存占用高 | 依赖重型自动化驱动 |
| **断网 / 内网可用性** | **前端 100% 本地化（零外部 CDN）** + 内置离线 `/test-env` 自检页 | 断网无法登录客户端 | 依赖外部 CDN 或外网检测站 |

---

## 架构说明与能力边界（诚实透明说明）

我们认为开源安全/隔离工具应当**清楚说明每一层的实现原理与物理边界**，不夸大宣传：

| 隔离层级 | 本项目实现方式 | 隔离效果评估 |
| :--- | :--- | :--- |
| **会话与存储隔离** | 独立 `--user-data-dir` 沙箱目录 | **引擎级真隔离**：Cookies、LocalStorage、IndexedDB、Cache、ServiceWorker 互不串联 |
| **网络出口与 WebRTC** | 单环境独立 HTTP/SOCKS5 代理 + `disable_non_proxied_udp` | **进程级真隔离**：配合不同代理 IP 可隔离出口 IP 与局域网 WebRTC IP 泄漏 |
| **时区 / 语言 / UA-CH** | 原生 CDP `Emulation.setTimezoneOverride` / `setLocaleOverride` / `setUserAgentOverride` | **协议级隔离**：由 Chromium ICU/网络层原生生效 |
| **Canvas / WebGL / Audio / MediaDevices / ClientRects** | 启动期 CDP 注入 + `Function.prototype.toString` 原生伪装 + 原生 getter 品牌检查 / `MediaQueryList` Proxy / 扩展对象缓存 | **应用层确定性微扰**：适用于常见前端指纹采集测试与隐私防护；但本质仍运行在标准 Chromium 内核之上。`docs/research/cloudflare-antidetection-2026-12.md` 记录了实测结果与边界 |
| **TLS / JA3 / HTTP2 指纹与底层 C++ 内核特征** | 取决于所绑定的 Chromium 可执行文件本身 | **物理边界**：标准 Chrome 同一二进制共享相同 TLS/JA3 握手特征；本项目保持 UA/UA-CH 与内核版本一致，因此标准 Chrome/Edge 的 TLS 指纹与其版本天然一致。若要伪装成其它 Chrome 大版本，可绑定自带 TLS persona 的内核（如 Clearcote `--fingerprint-tls-profile=chrome-<major>` 或 fingerprint-chromium 的 `--fingerprint-brand` / `--fingerprint-platform-version`，通过每配置 `extra_args` 传入），或使用 MITM TLS 代理（需信任自签 CA，本项目不内置） |

---

## 界面预览

### 深邃暗夜工作台（v2.5 · 含本地加密保险库状态与一键自检入口）
![Workspace Dark](docs/screenshots/workspace-dark.png)

### 简约明亮主题（一键切换）
![Workspace Light](docs/screenshots/workspace-light.png)

### 本地离线环境隔离自检页 (`/test-env`)
![Environment Self-Test](docs/screenshots/test-env.png)

### 本地离线 2FA (TOTP) 令牌保险库
![TOTP Vault](docs/screenshots/totp-vault.png)

---

## 快速开始

### 方式一：下载 Releases 免安装压缩包（最推荐）
直接前往 **[Releases](https://github.com/HeWenbin-bobo/MultiProfile-Browser-Hub/releases)** 页面下载对应系统压缩包并完整解压：

- **Windows (Win 10 / Win 11)**：
  1. 下载 `MultiProfile-Browser-Hub-Windows-Portable.zip`。说明：官方 release 若内置了便携 Python 运行时可直接使用；若包内无 `runtime/` 目录（仅 ~0.15 MB 的源码包），需本机已装 Python 3.10+ 并运行 `pip install -r requirements.txt`。
  2. 解压后双击 **`install_windows.bat`**（自动校验环境并创建桌面快捷方式，兼容 OneDrive 桌面；缺依赖时自动 pip 安装）。
  3. 日常使用直接双击桌面快捷方式或 **`start_windows.bat`**。
- **macOS (Apple Silicon M1/M2/M3/M4 & Intel)**：
  1. 下载 `MultiProfile-Browser-Hub-macOS-Portable.zip`（已内置 Unix `0755` 执行权限）。
  2. 解压后双击 **`Mac_Install_and_Start.command`**（首次如提示“无法验证开发者”，右键选择“打开”即可）。
  3. 脚本会自动初始化独立虚拟环境 `runtime_mac` 并在桌面生成带图标的 **`MultiProfile Browser Hub.app`**。
- **Linux**：
  1. 下载 `MultiProfile-Browser-Hub-Linux-Portable.zip` 并解压。
  2. 终端执行 `./start_linux.sh`。

### 方式二：从源码运行
```bash
git clone https://github.com/HeWenbin-bobo/MultiProfile-Browser-Hub.git
cd MultiProfile-Browser-Hub
python3 -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python app_runner.py
```

### 方式三：仅启动后端（headless / 外部脚本）
```bash
# 固定 API token（可选；不设则每次启动随机生成）
MPBH_API_TOKEN=my-secret-token python backend.py
# 然后：
curl -H "X-MPBH-Token: my-secret-token" http://127.0.0.1:9720/api/health
curl -H "Authorization: Bearer my-secret-token" http://127.0.0.1:9720/api/profiles
```
- 除 `/api/health` 外所有 `/api/*` 需要 token（`X-MPBH-Token` 或 `Authorization: Bearer`）；token 也可在面板「系统设置」页复制。
- 首次启动且保险库未启用时，保存密码 / 2FA / 代理凭据会被默认拒绝：请在侧边栏开启「本地保险库」主密码加密，或在设置页显式勾选「允许明文保存敏感字段」。
- 外部内核（可选）：把配置的「独立浏览器内核」指向 Clearcote / fingerprint-chromium 等自带引擎级指纹的 Chromium，并在「本配置附加启动参数」点「填入对应预设」（或手填 `--fingerprint=<seed> --fingerprint-platform=windows --fingerprint-tls-profile=chrome-<major>`；fingerprint-chromium 预设还会带 `--fingerprint-brand=Chrome`、并发、语言、时区与 `--disable-spoofing=canvas`，后端启动时也会对含 `--fingerprint*` 的配置自动追加/合并该项）。需先下载对应内核，如 [clearcote-browser releases](https://github.com/clearcotelabs/clearcote-browser/releases) 或 [fingerprint-chromium releases](https://github.com/adryfish/fingerprint-chromium/releases)。注意：实测 Clearcote 不采纳 CDP `userAgentMetadata`（UA-CH 品牌为原生 `Chromium` 列表），时区/语言仍由本项目 CDP 覆盖生效；fingerprint-chromium 的 `--fingerprint-brand=Chrome` 可补 `Google Chrome` 品牌，但其 Canvas 伪装在本机会卡住 `toDataURL`/`getImageData`（单跑内核也复现），故预设关闭其 Canvas 伪装、Canvas 噪点由本项目负责；绑定这类内核时可在编辑页取消勾选「注入 JS 指纹脚本」只保留 CDP 协议级覆盖（UA/时区/语言/代理认证），让内核级指纹单独生效。
- 反检测边界（诚实说明）：CDP 自动化泄漏与 JS 注入痕迹已加固（`bot-detector.rebrowser.net` 20 项无红、`nowsecure.nl` 实测通过），但 Cloudflare 是 IP 信誉 + TLS + 行为 + JS 的综合评分，交互式 Turnstile 需真人完成一次验证并复用 `cf_clearance`，不能保证绕过所有站点；详见 [`docs/research/cloudflare-antidetection-2026-12.md`](docs/research/cloudflare-antidetection-2026-12.md)。可选能力：`humanize_input` 拟人化输入（默认关）、`geo_consistency_hint` 出口 IP 归属地提示（默认开，只提示不自动改）。

---

## 合规与免责声明

本项目为通用多配置浏览器隔离与本地开发测试工具，采用 MIT 协议开源：
1. 本项目**仅限用于个人网页开发调试、多环境 QA 测试、浏览器会话隔离与隐私保护技术学习**。
2. 所有配置、备忘与 2FA 密钥均仅保存在用户本机 `data/` 目录中（建议在工作台侧边栏开启**主密码加密保险库**），软件不会向任何第三方服务器上传数据。
3. 严禁将本项目用于任何违反所在国家/地区法律法规、侵害他人合法权益或违反目标网站服务条款（ToS）的用途。因不当使用产生的一切责任由使用者自行承担。

---

## English

**MultiProfile Browser Hub v2.5** is a lightweight, portable, 100% offline, cross-platform (**Windows / macOS / Linux**) isolated Chromium workspace manager designed for web development, multi-environment QA testing, and browser session isolation.

### What's New in v2.5 / v2.4 / v2.3 / v2.2 / v2.1 / v2.0
- **v2.5.0 Kernel-mode Switch, Native-Shape Round 2, Human-like Input & Geo Hints**: `inject_js_fingerprint` per-profile switch (default on; off = kernel-only mode: CDP UA/UA-CH, timezone, locale and proxy auth overrides only, no JS/Worker fingerprint scripts — for fingerprint-chromium/Clearcote); second-round native-shape fixes (`navigator.languages` identity, GLSL `3.0 Chromium` string, native `MediaDeviceInfo`/`InputDeviceInfo`/`BatteryManager` prototypes, promise methods reject wrong `this`); fingerprint-chromium v150 binary verified (`--fingerprint-brand=Chrome` adds the `Google Chrome` UA-CH brand; its canvas spoofing hangs `toDataURL`/`getImageData` on this host so `--disable-spoofing=canvas` is auto-appended/merged for `--fingerprint*` profiles); `/test-env` adds brand-check/identity probes and GPU/`document.fonts` INFO boundaries; optional human-like input (`humanize_input` + `POST /api/profiles/{id}/input`, default off; Turnstile demo with official test key: humanize vs raw both 100% — no difference, visibility is the real prerequisite); exit-IP geo consistency hints (`geo_hint`, `geo_consistency_hint`, hint only); active bot-detector placeholder trigger (`POST /api/profiles/{id}/bot-detector`); research report extended to §12 (real-sitekey A/B feasibility: no Cloudflare credentials on host, test secrets accept any non-empty token).
- **v2.4.0 Anti-Detection Hardening & Cloudflare Research**: native-brand-check getters (wrong `this` throws `Illegal invocation` again, workers included); method-shorthand `matchMedia` returning a `MediaQueryList` `Proxy` (keeps `instanceof`/prototype/`media`/events); WebGL `getParameter` native brand check + per-context cached `WEBGL_debug_renderer_info` object; `speechSynthesis.getVoices()` prototype getters + stable voice identity; realistic WebGL values (`vendor="Google Inc. (NVIDIA)"`, `renderer="ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 (0x00002504) Direct3D11 vs_5_0 ps_5_0, D3D11)"`, `MAX_VERTEX_UNIFORM_VECTORS=4095`); expanded fingerprint-chromium preset (`--fingerprint-brand=Chrome`, concurrency, `--lang`/`--accept-lang`, optional `--timezone`, `--disable-spoofing=canvas`; backend auto-appends/merges `--disable-spoofing=canvas` for `--fingerprint*` profiles because fingerprint-chromium v150 canvas spoofing hangs `toDataURL`/`getImageData` on this host even without CDP injection); per-profile `inject_js_fingerprint` switch (default on; off = kernel-only mode: CDP UA/UA-CH, timezone, locale and proxy auth overrides only, no JS/Worker fingerprint scripts — for fingerprint-chromium/Clearcote); second-round fixes (`navigator.languages` identity, GLSL `3.0 Chromium` string, native `MediaDeviceInfo`/`InputDeviceInfo`/`BatteryManager` prototypes, promise methods reject wrong `this`); verified fingerprint-chromium v150 binary (`--fingerprint-brand=Chrome` adds the `Google Chrome` UA-CH brand); `/test-env` adds brand-check/identity probes and GPU/`document.fonts` INFO boundaries; optional human-like input (`humanize_input` + `POST /api/profiles/{id}/input`, default off), exit-IP geo consistency hints (`geo_hint`, `geo_consistency_hint`, hint only), and active bot-detector placeholder trigger (`POST /api/profiles/{id}/bot-detector`); `--headless` blocked in `extra_args`; 41 unittest cases; Cloudflare anti-detection research report under `docs/research/` with honest limits (rebrowser-bot-detector 20/20 no red, `nowsecure.nl` passes, interactive Turnstile on `nopecha.com` not auto-passed).
- **v2.3.0 Reliability, Fingerprint Surface & Operations**: authenticated proxies via CDP `Fetch.authRequired` (no inline `user:pass@`); Worker-context `WorkerNavigator` spoofing via `Target.setAutoAttach`; atomic JSON writes + corrupt `profiles.json` backup/refusal; DPR / screen orientation / `matchMedia` coherence, WebGL debug-renderer & extension consistency, AudioContext scalars, `speechSynthesis.getVoices()` and `navigator.gpu.requestAdapter()` spoofing (`document.fonts` not covered); `data/running.json` running-window restore after backend restart; batch-generate unique profiles, encrypted backup export/import, proxy health check, extensions manifest scan (restricted to trusted roots); kernel preset buttons + `extra_args` override validation; unittest cases + GitHub Actions CI. **Verified Clearcote boundary**: `--fingerprint*` / `--fingerprint-tls-profile` work, but Clearcote ignores CDP `userAgentMetadata` (native `Chromium`-only UA-CH brands) and `--fingerprint-timezone`/`--fingerprint-locale`; timezone/locale still work via our CDP overrides + `--lang`.
- **Local API Hardening (v2.2)**: wildcard CORS removed; loopback Host/Origin validation (anti DNS-rebinding / cross-origin reads); every `/api/*` except `/api/health` requires `X-MPBH-Token` or `Authorization: Bearer` (per-launch random token, `MPBH_API_TOKEN` to pin; copy from Settings); FastAPI `/docs`, `/redoc`, `/openapi.json` disabled; executable validation checks binary magic + Chromium resource files; `/api/open-folder` restricted to the app directory; master password min length 8; plaintext secrets refused unless the vault is enabled or `allow_plaintext_secrets` is explicitly checked.
- **UA / Client Hints Coherent With Kernel Version (v2.2)**: the real browser version is detected and used for UA/UA-CH generation (Chromium brand-list/GREASE algorithm, platform version mapping).
- **Per-Profile `extra_args` (v2.2)**: pass engine flags such as `--fingerprint=<seed>` or `--fingerprint-tls-profile=chrome-<major>` to external stealth Chromium builds (e.g. Clearcote).
- **Stealth Injection Hardening (v2.2)**: no Symbol guard on `Function.prototype.toString`; method-shorthand wrappers without own `prototype`; prototype getters for `enumerateDevices`; no `Runtime.enable`; `waitForDebuggerOnStart` pause-and-patch; `--disable-blink-features=AutomationControlled`.
- **Encrypted Local Vault (`vault_crypto.py`)**: Zero-dependency master-password encryption (`PBKDF2-HMAC-SHA256` 200k iterations + `SHA256-CTR` + `HMAC-SHA256` Encrypt-then-MAC) protecting stored passwords, TOTP 2FA secrets, and proxy credentials in `profiles.json`.
- **Native CDP Timezone & Locale Overrides**: Uses Chromium's protocol-level `Emulation.setTimezoneOverride` and `Emulation.setLocaleOverride` alongside `Emulation.setUserAgentOverride` (with Client Hints).
- **Full-Path Canvas, WebGL, MediaDevices & Native-Code Masking**: Patches `CanvasRenderingContext2D.prototype.getImageData` plus non-mutating offscreen export (`toDataURL` / `toBlob` / `OffscreenCanvas`), expands WebGL1/2 parameter consistency, adds deterministic `enumerateDevices()` & `ClientRects` micro-jitter, and masks overrides via `Function.prototype.toString` with zero visible global window flags.
- **Per-Profile Browser Binary Selection**: Bind different installed Chromium-family binaries (Chrome, Edge, Brave, or custom-compiled Chromium) per profile.
- **v2.1 Operations**: proxy-pool 1-to-1 batch import & dedupe, grid window tiling (`Browser.setWindowBounds`) + close-all, batch edit, `--load-extension` & extra launch URLs, live CDP cookie export/import, vault password change, card-view parity.
- **Built-In Offline Self-Test Page (`/test-env`)**: Launch any profile into `/test-env` to inspect live UA/Client Hints, timezone, locale, WebGL params, Canvas `toDataURL` + `getImageData` hashes, Audio hash, MediaDevices, and native-code masking checks.

### Quick Start
```bash
git clone https://github.com/HeWenbin-bobo/MultiProfile-Browser-Hub.git
cd MultiProfile-Browser-Hub
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app_runner.py
```
Or backend only: `MPBH_API_TOKEN=my-secret-token python backend.py` (then call `/api/*` with `X-MPBH-Token` or `Authorization: Bearer`). The vault is optional; when disabled, saving passwords/2FA/proxy credentials is refused unless you explicitly enable "allow plaintext secrets" in Settings.

### Honest Architectural Boundaries
- **True Engine-Level Isolation**: Per-profile `--user-data-dir` (Cookies, LocalStorage, Cache, IndexedDB) and per-profile HTTP/SOCKS5 proxy + WebRTC policy.
- **Protocol & JS-Layer Isolation**: Timezone, locale, UA/Client Hints, Canvas, WebGL, Audio, MediaDevices, and ClientRects.
- **Kernel/Network Boundary**: Profiles sharing the same stock Chromium binary share the same underlying TLS/JA3 handshake characteristics; the project keeps UA/UA-CH version-coherent with the actual kernel. To present a different Chrome major, bind an external kernel with a TLS persona (e.g. Clearcote `--fingerprint-tls-profile=chrome-<major>` via per-profile `extra_args`) or use a MITM TLS proxy (custom CA trust not bundled).

### License
[MIT License](LICENSE)
