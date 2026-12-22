# ESP32-S3-Touch-LCD-3.49 V2：三个触摸按钮 → PC 蓝牙消息

已在 Waveshare ESP32-S3-Touch-LCD-3.49 **V2 / Rev1.1** 与本机 Windows 实测通过。固件使用 640 × 172 横屏，显示三个按钮、蓝牙状态和最近一条消息的 PC 确认状态。

| 屏幕按钮 | PC 收到的消息 |
| --- | --- |
| 你好 / HELLO | 你好，PC！ |
| 确认 / CONFIRM | 已确认 |
| 完成 / DONE | 任务已完成 |

## 运行三按钮演示

本目录仅用于验证三按钮演示固件。日常使用便签与新闻请从项目根目录启动 [DeskBuddy](../README.md)，无需运行这个接收器。

1. 给屏幕供电。
2. 双击本目录的 **`Run-ButtonsDemo.bat`**。
3. 程序自动扫描并连接 **`Touch349-Buttons`**，状态变为“已连接”。不需要在 Windows 蓝牙设置里手动配对。
4. 点击屏幕按钮，PC 窗口显示收到时间、按钮、内容、来源和序号。小屏底部显示“电脑已收到 #序号”。

PC 窗口按按钮统计真实触摸次数。断线后自动尝试重连；点击“断开”会停止重连，再点“连接”恢复。退出窗口会释放连接。请只打开一个接收窗口，避免占用同一个 BLE 外围设备。

“通信自检”会让板端发送三个带有 `source=selftest` 标记的事件，用于检查通知与回执；自检不会增加触摸次数，不能代替用手触摸的验收。

消息日志追加保存到仓库的 `logs/touch349-messages.jsonl`，包含真实触摸和自检来源。列表最多保留最近 500 条，日志持续追加。“清空当前列表”只清理窗口显示。屏幕断开时点击按钮会提示先连接电脑，不离线排队；5 秒未收到 PC 确认会提示重试。

## PC 依赖及源码入口

使用仓库现有 Python 虚拟环境与 `bleak==3.0.2`，界面使用 Python 自带的 Tk。首次安装运行仓库的 `setup-pc.ps1`，再双击启动入口。开发时也可在仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe -m touch349.pc.app
```

- `pc/app.py`：Windows 窗口、连接操作与消息列表。
- `pc/receiver.py`：独立线程中的 BLE 扫描、订阅、日志、确认与重连。
- `pc/protocol.py`：UUID、按钮文字映射和分片解码。
- `device/main/main.cpp`：V2 屏幕、触摸与三个按钮。
- `device/main/ble_link.c`：NimBLE 外围服务、通知队列与回执处理。

修改 PC 显示的消息文字可调整 `pc/protocol.py` 的 `BUTTONS`。修改小屏按钮文字需要调整 `device/main/main.cpp`、重新生成字库并刷写。

## 蓝牙协议

设备名：`Touch349-Buttons`。使用 Nordic UART 风格的三个 UUID：

| 用途 | UUID | 属性 |
| --- | --- | --- |
| 服务 | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | Primary service |
| PC → 屏幕 | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` | Write with response |
| 屏幕 → PC | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` | Notify |

PC 先订阅通知，再写入 ASCII `HELLO`。设备返回一行 UTF-8 JSON：

```json
{"v":1,"type":"ready","board":"touch349-v2","buttons":3}
```

触摸松开后发出一行消息，例如：

```json
{"v":1,"type":"button","id":1,"seq":1,"source":"touch","ms":12345}
```

每个 JSON 帧以换行结束。通知可能按 ATT MTU 分片，PC 按字节缓存到完整换行后解码。`seq` 为本次启动中的递增序号，`ms` 为设备启动后的毫秒数。PC 写入本地日志后返回 ASCII `ACK:1`；屏幕收到匹配的最新序号后显示送达。这里的回执表示 PC 程序已接收并写入日志，不保证断电时的磁盘持久性。

`TEST:1`、`TEST:2`、`TEST:3` 用于通信自检，生成 `source=selftest` 的消息。其他命令会被拒绝。此近距离演示未启用蓝牙配对加密或身份认证。

## 固件开发和恢复

已使用 **ESP-IDF 5.3.2** 编译；依赖锁定 LVGL 8.4.0、`esp_lcd_axs15231b` 1.0.1~1、`esp_io_expander_tca9554` 2.0.3。`build-device.ps1` 默认复用 `~/esp` 内的工具链，使用临时目录中的英文路径构建，产物保存到 `touch349/dist/`。

```powershell
# 仅编译
.\touch349\build-device.ps1
# 编译并刷写；务必核对实际 COM 口并先保存这块设备的备份
.\touch349\build-device.ps1 -Flash -Port COM7
```

V2 驱动配置：LCD QSPI CS=9、CLK=10、D0–D3=11–14；背光 PWM=42；LCD 复位经 TCA9554 EXIO5；背光使能 EXIO1；SYS_EN EXIO6；触摸 I²C SDA=17、SCL=18、地址=0x3B。V1 的引脚不同，不应直接使用此固件。

本次刷写前，COM7 设备的原始完整 16 MB Flash 已保存到 `backups/touch-lcd-349-v2/original-full-16MB.bin`，`manifest.json` 记录设备身份、SHA-256 和校验状态。备份与芯片端 Flash 摘要一致。该目录独立于旧款 4.2 英寸屏的备份。

需要恢复时，先关闭接收程序，核对型号、串口和该设备的备份，再使用 ESP-IDF Python 执行下列命令；恢复会覆盖设备当前全部 Flash：

```powershell
python -m esptool --chip esp32s3 --port COM7 --baud 921600 write_flash 0x0 backups/touch-lcd-349-v2/original-full-16MB.bin
```

## 测试

```powershell
# 软件协议及已有 PC 回归测试
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*.py'
# 真实 BLE 自检；先关闭 PC 接收窗口，避免占用设备
.\.venv\Scripts\python.exe touch349/hardware-test.py --rounds 3
```

2026-10-27 的实机结果：三轮连接成功，9/9 自检通知及 PC 回执成功，MTU=185，完整命令/通知/回执约 59–75 ms，断开后可重新发现和连接，无效按钮命令被拒绝。用户随后实点三个按钮并确认全部正常收到；PC 日志也记录了三个编号的 `source=touch` 消息。81 项 PC 软件测试通过。

原始记录位于 `logs/touch349-hardware-test.json`、`logs/touch349-boot.log`、`logs/touch349-ble-console.log`、`logs/touch349-backup-verify.log`、`logs/touch349-flash.log` 和 `logs/touch349-pc-tests.log`。本次未测试 Wi-Fi、音频、SD 卡、IMU、RTC、续航、远距离或长期稳定性。

## 驱动与字体来源

显示/触摸及背光部分改编自微雪官方 V2 的 `ESP-IDF/09_LVGL_V8_Test`，上游提交 `1c157e6e8e68b89fd4dc400f46bf1724cb64a57e`，保留其 [Apache-2.0 许可证](device/LICENSE.waveshare)。

中文使用 Noto Sans CJK SC 的 22 px 小字库，见仓库的 `LICENSES/OFL.NotoSansCJK.txt`。字库源文件已生成并随代码保存，正常编译无需下载字体。重新生成可运行：

```powershell
.\.venv\Scripts\python.exe touch349/make-font.py path/to/NotoSansCJKsc-Regular.otf
```

- [微雪官方文档及 V1/V2 区别](https://docs.waveshare.com/ESP32-S3-Touch-LCD-3.49/Resources-And-Documents)
- [微雪 V2 示例仓库](https://github.com/waveshareteam/ESP32-S3-Touch-LCD-3.49-V2)
- [Noto CJK 字体源文件及许可证](https://github.com/notofonts/noto-cjk/tree/main/Sans)
