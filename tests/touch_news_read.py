"""Real-device read-marker acceptance; preserves personal content and feedback."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
import time
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from bleak import BleakClient
from pc.protocol import Protocol
from pc.news_feeds import RSS_ID_BASE
from pc.news_preferences import NewsPreferences
from tests.test_briefs import BRIEF
from tests.touch_companion_device import image_from_frame


async def main(address):
    own=RSS_ID_BASE+int(uuid.uuid4().hex[:12],16)
    path=ROOT/'logs/news-read-owned-news-ids.json'
    previous=json.loads(path.read_text(encoding='utf8')) if path.exists() else []
    path.write_text(json.dumps(previous+[own]),encoding='utf8')
    checks=[];before=original=None
    async with BleakClient(address,timeout=15) as client:
        p=Protocol(client,lambda value:None);await p.start()
        async def request(value):
            result=await p.request(value,timeout=90);assert result.get('ok'),result;return result
        async def state():return await request({'op':'state'})
        async def navigate(action):
            await request({'op':'navigate','action':action});await asyncio.sleep(.12)
        async def capture(name):
            image_from_frame(await request({'op':'frame_get'})).save(ROOT/f'logs/news-read-{name}.png')
        try:
            before=await state();original=await request({'op':'news_get'})
            assert not before['reminder_active'] and not before['news_arrival_pending']
            assert all(i['id'] in before['news_read_ids'] for i in original['items'] if i['pinned'])
            (ROOT/'logs/news-read-test-before.json').write_text(json.dumps({'state':before,'news':original},ensure_ascii=False,indent=2),encoding='utf8')
            fixture={'id':own,'title':'[测试 | 阅读标记]\n新闻第一行显示阅读状态','domain':'example.org',
                     'time':int(time.time()),'summary':BRIEF*2,'summary_basis':'article','pinned':False}
            result=await p.sync_news({'items':[fixture],'limit':original['limit'],'updated':int(time.time())})
            assert result.get('ok'),result
            if (await state())['news_arrival_pending']:await navigate('dismiss_news_alert')
            await navigate('news')
            if (await state())['current_news_id']!=own:await navigate('item_next')
            current=await state();assert current['current_news_id']==own and not current['current_news_read']
            await navigate('controls');await capture('unread-controls')
            await navigate('focus');await capture('unread-fullscreen')
            checks.append('fresh item is unread in controls and fullscreen')
            await navigate('controls');await navigate('scroll_down')
            scrolled=await state();assert scrolled['touch']['scroll_y']>0
            await navigate('open')
            read=await state();assert read['current_news_read']
            assert read['touch']['scroll_y']==scrolled['touch']['scroll_y']
            assert read['touch']['line_breaks_hash']==scrolled['touch']['line_breaks_hash']
            checks.append('opening marks read without resetting scroll position or line wraps')
            await navigate('scroll_up');await capture('read-controls')
            await navigate('focus');await capture('read-fullscreen')
        finally:
            if original:
                result=await p.sync_news({'items':original['items'],'limit':original['limit'],'updated':original['updated']})
                assert result.get('ok'),result
            if before:
                if (await state())['news_arrival_pending'] and not before['news_arrival_pending']:
                    await navigate('dismiss_news_alert')
                await request({'op':'mode','mode':before['mode']})
                await navigate('controls')
                if before['touch']['focus']:await navigate('focus')
                final=await state()
                assert final['notes']==before['notes'] and final['display']==before['display']
                assert final['news_meta']==before['news_meta'] and final['news_read_ids']==before['news_read_ids']
                assert final['news_arrival_count']==before['news_arrival_count']
                checks.append('personal notes/news/pins/read state/settings and notification count preserved')
            # Retain genuine user feedback, excluding only this test's owned IDs.
            journal=await request({'op':'news_feedback_get'})
            prefs=NewsPreferences(ROOT/'data');owned=set(json.loads(path.read_text(encoding='utf8')))
            for item in journal['items']:
                if item['id'] not in owned:prefs.record(item,address)
            if journal['items']:await request({'op':'news_feedback_ack','seq':max(i['seq'] for i in journal['items'])})
    report={'passed':len(checks)==3,'checks':checks,'owned_news_id':own}
    (ROOT/'logs/news-read-device-tests.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    assert report['passed'],report
    print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--address',required=True)
    asyncio.run(main(parser.parse_args().address))
