"""Verify RTC and content after a physical reset; no content mutation."""
import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from bleak import BleakClient
from pc.protocol import Protocol
from tests.device_target import sdk_python_path

ROOT=Path(__file__).resolve().parents[1]


async def read(address):
    async with BleakClient(address,timeout=15,winrt={'use_cached_services':False}) as client:
        protocol=Protocol(client,lambda value:None); await protocol.start()
        state=await protocol.request({'op':'state'})
        assert state['ok'] and state['hardware']=='waveshare-touch-lcd-3.49-v2'
        return state


async def main(address,port):
    before=await read(address)
    reset="""import esptool,time,pathlib
device=esptool.detect_chip(PORT,baud=115200)
serial=device._port
serial.timeout=.2
device.hard_reset()
end=time.monotonic()+8
data=bytearray()
while time.monotonic()<end:
 data.extend(serial.read(16384))
serial.close()
pathlib.Path('logs/touch349-companion-reboot-serial.log').write_bytes(data)
""".replace('PORT',repr(port))
    subprocess.run([str(sdk_python_path()/'Scripts/python.exe'),'-c',reset],cwd=ROOT,check=True,timeout=30,capture_output=True)
    await asyncio.sleep(1)
    after=await read(address)
    assert before['notes']==after['notes'],'Notes changed after reset'
    assert before['news_meta']==after['news_meta'],'News changed after reset'
    assert before['display']==after['display'],'Display changed after reset'
    assert after['clock']['source']=='rtc',after['clock']
    assert abs(after['clock']['unix']-time.time())<4,after['clock']
    report={'passed':True,'notes_preserved':len(after['notes']),'news_preserved':after['news_count'],
            'clock':after['clock']}
    (ROOT/'logs/touch349-companion-reboot-test.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--address',required=True); parser.add_argument('--port',required=True)
    args=parser.parse_args(); asyncio.run(main(args.address,args.port))
