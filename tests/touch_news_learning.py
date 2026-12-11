"""Real-device feedback journal test using owned news fixtures, never personal notes."""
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


async def connect(address):
    client=BleakClient(address,timeout=15,winrt={'use_cached_services':False})
    await client.connect()
    protocol=Protocol(client,lambda value:None);await protocol.start()
    return client,protocol


async def main(address,port):
    client,p=await connect(address)
    before=None;original=None;own=[];records=[];checks=[]
    async def request(operation):
        reply=await p.request(operation,timeout=90);assert reply.get('ok'),reply
        return reply
    async def navigate(action,identity=None):
        packet={'op':'navigate','action':action}
        if identity:packet['identity']=identity
        await request(packet);await asyncio.sleep(.15)
    async def select(identifier):
        await navigate('news')
        for _ in range(52):
            state=await request({'op':'state'})
            if state['current_news_id']==identifier:return
            await navigate('item_next')
        raise AssertionError('Owned news fixture is not reachable')
    try:
        before=await request({'op':'state'})
        assert before['news_feedback_supported'] and not before['reminder_active']
        assert not before.get('news_arrival_pending'),'Preserve an outstanding user notification'
        original=await request({'op':'news_get'})
        assert len(original['items'])+2<=50
        (ROOT/'logs/news-learning-device-before.json').write_text(json.dumps({'state':before,'news':original},ensure_ascii=False,indent=2),encoding='utf8')
        for index in range(2):
            identifier=RSS_ID_BASE+int(uuid.uuid4().hex[:12],16);own.append(identifier)
        fixtures=[{'id':identifier,'title':f'[测试] 新闻反馈 {index+1}，仅供程序验证',
                   'domain':'example.org','summary':BRIEF,'summary_basis':'article','time':int(time.time()),'pinned':False}
                  for index,identifier in enumerate(own)]
        reply=await p.sync_news({'updated':int(time.time()),'limit':max(original['limit'],len(original['items'])+2),'items':fixtures+original['items']})
        assert reply.get('ok'),reply
        if (await request({'op':'state'})).get('news_arrival_pending'):await navigate('dismiss_news_alert')
        await select(own[0]);await navigate('controls');await navigate('focus')
        await navigate('swipe_next')
        await select(own[0]);await navigate('pin');await navigate('pin') # Unpin is neutral.
        await navigate('open') # The custom client does not open an actual browser.
        await navigate('gesture_delete','news:'+str(own[0]))
        state=await request({'op':'state'});assert state['touch']['delete_confirmation']
        first=await request({'op':'news_feedback_get'})
        relevant=[record for record in first['items'] if record['id'] in own]
        assert [record['kind'] for record in relevant]==['browsed','pinned','opened']
        await navigate('cancel')
        assert not (await request({'op':'state'}))['touch']['delete_confirmation']
        await navigate('gesture_delete','news:'+str(own[0]));await navigate('confirm_delete')
        records=(await request({'op':'news_feedback_get'}))['items']
        relevant=[record for record in records if record['id'] in own]
        assert [record['kind'] for record in relevant]==['browsed','pinned','opened','deleted']
        assert all(record['title'].startswith('[测试]') for record in relevant)
        checks.append('only real swipe/pin/open/confirmed-delete create exact feedback; unpin/cancel stay neutral')
        await select(own[1]);await navigate('focus')
        if not (await request({'op':'state'}))['touch']['focus']:await navigate('focus')
        image_from_frame(await request({'op':'frame_get'})).save(ROOT/'logs/news-learning-device-reading.png')
        await client.disconnect()
        reset="""import esptool,time
device=esptool.detect_chip(PORT,baud=115200)
device.hard_reset()
time.sleep(3)
device._port.close()
""".replace('PORT',repr(port))
        subprocess.run([str(sdk_python_path()/'Scripts/python.exe'),'-c',reset],cwd=ROOT,check=True,timeout=30,capture_output=True)
        await asyncio.sleep(2)
        client,p=await connect(address)
        restored=(await request({'op':'news_feedback_get'}))['items']
        assert [record for record in restored if record['id'] in own]==relevant
        checks.append('feedback journal survives hardware reset before PC acknowledgement')
        records=restored
    finally:
        if not client.is_connected:client,p=await connect(address)
        if original:
            reply=await p.sync_news({'updated':original['updated'],'limit':original['limit'],'items':original['items']})
            assert reply.get('ok'),reply
            if (await request({'op':'state'})).get('news_arrival_pending') and not before.get('news_arrival_pending'):
                await navigate('dismiss_news_alert')
        if before:
            await request({'op':'mode','mode':before['mode']})
            final=await request({'op':'state'})
            assert final['notes']==before['notes'] and final['display']==before['display']
            items=(await request({'op':'news_get'}))['items']
            assert items==original['items']
            checks.append('personal notes, actual news, display settings and mode restored; no fake feedback trained')
        await client.disconnect()
        report={'passed':len(checks)==3,'checks':checks,'owned_news_ids':own,'journal':records,'notes_preserved':len(before['notes']) if before else 0}
        (ROOT/'logs/news-learning-device-tests.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    assert report['passed'],report
    print(json.dumps({key:value for key,value in report.items() if key not in ('journal','owned_news_ids')},ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--address',required=True);parser.add_argument('--port',required=True)
    args=parser.parse_args();asyncio.run(main(args.address,args.port))
