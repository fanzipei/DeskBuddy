"""A single BLE owner thread; Tk is accessed only from the main thread."""
import asyncio
from datetime import datetime
import json
from pathlib import Path
import queue
import threading

from bleak import BleakClient, BleakScanner

from .protocol import BUTTONS, DEVICE_NAME, Decoder, RX, SERVICE, TX

ROOT = Path(__file__).resolve().parents[2]


def matches(device, advertisement):
    return (advertisement.local_name or device.name) == DEVICE_NAME and SERVICE in [
        value.lower() for value in advertisement.service_uuids
    ]


class Receiver:
    def __init__(self, events, address=None, log_path=None):
        self.events = events
        self.address = address
        self.log_path = Path(log_path or ROOT / "logs/touch349-messages.jsonl")
        self.enabled = threading.Event()
        self.stopping = threading.Event()
        self.commands = queue.Queue()
        self.thread = threading.Thread(target=self.run, name="Touch349 BLE", daemon=True)

    def start(self):
        self.thread.start()

    def connect(self):
        self.enabled.set()

    def disconnect(self):
        self.enabled.clear()

    def stop(self):
        self.stopping.set()
        self.enabled.clear()

    def selftest(self):
        self.commands.put("selftest")

    def emit(self, kind, **data):
        self.events.put({"kind": kind, **data})

    def run(self):
        try:
            asyncio.run(self.main())
        except Exception as exc:
            self.emit("status", text=f"蓝牙线程错误：{exc}", connected=False)

    async def main(self):
        while not self.stopping.is_set():
            if not self.enabled.is_set():
                await asyncio.sleep(0.2)
                continue
            try:
                self.emit("status", text="正在扫描触摸屏…", connected=False)
                if self.address:
                    device = await BleakScanner.find_device_by_address(self.address, timeout=6)
                else:
                    device = await BleakScanner.find_device_by_filter(matches, timeout=6)
                if device is None:
                    raise RuntimeError("未找到 Touch349-Buttons；请确认屏幕供电、电脑蓝牙已开启")
                if not self.enabled.is_set() or self.stopping.is_set():
                    continue
                await self.session(device)
            except Exception as exc:
                if self.enabled.is_set() and not self.stopping.is_set():
                    self.emit("status", text=f"{exc}；3 秒后重试", connected=False)
                    for _ in range(15):
                        if not self.enabled.is_set() or self.stopping.is_set():
                            break
                        await asyncio.sleep(0.2)
            finally:
                if not self.enabled.is_set():
                    self.emit("status", text="已断开，点击连接可重新连接", connected=False)

    async def session(self, device):
        decoder = Decoder()
        ready = asyncio.Event()
        acks = asyncio.Queue()
        seen = set()
        fatal = []
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        # Persist before acknowledging: a PC ACK means this event was written.
        with self.log_path.open("a", encoding="utf-8", buffering=1) as log:
            def notify(_sender, payload):
                try:
                    for item in decoder.feed(payload):
                        if item["type"] == "ready":
                            ready.set()
                            continue
                        if item["seq"] not in seen:
                            name, message = BUTTONS[item["id"]]
                            record = {"time": datetime.now().astimezone().isoformat(timespec="milliseconds"),
                                      **item, "button": name, "message": message, "address": device.address}
                            log.write(json.dumps(record, ensure_ascii=False) + "\n")
                            seen.add(item["seq"])
                            self.emit("message", record=record)
                        acks.put_nowait(item["seq"])
                except Exception as exc:
                    fatal.append(exc)

            self.emit("status", text=f"正在连接 {device.address}…", connected=False)
            async with BleakClient(device, timeout=15) as client:
                if SERVICE not in [s.uuid.lower() for s in client.services]:
                    raise RuntimeError("设备未提供预期的蓝牙服务")
                await client.start_notify(TX, notify)
                await client.write_gatt_char(RX, b"HELLO", response=True)
                await asyncio.wait_for(ready.wait(), timeout=6)
                while not self.commands.empty():
                    self.commands.get_nowait()
                self.emit("status", text=f"已连接 · {device.address}", connected=True)
                test_remaining = []
                while self.enabled.is_set() and not self.stopping.is_set():
                    if fatal:
                        raise RuntimeError(f"消息处理失败：{fatal[0]}")
                    if not client.is_connected:
                        raise RuntimeError("触摸屏蓝牙已断开")
                    while not acks.empty():
                        seq = acks.get_nowait()
                        await client.write_gatt_char(RX, f"ACK:{seq}".encode(), response=True)
                        self.emit("ack", seq=seq)
                    try:
                        command = self.commands.get_nowait()
                    except queue.Empty:
                        command = None
                    if command == "selftest" and not test_remaining:
                        test_remaining = [1, 2, 3]
                    if test_remaining:
                        button = test_remaining.pop(0)
                        await client.write_gatt_char(RX, f"TEST:{button}".encode(), response=True)
                    await asyncio.sleep(0.08)
                await client.stop_notify(TX)
