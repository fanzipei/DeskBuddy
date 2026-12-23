"""Bridge the dedicated Rust WinRT workers to the existing asyncio protocols."""
import asyncio
from contextlib import asynccontextmanager, suppress
import logging
import os

from .backend import native

LOG = logging.getLogger(__name__)


class _NotFound(ConnectionError):
    pass


class _NativeClient:
    def __init__(self, transport, stopping, actions):
        self.transport = transport
        self.stopping = stopping
        self.actions = actions
        self.is_connected = False
        self.pending = None
        self.listener = None
        self.on_disconnect = None
        self.on_notify = None
        self.early = []

    @property
    def mtu_size(self):
        return self.transport.mtu_size

    async def _next(self):
        while not self.stopping():
            event = await asyncio.to_thread(self.transport.wait)
            if event is None:
                continue
            kind, data = event
            if kind == "error":
                raise ConnectionError(data.decode("utf-8", "replace"))
            if kind == "notify":
                if self.on_notify:
                    self.on_notify(None, data)
                elif len(self.early) < 256:
                    self.early.append(data)
                else:
                    raise ConnectionError("蓝牙通知积压")
            else:
                return kind, data
        raise ConnectionAbortedError("蓝牙同步已暂停")

    async def open(self, found):
        kind, data = await self._next()
        if kind == "missing":
            raise _NotFound("未发现日历屏" if self.actions else "未发现触屏")
        if kind != "found":
            raise ConnectionError("未收到蓝牙设备地址")
        self.address = data.decode("ascii")
        if found:
            found()
        kind, data = await self._next()
        if kind != "ready":
            raise ConnectionError("蓝牙连接未就绪")
        if not data[0]:
            self.actions = None
        self.is_connected = True
        self.listener = asyncio.create_task(self._listen())

    async def _listen(self):
        try:
            while True:
                kind, data = await self._next()
                if kind != "done" or self.pending is None or self.pending.done():
                    raise ConnectionError("蓝牙操作回执不匹配")
                self.pending.set_result(data)
        except Exception as exc:
            self.is_connected = False
            if self.pending is not None and not self.pending.done():
                self.pending.set_exception(exc)
            if self.on_disconnect:
                self.on_disconnect(exc)
            if not self.stopping():
                LOG.warning("Rust/WinRT BLE disconnected: %s", exc)

    async def _request(self, op, data=b""):
        if not self.is_connected:
            raise ConnectionError("蓝牙设备已断开")
        if self.pending is not None:
            raise RuntimeError("蓝牙操作正在进行")
        self.pending = asyncio.get_running_loop().create_future()
        try:
            self.transport.submit(op, data)
            return await asyncio.wait_for(self.pending, 9)
        except BaseException:
            # A cancelled write may still complete. Never reuse its reply.
            self.is_connected = False
            raise
        finally:
            self.pending = None

    async def read_gatt_char(self, characteristic):
        return await self._request("actions" if characteristic == self.actions else "status")

    async def write_gatt_char(self, characteristic, data, *, response):
        if not response:
            raise ValueError("需要蓝牙写入回执")
        await self._request("write", bytes(data))

    async def start_notify(self, characteristic, callback):
        self.on_notify = callback
        for data in self.early:
            callback(None, data)
        self.early.clear()

    async def close(self):
        self.is_connected = False
        if self.listener:
            self.listener.cancel()
            with suppress(asyncio.CancelledError):
                await self.listener
        await asyncio.to_thread(self.transport.close)


@asynccontextmanager
async def _bleak(address, service, actions, status, found):
    from bleak import BleakClient, BleakScanner
    from bleak.backends.winrt.util import uninitialize_sta

    uninitialize_sta()
    calendar = actions is not None
    if calendar:
        device = await BleakScanner.find_device_by_filter(
            lambda d, a: service in [u.lower() for u in a.service_uuids]
            and (not address or d.address.lower() == address.lower()),
            timeout=8, service_uuids=[service])
    else:
        device = address or await BleakScanner.find_device_by_name("DeskCompanion", timeout=8)
    if not device:
        raise ConnectionError("日历屏未连接" if calendar else "没有发现触屏，请开机并靠近电脑。")
    if found:
        found()
    async with BleakClient(device, timeout=25 if calendar else 15, pair=calendar,
                           winrt={"use_cached_services": False}) as client:
        if client.services.get_service(service) is None:
            raise ConnectionError("未找到 DeskBuddy 蓝牙服务，请检查设备固件。")
        if calendar:
            await asyncio.wait_for(client.read_gatt_char(status), timeout=8)
        yield client, client.services.get_characteristic(actions) if calendar else None


@asynccontextmanager
async def connect(address, service, stopping, *, actions=None, status=None, found=None):
    """Select one transport at startup. Never retry a published session via Bleak."""
    label = "Calendar" if actions else "Touch"
    factory = getattr(native, "BleTransport", None)
    if factory and os.environ.get("DESKBUDDY_BLE_BACKEND", "").lower() != "bleak":
        client = None
        try:
            try:
                client = _NativeClient(factory(actions is not None, address), stopping, actions)
                await client.open(found)
            except _NotFound:
                raise
            except (OSError, ValueError) as exc:
                if stopping():
                    raise
                LOG.info("%s BLE: switching to Bleak during setup (%s)", label, exc)
            else:
                LOG.info("%s BLE: Rust/WinRT", label)
                yield client, client.actions
                return
        finally:
            if client:
                await client.close()
    if stopping():
        raise ConnectionAbortedError("蓝牙同步已暂停")
    async with _bleak(address, service, actions, status, found) as session:
        LOG.info("%s BLE: Bleak", label)
        yield session
