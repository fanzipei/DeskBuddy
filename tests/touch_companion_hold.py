"""Exercise guarded hold-swipe actions over BLE without touching personal items."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
import time
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from bleak import BleakClient
from pc.protocol import Protocol
from tests.touch_companion_device import image_from_frame

ROOT=Path(__file__).resolve().parents[1]


async def main(address):
    events=[];owned=[];checks=[];initial=None
    async with BleakClient(address,timeout=15,winrt={'use_cached_services':False}) as client:
        p=Protocol(client,events.append);await p.start()
        async def request(operation):
            reply=await p.request(operation,timeout=90);assert reply.get('ok'),reply
            return reply
        async def navigate(action,identity=None):
            operation={'op':'navigate','action':action}
            if identity is not None:operation['identity']=identity
            await request(operation);await asyncio.sleep(.15)
        async def select(identifier):
            await request({'op':'mode','mode':0})
            for _ in range(21):
                state=await request({'op':'state'})
                if state['current_note_id']==identifier:return
                await navigate('item_next')
            raise AssertionError('Test note not found')
        try:
            initial=await request({'op':'state'})
            assert not initial['reminder_active'] and len(initial['notes'])+2<=initial['note_limit']
            for text in ('【触屏手势测试】\n这条用于检查发送与阅读位置。','【可删除的手势测试】\n全屏按住约0.6秒，右滑发送，左滑删除。'):
                identifier='hold-'+uuid.uuid4().hex[:30];owned.append(identifier)
                await request({'op':'add','id':identifier,'text':text,'created':int(time.time())})
            await select(owned[1]);await navigate('controls');await navigate('focus')
            state=await request({'op':'state'});assert state['touch']['focus']
            assert 0<state['touch']['full_guard_remaining_ms']<=2000
            assert state['touch']['double_tap_ms']==700
            await asyncio.sleep(2.1)
            state=await request({'op':'state'})
            assert state['touch']['focus'] and state['touch']['full_guard_remaining_ms']==0
            checks.append('fullscreen starts with a two-second tap-exit guard and expires while staying fullscreen')
            count=len(state['notes']);before=len(events)
            await navigate('gesture_open','note:'+owned[0])
            await navigate('gesture_delete','note:'+owned[0])
            state=await request({'op':'state'})
            assert len(state['notes'])==count and not any(e.get('event') in ('open_note','note_deleted') for e in events[before:])
            await navigate('gesture_delete')
            assert len((await request({'op':'state'}))['notes'])==count
            checks.append('missing/stale gesture identities cannot open or delete another item')
            await navigate('gesture_open','note:'+owned[1])
            assert any(e.get('event')=='open_note' and e.get('id')==owned[1] for e in events)
            assert (await request({'op':'state'}))['touch']['focus']
            image_from_frame(await request({'op':'frame_get'})).save(ROOT/'logs/touch349-hold-open.png')
            await navigate('gesture_delete','note:'+owned[1])
            state=await request({'op':'state'})
            assert len(state['notes'])==count and state['touch']['delete_confirmation']
            assert not any(e.get('event')=='note_deleted' and e.get('id')==owned[1] for e in events)
            image_from_frame(await request({'op':'frame_get'})).save(ROOT/'logs/touch349-hold-delete-confirmation.png')
            await navigate('cancel');await navigate('confirm_delete')
            state=await request({'op':'state'})
            assert len(state['notes'])==count and not state['touch']['delete_confirmation']
            await navigate('gesture_delete','note:'+owned[1])
            await select(owned[0]);await navigate('confirm_delete')
            assert len((await request({'op':'state'}))['notes'])==count
            await select(owned[1]);await navigate('gesture_delete','note:'+owned[1])
            await navigate('confirm_delete')
            state=await request({'op':'state'})
            assert owned[1] not in {n['id'] for n in state['notes']}
            assert state['touch']['focus'] and not state['touch']['delete_confirmation']
            assert any(e.get('event')=='note_deleted' and e.get('id')==owned[1] for e in events)
            await select(owned[0])
            image_from_frame(await request({'op':'frame_get'})).save(ROOT/'logs/touch349-hold-deleted.png')
            checks.append('note swipe requires confirmation; cancel and changed target preserve content; confirmed deletion emits exact PC event and keeps fullscreen')
            await navigate('news');state=await request({'op':'state'})
            if state['news_count']:
                article=state['current_news_id']
                await navigate('gesture_open','news:'+str(article))
                assert any(e.get('event')=='open_news' and e.get('id')==article for e in events)
                checks.append('guarded news send emits existing open-browser event')
                await navigate('gesture_delete','news:'+str(article))
                news_state=await request({'op':'state'})
                assert news_state['touch']['delete_confirmation'] and news_state['news_meta']==initial['news_meta']
                await navigate('cancel');await navigate('confirm_delete')
                news_state=await request({'op':'state'})
                assert not news_state['touch']['delete_confirmation'] and news_state['news_meta']==initial['news_meta']
                checks.append('news swipe also requires confirmation; cancel preserves all real news')
        finally:
            if initial:
                for identifier in owned:
                    reply=await p.request({'op':'delete','id':identifier})
                    assert reply.get('ok') or reply.get('error')=='not_found'
                await request({'op':'mode','mode':initial['mode']})
                final=await request({'op':'state'})
                assert final['notes']==initial['notes'] and final['news_meta']==initial['news_meta']
                checks.append('all temporary notes removed; personal notes and news preserved')
    result={'passed':True,'checks':checks,'personal_notes_preserved':len(initial['notes'])}
    (ROOT/'logs/touch349-hold-device-tests.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--address',required=True)
    asyncio.run(main(parser.parse_args().address))
