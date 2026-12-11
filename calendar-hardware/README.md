# DeskBuddy 日历屏固件

打开本目录下的 [CalendarDisplay/CalendarDisplay.ino](CalendarDisplay/CalendarDisplay.ino)。硬件为 Waveshare ESP32-S3-RLCD-4.2 N16R8，使用 ESP32 Arduino Core 3.3.12 和 U8g2 2.36.18，目标配置如下。

```text
esp32:esp32:esp32s3:USBMode=hwcdc,CDCOnBoot=cdc,FlashSize=16M,PSRAM=opi,PartitionScheme=app3M_fat9M_16MB
```

已有兼容的 CalendarDisplay 固件可在 DeskBuddy 的“设备与显示 → 日历屏”启用同步。3.49 英寸触屏使用 [device349](../device349)，连接和刷写方式见 [触屏指南](../docs/touch349.md)。
