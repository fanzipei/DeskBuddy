# 第三方代码与依赖

## Waveshare ESP32-S3-RLCD-4.2

来源：[waveshareteam/ESP32-S3-RLCD-4.2](https://github.com/waveshareteam/ESP32-S3-RLCD-4.2)。

`CalendarDisplay/ST7305_U8g2.cpp` 和 `CalendarDisplay/ST7305_U8g2.h` 基于官方屏幕驱动修改，包括显示输出、方向与极性适配。原始 Apache-2.0 许可证保留在 [CalendarDisplay/LICENSE.waveshare](CalendarDisplay/LICENSE.waveshare)。

第三方原有许可证不受本仓库原创代码的保留权利声明影响。

固件入口 `CalendarDisplay.ino` 已声明 Apache-2.0，保留其现有声明。发布固件包同时附带微雪和 U8g2 的许可证；U8g2 字体按其许可证文件列出的各字体条件提供。

## 安装时下载的依赖

Python 与 Arduino 依赖未把其源码或二进制整体复制进本 Git 仓库；安装时从相应发布源下载。各依赖的授权以下载包自带许可证为准，包括 PySide6/Qt、Bleak、Pillow、HTTPX、PyMuPDF、qrcode、cryptography、esptool、Arduino-ESP32 与 U8g2。重新分发包含这些依赖的独立应用或固件时，应同时检查并遵守各自许可和通知要求。

PC 依赖见 [requirements.txt](../requirements.txt)，日历屏固件的构建版本见 [日历屏固件说明](README.md)。

## 外部服务协议

微信适配参考 [Tencent/openclaw-weixin 的 iLink 协议](https://github.com/Tencent/openclaw-weixin/blob/main/docs/protocol.md)，不捆绑微信客户端或登录令牌。Ollama 和 Unsloth 均由用户另外安装，模型文件与模型许可证由各自分发方提供。
