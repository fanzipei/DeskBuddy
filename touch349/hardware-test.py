"""Real BLE round-trip test; TEST events are explicitly labelled selftest.

Run with the PC GUI closed: .venv/Scripts/python.exe touch349/hardware-test.py
"""
import argparse
import asyncio
from datetime import datetime
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bleak import BleakClient, BleakScanner
from touch349.pc.protocol import Decoder, RX, SERVICE, TX
from touch349.pc.receiver import ROOT, matches


async def main(rounds):
    report = {"started": datetime.now().astimezone().isoformat(), "rounds": []}
    output = ROOT / "logs/touch349-hardware-test.json"
    try:
        for index in range(rounds):
            found = await BleakScanner.discover(timeout=5, return_adv=True)
            candidates = [(device, adv) for device, adv in found.values() if matches(device, adv)]
            if len(candidates) != 1:
                raise RuntimeError(f"Expected one Touch349, found {len(candidates)}")
            device, adv = candidates[0]
            decoder = Decoder()
            inbox = asyncio.Queue()
            errors = []

            def receive(_sender, data):
                try:
                    for item in decoder.feed(data):
                        inbox.put_nowait(item)
                except Exception as exc:
                    errors.append(str(exc))

            record = {"round": index+1, "address": device.address, "rssi": adv.rssi, "events": []}
            async with BleakClient(device, timeout=15) as client:
                assert client.services.get_service(SERVICE), "Missing expected service"
                record["mtu"] = client.mtu_size
                await client.start_notify(TX, receive)
                await client.write_gatt_char(RX, b"HELLO", response=True)
                item = await asyncio.wait_for(inbox.get(), 5)
                assert item["type"] == "ready" and item["buttons"] == 3, item
                record["handshake"] = item
                for button in (1, 2, 3):
                    started = time.perf_counter()
                    await client.write_gatt_char(RX, f"TEST:{button}".encode(), response=True)
                    item = await asyncio.wait_for(inbox.get(), 5)
                    assert item["type"] == "button" and item["id"] == button and item["source"] == "selftest", item
                    await client.write_gatt_char(RX, f"ACK:{item['seq']}".encode(), response=True)
                    item["round_trip_ms"] = round((time.perf_counter()-started)*1000, 2)
                    record["events"].append(item)
                # A malformed command must be rejected without producing an event.
                rejected = False
                try:
                    await client.write_gatt_char(RX, b"TEST:9", response=True)
                except Exception:
                    rejected = True
                assert rejected, "Invalid button command was accepted"
                record["invalid_command_rejected"] = rejected
                assert not errors, errors
                await client.stop_notify(TX)
            report["rounds"].append(record)
            print(json.dumps(record, ensure_ascii=False), flush=True)
            await asyncio.sleep(0.7)
        report["passed"] = True
    except Exception as exc:
        report["passed"] = False
        report["error"] = repr(exc)
        raise
    finally:
        report["finished"] = datetime.now().astimezone().isoformat()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=3)
    arguments = parser.parse_args()
    asyncio.run(main(arguments.rounds))
