# MultiProfile Browser Hub

<p align="center">
  <img src="static/app_icon.png" alt="MultiProfile Browser Hub" width="84" />
</p>

<p align="center">
  <strong>轻量、绿色便携、100% 本地离线的跨平台多配置 Chromium 浏览器隔离工作台（v2.2）</strong><br/>
  <sub>Lightweight · Portable · Local Vault Encryption · Native CDP Overrides · Windows / macOS / Linux</sub>
</p>

<p align="center">
  <img alt="Version" src="https://img.shields.io/badge/Release-v2.2.0-10b981?style=flat-square" />
  <img alt="License" src="https://img.shields.io/badge/License-MIT-3b82f6?style=flat-square" />
  <img alt="Platform" src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-6366f1?style=flat-square" />
  <img alt="Offline UI" src="https://img.shields.io/badge/UI-100%25%20Offline%20Zero%20CDN-0d9488?style=flat-square" />
</p>

[中文说明](#中文说明) | [v2.2 / v2.1 / v2.0 核心升级](#v22--v21--v20-核心升级) | [架构说明与能力边界](#架构说明与能力边界诚实透明说明) | [界面预览](#界面预览) | [快速开始](#快速开始) | [English](#english)

---

## 中文说明

**MultiProfile Browser Hub** 是一款面向前端多环境调试、QA 联调测试、多工作区会话隔离与隐私保护学习的开源多配置浏览器管理工具。无需繁琐配置、无需注册云账号、无需付费订阅，解压即可在 **Windows / macOS (Apple Silicon & Intel) / Linux** 上独立运行多个完全隔离的 Chromium 浏览器实例。

---

## v2.2 / v2.1 / v2.0 核心升级

- **✨ v2.2.0 安全与版本一致性升级**：
  - **本地 API 安全加固**：移除通配 CORS；新增 Host/Origin 回环校验（防 DNS rebinding 与恶意网页跨域读取）与每次启动随机生成的 `X-MPBH-Token` / `Authorization: Bearer` 鉴权（设置页可复制 token 给外部脚本）；关闭 FastAPI 自带 `/docs`、`/redoc`、`/openapi.json`；浏览器可执行文件启动前做二进制魔数 + Chromium 资源文件校验；`/api/open-folder` 限制在应用目录内；主密码最短 8 位；**保险库未启用时默认禁止明文保存密码/2FA/代理凭据**（需设置页显式勾选「允许明文保存敏感字段」）。
  - **UA / Client Hints 与内核版本一致**：自动读取内核真实版本并重写 UA 与 UA-CH（品牌列表/GREASE/平台版本按 Chromium 算法生成），避免 UA 声称版本与 TLS/内核版本不一致。
  - **每配置独立启动参数 (`extra_args`)**：可为单个配置追加 `--fingerprint=<seed>`、`--fingerprint-tls-profile=chrome-<major>` 等参数，用于接入 Clearcote 等自带引擎级指纹/TLS persona 的 Chromium 内核。
  - **反检测注入加固**：去掉 `Function.prototype.toString` 上的自有 Symbol 守卫，所有包装函数改为无 `prototype` 的 method 形态，`enumerateDevices` 返回原型 getter，CDP 注入不再发送 `Runtime.enable`，并改为 `waitForDebuggerOnStart` 暂停后注入。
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

## 为什么选择 MultiProfile Browser Hub？

| 对比维度 | MultiProfile Browser Hub v2.2 | 传统商业多开浏览器 | 普通开源脚本 |
| :--- | :--- | :--- | :--- |
| **安装包体积** | **Windows 完整免安装便携包仅 ~18.6 MB** | 通常 300 MB ~ 1 GB+ | 需自行装 Python / Node 及上百 MB 驱动 |
| **隐私与数据安全** | **100% 本地离线 + 可选主密码加密保险库**，零云端上报 | 强制登录厂商账号，配置上传云端 | 多为明文 JSON，缺少保护 |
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
| **Canvas / WebGL / Audio / MediaDevices / ClientRects** | 启动期 CDP 注入 + `Function.prototype.toString` 原生伪装 | **应用层确定性微扰**：适用于常见前端指纹采集测试与隐私防护；但本质仍运行在标准 Chromium 内核之上 |
| **TLS / JA3 / HTTP2 指纹与底层 C++ 内核特征** | 取决于所绑定的 Chromium 可执行文件本身 | **物理边界**：标准 Chrome 同一二进制共享相同 TLS/JA3 握手特征；本项目保持 UA/UA-CH 与内核版本一致，因此标准 Chrome/Edge 的 TLS 指纹与其版本天然一致。若要伪装成其它 Chrome 大版本，可绑定自带 TLS persona 的内核（如 Clearcote `--fingerprint-tls-profile=chrome-<major>`，通过每配置 `extra_args` 传入），或使用 MITM TLS 代理（需信任自签 CA，本项目不内置） |

---

## 界面预览

### 深邃暗夜工作台（v2.2 · 含本地加密保险库状态与一键自检入口）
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
直接前往右侧 **[Releases](../../releases)** 页面下载对应系统压缩包并完整解压：

- **Windows (Win 10 / Win 11)**：
  1. 下载 `MultiProfile-Browser-Hub-Windows-Portable.zip`（**内置精简便携 Python 3.12 与全部依赖，无需安装 Python**）。
  2. 解压后双击 **`install_windows.bat`**（自动校验环境并创建桌面快捷方式，兼容 OneDrive 桌面）。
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
git clone https://github.com/mapleleafpzw/MultiProfile-Browser-Hub.git
cd MultiProfile-Browser-Hub
python3 -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python app_runner.py
```

---

## 合规与免责声明

本项目为通用多配置浏览器隔离与本地开发测试工具，采用 MIT 协议开源：
1. 本项目**仅限用于个人网页开发调试、多环境 QA 测试、浏览器会话隔离与隐私保护技术学习**。
2. 所有配置、备忘与 2FA 密钥均仅保存在用户本机 `data/` 目录中（建议在工作台侧边栏开启**主密码加密保险库**），软件不会向任何第三方服务器上传数据。
3. 严禁将本项目用于任何违反所在国家/地区法律法规、侵害他人合法权益或违反目标网站服务条款（ToS）的用途。因不当使用产生的一切责任由使用者自行承担。

---

## English

**MultiProfile Browser Hub v2.2** is a lightweight, portable, 100% offline, cross-platform (**Windows / macOS / Linux**) isolated Chromium workspace manager designed for web development, multi-environment QA testing, and browser session isolation.

### What's New in v2.2 / v2.1 / v2.0
- **Encrypted Local Vault (`vault_crypto.py`)**: Zero-dependency master-password encryption (`PBKDF2-HMAC-SHA256` 200k iterations + `SHA256-CTR` + `HMAC-SHA256` Encrypt-then-MAC) protecting stored passwords, TOTP 2FA secrets, and proxy credentials in `profiles.json`.
- **Native CDP Timezone & Locale Overrides**: Uses Chromium's protocol-level `Emulation.setTimezoneOverride` and `Emulation.setLocaleOverride` alongside `Emulation.setUserAgentOverride` (with Client Hints).
- **Full-Path Canvas, WebGL, MediaDevices & Native-Code Masking**: Patches `CanvasRenderingContext2D.prototype.getImageData` plus non-mutating offscreen export (`toDataURL` / `toBlob` / `OffscreenCanvas`), expands WebGL1/2 parameter consistency, adds deterministic `enumerateDevices()` & `ClientRects` micro-jitter, and masks overrides via `Function.prototype.toString` with zero visible global window flags.
- **Per-Profile Browser Binary Selection**: Bind different installed Chromium-family binaries (Chrome, Edge, Brave, or custom-compiled Chromium) per profile.
- **Local API Hardening**: loopback Host/Origin checks, per-launch `X-MPBH-Token`, executable validation, and a scoped `/api/open-folder`.
- **UA / Client Hints Coherent With Kernel Version**: the real browser version is detected and used for UA/UA-CH generation (brand list, GREASE, platform version).
- **Per-Profile `extra_args`**: pass engine flags such as `--fingerprint=<seed>` or `--fingerprint-tls-profile=chrome-<major>` to external stealth Chromium builds (e.g. Clearcote).
- **Built-In Offline Self-Test Page (`/test-env`)**: Launch any profile into `/test-env` to inspect live UA/Client Hints, timezone, locale, WebGL params, Canvas `toDataURL` + `getImageData` hashes, Audio hash, MediaDevices, and native-code masking checks.

### Honest Architectural Boundaries
- **True Engine-Level Isolation**: Per-profile `--user-data-dir` (Cookies, LocalStorage, Cache, IndexedDB) and per-profile HTTP/SOCKS5 proxy + WebRTC policy.
- **Protocol & JS-Layer Isolation**: Timezone, locale, UA/Client Hints, Canvas, WebGL, Audio, MediaDevices, and ClientRects.
- **Kernel/Network Boundary**: Profiles sharing the same stock Chromium binary share the same underlying TLS/JA3 handshake characteristics. Per-profile binary selection lets power users mix Chrome/Edge/Brave or custom Chromium builds; kernel-level anti-fingerprinting requires custom-compiled Chromium forks or TLS gateways.

### License
[MIT License](LICENSE)
