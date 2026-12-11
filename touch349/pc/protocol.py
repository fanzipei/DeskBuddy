"""Newline-framed UTF-8 JSON carried over arbitrarily fragmented BLE packets."""
import json

SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
DEVICE_NAME = "Touch349-Buttons"
BUTTONS = {1: ("你好", "你好，PC！"), 2: ("确认", "已确认"), 3: ("完成", "任务已完成")}


class Decoder:
    def __init__(self):
        self.buffer = bytearray()

    def feed(self, data):
        self.buffer.extend(data)
        if len(self.buffer) > 4096:
            self.buffer.clear()
            raise ValueError("蓝牙消息超过长度限制")
        messages = []
        while b"\n" in self.buffer:
            line, _, rest = self.buffer.partition(b"\n")
            self.buffer[:] = rest
            if not line.strip():
                continue
            item = json.loads(line.decode("utf-8"))
            if not isinstance(item, dict) or item.get("v") != 1:
                raise ValueError("不支持的消息格式")
            if item.get("type") == "button":
                if type(item.get("id")) is not int or item["id"] not in BUTTONS:
                    raise ValueError("无效按钮编号")
                if type(item.get("seq")) is not int or not 0 < item["seq"] <= 0xFFFFFFFF:
                    raise ValueError("无效消息序号")
                if item.get("source") not in ("touch", "selftest"):
                    raise ValueError("无效消息来源")
                if type(item.get("ms")) is not int or item["ms"] < 0:
                    raise ValueError("无效设备时间")
            elif item.get("type") != "ready" or item.get("board") != "touch349-v2":
                raise ValueError("不是 Touch349 V2 设备消息")
            messages.append(item)
        return messages
