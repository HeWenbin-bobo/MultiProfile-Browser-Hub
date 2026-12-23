# AGENTS.md — MultiProfile Browser Hub 的 AI 协作规则

本项目是 **MultiProfile Browser Hub**：跨平台（Windows / macOS / Linux）的多配置 Chromium 隔离工作台。Python FastAPI 后端 + 纯 Python CDP（Chrome DevTools Protocol）助手 + 本地保险库加密 + 零构建 Vue 3 单页前端。`CLAUDE.md` 只做 `@AGENTS.md` 导入，本文件是唯一真源。

## 开工前先读

1. 定位改动点：后端路由在 `backend.py`，浏览器与指纹逻辑在 `cdp_helper.py`，加密在 `vault_crypto.py`，启动器在 `app_runner.py`，界面在 `static/index.html`（内联 Vue 3 脚本）与 `static/test_env.html`。
2. 追完整链路再改：一个功能通常横跨 `static/index.html`（表单/展示）→ `backend.py`（校验/持久化/启动参数）→ `cdp_helper.py`（CDP 注入/覆盖）→ `data/`（落盘）。完成判据：能说清每一跳的输入、输出和失败路径。
3. 改完跑「验证」一节，并对照「踩过的坑」核一遍相关条目。

## 项目结构速查

| 路径 | 职责 | 注意 |
|---|---|---|
| `backend.py` | FastAPI 应用与全部 `/api/*` 路由；`APP_VERSION = "2.5.0"` | 单文件 ~2600 行，新增路由按现有分组放 |
| `cdp_helper.py` | 纯标准库 RFC-6455 WebSocket 客户端、CDP 环境注入脚本、窗口平铺、Cookies 读写、代理测试 | 无第三方依赖 |
| `vault_crypto.py` | `LocalVault`：PBKDF2-HMAC-SHA256(200k) + HMAC-CTR + HMAC-SHA256 认证加密 | 只加密 `password` / `twofa_secret` / `proxy_server` |
| `app_runner.py` | 桌面启动器：选 Python/端口、起后端、开 Chrome `--app` 窗口、写日志 | 默认端口 9720，占用则 9720~9769 顺延；已有本应用实例则复用 |
| `static/index.html` | 主界面（Vue 3，内联脚本，无构建步骤） | 离线，零 CDN；`vue.global.prod.js` 本地文件 |
| `static/test_env.html` | `/test-env` 离线环境自检页 | 纯静态，不依赖后端 API |
| `static/style.css` | 暗/亮双主题（`:root` + `html.light`） | 改后必须同步 `index.html` 的 `?v=` |
| `build_github_releases.py` | 生成 `../releases/` 下三平台便携 zip | `CORE_FILES` 必须列出所有顶层 `.py` |
| `data/` | 运行态：`profiles.json`、`settings.json`、`vault.meta.json`、`running.json`（已启动窗口的 pid/port 注册表）、`profiles/profile_<id>/`、`logs/`、`app_ui_profile/` | 已被 `.gitignore` 忽略，绝不入库；测试/冒烟后清理生成物（`__pycache__/`、空的 `data/`） |
| `docs/screenshots/` | README 引用的界面截图 | 截图更新后同步 README |
| `docs/research/` | 专项研究报告（如 `cloudflare-antidetection-2026-12.md`） | 只记录结论与来源，不含凭据；改动产品代码前先读相关报告 |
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
- **每次 commit 必须写详细**：标题之外必须有 body，写清楚「做了什么 / 为什么这样做 / 涉及哪些模块或文件 / 验证方式与结果 / 未验证项（如有） / 风险与回滚」。不要一句话 commit，不要只写标题。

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
- **CDP 覆盖**：UA/Client Hints 用 `Emulation.setUserAgentOverride`；时区用 `Emulation.setTimezoneOverride`（仅当 `timezone != "Auto"`）；语言用 `Emulation.setLocaleOverride`（`lang` 第一项把 `-` 换成 `_`）。`maintain_cdp_environment` 在浏览器进程存活期间对每个新 page/iframe 会话生效。**注意**：标准 Chrome/Edge 会完整采纳 `userAgentMetadata`（品牌列表/平台/平台版本）；Clearcote 开源构建只采纳 `userAgent` 字符串，忽略 `userAgentMetadata`（UA-CH 保持原生 `Chromium` + GREASE，无 `Google Chrome` 品牌）——绑定 Clearcote 时不要假设 `chromium_brand_list` 的品牌列表会出现在页面里，见踩坑 22。
- **Worker 上下文覆盖**：页面级 `addScriptToEvaluateOnNewDocument` 不会在 Worker 里执行，`WorkerNavigator` 会泄漏真实 `hardwareConcurrency` / `deviceMemory` / `language` / `languages` / `platform`。`maintain_cdp_environment` 对每个 page session 发 `Target.setAutoAttach`（`waitForDebuggerOnStart: True`、`filter: [{"type": "worker", "exclude": False}]`），在 `prepare_worker` 里注入 `build_worker_environment_script`（只 patch WorkerNavigator + toString 伪装）后 `Runtime.runIfWaitingForDebugger`。
- **认证代理**：Chromium `--proxy-server` 不接受内联 `user:pass@`（会 `ERR_NO_SUPPORTED_PROXIES`）。`parse_proxy_auth()` 把凭据从 URL 拆出，`--proxy-server` 只传 host:port，凭据放 `env_cfg["proxy_auth"]`；`maintain_cdp_environment` 对 page session 发 `Fetch.enable(handleAuthRequests=True)`，在 `handle_event` 里处理 `Fetch.requestPaused`→`continueRequest` 与 `Fetch.authRequired`→`continueWithAuth`（必须带事件里的 `sessionId`）。
- **原子写盘**：`profiles.json` / `settings.json` 经 `_write_json_atomic`（同目录 mkstemp + fsync + `os.replace`）；`vault.meta.json` 用同目录 `.tmp` + fsync + `os.replace`。不要再改回 `open(..., "w")` 直接覆盖。
- **反检测注入（不要退回旧写法）**：注入脚本不再用 `Symbol.for('__mpbh_fn_guard_v2')` 挂在 `Function.prototype.toString` 上（`getOwnPropertySymbols` 可检出）；脚本本身幂等，重复注入无害。所有包装函数用 method shorthand（`getParameter() {}`）而非 `function()`，保证无自有 `prototype`、`toString` 返回 `[native code]`。`enumerateDevices` 返回对象用共享原型 + `WeakMap` 数据 + 原型 getter（`hasOwnProperty('deviceId') === false`）。**v2.4 追加**：`defGetter` 必须先调原生 getter 再返回伪装值（错误 `this` 仍抛 `TypeError: Illegal invocation`）；`matchMedia` 用 method shorthand 且返回真实 `MediaQueryList` 的 `Proxy`（不要退回普通对象字面量）；`getParameter` 先调原生做品牌检查；`WEBGL_debug_renderer_info` 扩展按 context `WeakMap` 缓存（同 context 同对象、常量在原型）；`getVoices()` 用 `SpeechSynthesisVoice.prototype` 原型 getter + `WeakMap` 数据、每次新数组但语音对象同一身份。**v2.4 第二轮追加**：`navigator.languages` 复用同一冻结数组（`langsArr`）；WebGL2 GLSL 字符串是 `... (OpenGL ES GLSL ES 3.0 Chromium)`；`enumerateDevices()` 实例用原生 `MediaDeviceInfo.prototype` / `InputDeviceInfo.prototype`（getter/`toJSON`/`getCapabilities` 装到原型上，实例无自有属性）；`getBattery()` 返回 `BatteryManager.prototype` 实例（同实例、无自有属性）；promise 方法（`enumerateDevices`/`getBattery`/`requestAdapter`）用 `brandChecked(orig, thisArg, args, produce)` 先调原生再替换结果；`_augment_extra_args` 在 `extra_args` 含 `--fingerprint*` 时自动追加/合并 `--disable-spoofing=canvas`（fingerprint-chromium v150 的 Canvas 伪装在本机会卡住 toDataURL/getImageData，单跑内核也复现，与 CDP 注入无关）。**第三轮追加（`inject_js_fingerprint` 开关）**：profile 字段 `inject_js_fingerprint`（默认 `true`）经 `env_cfg["inject_js_fingerprint"]` 传入 `maintain_cdp_environment`；为 `False` 时只做协议级覆盖（`Emulation.setUserAgentOverride`/`setTimezoneOverride`/`setLocaleOverride`、认证代理 `Fetch.enable`、`Page.enable`），不注入页面/Worker 脚本、不对 page session 发 `Target.setAutoAttach`；`_augment_extra_args` 不受此开关影响（始终追加）。编辑页「注入 JS 指纹脚本」复选框；`/test-env` 已加品牌检查（错误 `this` 抛 `TypeError`，promise 方法按 reject 处理）、身份/形状检查与 GPU/`document.fonts` INFO 边界项。**第四轮追加（行为层/地理提示/bot-detector 触发）**：`human_mouse_path`/`human_mouse_move`/`human_click`/`human_type`/`human_scroll`/`human_action_via_cdp` + `POST /api/profiles/{id}/input`（profile 字段 `humanize_input` 默认 false，仅显式 API 调用，应用不自动派发输入）；`fetch_exit_geo`/`check_locale_geo_consistency` + `POST /api/geo/check`、`POST /api/profiles/{id}/geo-check`、启动后台线程写 `_GEO_HINT_CACHE`（10 分钟 TTL）、`/api/profiles` 瞬态字段 `geo_hint`（在 `TRANSIENT_PROFILE_KEYS` 内，不落盘）、全局设置 `geo_consistency_hint` 默认 true（只提示不自动改）；`trigger_bot_detector_checks` + `POST /api/profiles/{id}/bot-detector` 仅主动触发 `dummyFn` 与 `sourceUrlLeak`（`mainWorldExecution` 从 CDP 主世界调用会本身触发假红、`exposeFunctionLeak` 需 exposeFunction，均不触发）。CDP 侧**绝不发送 `Runtime.enable`**（经典自动化泄漏）；必须发 `Page.enable`，否则 `Page.addScriptToEvaluateOnNewDocument` 在导航时不生效；`Target.setAutoAttach` 用 `waitForDebuggerOnStart: True`，在 `prepare_target` 里先装覆盖再 `Runtime.runIfWaitingForDebugger`，随后补一次 `Runtime.evaluate` 覆盖已加载文档。启动参数带 `--disable-blink-features=AutomationControlled`。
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
22. **Clearcote（`clearcotelabs/clearcote-browser` v0.1.0-pre.25 / Chromium 151.0.7922.108）实测行为**：
    - 原生 `--fingerprint=<seed>` 生效：`hardwareConcurrency` 固定 4、`screen` 1920x1080、`dpr` 1，Canvas 加种子噪声（同 seed 可复现、异 seed 不同）；`--fingerprint-platform=windows|macos|linux` 切换 UA/platform/UA-CH 平台；`--fingerprint-tls-profile=chrome-151|chrome-120` 切换 TLS ClientHello persona。
    - `--fingerprint-timezone` / `--fingerprint-locale` **不生效**（实测仍为宿主 Asia/Shanghai、zh-CN）；时区/语言分别靠本项目 `Emulation.setTimezoneOverride` / `setLocaleOverride` + `--lang` 生效。
    - **不采纳 CDP `Emulation.setUserAgentOverride` 的 `userAgentMetadata`**：发自定义 `FooBrand`/`BarBrand` override 后 `navigator.userAgent` 变了，但 `navigator.userAgentData.brands` 仍为原生 `[Chromium 151, Not=A?Brand 99]`，`platform`/`platformVersion` 也是原生（Windows 19.0.0、macOS 15.5.0）。因此本项目 `chromium_brand_list` 生成的 `Google Chrome` 品牌在 Clearcote 上不显示；这是 Clearcote 原生 Chromium 身份，与官方 Chrome 的 UA-CH 有差异。
    - 原生 UA 是 `Chrome/151.0.0.0`（`.0.0.0` 简化版），本项目的 `detect_browser_version` 从 manifest 读 `151.0.7922.108` 并重写 `--user-agent`，所以页面 UA 显示完整内核版本。
    - 经后端 `browser_executable` + 预设 `extra_args="--fingerprint=mpbh-<id> --fingerprint-platform=<os> --fingerprint-tls-profile=chrome-151"` 启动成功；`/test-env` 页实测 UA 151.0.7922.108、en-US、Asia/Tokyo、8 核/8GB、1920x1080、`webdriver=false`，Worker 内同样被覆盖。

## 验证

本仓库有自动化测试与 CI：`tests/` 共 41 个用例（`test_cdp_helpers.py` 24 个纯函数/JS 语法/脚本标记/拟人化输入/地理一致性用例 + `test_backend_security.py` 17 个隔离后端冒烟用例），`.github/workflows/test.yml` 在 push main / PR 时跑 `py_compile` + `node --check` + `unittest`。每次改动至少完成：

1. `PYTHONIOENCODING=utf-8 python -m unittest discover -s tests`（41 用例应全绿；`test_backend_security.py` 会起隔离 uvicorn 子进程，不碰仓库 `data/`）。
2. `python -m py_compile app_runner.py backend.py cdp_helper.py vault_crypto.py build_github_releases.py`（语法与编译）。
3. 改 `static/index.html` / `static/test_env.html` 内联脚本后，用 Python 抽出最后一个 `<script>` 块写到临时文件，跑 `node --check <临时文件>`。
4. 改后端/前端交互时启动冒烟：`pip install -r requirements.txt` 后 `python backend.py`（或 `PORT=9720 python backend.py`），`curl http://127.0.0.1:9720/api/health`，并在浏览器打开 `http://127.0.0.1:9720/` 走一遍受影响页面；改 CDP 注入时用配置窗口打开 `/test-env` 看检测结果。
5. 改打包脚本时实际运行 `python build_github_releases.py` 并检查 `../releases/` 产物（需要 `../runtime` 才带 Windows 运行时，缺失时只打其余文件；zip 内 `.sh` / `.command` 必须为 LF，`_add_file` 已强制归一）。

完成判据：上述命令有实际输出且通过；没跑过的项明确写「未验证」，不要写「应该没问题」。

## Git / GitHub 协作

- 只向 `origin`（`HeWenbin-bobo/MultiProfile-Browser-Hub`）推送；本仓没有上游 remote。
- 未经明确确认不执行 `git commit/tag/push`；提交前看 `git status` 与 `git diff --cached`，确认没有 `data/`、`runtime*/`、`releases/`、`.omc/`、`.remember/`、日志或导出文件。
- 提交信息沿用现有风格：`<版本或类型>: <英文简述>`，例如 `v2.1.0: proxy pool 1-to-1 import, ...`、`docs: update screenshots`；标题下写清改了什么、为什么、验证方式与未验证项。
- 文档与代码不一致时以代码为准并同步修正文档；用户可见能力、启动/部署变化同步 `README.md`（README 只保留定位、快速开始、主要入口与能力边界）。README 里的仓库地址必须是本仓 `HeWenbin-bobo/MultiProfile-Browser-Hub`，Releases 链接用完整 URL。
- PR 正文用人和人说话的方式写清问题、原因、改法。
- **发 Release**：版本号与 `APP_VERSION` / README 徽章一致（如 `v2.5.0`）；先 `git tag -a vX.Y.Z -m "..."` 再 `git push origin vX.Y.Z`；运行 `python build_github_releases.py` 生成 `../releases/` 三个 zip（需在仓外目录，不入库），用 GitHub API（`POST /repos/{owner}/{repo}/releases`，token 从 `git credential fill` 取，勿打印）创建 release 并上传 assets；注意 Windows zip 需要相邻的 `../runtime` 便携 Python 才含运行时，缺失时 zip 仅 ~0.15MB 属正常。
- **Release 命名规则（参考上游 `mapleleafpzw/MultiProfile-Browser-Hub` 的 Releases）**：tag 用 `vX.Y.Z`；release `name` 用 `vX.Y.Z - <英文标题式要点列表>`，要点用 Title Case、逗号分隔、最后一项前用 ` & `（例如 `v2.1.0 - Proxy Pool 1-to-1 Import, Window Grid Tiling, Extensions, Live CDP Cookie I/O & Vault Password Change`）；补丁版以 `Fix ...` 开头（如 `v2.0.1 - Fix Large Profile List Scrolling & Stale UI Cache`）。正文结构：`## 🚀 MultiProfile Browser Hub vX.Y.Z` + 一句摘要 + `### ✨ What's New`（或 `### Bug Fixes`）要点 + `### 📦 Portable Downloads`（三个 zip 各一行）+ 末尾 **`### 📜 Release History / 版本历史`**（列出当前及之前每个版本一行：版本号 + 一句话做了什么；历史来自 `git log` 与已有 GitHub Releases，不能省）。
- **发 Release 必须有 history**：每个 release 正文都要带「版本历史」段，写清楚每一次 release 做了什么（版本号、日期、核心变更）；新版本发布时把上一版补进历史段，保证读者只看最新 release 也能看到完整演进。
- **版本历史格式**：用 `### 📜 Release History / 版本历史` 表格或列表，每行 `vX.Y.Z (YYYY-MM-DD) — 一句话核心变更`；最新版在最上，历史从 GitHub Releases 与 `git log` 取；当前已知历史：`v2.5.0 (2026-12-24)` 内核模式开关（`inject_js_fingerprint`）/原生形状二轮加固（languages/GLSL/devices/battery/promise 品牌检查）/fingerprint-chromium 实测与 Canvas 冲突处理/`/test-env` 探针补齐/拟人化输入（`humanize_input` + `/api/profiles/{id}/input`）/出口 IP 地理一致性提示（`geo_hint` + `geo_consistency_hint`）/bot-detector 占位触发/报告 §8–§12 + 41 用例、`v2.4.0 (2026-12-22)` 反检测注入加固（原生品牌检查 getter/`MediaQueryList` Proxy/WebGL 扩展缓存/voices 身份/真实 ANGLE 值/`--headless` 拦截/fingerprint-chromium 预设）+ Cloudflare 研究报告 + 24 用例、`v2.3.0 (2026-12-22)` 认证代理/Worker 隔离/原子写/损坏 JSON 备份/指纹面补齐/测试 CI/运行态恢复/批量生成/加密备份/扩展扫描/代理健康/内核预设、`v2.2.0 (2026-12-21)` API 加固/反检测注入/UA 版本一致/extra_args、`v2.1.0 (2026-12-11)` 代理池/平铺/扩展/Cookies、`v2.0.1` 滚动与缓存修复、`v2.0.0` 保险库/CDP 时区/Canvas、`v1.0.0` 首发。

## 用户偏好

- 中文交流；代码注释、文档、PR 用简体中文或与现有文件一致的语言。
- 对「界面显示与实际执行不一致」零容忍：判据改动必须前后端同步（见「判据同源」）。
- 对「静默失败 / 假绿 / 默认放行」零容忍：失败要显式暴露给用户，成功按产物判断。
- 改任何一环前先追完整条调用链（前端 → 路由 → 存储/浏览器进程）。
- 并发与长任务要谨慎：`running_processes` 与 `profiles_lock` 是共享状态，新逻辑要考虑竞态与窗口/进程清理。

## 升级方向（v2.3.0 已交付；v2.4.0 已交付；v2.5.0 已交付；v2.5+ 继续探索）

基于 2026-12-22 对代码的差距核查与开源同类项目调研（Donut Browser / Clearcote / fingerprint-chromium / Moltskin / Camoufox / ovobrowser FINGERPRINT.md），按优先级排列。**本表所有项已实现并随 v2.3.0 发布**；每条保留现状证据、改法与验收判据，供后续回归或二次迭代参考。Cloudflare 专项研究（2026-12-22）见 `docs/research/cloudflare-antidetection-2026-12.md`，其 §5 第 1–3 项（JS 注入可检测痕迹、WebGL 值一致性、fingerprint-chromium 预设扩展）已随 v2.4.0 发布，记录见报告 §7；第二轮研究（`research/cloudflare-antidetection-r2`，报告 §8）继续修复 `languages` 身份、GLSL 字符串、`MediaDeviceInfo`/`InputDeviceInfo`/`BatteryManager` 原型形状、promise 方法错误 `this` 品牌检查，并实测 fingerprint-chromium v150 二进制（发现 `--fingerprint` Canvas 伪装在本机会卡住，后端启动时自动追加/合并 `--disable-spoofing=canvas`）；第三轮（`feat/antidetect-v24x`，报告 §9）新增 `inject_js_fingerprint` 二选一开关与 `/test-env` 探针补齐；第四轮（报告 §10）补齐行为层最小封装（`humanize_input` + `POST /api/profiles/{id}/input`，默认关）、出口 IP 地理一致性提示（`geo_hint` 瞬态 + `geo_consistency_hint` 设置，只提示不自动改）、bot-detector 占位检测主动触发（`POST /api/profiles/{id}/bot-detector`，仅 `dummyFn`/`sourceUrlLeak`）；第五轮（报告 §11）实测拟人化轨迹对公开 Turnstile 演示页的通过率：官方测试 key（3x…FF interactive）下 `humanize=true` 5/5 + 3/3、`humanize=false` 5/5 + 3/3、no-click 0/1、always-block 恒拒绝，**humanize 与 raw 通过率无差异**（测试 key 只校验是否点击+环境，不评分轨迹）；另发现后台/RDP 会话下页面 `visibilityState=hidden` 时 Turnstile 不出 token 且 mouseMoved 每次 5s（stock Chrome 同样如此，与项目无关），加 `--disable-backgrounding-occluded-windows --disable-renderer-backgrounding --disable-features=CalculateNativeWinOcclusion` 可让页面 visible 并恢复；真实站点 Turnstile 通过率无法用公开页测得（需自有 sitekey + 后端校验），未对第三方站点做自动化绕过；第六轮（报告 §12）核查「真实 sitekey + 后端校验」可行性：本机无 Cloudflare 账号/凭据，无法创建真实 sitekey，公开页/官方 demo 全是测试 key（官方 `demo.turnstile.workers.dev` 源码用 `1x…AA` + 测试 secret，且本机 DNS 被污染无法直连），实测测试 secret 对 `not-a-token` 也返回 `success:true`（不校验 token 内容）；已在报告 §12.3 写明在自有站点上做真实 A/B 的步骤与指标，待用户提供自有站点后执行；**以上 §8–§12 全部随 v2.5.0 发布**；§5 第 4 项（住宅 IP 与行为节奏）现已有可选薄封装与提示，仍不自动执行。

### 总览

| 优先级 | 项 | 状态 | 改动面 | 验收判据 |
|---|---|---|---|---|
| P0 | 认证代理（内联 `user:pass@` 导致 `ERR_NO_SUPPORTED_PROXIES`） | ✅ 本分支已做 | backend.py + cdp_helper.py | 认证代理返回 `PROXY_OK` |
| P0 | Worker 上下文 `WorkerNavigator` 泄漏宿主机参数 | ✅ 本分支已做 | cdp_helper.py | Worker 内读到伪装的 cores/lang/platform |
| P0 | 原子写盘（profiles/settings/vault） | ✅ 本分支已做 | backend.py + vault_crypto.py | 写后无 `.tmp` 残留、JSON 合法 |
| P0 | 损坏 `profiles.json` 被静默当空列表，下一次保存覆盖原数据 | ✅ 已做 | backend.py `load_raw_profiles` / `save_profiles` | 解析失败时备份 `.corrupt-<ts>` + 拒绝写 + API 返回错误 |
| P0 | `.gitattributes` 缺失，Windows 检出 `.sh`/`.command` 为 CRLF 制造 diff 噪音 | ✅ 已做（仅新增 .gitattributes，未 renormalize） | 新增 `.gitattributes` | `git ls-files --eol` 显示脚本 `i/lf` |
| P1 | screen / DPR / `matchMedia` 覆盖不完整 | ✅ 已做 | cdp_helper.py | `devicePixelRatio`、`screen.orientation`、`matchMedia('(device-width)')` 与 `screen` 一致 |
| P1 | WebGL `getSupportedExtensions()` / `WEBGL_debug_renderer_info` 未伪装 | ✅ 已做 | cdp_helper.py | 扩展列表与 renderer 字符串一致（不出现宿主独有扩展） |
| P1 | AudioContext `sampleRate`/`baseLatency`/`outputLatency` 为宿主值 | ✅ 已做 | cdp_helper.py | 三个标量与 `AudioBuffer` 长度一致 |
| P1 | `speechSynthesis.getVoices()` / `navigator.gpu` / `document.fonts` 未覆盖 | ✅ voices/GPU 已做；document.fonts 仍未覆盖（需内核级） | cdp_helper.py 或 README | 页面读取不暴露宿主语音/GPU/字体 |
| P1 | Worker `Intl` 时区/locale | ✅ 已实测跟随 CDP override | — | Worker 内 `Intl.DateTimeFormat().resolvedOptions()` = Asia/Tokyo / en-US |
| P2 | 无自动化测试 / 无 CI | ✅ 已做（tests/ 41 用例 + .github/workflows/test.yml） | 新增 `tests/` + `.github/workflows/test.yml` | CI 跑 py_compile + node --check + unittest 全绿 |
| P2 | 后端重启后不追踪已启动窗口 | ✅ 已做（data/running.json + PID/CDP 双校验恢复） | backend.py `running_processes` | 重启后 `/api/profiles` 能识别或清理旧窗口 |
| P2 | `app_runner.py` 与 `backend.py` 各有一份 settings 默认值 | ✅ 已做（导入 backend.DEFAULT_SETTINGS） | app_runner.py | 统一导入 `DEFAULT_SETTINGS`，不漂移 |
| P2 | `/api/profiles` 每 3 秒轮询扫 SQLite Cookies 摘要 | ✅ 已做（15s TTL `_SUMMARY_CACHE`） | backend.py | profile 多时延迟可接受（或加 TTL / 独立接口） |
| P2 | Windows zip 未内置 Python 运行时（本机无 `../runtime`） | ✅ README 已说明两种包形态（有 runtime/ 可直接用，无则需系统 Python 3.10+） | README.md | README 与实际产物一致 |
| P3 | 批量生成互不重复的 profile 模板 | ✅ 已做（POST /api/profiles/batch-generate + 备份页「批量生成」卡片） | backend.py + index.html | 生成 N 个后 `screen+lang+timezone+ua` 无重复 |
| P3 | 加密备份导出（复用 vault_crypto） | ✅ 已做（export-encrypted / import-encrypted + 备份页「加密备份」卡片） | backend.py + vault_crypto.py + index.html | 导出包无法用错误密码解开 |
| P3 | 代理健康检查（定时测出口 IP/延迟，不自动换线） | ✅ 已做（GET /api/proxies/health + 设置页「检测全部代理」按钮） | backend.py + index.html | 失败标记显示在面板 |
| P3 | 扩展目录管理 UI（列 manifest name/version/permissions） | ✅ 已做（后端 GET /api/extensions/scan + 设置页「扫描扩展」卡片） | backend.py + index.html | 页面显示扩展列表 |
| P3 | 外部内核预设（Clearcote / fingerprint-chromium 参数提示） | ✅ 已做（编辑页「填入 Clearcote 预设 / fingerprint-chromium 预设」按钮） | index.html | 编辑页显示推荐 `extra_args` |
| P3 | `extra_args` 危险参数校验（禁 `--user-data-dir` 等覆盖） | ✅ 已做（`_validate_extra_args`，add/update/launch 三处） | backend.py | 拒绝覆盖核心路径的参数 |

### P0 细节

- **损坏 JSON 静默吞掉**（实测）：`load_raw_profiles()` 在 `profiles.json` 解析失败时 `return []`，随后任何 add/update 调 `save_profiles` 会把空列表写回，**覆盖原数据**。修法：解析失败时 `shutil.copy2` 到 `profiles.json.corrupt-<ts>`、`/api/profiles` 返回 `{"success": false, "error": "profiles.json 损坏，已备份..."}`，所有写接口拒绝；`load_raw_profiles` 增加可选 `strict` 参数。
- **`.gitattributes`（当前实际内容，勿擅自扩宽）**：只约束 `*.sh text eol=lf`、`*.command text eol=lf`、`*.bat text eol=crlf`、`*.vbs binary`、`*.png binary`、`*.ico binary`、`*.jpg binary`、`*.jpeg binary`、`*.zip binary`。**不要**给 `*.html` / `*.css` / `*.py` / `* text=auto` 加 `eol=lf`：这些文件的已提交 blob 是 CRLF，加了会让每次编辑变成整文件 diff；也不要运行 `git add --renormalize .`。

### P1 细节

- **screen/DPR**：当前只 patch 了 `Screen.prototype` 的 6 个属性；`window.devicePixelRatio` 仍为宿主值（Windows 常见 1.0/1.25/1.5），`screen.orientation`、`matchMedia('(device-width: 1920px)')`、`matchMedia('(resolution: 1dppx)')` 仍返回宿主结果。修法：在注入脚本里 `defGetter(window, 'devicePixelRatio', () => cfg.dpr)`（并定义 `cfg.dpr` 从 `screen` 配置派生或固定 1），patch `ScreenOrientation.prototype` 的 `type/angle`；`matchMedia` 拦截 `(device-width|device-height|resolution|orientation)` 查询按 `cfg` 重写（或至少保证与 `screen` 不矛盾）。
- **WebGL**：`getSupportedExtensions()` 返回宿主扩展列表（`WEBGL_debug_renderer_info` 对象常量 37445/37446 已由 `getParameter` 覆盖，但 `getExtension` 本身返回宿主对象；可在 `getExtension` 返回前把 `UNMASKED_VENDOR_WEBGL/UNMASKED_RENDERER_WEBGL` 常量映射为伪造值——通常它们就是 37445/37446 无需改，但 `getSupportedExtensions` 应裁剪宿主独有扩展或与 `webgl_vendor` 一致）。验收：`gl.getSupportedExtensions()` 不含仅宿主 GPU 才有的扩展。
- **AudioContext 标量**：`AudioContext.prototype.sampleRate`（48000/44100）、`baseLatency`、`outputLatency` 未 patch；可加确定性覆盖，并保证与 `AudioBuffer` 长度一致（避免 `new AudioContext().sampleRate` 与 `OfflineAudioContext(1, 4410, 44100)` 矛盾）。
- **speechSynthesis / navigator.gpu / document.fonts**：均未覆盖。完整应用层补齐成本高（需按 OS/语言生成 voices、WebGPU adapter 信息、字体白名单），若目标是强风控站点，更推荐在文档中引导绑定自带 C++ 内核的 Clearcote（`--fingerprint-*` / `--fingerprint-tls-profile`，通过每配置 `extra_args` 传入）。
- **Worker `Intl`**：已实测 Worker 的 `Intl.DateTimeFormat().resolvedOptions()` 返回 `Asia/Tokyo` / `en-US`（与主线程一致），无需额外 patch；仅 `WorkerNavigator` 需要 patch（已做）。

### P2 细节

- **测试（已实现）**：`tests/test_cdp_helpers.py`（`chromium_brand_list`、`platform_version_for`、`parse_proxy_auth`、`build_worker_environment_script`、`build_environment_script` 可 `node --check`）与 `tests/test_backend_security.py`（隔离起 uvicorn 验证鉴权/明文拦截/原子写/损坏 JSON 备份），CI 用 `.github/workflows/test.yml` 跑 `py_compile` + `node --check` + `unittest`。
- **运行态追踪（已实现）**：`data/running.json`（原子写，记录 `pid` / `port` / `profile_dir` / `browser_executable`）；后端启动时 `_restore_running_registry()` 校验 PID 存活 + CDP `/json/version` 可达后恢复 `running_processes`（`proc=None` 条目按 PID 处理，Windows 用 `taskkill /PID /T /F`，POSIX 用 SIGTERM）；launch / close / delete 时同步落盘。
- **`app_runner` 与 `backend` 重复默认值（已实现）**：`app_runner.py` 的 `load_settings()` 合并 `backend.DEFAULT_SETTINGS`，不再各存一份。
- **Cookies 摘要轮询（已实现）**：`_SUMMARY_CACHE` 给 `/api/profiles` 的 Cookies 摘要加 15s TTL。
- **Windows zip 运行时**：本机无 `../runtime`，Windows zip ~0.15MB 不含 Python 运行时；README 已写明两种包形态（有 `runtime/` 直接用，无则需系统 Python 3.10+）。

### P3 细节（功能增强，参考同类项目）

- **批量生成互不重复 profile**：按 `os`+`screen`+`lang`+`timezone` 组合生成 N 个，保证不重复（当前 clone 随机但可能撞）。
- **加密备份导出**：复用 `vault_crypto`，导出包用主密码加密；导入时要求输入密码。
- **代理健康检查**：定时测出口 IP/延迟并在面板标记；**不做自动切换**（避免账号出口漂移）。
- **扩展管理 UI**：扫描 `extensions_dir` 下 `manifest.json`，显示 name/version/permissions。
- **外部内核预设**：检测 Clearcote/fingerprint-chromium 并给出推荐 `extra_args`（如 `--fingerprint=<seed> --fingerprint-platform=windows --fingerprint-tls-profile=chrome-151`）。
- **`extra_args` 安全校验**：拒绝覆盖 `--user-data-dir` / `--remote-debugging-port` 等核心参数的 token，只放行白名单前缀（`--fingerprint*`、`--disable-*`、`--enable-*` 等）。

## 现状与已知边界

- 有自动化测试（`tests/` 41 用例）与 CI（`.github/workflows/test.yml`）；本机改动仍按「验证」一节跑编译、语法检查和手工冒烟。
- 本地 API 已有 Host/Origin 校验与 `X-MPBH-Token` / `Bearer` 鉴权（见「硬约束」），仅放行同源回环 UI；`/api/health` 与静态资源保持开放；`/docs`、`/redoc`、`/openapi.json` 已关闭。
- 明文敏感字段默认禁止，需在设置页显式勾选 `allow_plaintext_secrets` 才允许在保险库未启用时保存。
- `profiles.json` / `settings.json` / `vault.meta.json` / `running.json` 已改为原子写（tmp + fsync + os.replace）；没有自动多版本备份（仅有 `.tmp` 失败清理与损坏 `profiles.json` 的 `.corrupt-<ts>` 备份）。
- `running_processes` 重启后可由 `data/running.json` 恢复（PID + CDP 双校验）；若窗口已退出则清理注册表条目。
- 外部内核：可把 `browser_executable` 指向自带 C++ 指纹/TLS persona 的 Chromium（如 Clearcote 开源构建，`--fingerprint-tls-profile=chrome-<major>` 通过每配置 `extra_args` 传入；实测其 `--version` 会挂起，已由 manifest 回退兼容）。**Clearcote 实测限制**：它不采纳 CDP `Emulation.setUserAgentOverride` 的 `userAgentMetadata`（品牌列表/平台/平台版本保持原生，品牌只有 `Chromium` + GREASE、没有 `Google Chrome`）；`--fingerprint` 生效（cores/screen/dpr 固定为 4 / 1920x1080 / 1，Canvas 加种子噪声），`--fingerprint-timezone` / `--fingerprint-locale` 不生效（时区/语言靠本项目的 CDP override + `--lang` 兜底）。本项目自身不编译内核、不内置 TLS MITM 代理。
- **Cloudflare 反检测研究**（2026-12-22，随 v2.4.0 发布，第二轮在 `research/cloudflare-antidetection-r2`，见 `docs/research/cloudflare-antidetection-2026-12.md`）：真实 Chrome 158 + 本项目 CDP 注入在 `bot-detector.rebrowser.net` 20 项检测无红（`Runtime.enable`/`nativeTampering`/`workerConsistency` 等全绿）。研究发现的 JS 注入可检测痕迹（getter 错误 `this` 不抛 `Illegal invocation`、`matchMedia` 有自有 `prototype`/普通对象返回、`WEBGL_debug_renderer_info` 扩展每次新对象、`getVoices()` 每次新对象）与 WebGL 值偏差（`ANGLE (Google Inc. (NVIDIA))`、`MAX_VERTEX_UNIFORM_VECTORS=4096`）**已修复**（报告 §7）：`defGetter` 先调原生 getter 保品牌检查；`matchMedia` method-shorthand + `MediaQueryList` Proxy；WebGL 扩展按 context WeakMap 缓存；voices 原型 getter + WeakMap + 每次新数组；WebGL 默认值改为 `Google Inc. (NVIDIA)` + `ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 (0x00002504) Direct3D11 vs_5_0 ps_5_0, D3D11)`，`MAX_VERTEX_UNIFORM_VECTORS=4095`；`--headless` 加入 `_EXTRA_ARGS_BLOCKED_PREFIXES`；fingerprint-chromium 预设扩展为 `--fingerprint-brand=Chrome` + 并发/语言/时区。**第二轮**（报告 §8）：`languages` 同数组、GLSL 3.0 字符串、`MediaDeviceInfo`/`InputDeviceInfo`/`BatteryManager` 原生原型形状、promise 方法错误 `this` 品牌检查；实测 `adryfish/fingerprint-chromium` v150.0.7871.186 Windows 二进制：`--fingerprint-brand=Chrome` 补上 `Google Chrome` 品牌、`--fingerprint-brand-version` 对齐 fullVersionList、`--fingerprint-platform-version` 可改 platformVersion；**`--fingerprint` 的 Canvas 伪装与 CDP 注入同时开启会死锁 `toDataURL`/`getImageData`**，后端 `_augment_extra_args` 自动追加/合并 `--disable-spoofing=canvas`，UI 预设也带上。外部内核优先 `adryfish/fingerprint-chromium` 而非 Clearcote。**第三轮**（`feat/antidetect-v24x`，报告 §9）：新增 profile 字段 `inject_js_fingerprint`（默认 true）实现「内核级指纹 vs CDP 注入」二选一开关——关闭时只保留 UA/UA-CH、时区、语言、代理认证等 CDP 协议覆盖，不注入 JS/Worker 指纹脚本；`/test-env` 补齐品牌检查（错误 `this` 抛 TypeError，promise 方法按 reject）、身份/形状检查与 GPU/`document.fonts` INFO 边界项；更正：fingerprint-chromium `--fingerprint` 的 Canvas 伪装在本机单跑也会卡住（与 CDP 注入无关），`_augment_extra_args` 始终追加 `--disable-spoofing=canvas`。本机同 IP 下 `nowsecure.nl` 通过、`nopecha.com/demo/cloudflare` 的交互式 Turnstile 真实 Chrome 与项目均未自动通过；Cloudflare 是综合评分（IP/TLS/行为/JS），不能保证绕过所有站点。**第四轮**（`feat/antidetect-v24x`，报告 §10）：补齐评审剩余项——行为层最小封装（`human_*` + `POST /api/profiles/{id}/input`，`humanize_input` 默认关，仅显式 API 调用）、时区/语言与出口 IP 一致性提示（`geo_hint` 瞬态字段 + 编辑页/设置页检查按钮 + `geo_consistency_hint` 开关，只提示不自动改）、bot-detector 占位检测主动触发（`POST /api/profiles/{id}/bot-detector`，只触发 `dummyFn`/`sourceUrlLeak` 保持 0 红；`mainWorldExecution`/`exposeFunctionLeak` 触发本身会误报/需 exposeFunction，不触发）；`/test-env` 边界项 INFO 已复核（GPU 原生有 adapter、fonts size=0）。仍未覆盖：`navigator.gpu.requestAdapter()` 仍返回 null、`document.fonts`、插件列表等内核级差异；时区/语言与出口 IP 一致性为提示（需联网 ip-api.com，可关）。
