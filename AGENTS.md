# AGENTS.md — MultiProfile Browser Hub 的 AI 协作规则

本项目是 **MultiProfile Browser Hub**：跨平台（Windows / macOS / Linux）的多配置 Chromium 隔离工作台。Python FastAPI 后端 + 纯 Python CDP（Chrome DevTools Protocol）助手 + 本地保险库加密 + 零构建 Vue 3 单页前端。`CLAUDE.md` 只做 `@AGENTS.md` 导入，本文件是唯一真源。

## 开工前先读

1. 定位改动点：后端路由在 `backend.py`，浏览器与指纹逻辑在 `cdp_helper.py`，加密在 `vault_crypto.py`，启动器在 `app_runner.py`，界面在 `static/index.html`（内联 Vue 3 脚本）与 `static/test_env.html`。
2. 追完整链路再改：一个功能通常横跨 `static/index.html`（表单/展示）→ `backend.py`（校验/持久化/启动参数）→ `cdp_helper.py`（CDP 注入/覆盖）→ `data/`（落盘）。完成判据：能说清每一跳的输入、输出和失败路径。
3. 改完跑「验证」一节，并对照「踩过的坑」核一遍相关条目。

## 项目结构速查

| 路径 | 职责 | 注意 |
|---|---|---|
| `backend.py` | FastAPI 应用与全部 `/api/*` 路由；`APP_VERSION = "2.2.0"` | 单文件 ~2000 行，新增路由按现有分组放 |
| `cdp_helper.py` | 纯标准库 RFC-6455 WebSocket 客户端、CDP 环境注入脚本、窗口平铺、Cookies 读写、代理测试 | 无第三方依赖 |
| `vault_crypto.py` | `LocalVault`：PBKDF2-HMAC-SHA256(200k) + HMAC-CTR + HMAC-SHA256 认证加密 | 只加密 `password` / `twofa_secret` / `proxy_server` |
| `app_runner.py` | 桌面启动器：选 Python/端口、起后端、开 Chrome `--app` 窗口、写日志 | 默认端口 9720，占用则 9720~9769 顺延；已有本应用实例则复用 |
| `static/index.html` | 主界面（Vue 3，内联脚本，无构建步骤） | 离线，零 CDN；`vue.global.prod.js` 本地文件 |
| `static/test_env.html` | `/test-env` 离线环境自检页 | 纯静态，不依赖后端 API |
| `static/style.css` | 暗/亮双主题（`:root` + `html.light`） | 改后必须同步 `index.html` 的 `?v=` |
| `build_github_releases.py` | 生成 `../releases/` 下三平台便携 zip | `CORE_FILES` 必须列出所有顶层 `.py` |
| `data/` | 运行态：`profiles.json`、`settings.json`、`vault.meta.json`、`profiles/profile_<id>/`、`logs/`、`app_ui_profile/` | 已被 `.gitignore` 忽略，绝不入库；测试/冒烟后清理生成物（`__pycache__/`、空的 `data/`） |
| `docs/screenshots/` | README 引用的界面截图 | 截图更新后同步 README |
| 启动脚本 | `start_*.{bat,sh,vbs}`、`Mac_Install_and_Start.command`、`install_windows.bat` | VBS 是 UTF-16LE；`.bat` 用 `chcp 65001`；`.sh` / `.command` 必须 LF |
| 图标 | 根目录 `logo.ico`（Windows 快捷方式图标，`install_windows.bat` / `build_github_releases.py` 引用）；`static/app_icon.png`（页面 favicon / 侧边栏 logo / macOS `.app` 图标） | 不要新增重复副本（曾有过未引用的 `static/logo.ico`，已删除） |

## 硬约束

- **凭据与数据不入库、不落日志**：`data/`、`profiles.json`、`vault.meta.json`、导出的 JSON / Cookies、`*.log`、`runtime*/`、`releases/`、`.venv/` 一律不提交。日志、报错、报告里不出现明文密码、2FA 密钥、代理账密、Cookie。
- **本地服务不暴露**：后端只绑 `127.0.0.1`。不要把 host 改成 `0.0.0.0`，也不要加让外部访问的隧道或反代。
- **本地 API 访问控制**（`backend.py` 的 `local_api_guard` 中间件）：Host 必须是回环主机名（`127.0.0.1` / `localhost` / `::1`，防 DNS rebinding）；带 `Origin` 头时必须是回环 `http` 来源（防恶意网页跨域读取）；除 `/api/health` 外所有 `/api/*` 必须带 `X-MPBH-Token`（或 `Authorization: Bearer <token>`），值为每次启动随机生成的 `API_TOKEN`（可用 `MPBH_API_TOKEN` 环境变量固定），由 `GET /` 注入 `index.html` 的 `API_TOKEN` 常量，前端 `window.fetch` 包装统一加头，设置页「本地 API Token」卡片可复制给外部脚本。FastAPI 的 `/docs`、`/redoc`、`/openapi.json` 已关闭（`docs_url=None, redoc_url=None, openapi_url=None`）。新增 API 不需要额外改鉴权；新增绕过 `fetch` 的前端请求（如 `EventSource`）必须自行带上该头。**禁止**恢复 `CORSMiddleware(allow_origins=["*"])` 或关闭该中间件。
- **主密码不落盘**：`data/vault.meta.json` 只存 salt 与 verifier。任何代码路径不得把主密码或派生密钥写进文件、日志或响应。
- **保险库锁定时拒绝写操作**：所有会改 `profiles.json` 的接口先判 `vault.status()["locked"]` 并返回 `_locked_error()`；`save_profiles()` 在锁定时会抛 `PermissionError`。
- **明文敏感字段默认禁止**：保险库未启用且 `settings.allow_plaintext_secrets` 未显式开启时，add / update / clone / batch-import / import-json 只要携带 `password` / `twofa_secret` / `proxy_server` 就返回 `_plaintext_blocked_error()`，`save_profiles()` 也做兜底拒绝；`/api/vault/disable` 在 profiles 仍有敏感字段时同样要求先显式允许明文。UI 顶部有提示条，设置页有勾选框。
- **只关闭本应用启动的进程**：关闭浏览器走 `close_browser_profile`（先 CDP `Browser.close` 让 Chromium 刷盘，再 `terminate`/`kill` 该 `Popen` 句柄）；禁止按进程名全局 kill。
- **浏览器可执行文件校验**（`_is_chromium_executable`）：名称必须在 Chromium 家族名单或 `chrome*/chromium*/msedge*/brave*/vivaldi*` 前缀内；文件必须是原生二进制（PE `MZ` / ELF / Mach-O；Linux 发行版的 shell wrapper 会解析其 exec 的二进制）；且 exe 同目录或版本子目录下必须存在 `resources.pak` + `icudtl.dat`（macOS 要求 `.app/Contents/Info.plist` + `Contents/Frameworks/*.framework`）。仅改名叫 `chrome-xxx` 的任意 exe 会被拒绝。
- **前端 100% 离线**：`static/` 不引用任何外部 CDN、字体、脚本；新增前端依赖必须本地化。
- **每次 commit 必须写详细**：标题之外必须有 body，写清楚「做了什么 / 为什么这样做 / 涉及哪些模块或文件 / 验证方式与结果 / 未验证项（如有） / 风险与回滚」。不要一句话 commit。

## 判据同源（改一处必须改另一处）

界面与后端目前各存一份的判据：

| 判据 | 后端 | 前端 |
|---|---|---|
| 分类默认启动页 | `CATEGORY_DEFAULT_URLS`（`backend.py`） | `onCategoryChange` 里的 `map` |
| 时区预设 | `TIMEZONE_PRESETS`（`backend.py`，经 `/api/status` 下发） | `timezonePresets` 初始值（仅兜底） |
| 随机环境参数 | `generate_random_environment`（`backend.py`） | `randomizeEnv`（Chrome 版本列表不同） |
| 主密码最短长度 | `MIN_MASTER_PASSWORD_LEN`（`vault_crypto.py`，当前 8） | `static/index.html` 保险库弹窗 placeholder「至少 8 位字符」 |
| 全局设置键 | `DEFAULT_SETTINGS`（`backend.py`） | `appSettings` 与设置页表单（`static/index.html`） |
| 便携包初始设置 | `CLEAN_SETTINGS`（`build_github_releases.py`） | — |

规则：新增或修改任何一项，上下两处一起改；确认框、提示文案描述的行为必须与实现一致（文案也是判据）。

## 配置、版本与打包清单

- **新增全局设置键**：① `backend.py` 的 `DEFAULT_SETTINGS`；② `build_github_releases.py` 的 `CLEAN_SETTINGS`；③ `static/index.html` 的 `appSettings` 和设置页输入框；④ README（用户可见时）。
- **新增顶层 `.py` 模块**：加进 `build_github_releases.py` 的 `CORE_FILES`，否则便携包缺文件。
- **改 `static/style.css`**：同步 `static/index.html` 的 `/static/style.css?v=` 版本号（`/static/*` 没有 no-cache 头，只靠查询串破缓存）。
- **升版**（语义化 `vX.Y.Z`）：`backend.py` 的 `APP_VERSION`（及模块 docstring / 首页 fallback 文案）、`cdp_helper.py` 的 docstring 与本地 HTTP User-Agent、`README.md` 徽章与正文版本描述、`static/index.html` 的 `?v=` 与 `brand-ver`、`static/test_env.html` 的标题/页头/画布文本/报告 `version`、`AGENTS.md` 里引用的 `APP_VERSION`。
- **新增 API**：返回 `{"success": bool, ...}`；前端调用处处理 `success:false` 并 `showToast(..., 'error')`，不要吞错。

## 关键实现事实

- **便携路径**：`profiles.json` 里 `user_data_dir` 存相对路径 `data/profiles/profile_<id>`；绝对路径失效时 `_normalize_profile_paths` 重置回相对路径。不要写死盘符或用户目录。
- **保险库与字段**：锁定状态下 `load_profiles()` 返回敏感字段为空并带 `_password_locked` / `_twofa_secret_locked` / `_proxy_server_locked` 标记；`TRANSIENT_PROFILE_KEYS` 必须包含所有计算字段和这些标记，否则会被写回 `profiles.json`。更新 `last_used` 等运行态字段用 `load_raw_profiles` + `save_raw_profiles`，不要走加解密路径。
- **环境指纹**：`build_environment_script` 的种子由 `profile_id` 确定性派生（同 id 同指纹）；克隆会分配新 id 并重新随机 `environment`。注入脚本是幂等的（重复注入无副作用），不往 `window` 写任何全局标志（`Reflect.ownKeys(window)` 需保持干净）。
- **CDP 覆盖**：UA/Client Hints 用 `Emulation.setUserAgentOverride`；时区用 `Emulation.setTimezoneOverride`（仅当 `timezone != "Auto"`）；语言用 `Emulation.setLocaleOverride`（`lang` 第一项把 `-` 换成 `_`）。`maintain_cdp_environment` 在浏览器进程存活期间对每个新 page/iframe 会话生效。
- **Worker 上下文覆盖**：页面级 `addScriptToEvaluateOnNewDocument` 不会在 Worker 里执行，`WorkerNavigator` 会泄漏真实 `hardwareConcurrency` / `deviceMemory` / `language` / `languages` / `platform`。`maintain_cdp_environment` 对每个 page session 发 `Target.setAutoAttach`（`waitForDebuggerOnStart: True`、`filter: [{"type": "worker", "exclude": False}]`），在 `prepare_worker` 里注入 `build_worker_environment_script`（只 patch WorkerNavigator + toString 伪装）后 `Runtime.runIfWaitingForDebugger`。
- **认证代理**：Chromium `--proxy-server` 不接受内联 `user:pass@`（会 `ERR_NO_SUPPORTED_PROXIES`）。`parse_proxy_auth()` 把凭据从 URL 拆出，`--proxy-server` 只传 host:port，凭据放 `env_cfg["proxy_auth"]`；`maintain_cdp_environment` 对 page session 发 `Fetch.enable(handleAuthRequests=True)`，在 `handle_event` 里处理 `Fetch.requestPaused`→`continueRequest` 与 `Fetch.authRequired`→`continueWithAuth`（必须带事件里的 `sessionId`）。
- **原子写盘**：`profiles.json` / `settings.json` 经 `_write_json_atomic`（同目录 mkstemp + fsync + `os.replace`）；`vault.meta.json` 用同目录 `.tmp` + fsync + `os.replace`。不要再改回 `open(..., "w")` 直接覆盖。
- **反检测注入（不要退回旧写法）**：注入脚本不再用 `Symbol.for('__mpbh_fn_guard_v2')` 挂在 `Function.prototype.toString` 上（`getOwnPropertySymbols` 可检出）；脚本本身幂等，重复注入无害。所有包装函数用 method shorthand（`getParameter() {}`）而非 `function()`，保证无自有 `prototype`、`toString` 返回 `[native code]`。`enumerateDevices` 返回对象用共享原型 + `WeakMap` 数据 + 原型 getter（`hasOwnProperty('deviceId') === false`）。CDP 侧**绝不发送 `Runtime.enable`**（经典自动化泄漏）；必须发 `Page.enable`，否则 `Page.addScriptToEvaluateOnNewDocument` 在导航时不生效；`Target.setAutoAttach` 用 `waitForDebuggerOnStart: True`，在 `prepare_target` 里先装覆盖再 `Runtime.runIfWaitingForDebugger`，随后补一次 `Runtime.evaluate` 覆盖已加载文档。启动参数带 `--disable-blink-features=AutomationControlled`。
- **Canvas 加噪**：`getImageData` 原地微扰返回值；`toDataURL` / `toBlob` / `OffscreenCanvas.convertToBlob` 在离屏克隆上加噪，不污染原画布；超过 2048×2048 不加噪。
- **启动参数**：内核优先级 配置级 `browser_executable` > 全局 `browser_executable` > 自动探测。`--proxy-server` 仅 `proxy_mode == "custom"` 且 `proxy_server` 非空时加。扩展目录来自配置级或全局 `extensions_dir`，每个目录需含 `manifest.json`（父目录会自动找一层子目录）。`extra_launch_args`（全局）与配置级 `extra_args`（每个 profile 独立，如 Clearcote 的 `--fingerprint=<seed> --fingerprint-tls-profile=chrome-151`）都只接受 `--` 开头的 token，带值的选项写 `--opt=value`。有临时 URL 覆盖时忽略 `extra_urls`。
- **UA/内核版本一致性**：`detect_browser_version(exe)` 用 `<exe> --version`（失败时读同目录 `<ver>.manifest`，Clearcote 的 `--version` 会卡住）取内核真实版本；启动时把 `env_cfg["ua"]` 的 `Chrome/<ver>` 重写为内核版本（内存态），`build_ua_override_params` 按 Chromium 源码 `GenerateBrandVersionList` 算法生成 UA-CH 品牌列表/GREASE，`platformVersion` 按 Windows build 映射。**TLS 层**：本项目不修改内核，标准 Chrome/Edge 的 TLS ClientHello 与其版本天然一致；要伪装成其它 Chrome 大版本需用自带 TLS persona 的内核（如 Clearcote `--fingerprint-tls-profile=chrome-<major>`）或 MITM 代理（impersonate-proxy），本仓不内置 CA。
- **批量导入**：列分隔符按 `----` → Tab → 逗号 → 冒号（非 `http` 开头）依次探测；第 1~4 列 = 用户名/密码/2FA/代理，第 4 列代理优先于代理池；代理池按行顺序循环分配；`skip_duplicates` 按用户名小写去重。
- **Cookies**：列表里的数量来自只读 SQLite（按 mtime 缓存，运行中加锁时回退旧缓存）；实时导出/注入走 CDP `Storage.getCookies` / `Storage.setCookies`，要求窗口在运行中，导出内容是明文。
- **关闭与平铺**：关闭先 CDP `Browser.close` 并轮询最多 15×0.15s，再 `terminate`/`kill`。平铺用 `Browser.getWindowForTarget` + `Browser.setWindowBounds`，默认列数按窗口数取 1/2/3/4。
- **本地回环绕过系统代理**：`app_runner.is_our_backend_alive` 与 `cdp_helper.http_get_json_local` 都用 `ProxyHandler({})`；新增本地 HTTP 调用同样处理，否则用户开系统代理时健康检查和 CDP 会失败。
- **启动器**：以 `app_id == "multiprofile-browser-hub"` 或存在 `total_profiles` 识别已有实例；后端日志 `data/logs/backend.log`（超过 2MB 启动时清空），启动器日志 `data/logs/launcher.log`。

## 踩过的坑

1. **`_xxx_locked` 标记和计算字段不加入 `TRANSIENT_PROFILE_KEYS` 会被持久化**：它们只在响应里存在，写盘前必须剥掉。
2. **锁定时用 `save_profiles` 会 500**：`save_profiles` 锁定时抛 `PermissionError`，路由层必须先判锁并返回 `_locked_error()`。
3. **运行态更新别走解密路径**：保险库锁定时 `load_profiles()` 拿到的是空字段，写回会抹掉密文；更新 `last_used` 用 `load_raw_profiles` / `save_raw_profiles`。
4. **本地 HTTP 请求走系统代理会失败**：`urllib` 默认读环境/系统代理，本地回环调用必须 `ProxyHandler({})`（见「关键实现事实」本地回环条目）。
5. **`/static/*` 没有 no-cache 头**：`/` 与 `/test-env` 带 `_NO_CACHE_HEADERS`，但 CSS/JS 走 `StaticFiles`，改 `style.css` 不升 `?v=` 用户拿到旧样式。
6. **`extra_launch_args` 的独立值 token 会被丢弃**：`shlex.split` 后只保留 `--` 开头的 token，写 `--mute-audio` 可以，`--foo bar` 的 `bar` 会丢。
7. **Windows 检出会把 `.sh` / `.command` 变成 CRLF**（`core.autocrlf=true`）：仓库里是 LF，但工作区是 CRLF，`build_github_releases.py` 读工作区文件时曾直接打进 zip（bash 报 `\r: command not found`）；现已在 `_add_file` 里对 `.sh` / `.command` 强制归一为 LF，重建后需确认 zip 内脚本无 CRLF。
8. **VBS 是 UTF-16LE**：编辑 `start_silent.vbs` / `create_desktop_shortcut.vbs` 不要转成 UTF-8。
9. **前后端判据两份**：见「判据同源」表；改完 grep 两侧函数/常量名确认同步。
10. **升版漏改前端 `?v=` 会让用户拿到旧样式，漏改 README 徽章会显示旧版本**：按「配置、版本与打包清单」逐处改。
11. **`Function.prototype.toString` 上挂 Symbol 守卫会被 `Object.getOwnPropertySymbols` 直接检出**（`Symbol.keyFor` 还能拿到名字）：改用幂等注入（脚本重复执行无副作用），不往任何内建函数上留自有 Symbol。
12. **普通 `function` 包装有自有 `prototype`，原生方法没有**：用 method shorthand 包装（`({ getParameter() { ... } }).getParameter`），`hasOwnProperty('prototype')` 为 false，`toString` 返回 `[native code]`；getter 用 `Object.getOwnPropertyDescriptor({ get [prop]() {...} }, prop).get`。
13. **`Page.enable` 与 `Runtime.enable` 要分开看**：`Runtime.enable` 是 Cloudflare/DataDome 用的 CDP 泄漏，绝不能发；但 `Page.addScriptToEvaluateOnNewDocument` 依赖 `Page.enable`，不发的话脚本在导航时根本不执行（实测过）。新 target 用 `waitForDebuggerOnStart: True` 暂停，装完覆盖再放行，保证页面脚本执行前已打补丁。
14. **Clearcote 等自编译内核的 `--version` 会卡住（启动完整浏览器而非打印版本）**：`detect_browser_version` 超时后回退读同目录 `<ver>.manifest`（如 `151.0.7922.108.manifest`）。标准 Chrome/Edge 的 `--version` 正常。
15. **通配 CORS + 无鉴权 = 任意网页可读本地 API（含明文密码/2FA/Cookie）**：已用 `local_api_guard` 修掉（回环 Host/Origin + `X-MPBH-Token`）。不要为了"调试方便"把 `allow_origins=["*"]` 或免 token 的 `/api/*` 加回来。
16. **UA 版本与内核版本不一致本身就是检测信号**：`detect_browser_version` 取真实内核版本，启动时重写 UA、UA-CH 按 Chromium `GenerateBrandVersionList` 算法生成；新增环境/克隆/批量随机默认用内核版本。
17. **仅按文件名前缀判断可执行文件不够**：改名叫 `chrome-fake.exe` 的任意二进制曾能过旧校验；现在同时校验二进制魔数（PE/ELF/Mach-O）与 Chromium 安装标志文件（`resources.pak` + `icudtl.dat`）。
18. **FastAPI 默认开启的 `/docs`、`/redoc`、`/openapi.json` 不经过 `local_api_guard` 的 token 校验**：已在 `FastAPI(...)` 里全部关闭；以后新增任何“框架自带端点”都要确认它在中间件覆盖范围内。
19. **保险库可选 = 默认明文**：未启用保险库时保存 `password`/`twofa_secret`/`proxy_server` 会明文写入 `profiles.json`。现在默认禁止，需显式勾选 `allow_plaintext_secrets` 才放行；关闭保险库加密时若仍有敏感字段也会被拦。
20. **Worker 里的 `navigator` 是 `WorkerNavigator`，页面注入脚本管不到**：实测主线程 `hardwareConcurrency` 已是 4，Worker 里仍读到宿主机 32 / `zh-CN`。必须对 worker target 单独 `Target.setAutoAttach(filter worker)` 并在放行前 patch `WorkerNavigator.prototype`。另外 worker 的 `Target.attachToTarget` 走 browser 级会话会挂起，必须从 page session 用 `Target.setAutoAttach` + `TargetFilter` 拿 worker sessionId。
21. **`Fetch.requestPaused` / `Fetch.authRequired` 的回调必须带事件的 `sessionId`**：`Fetch.enable` 是在 page session 上开的，`client.call("Fetch.continueRequest", ..., session_id=ev_sid)` 漏了 sessionId 会挂起导航（实测 timeout）；带上后认证代理返回 `PROXY_OK`。

## 验证

本仓库目前**没有自动化测试**（无 `tests/`、无 pytest、无 CI 工作流），不要声称跑过测试。每次改动至少完成：

1. `python -m py_compile app_runner.py backend.py cdp_helper.py vault_crypto.py build_github_releases.py`（语法与编译）。
2. 改 `static/index.html` / `static/test_env.html` 内联脚本后，用 Python 抽出最后一个 `<script>` 块写到临时文件，跑 `node --check <临时文件>`。
3. 改后端/前端交互时启动冒烟：`pip install -r requirements.txt` 后 `python backend.py`（或 `PORT=9720 python backend.py`），`curl http://127.0.0.1:9720/api/health`，并在浏览器打开 `http://127.0.0.1:9720/` 走一遍受影响页面；改 CDP 注入时用配置窗口打开 `/test-env` 看检测结果。
4. 改打包脚本时实际运行 `python build_github_releases.py` 并检查 `../releases/` 产物（需要 `../runtime` 才带 Windows 运行时，缺失时只打其余文件；zip 内 `.sh` / `.command` 必须为 LF，`_add_file` 已强制归一）。

完成判据：上述命令有实际输出且通过；没跑过的项明确写「未验证」，不要写「应该没问题」。

## Git / GitHub 协作

- 只向 `origin`（`HeWenbin-bobo/MultiProfile-Browser-Hub`）推送；本仓没有上游 remote。
- 未经明确确认不执行 `git commit/tag/push`；提交前看 `git status` 与 `git diff --cached`，确认没有 `data/`、`runtime*/`、`releases/`、`.omc/`、`.remember/`、日志或导出文件。
- 提交信息沿用现有风格：`<版本或类型>: <英文简述>`，例如 `v2.1.0: proxy pool 1-to-1 import, ...`、`docs: update screenshots`；标题下写清改了什么、为什么、验证方式与未验证项。
- 文档与代码不一致时以代码为准并同步修正文档；用户可见能力、启动/部署变化同步 `README.md`（README 只保留定位、快速开始、主要入口与能力边界）。README 里的仓库地址必须是本仓 `HeWenbin-bobo/MultiProfile-Browser-Hub`，Releases 链接用完整 URL。
- PR 正文用人和人说话的方式写清问题、原因、改法。
- **发 Release**：版本号与 `APP_VERSION` / README 徽章一致（如 `v2.2.0`）；先 `git tag -a vX.Y.Z -m "..."` 再 `git push origin vX.Y.Z`；运行 `python build_github_releases.py` 生成 `../releases/` 三个 zip（需在仓外目录，不入库），用 GitHub API（`POST /repos/{owner}/{repo}/releases`，token 从 `git credential fill` 取，勿打印）创建 release 并上传 assets；注意 Windows zip 需要相邻的 `../runtime` 便携 Python 才含运行时，缺失时 zip 仅 ~0.15MB 属正常。
- **Release 命名规则（参考上游 `mapleleafpzw/MultiProfile-Browser-Hub` 的 Releases）**：tag 用 `vX.Y.Z`；release `name` 用 `vX.Y.Z - <英文标题式要点列表>`，要点用 Title Case、逗号分隔、最后一项前用 ` & `（例如 `v2.1.0 - Proxy Pool 1-to-1 Import, Window Grid Tiling, Extensions, Live CDP Cookie I/O & Vault Password Change`）；补丁版以 `Fix ...` 开头（如 `v2.0.1 - Fix Large Profile List Scrolling & Stale UI Cache`）。正文结构：`## 🚀 MultiProfile Browser Hub vX.Y.Z` + 一句摘要 + `### ✨ What's New`（或 `### Bug Fixes`）要点 + `### 📦 Portable Downloads`（三个 zip 各一行）+ 末尾 **`### 📜 Release History / 版本历史`**（列出当前及之前每个版本一行：版本号 + 一句话做了什么；历史来自 `git log` 与已有 GitHub Releases，不能省）。
- **发 Release 必须有 history**：每个 release 正文都要带「版本历史」段，写清楚每一次 release 做了什么（版本号、日期、核心变更）；新版本发布时把上一版补进历史段，保证读者只看最新 release 也能看到完整演进。

## 用户偏好

- 中文交流；代码注释、文档、PR 用简体中文或与现有文件一致的语言。
- 对「界面显示与实际执行不一致」零容忍：判据改动必须前后端同步（见「判据同源」）。
- 对「静默失败 / 假绿 / 默认放行」零容忍：失败要显式暴露给用户，成功按产物判断。
- 改任何一环前先追完整条调用链（前端 → 路由 → 存储/浏览器进程）。
- 并发与长任务要谨慎：`running_processes` 与 `profiles_lock` 是共享状态，新逻辑要考虑竞态与窗口/进程清理。

## 现状与已知边界

- 无自动化测试、无 CI；验证靠「验证」一节的编译、语法检查和手工冒烟。
- 本地 API 已有 Host/Origin 校验与 `X-MPBH-Token` / `Bearer` 鉴权（见「硬约束」），仅放行同源回环 UI；`/api/health` 与静态资源保持开放；`/docs`、`/redoc`、`/openapi.json` 已关闭。
- 明文敏感字段默认禁止，需在设置页显式勾选 `allow_plaintext_secrets` 才允许在保险库未启用时保存。
- `profiles.json` / `settings.json` / `vault.meta.json` 已改为原子写（tmp + fsync + os.replace）；没有自动多版本备份（仅有 `.tmp` 失败清理）。
- `running_processes` 只在内存：后端重启后不追踪之前启动的浏览器窗口。
- 外部内核：可把 `browser_executable` 指向自带 C++ 指纹/TLS persona 的 Chromium（如 Clearcote 开源构建，`--fingerprint-tls-profile=chrome-<major>` 通过每配置 `extra_args` 传入；实测其 `--version` 会挂起，已由 manifest 回退兼容）。本项目自身不编译内核、不内置 TLS MITM 代理。
