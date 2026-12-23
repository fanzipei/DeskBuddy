# DeskBuddy

<img src="assets/deskbuddy.png" width="112" alt="抱着蓝色触摸屏的 DeskBuddy 日历小人">

DeskBuddy 是一款 Windows 桌面助手，把日程、蓝牙小屏上的便签和新闻，以及微信 ClawBot 接入放在一个应用里。悬停桌面小人即可查看日历、记日程或写便签。

## 需要的硬件

Windows 电脑可单独运行桌面日历和便签。按需选购下面的显示设备。两块屏可以分别使用，也可以同时由一台电脑连接。

| 硬件 | 用途与要求 |
| --- | --- |
| **Windows 电脑** | Windows 10 或 11，推荐 64 位。运行桌面小人、托盘后台和同步服务。 |
| **支持 BLE 的蓝牙适配器** | 使用任何实体屏时需要。电脑内置蓝牙可用，也可使用支持 Bluetooth Low Energy 的 USB 适配器。 |
| **日历屏（可选）** | 微雪 Waveshare **ESP32-S3-RLCD-4.2 N16R8**，16 MB Flash、8 MB PSRAM。同步月历、日程和提醒。使用 [CalendarDisplay 固件](calendar-hardware/README.md)。 |
| **触屏（可选）** | 微雪 Waveshare **ESP32-S3-Touch-LCD-3.49 V2 / Rev1.1**，横屏 640 × 172。用于阅读便签和新闻、触摸翻阅及置顶。使用 [device349 固件](docs/touch349.md)。购买或刷写时请核对 **V2** 板型。 |
| **USB-C 数据线** | 用于给开发板供电，首次刷写和串口调试需要支持数据传输的线。 |
| **安装了微信的手机（可选）** | 用于扫码绑定微信 ClawBot。 |

日历屏与触屏各用对应固件。已有兼容固件的屏幕可直接连接。`device/` 还保留了 4.2 英寸板用作便签、新闻屏的旧款固件目标，构建见[开发与刷写](docs/development.md)。同一块板每次运行其中一套固件。

## 安装与启动

1. 安装 64 位 Python 3.12 或 3.14.5 及以上的 3.14 补丁版，确保在 PowerShell 中可以运行 `python --version`。
2. 克隆仓库或下载源码 ZIP，进入解压目录，在 PowerShell 中运行：

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\setup-pc.ps1
   ```

3. 从桌面或开始菜单打开 **DeskBuddy**，也可双击 `DeskBuddy.vbs`。在托盘或悬浮日历的「设置 → 设备与显示」管理两块屏。
4. 从旧版迁移时，先退出两个旧程序。DeskBuddy 首次启动会从同级 `桌面日历/data` 目录导入日历和已有微信绑定，并继续使用当前项目 `data/` 中的触屏便签、新闻和设置。若旧快捷方式指向已移除的批处理文件，请改用 `DeskBuddy.vbs`。

### 启用 Rust 核心（Windows，可选）

当前 Rust 扩展接口版本为 10。升级后请重新编译，不需要刷写设备或转换已有数据。

- Rust 直接创建 Windows 桌宠、悬浮面板、日程录入与编辑窗口、系统托盘和便签输入、预览窗口。桌宠使用透明分层窗口绘制，支持跨屏拖动、悬停和日期更新。触屏相关的全局快捷键由 Rust 注册，修改时若发生冲突会保留原组合。
- 悬浮面板的日程和小屏页支持缩放、深浅色、双击编辑和右键操作。日历上可用方向键选日期、Page Up / Page Down 翻月、Home 回到今天。按 Tab 切换页面，便签可拖动排序，Ctrl + Enter 保存，Esc 取消编辑。
- 在“记日程”中，可粘贴文字和图片、拖入文件或选择截图，最多添加四个附件。Ctrl + Enter 提交，Esc 收起并保留输入。图片和文件先生成草稿，确认后才写入。双击已有日程可直接修改，调整开始时间会联动结束时间。全天日程的结束日期包含当天。重复日程的修改和删除作用于整个系列。
- 日历使用 Rust 解析中文相对日期、筛选日期区间、计算重复日程、导出 ICS 并生成设备日程快照。日历和触屏的像素打包、蓝牙分包和触屏消息帧也由 Rust 处理。
- 便签用 Rust 合并设备记录与离线操作，计算显示顺序、删除版本链和回执结果。状态文件和新闻缓存沿用原 JSON 格式，由 Rust 写入同目录临时文件，同步到磁盘后再替换旧文件。
- 新闻使用 Rust 进行刷新调度、标题去重、候选轮换与探索评分、偏好压缩、上下文预算计算、正文清理与切分、推荐混排、多来源合并、队列保留和已读记录合并。
- 微信新闻查询、长消息分段和已读回执分配迁入 Rust。模型密钥和微信凭据通过同一套 Windows DPAPI 封装读写，沿用原文件。
- v6 将概览、桌面与快捷键、设备与显示、模型、新闻、微信六个设置页和托盘线程的 Windows 消息循环迁入 Rust。Ctrl + S 保存，Esc 关闭。模型列表刷新期间保留已选模型，更换服务器时会先询问是否沿用本机密钥。
- v8 使用 Rust 和 Windows GDI 采集与裁剪日程附件和便签截图。支持跨屏拖动，Esc 或右键取消。整屏图像仅保存在 Rust 内存中，只有选区会交给后续处理。
- v7 使用 Rust 和 Windows WinHTTP 直连 OpenAI 兼容接口，覆盖模型列表、图文识别、日程解析和新闻请求。请求禁止跟随重定向。共享接口配置了系统代理时沿用原代理路径，本机和局域网服务仍直连。
- 新闻标题筛选、翻译、偏好学习和正文简讯的分批与合并由 Rust 处理。标题筛选的估算输入最多 3072 个 token，且不超过模型窗口的四分之三。输出截断时先在剩余窗口内增加输出额度并重试一次，最高 3072 个 token。窗口不足才继续分批，失败时保留原新闻队列。Qwen 新闻请求会尝试关闭额外思考，若接口明确拒绝该参数，会移除参数重试。
- 构建脚本还会生成独立的 Rust 程序 `deskbuddy/deskbuddy-clipboard.exe`。它只在取词或粘贴时启动。便签取词会暂存最多 32 MB 的常用剪贴板格式，恢复前检查序号，以免覆盖新复制的内容。日程窗口可异步粘贴文字、文件、PNG 和常用 Windows 位图。助手缺失时使用原有 Python 取词和 Qt 粘贴路径。
- v9 用 Rust 和随扩展编译的 SQLite 处理日历数据库、微信队列和旧版数据库导入。原有表结构和数据文件不变。日程变更、历史记录和命令回执一起提交，重复收到同一命令不会再次执行。设备删除后撤销，重复回执也不会把恢复的日程删掉。
- v10 通过 Rust 和 Windows WinRT 扫描并连接日历屏、触屏，处理 GATT 读写、触屏通知和 MTU 更新。日历屏首次配对或原生连接初始化失败时，使用 Bleak 兼容路径。未发现设备时按原有重连周期重试。已建立的会话断开后由上层同步流程恢复，不会在同一轮中换驱动重发。
- 当前仍需 Python 环境。日历主线程的事件循环、图片转换和特殊格式粘贴仍使用 Qt。二维码编码、文档附件解析、蓝牙重连调度与兼容路径、微信网络收发与消息分发、日程校验、模型配置与代理请求仍由 Python 管理。未加载扩展时可继续使用 Python 界面和业务逻辑。

先安装 Rust stable（x64 MSVC，1.88 或更新）和 Visual Studio 的 C++ 桌面开发工具。安装脚本检测到 Cargo 后会自动编译。加 `-BuildNative` 可要求构建必须成功，加 `-SkipNative` 可跳过编译。已有安装请从托盘退出 DeskBuddy，再在项目根目录执行以下命令。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\build-native.ps1
.\.venv\Scripts\python.exe -m pip install pytest
cargo test --locked --manifest-path native/Cargo.toml
.\.venv\Scripts\python.exe -m pytest -q tests
```

日志中的 `Calendar BLE: Rust/WinRT` 和 `Touch BLE: Rust/WinRT` 分别表示日历屏和触屏已启用原生蓝牙。排查驱动兼容性时，可退出程序，在 PowerShell 中执行 `$env:DESKBUDDY_BLE_BACKEND='bleak'`，再从同一终端启动 DeskBuddy。该开关只影响蓝牙。关闭终端后从原快捷方式启动即可恢复默认选择。

重新启动后，查看 `logs/deskbuddy.log` 的启动记录，`engine=Rust` 表示加载成功。看到 `Calendar database: Rust/SQLite` 表示已启用原生数据库。`Hover panel: Rust/Win32` 表示已启用原生悬浮面板，`Calendar composer: Rust/Win32` 表示已启用原生日程窗口。打开设置后，`Settings window: Rust/Win32` 表示已启用原生设置页。v3 至 v5 扩展沿用旧版设置和截图窗口，缺少原生组件时仍可回退到 Tk 或 Qt。更新 Rust 源码后请重新编译。缺少扩展或接口版本不兼容时自动回退到 Python。临时禁用时，先退出程序，在当前 PowerShell 中执行 `$env:DESKBUDDY_PYTHON_ONLY='1'`，再运行 `.\.venv\Scripts\python.exe -m deskbuddy`。关闭该终端后，从原快捷方式启动即可恢复默认选择。

## 日常操作

- 悬停桌面小人，在「日程」查看和编辑事件，在「小屏」写便签并查看待同步数量和未读新闻。
- **Ctrl+Alt+P** 记日程。如果被占用，应用尝试 **Ctrl+Alt+Shift+P**。主键被占用时每 15 秒重试一次，成功后自动释放备用键。如需在冲突期间优先使用 **Ctrl+Alt+P**，可安装 AutoHotkey v2 到默认目录，在 `data/calendar/` 下创建空文件 `override-ctrl-alt-p` 后重启。此模式会临时覆盖其他应用的同名快捷键，退出或原生注册成功后停止。删除该文件并重启即可恢复备用键策略。实际生效的按键可在「设置 → 桌面与快捷键」查看。
- **Ctrl+Alt+空格** 写便签，**Ctrl+Alt+J** 将当前选中的文字放入触屏同步队列。设备断连时，本机保留待同步操作。
- 在「设置 → 微信」扫码连接 ClawBot。可发送“帮我记下……”“查看日程”或“未读新闻发给我”。[微信接入说明](docs/wechat-notes.md)

## 本机配置模型

| 接口配置 | 用途分配 |
| --- | --- |
| ![接口名称、地址、加密密钥与模型选择](assets/model-settings.png) | ![逐项查看用途、接口与实际模型](assets/model-routes.png) |

在「设置 → 模型」可添加多个 OpenAI 兼容 API，为每个接口设置名称、基础地址及所需密钥，然后从接口返回的列表选择模型。打开模型页或切换接口时会自动读取列表。更换地址时，密钥留空即可沿用该接口已加密保存的密钥。更换服务器时，请在首次刷新、验证或保存时核对新地址，确认后才会复用密钥。原模型仍可用时可直接保存。如果服务商更改了模型名称，点击「刷新列表」并重新选择。

「验证文字」只发送简短测试请求。「验证图片」使用合成数字图片，不会上传桌面截图。截图接口的地址、模型或密钥发生变化后需要重新验证图片，未验证时不会发送截图。

切换至「用途分配」，可为日程理解、截图识别、新闻推荐、标题翻译、正文简讯和偏好学习选择命名接口。未单独指定的用途使用默认接口。截图所用的接口须先通过文字与图片验证，再到「桌面与快捷键」启用截图。

新安装不预填服务地址、模型或密钥。应用不从系统环境变量读取模型配置。旧版只使用环境变量的接口需在设置页首次填写密钥，支持免密的服务可以新建接口并留空密钥。通过设置界面输入的密钥由 Windows 按当前用户加密保存。个人模型配置、凭据、微信绑定、便签、日程、日志和设备备份保存在本机；提交代码时请勿加入这些文件。

## 固件与开发

| 路径 | 内容 |
| --- | --- |
| `deskbuddy/`、`calendar_pet/`、`pc/` | Windows 启动、桌面日历、触屏同步、模型和微信接入 |
| `calendar-hardware/CalendarDisplay/` | 4.2 英寸日历屏固件，使用 Arduino ESP32 和 U8g2 |
| `device349/`、`device/` | 触屏及旧款便签屏固件，使用 ESP-IDF |
| `touch349/` | 三按钮蓝牙演示，专用入口为 [Run-ButtonsDemo.bat](touch349/Run-ButtonsDemo.bat)，不用于日常便签同步 |

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest -q tests
.\.venv\Scripts\python.exe -m deskbuddy --smoke-test
```

离线测试使用临时数据。实机刷写前请确认型号和串口，并备份硬件数据。[日历屏固件](calendar-hardware/README.md) · [触屏固件](docs/touch349.md) · [开发与刷写](docs/development.md)

## 许可

桌面小伴侣原创代码沿用 [Apache-2.0](LICENSE)。日历搭子原创模块沿用[原有许可](LICENSES/CalendarPet.txt)。第三方驱动、字库及依赖见[第三方声明](THIRD_PARTY_NOTICES.md)和[日历固件声明](calendar-hardware/THIRD_PARTY_NOTICES.md)。
