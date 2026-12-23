"""Exercise the asynchronous native adapter without scanning the host radio."""
import asyncio
from contextlib import asynccontextmanager
import json
from queue import Empty, Queue
from types import SimpleNamespace

import pytest

from deskbuddy import bluetooth
from pc.protocol import Protocol


class Transport:
    mtu_size = 185

    def __init__(self):
        self.events = Queue()
        self.sent = []
        self.closed = False

    def ready(self, actions=False):
        self.events.put(("found", b"00:01:02:03:04:05"))
        self.events.put(("ready", bytes([actions])))

    def wait(self):
        try:
            return self.events.get(timeout=0.02)
        except Empty:
            return None

    def submit(self, op, data):
        self.sent.append((op, data))
        self.events.put(("done", op.encode()))

    def close(self):
        self.closed = True


@pytest.fixture
def link(monkeypatch):
    transport = Transport()
    monkeypatch.delenv("DESKBUDDY_BLE_BACKEND", raising=False)
    monkeypatch.setattr(bluetooth, "native", SimpleNamespace(BleTransport=lambda *_: transport))

    @asynccontextmanager
    async def forbidden(*args):
        pytest.fail("Unexpected fallback")
        yield

    monkeypatch.setattr(bluetooth, "_bleak", forbidden)
    return transport


def connection(**kwargs):
    return bluetooth.connect("", "service", lambda: False, **kwargs)


@pytest.mark.parametrize("supports_actions", [True, False])
def test_calendar_read_write(link, supports_actions):
    link.ready(supports_actions)
    found = []

    async def run():
        async with connection(actions="actions", status="status",
                              found=lambda: found.append(True)) as (client, actions):
            assert client.address == "00:01:02:03:04:05"
            assert client.mtu_size == 185
            assert await client.read_gatt_char("status") == b"status"
            assert bool(actions) == supports_actions
            if actions:
                assert await client.read_gatt_char(actions) == b"actions"
            await client.write_gatt_char("write", bytearray(b"header"), response=True)

    asyncio.run(run())
    assert found == [True]
    assert link.closed and link.sent[-1] == ("write", b"header")


def test_touch_notification_before_ready_and_fragmented_reply(link):
    link.events.put(("notify", b'{"event":"battery"}\n'))
    link.ready()
    events = []

    def reply(op, data):
        assert op == "write"
        frame = json.dumps({"rid": json.loads(data)["rid"], "ok": True}).encode() + b"\n"
        link.events.put(("notify", frame[:5]))
        link.events.put(("done", b""))
        link.events.put(("notify", frame[5:]))

    link.submit = reply

    async def run():
        async with connection() as (client, _):
            protocol = Protocol(client, events.append)
            await protocol.start()
            assert events == [{"event": "battery"}]
            assert (await protocol.request({"op": "state"}, timeout=1))["ok"]

    asyncio.run(run())
    assert link.closed


@pytest.mark.parametrize("write_finished", [True, False])
def test_disconnect_aborts_pending_request_without_replay(link, write_finished):
    link.ready()

    def disconnect(op, data):
        link.sent.append(op)
        if write_finished:
            link.events.put(("done", b""))
        link.events.put(("error", b"disconnected"))

    link.submit = disconnect

    async def run():
        async with connection() as (client, _):
            protocol = Protocol(client, lambda _: None)
            await protocol.start()
            await asyncio.wait_for(protocol.request({"op": "state"}, timeout=90), timeout=2)

    with pytest.raises(ConnectionError, match="disconnected"):
        asyncio.run(run())
    assert link.closed and link.sent == ["write"]


def test_setup_error_closes_before_pairing_fallback(link, monkeypatch):
    link.events.put(("error", b"needs pairing"))

    @asynccontextmanager
    async def fallback(*args):
        assert link.closed
        yield "paired", None

    monkeypatch.setattr(bluetooth, "_bleak", fallback)

    async def run():
        async with connection(actions="actions", status="status") as (client, _):
            assert client == "paired"

    asyncio.run(run())


def test_missing_device_does_not_scan_twice(link):
    link.events.put(("missing", b""))

    async def run():
        async with connection():
            pytest.fail("Missing device")

    with pytest.raises(ConnectionError, match="未发现触屏"):
        asyncio.run(run())
    assert link.closed


def test_stop_interrupts_scan_without_fallback(link):
    async def run():
        async with bluetooth.connect("", "service", lambda: True):
            pytest.fail("Stopped")

    with pytest.raises(ConnectionAbortedError):
        asyncio.run(run())
    assert link.closed


def test_cancelled_write_cannot_complete_next_command(link):
    link.ready()
    started = asyncio.Event()
    link.submit = lambda *_: started.set()

    async def run():
        async with connection() as (client, _):
            task = asyncio.create_task(client.write_gatt_char("rx", b"one", response=True))
            await started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            with pytest.raises(ConnectionError):
                await client.write_gatt_char("rx", b"two", response=True)

    asyncio.run(run())
    assert link.closed


def test_native_rejects_invalid_address_before_scanning():
    if not hasattr(bluetooth.native, "BleTransport"):
        pytest.skip("v10 Windows extension required")
    with pytest.raises(ValueError):
        bluetooth.native.BleTransport(True, "invalid")
