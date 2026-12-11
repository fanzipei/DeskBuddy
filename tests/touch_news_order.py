"""Test unread-first navigation and replay using owned news, preserving user data."""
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
from tests.touch_companion_device import image_from_frame
from tests.test_briefs import BRIEF


async def main(address,port):
    async def connect():
        client=BleakClient(address,timeout=15,winrt={'use_cached_services':False})
        await client.connect();p=Protocol(client,lambda value:None);await p.start()
        return client,p
    client,p=await connect()
    before=original=None;checks=[]
    own=[RSS_ID_BASE+int(uuid.uuid4().hex[:12],16) for _ in range(6)]
    report_path=ROOT/'logs/news-unread-device-tests.json'
    owned_path=ROOT/'logs/news-unread-owned-news-ids.json'
    previous=set()
    for path in (owned_path,report_path):
        if path.exists():
            value=json.loads(path.read_text(encoding='utf8'))
            previous.update(value if isinstance(value,list) else value.get('owned_news_ids',[]))
    owned_path.write_text(json.dumps(sorted(previous|set(own))),encoding='utf8')
    report_path.write_text(json.dumps({'passed':False,'owned_news_ids':own},indent=2),encoding='utf8')
    async def request(operation):
        reply=await p.request(operation,timeout=90);assert reply.get('ok'),reply;return reply
    async def navigate(action):
        await request({'op':'navigate','action':action});await asyncio.sleep(.12)
    async def state():return await request({'op':'state'})
    async def publish(indices,stage_only=False):
        items=[{'id':own[i],'title':f'[测试] 未读优先 {i+1}','domain':'example.org',
                'summary':BRIEF,'summary_basis':'article','time':int(time.time()),'pinned':False} for i in indices]
        pinned=sum(item['pinned'] for item in original['items'])
        if stage_only:
            token=uuid.uuid4().hex
            await request({'op':'news_begin','token':token,'count':len(items),'limit':max(original['limit'],len(items)+pinned),'updated':int(time.time())})
            for offset in range(0,len(items),5):
                await request({'op':'news_chunk','token':token,'offset':offset,'items':items[offset:offset+5]})
            return token
        reply=await p.sync_news({'items':items,'limit':max(original['limit'],len(items)+pinned),'updated':int(time.time())})
        assert reply.get('ok'),reply
        if (await state()).get('news_arrival_pending'):await navigate('dismiss_news_alert')
    async def select_unread(identifier):
        for _ in range(52):
            if (await state())['current_news_id']==identifier:return
            await navigate('item_next')
        raise AssertionError('Unread fixture not reached')
    try:
        before=await state();assert not before['reminder_active'] and not before.get('news_arrival_pending')
        original=await request({'op':'news_get'})
        pins={item['id'] for item in original['items'] if item['pinned']}
        assert pins.issubset(set(before['news_read_ids'])),'Unviewed personal pins preserved; skip draining them in test'
        (ROOT/'logs/news-unread-device-before.json').write_text(json.dumps({'state':before,'news':original},ensure_ascii=False,indent=2),encoding='utf8')
        await navigate('news')
        await publish([1]);await select_unread(own[1]);await navigate('open')
        await publish([3]);await select_unread(own[3]);await navigate('open')
        await publish([0,1,2,3])
        current=await state();assert current['current_news_id']==own[3] and current['news_unread_count']==2
        await navigate('item_next');assert (await state())['current_news_id']==own[0]
        await navigate('item_next');assert (await state())['current_news_id']==own[2]
        checks.append('next skips previously read news and pins, including list wrap')
        await navigate('controls');await navigate('focus')
        await navigate('item_next')
        current=await state()
        assert current['news_replay_pending'] and current['current_news_id']==own[2] and current['news_unread_count']==0
        image_from_frame(await request({'op':'frame_get'})).save(ROOT/'logs/news-unread-replay-notice.png')
        await asyncio.sleep(2)
        current=await state()
        assert not current['news_replay_pending'] and current['news_replaying'] and current['current_news_id']==own[3]
        await navigate('item_next');assert not (await state())['news_replay_pending']
        checks.append('last unread shows a brief notice before replay; continued replay does not repeat the notice')
        await publish([2,0,3,1,4])
        await navigate('item_next');assert (await state())['current_news_id']==own[4]
        token=await publish([3,2,4,0,1,5],stage_only=True)
        await navigate('item_next');assert (await state())['news_replay_pending']
        # A refresh during the notice must still prefer newly arrived unread F.
        await request({'op':'news_commit','token':token})
        assert (await state())['news_arrival_pending']
        await navigate('dismiss_news_alert');await navigate('item_next')
        current=await state();assert current['current_news_id']==own[5] and current['news_unread_count']==1
        checks.append('refresh/reorder preserves IDs; a new unread arrival interrupts replay and wins next selection')
        await navigate('open')
        saved_read=set((await state())['news_read_ids'])
        await client.disconnect()
        reset='import esptool,time\nd=esptool.detect_chip(PORT,baud=115200)\nd.hard_reset()\ntime.sleep(3)\nd._port.close()'.replace('PORT',repr(port))
        subprocess.run([str(sdk_python_path()/'Scripts/python.exe'),'-c',reset],cwd=ROOT,check=True,timeout=30,capture_output=True)
        await asyncio.sleep(2);client,p=await connect()
        assert set((await state())['news_read_ids'])==saved_read
        checks.append('read history survives hardware reset')
    finally:
        if not client.is_connected:client,p=await connect()
        if original:
            reply=await p.sync_news({'items':original['items'],'limit':original['limit'],'updated':original['updated']})
            assert reply.get('ok'),reply
            if (await state()).get('news_arrival_pending') and not before.get('news_arrival_pending'):
                await navigate('dismiss_news_alert')
        if before:
            await request({'op':'mode','mode':before['mode']})
            final=await state()
            assert final['notes']==before['notes'] and final['display']==before['display']
            assert final['news_meta']==before['news_meta']
            assert set(final['news_read_ids'])==set(before['news_read_ids'])
            checks.append('personal notes/news/pins/settings/read history restored; only owned fixture feedback needs exclusion')
        await client.disconnect()
        report={'passed':len(checks)==5,'checks':checks,'owned_news_ids':own,'notes_preserved':len(before['notes']) if before else None}
        report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    assert report['passed'],report
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--address',required=True);parser.add_argument('--port',required=True)
    args=parser.parse_args();asyncio.run(main(args.address,args.port))
