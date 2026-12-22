# 开发与设备更新

## PC 程序

按[安装与启动](../README.md#安装与启动)配置 Windows 开发环境。双击 `DeskBuddy.vbs` 或运行 `.\.venv\Scripts\python.exe -m deskbuddy`。

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest -q tests
.\.venv\Scripts\python.exe -m deskbuddy --smoke-test
```

冒烟测试使用临时数据，不连接实体设备。GitHub Actions 在 Windows 上分别测试 Rust 扩展和 Python 回退路径。

`deskbuddy/__main__.py` 负责单实例启动，`deskbuddy/desktop.py` 连接 Qt 桌面小人和 Tk 托盘、设置窗口。`calendar_pet/` 负责日程、日历屏和微信接收。`pc/` 负责触屏、便签和新闻，通过本机微信队列处理分配给它的消息。

本机数据位于 `data/`，包括日历数据库、触屏缓存及 Windows DPAPI 加密的接口密钥和微信凭据。不要提交该目录、运行日志或完整 Flash 备份。

## ESP-IDF 固件

使用 ESP-IDF **v5.3.2** 和 ESP32-S3 工具链，目标板为 16 MB Flash / 8 MB PSRAM 的 ESP32-S3-RLCD-4.2。在已激活的 ESP-IDF PowerShell 中：

```powershell
cd device
idf.py -B "$env:TEMP\deskbuddy-rlcd-notes-build" build
```

或使用仓库脚本，它会将产物复制到 `device/dist/`：

```powershell
.\tools\build-device.ps1
# SDK 不在用户目录的 esp/ 时，可指定位置：
.\tools\build-device.ps1 -EspRoot 'D:\esp'
```

脚本优先使用已设置的 `IDF_PATH`、`IDF_TOOLS_PATH`、`IDF_PYTHON_ENV_PATH`。本机备用路径按 `~/esp/esp-idf` 与 `~/esp/tools/python_env/idf5.3_py3.12_env` 布局解析。使用 SDK 激活脚本设置好 CMake、Ninja、编译器路径后，可使用其他安装布局。

构建目录放在系统临时目录，避免旧工具链处理中文构建路径时出错。源码与配置均在本仓库，第三方来源和修改说明见 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)。

## 先备份，再刷写

先退出托盘程序，释放 BLE/串口；通过设备管理器确认 COM 口。以下用 COM6 举例，需换成实际串口。

```powershell
.\tools\backup-device.ps1 -Port COM6
.\tools\build-device.ps1
.\tools\flash-companion.ps1 -Port COM6
```

备份脚本读取完整 16 MB Flash，保存 `backups/original-full-16MB.bin` 和 SHA256 清单。已有完整备份只校验、不覆盖。Flash 备份可能含设备数据和凭证，整个 `backups/` 由 Git 忽略。非标准 SDK Python 路径可用 `-Python '路径\python.exe'` 指定。

正常更新写入 bootloader、分区表和应用，保留 NVS 及专用便签存储区。设备数据使用独立键：原始便签布局、`news_v2`、`display_v1`；旧 `reminders_v1` 仅保留但不再读取。现有固件未启用 Secure Boot 或 Flash Encryption，可用同一套开源工具安装修改后的固件。

恢复命令 `tools/flash-companion.ps1 -RestoreOriginal` 会恢复备份时的应用及存储区，**移除备份以后的小伴侣数据**。执行前另存当前数据；不要把它当作普通更新命令。该命令的应用回滚范围为从 Flash 起始的 2 MB，正常刷写会检查应用大小不超出此范围。

## 实机验收

`tests/*_device.py`、`tests/display_reboot.py` 等脚本会实际操作硬件，须手动运行，默认使用本地设置中的蓝牙地址或自动发现 DeskCompanion。可用 `DESK_COMPANION_ADDRESS` 指定目标；同时存在多个设备时应明确指定。

```powershell
$env:DESK_COMPANION_ADDRESS = 'AA:BB:CC:DD:EE:FF'
.\.venv\Scripts\python.exe -m tests.display_device
```

部分重启测试使用 COM6，请先核对脚本与串口。验收结果和完整记录默认保存在忽略的 `logs/` 中，不作为公开报告提交；`docs/images/` 单独保留经过筛选的合成输入图与临时测试便签帧缓冲，来源见该目录说明。硬件脚本会保留用户数据，并在没有空位时拒绝覆盖测试。

## Git 与发布

GitHub 源码仓库为 [fanzipei/DeskBuddy](https://github.com/fanzipei/DeskBuddy)，默认分支为 `main`。提交前检查暂存内容与忽略规则，确保未包含本机数据或凭证。

发布固件二进制时应保留 LICENSE、NOTICE 和适用第三方声明，并依据所包含组件的条款提供对应源码、构建脚本等材料。根目录 Apache-2.0 不替换第三方字体或依赖的授权，见 [许可说明](licensing.md)。
