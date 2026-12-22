from __future__ import annotations

import asyncio
import logging
import struct
import threading
import time
import zlib

from PySide6.QtCore import QThread, Signal
from deskbuddy.backend import native

from .display import FRAME_BYTES
from .device_data import deletion_ack, deletion_message, snapshot_packets

SERVICE = '9a5e0001-24dc-4d20-8aa1-65e6b402c73d'
WRITE = '9a5e0002-24dc-4d20-8aa1-65e6b402c73d'
STATUS = '9a5e0003-24dc-4d20-8aa1-65e6b402c73d'
ACTIONS = '9a5e0004-24dc-4d20-8aa1-65e6b402c73d'


class TransferError(Exception):
    """The display responded but did not accept the transfer."""


def packets(frame: bytes, frame_id: int, epoch: int, persist: bool = False, chunk: int = 173, rotation: int = 0, theme='light'):
    if rotation not in (0, 1, 2, 3) or len(frame) != (15000 if rotation % 2 else FRAME_BYTES):
        raise ValueError('Invalid framebuffer size')
    if native:
        yield from native.frame_packets(frame, frame_id, epoch, bool(persist), chunk, rotation, theme == 'dark')
        return
    yield struct.pack('<BIIIIB', 1, frame_id, len(frame), zlib.crc32(frame), epoch, int(persist) | rotation << 1 | (8 if theme == 'dark' else 0))
    for offset in range(0, len(frame), chunk):
        yield struct.pack('<BIH', 2, frame_id, offset) + frame[offset:offset + chunk]
    yield struct.pack('<BI', 3, frame_id)


class BleWorker(QThread):
    status = Signal(str)
    found = Signal(str)
    synced = Signal()
    deletion = Signal(str, str)
    linked = Signal(bool)
    battery = Signal(int, int)

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.lock = threading.Lock()
        self.pending = None
        self.serial_number = 0
        self.pending_snapshot = None
        self.snapshot_number = 0
        self.action_acks = set()
        self.inflight_actions = set()
        self.action_retry_at = {}

    def submit(self, frame: bytes, persist=False, rotation=0, theme='light'):
        with self.lock:
            self.serial_number += 1
            self.pending = (self.serial_number, frame, persist or bool(self.pending and self.pending[2]), rotation, theme)

    async def read_telemetry(self, client):
        raw = await asyncio.wait_for(client.read_gatt_char(STATUS), timeout=8)
        if len(raw) >= 13:
            millivolts, percent, _ = struct.unpack('<HBB', raw[9:13])
            self.battery.emit(millivolts, -1 if percent == 255 else percent)

    def submit_snapshot(self, raw):
        with self.lock:
            if self.pending_snapshot is None or self.pending_snapshot[1] != raw:
                self.snapshot_number += 1
                self.pending_snapshot = (self.snapshot_number, raw)

    def ack_deletion(self, action):
        with self.lock:
            self.action_acks.add(action)

    def retry_deletion(self, action):
        with self.lock:
            self.inflight_actions.discard(action)
            self.action_retry_at[action] = time.monotonic() + 5

    async def poll_actions(self, client, characteristic):
        if characteristic is None:
            return False
        raw = await asyncio.wait_for(client.read_gatt_char(characteristic), timeout=8)
        message = deletion_message(raw)
        if message is None:
            return False
        token, event_id = message
        action = client.address.lower() + '/' + token
        with self.lock:
            ack_ready = action in self.action_acks
            send_signal = action not in self.inflight_actions and time.monotonic() >= self.action_retry_at.get(action, 0)
            if not ack_ready and send_signal:
                self.inflight_actions.add(action)
        if ack_ready:
            await asyncio.wait_for(client.write_gatt_char(WRITE, deletion_ack(token), response=True), timeout=8)
            with self.lock:
                self.action_acks.discard(action)
                self.inflight_actions.discard(action)
                self.action_retry_at.pop(action, None)
        elif send_signal:
            self.deletion.emit(action, event_id)
        return True

    async def wait_ack(self, client, transfer_id, crc, expected_code, attempts=60):
        for _ in range(attempts):
            ack = await asyncio.wait_for(client.read_gatt_char(STATUS), timeout=8)
            if len(ack) >= 9:
                code, received_id, received_crc = struct.unpack('<BII', ack[:9])
                if received_id == transfer_id and code == expected_code and received_crc == crc:
                    return
                if received_id == transfer_id and code >= 128:
                    raise TransferError(f'日历屏拒绝了数据（{code}）')
            await asyncio.sleep(0.1)
        raise TransferError(f'日历屏未确认同步状态（{expected_code}）')

    async def transfer(self, client, characteristic, stream, transfer_id, crc, ready, actions=None):
        # A successful GATT write does not guarantee the firmware accepted the header.
        header = next(stream)
        for attempt in range(3):
            if self.isInterruptionRequested():
                return False
            await asyncio.wait_for(client.write_gatt_char(characteristic, header, response=True), timeout=8)
            try:
                await self.wait_ack(client, transfer_id, 0, ready, attempts=3)
                break
            except TransferError as error:
                logging.warning('Calendar BLE header attempt %d: %s', attempt + 1, error)
                if attempt == 2:
                    raise
                await asyncio.sleep(0.5)
        for index, packet in enumerate(stream, 1):
            if self.isInterruptionRequested():
                return False
            await asyncio.wait_for(client.write_gatt_char(characteristic, packet, response=True), timeout=8)
            if actions is not None and index % 16 == 0:
                await self.poll_actions(client, actions)
        await self.wait_ack(client, transfer_id, crc, ready + 1)
        logging.info('Calendar BLE %s confirmed', 'frame' if ready == 1 else 'snapshot')
        return True

    async def send_transfer(self, *args):
        try:
            return await self.transfer(*args)
        except TransferError as error:
            logging.warning('Calendar BLE retry on existing link: %s', error)
            self.status.emit('日历屏已连接 · 同步未确认，正在重试')
            for _ in range(10):
                if self.isInterruptionRequested():
                    break
                await asyncio.sleep(0.5)
            return False

    def run(self):
        try:
            asyncio.run(self.work())
        except Exception:
            logging.exception('Bluetooth worker stopped')
            self.status.emit('蓝牙服务已停止，请重启助手')

    async def work(self):
        from bleak import BleakClient, BleakScanner
        from bleak.backends.winrt.util import uninitialize_sta
        uninitialize_sta()
        sent_version = -1
        while not self.isInterruptionRequested():
            self.linked.emit(False)
            if not self.settings.ble_enabled:
                self.status.emit('蓝牙同步已暂停')
                await asyncio.sleep(2)
                continue
            try:
                self.status.emit('正在寻找日历屏…')
                saved = self.settings.ble_address.lower()
                device = await BleakScanner.find_device_by_filter(
                    lambda d, a: SERVICE in [u.lower() for u in a.service_uuids]
                    and (not saved or d.address.lower() == saved),
                    timeout=8, service_uuids=[SERVICE])
                if not device:
                    self.status.emit('日历屏未连接 · 自动重试中')
                    await asyncio.sleep(5)
                    continue
                self.status.emit('正在连接日历屏…')
                async with BleakClient(device, timeout=25, pair=True, winrt={'use_cached_services': False}) as client:
                    self.linked.emit(True)
                    self.found.emit(device.address)
                    self.status.emit('日历屏已连接')
                    sent_version = -1
                    sent_snapshot = -1
                    next_telemetry = 0
                    characteristic = client.services.get_characteristic(WRITE)
                    actions_char = client.services.get_characteristic(ACTIONS)
                    await asyncio.wait_for(client.read_gatt_char(STATUS), timeout=8)
                    # WinRT's initial MTU can be 23 until service discovery and
                    # the first encrypted operation finish negotiating the link.
                    await asyncio.sleep(0.5)
                    while client.is_connected and not self.isInterruptionRequested() and self.settings.ble_enabled:
                        if time.monotonic() >= next_telemetry:
                            await self.read_telemetry(client)
                            next_telemetry = time.monotonic() + 10
                        if await self.poll_actions(client, actions_char):
                            await asyncio.sleep(0.1)
                            continue
                        with self.lock:
                            current = self.pending
                            metadata = self.pending_snapshot
                        if actions_char is not None and metadata and metadata[0] != sent_snapshot:
                            metadata_version, raw = metadata
                            transfer_id = int(time.time() * 1000) & 0xffffffff
                            chunk = min(171, max(11, client.mtu_size - 12))
                            self.status.emit('正在同步设备提醒列表…')
                            stream = snapshot_packets(raw, transfer_id, chunk)
                            if await self.send_transfer(client, characteristic, stream, transfer_id, zlib.crc32(raw), 3):
                                sent_snapshot = metadata_version
                                await asyncio.sleep(0.6)
                            continue
                        if current and current[0] != sent_version:
                            version, frame, persist, rotation, theme = current
                            chunk = min(173, max(13, client.mtu_size - 10))
                            logging.info('BLE frame mtu=%d payload=%d bytes=%d rotation=%d', client.mtu_size, chunk, len(frame), rotation)
                            frame_id = int(time.time() * 1000) & 0xffffffff
                            self.status.emit('正在同步日历…')
                            stream = packets(frame, frame_id, int(time.time()), persist, chunk, rotation, theme)
                            if not await self.send_transfer(client, characteristic, stream, frame_id,
                                                            zlib.crc32(frame), 1, actions_char):
                                continue
                            sent_version = version
                            self.status.emit('日历屏已同步 · ' + time.strftime('%H:%M'))
                            self.synced.emit()
                            with self.lock:
                                if self.pending and self.pending[0] == version:
                                    self.pending = (version, frame, False, rotation, theme)
                        await asyncio.sleep(0.5)
            except Exception as error:
                self.linked.emit(False)
                logging.warning('BLE: %s', error)
                self.status.emit('蓝牙重连中 · ' + str(error)[:70])
                for _ in range(10):
                    if self.isInterruptionRequested():
                        return
                    await asyncio.sleep(0.5)
