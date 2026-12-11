"""Persistent new-news popup checks on owned fixtures; restores personal state."""
import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from bleak import BleakClient
from pc.protocol import Protocol
from pc.news_feeds import RSS_ID_BASE
from tests.device_target import sdk_python_path
from tests.test_briefs import BRIEF
from tests.touch_companion_device import image_from_frame


async def main(address,port):
    async def connect():
        client=BleakClient(address,timeout=15,winrt={'use_cached_services':False})
        await client.connect();p=Protocol(client,lambda value:None);await p.start()
        return client,p
    client,p=await connect();before=original=None;checks=[]
    own=[RSS_ID_BASE+int(uuid.uuid4().hex[:12],16) for _ in range(7)]
    report_path=ROOT/'logs/news-arrival-device-tests.json'
    owned_path=ROOT/'logs/news-arrival-owned-news-ids.json'
    known=set(json.loads(owned_path.read_text(encoding='utf8'))) if owned_path.exists() else set()
    owned_path.write_text(json.dumps(sorted(known|set(own))),encoding='utf8')
    report_path.write_text(json.dumps({'passed':False,'owned_news_ids':own}),encoding='utf8')
    async def request(value):
        reply=await p.request(value,timeout=90);assert reply.get('ok'),reply;return reply
    async def state():return await request({'op':'state'})
    async def navigate(action):
        await request({'op':'navigate','action':action});await asyncio.sleep(.12)
    async def publish(indices):
        fixtures=[{'id':own[i],'title':f'[测试] 新新闻提醒 {i+1}','summary':BRIEF,'summary_basis':'article',
                   'domain':'example.org','time':int(time.time()),'pinned':False} for i in indices]
        reply=await p.sync_news({'items':fixtures,'limit':max(original['limit'],len(fixtures)+sum(n['pinned'] for n in original['items'])),
                                 'updated':int(time.time())})
        assert reply.get('ok'),reply
    try:
        before=await state();assert not before['reminder_active'] and not before['news_arrival_pending']
        original=await request({'op':'news_get'})
        pins={n['id'] for n in original['items'] if n['pinned']}
        assert pins.issubset(set(before['news_read_ids'])),'Preserve unviewed personal pins; do not consume them for this test'
        (ROOT/'logs/news-arrival-device-before.json').write_text(json.dumps({'state':before,'news':original},ensure_ascii=False,indent=2),encoding='utf8')
        await navigate('news');await publish([0,1])
        if (await state())['news_arrival_pending']:await navigate('dismiss_news_alert')
        while (await state())['news_unread_count']:
            await navigate('item_next')
            current=await state();assert current['current_news_id'] in own
            await navigate('open')
        await navigate('controls')
        saved=await state()
        await publish([0,1,2])
        current=await state()
        assert current['news_arrival_pending'] and current['touch']['news_alert_visible'] and current['news_unread_count']==1
        assert current['news_arrival_count']==1
        assert current['current_news_id']==saved['current_news_id']
        image_from_frame(await request({'op':'frame_get'})).save(ROOT/'logs/news-arrival-popup.png')
        for action in ('item_next','swipe_next','pin','controls'):
            await navigate(action)
        current=await state()
        assert current['current_news_id']==saved['current_news_id'] and current['news_unread_count']==1
        await asyncio.sleep(10.5)
        current=await state()
        assert current['news_arrival_pending'] and current['touch']['news_alert_visible']
        assert not current['touch']['focus'] and not current['touch']['auto_scroll']
        checks.append('caught-up to fresh unread opens a persistent popup; navigation underneath and automatic fullscreen/scroll are paused')
        await publish([0,1,2,3]);await publish([3,2,1,0])
        current=await state()
        assert current['news_arrival_pending'] and current['touch']['news_alert_visible'] and current['news_unread_count']==2
        assert current['news_arrival_count']==2
        await publish([0,1,3,4]) # C leaves the active list, E arrives: cumulative count must still increase.
        assert (await state())['news_arrival_count']==3
        await publish([0,1,2,3,4]) # C returns: must not count it again.
        assert (await state())['news_arrival_count']==3
        image_from_frame(await request({'op':'frame_get'})).save(ROOT/'logs/news-arrival-popup-accumulated.png')
        checks.append('additional new IDs accumulate 1/2/3 in the same popup; repeats and reappearing stories do not count again')
        await client.disconnect()
        reset='import esptool,time\nd=esptool.detect_chip(PORT,baud=115200)\nd.hard_reset()\ntime.sleep(3)\nd._port.close()'.replace('PORT',repr(port))
        subprocess.run([str(sdk_python_path()/'Scripts/python.exe'),'-c',reset],cwd=ROOT,check=True,timeout=30,capture_output=True)
        await asyncio.sleep(2);client,p=await connect()
        current=await state();assert current['news_arrival_pending'] and current['touch']['news_alert_visible']
        assert current['news_arrival_count']==3
        await navigate('dismiss_news_alert')
        current=await state();assert not current['news_arrival_pending'] and not current['touch']['news_alert_visible']
        assert current['news_unread_count']==3 and current['news_arrival_count']==0
        await publish([0,1,2,3,4]);assert not (await state())['news_arrival_pending']
        checks.append('popup survives reboot; explicit acknowledgement clears it without reading or opening any news')
        current=await state()
        if current['current_news_id'] in current['news_read_ids']:
            await navigate('item_next')
        await navigate('open')
        assert (await state())['news_unread_count']==2
        await publish([0,1,2,3,4,5]);assert not (await state())['news_arrival_pending']
        checks.append('further arrivals while unread news already exists do not repeatedly interrupt reading')
        while (await state())['news_unread_count']:
            await navigate('item_next')
            assert (await state())['current_news_id'] in own
            await navigate('open')
        await publish([0,1,2,3,4,5,6]);assert (await state())['news_arrival_pending']
        assert (await state())['news_arrival_count']==1
        await navigate('dismiss_news_alert')
        checks.append('a later completed reading cycle re-arms the next new-news notification')
    finally:
        if not client.is_connected:client,p=await connect()
        if original:
            reply=await p.sync_news({'items':original['items'],'limit':original['limit'],'updated':original['updated']})
            assert reply.get('ok'),reply
        if before:
            if not before['news_arrival_pending'] and (await state())['news_arrival_pending']:
                await navigate('dismiss_news_alert') # Only undo the notification induced by fixture restoration.
            await request({'op':'mode','mode':before['mode']})
            final=await state()
            assert final['notes']==before['notes'] and final['display']==before['display']
            assert final['news_meta']==before['news_meta'] and set(final['news_read_ids'])==set(before['news_read_ids'])
            checks.append('personal notes/news/pins/read progress and notification state restored')
        await client.disconnect()
        report={'passed':len(checks)==6,'checks':checks,'owned_news_ids':own,'notes_preserved':len(before['notes']) if before else None}
        report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    assert report['passed'],report
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--address',required=True);parser.add_argument('--port',required=True)
    args=parser.parse_args();asyncio.run(main(args.address,args.port))
