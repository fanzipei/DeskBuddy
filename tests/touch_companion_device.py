"""Non-destructive real-device acceptance for the Touch349 companion port."""
import argparse
import asyncio
from datetime import datetime
import json
from pathlib import Path
import sys
import time
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from bleak import BleakClient
from PIL import Image, ImageChops, ImageFilter
from pc.protocol import Protocol

ROOT=Path(__file__).resolve().parents[1]


def image_from_frame(frame):
    assert frame['format']=='rgb565-rle'
    raw=frame['pixels']; pixels=[]
    for offset in range(0,len(raw),8):
        length=int(raw[offset:offset+4],16); color=int(raw[offset+4:offset+8],16)
        rgb=((color>>11)*255//31,((color>>5)&63)*255//63,(color&31)*255//31)
        pixels.extend([rgb]*length)
    assert len(pixels)==frame['width']*frame['height']
    image=Image.new('RGB',(frame['width'],frame['height'])); image.putdata(pixels)
    return image


async def main(address):
    checks=[]; events=[]; owned=[]; initial=None; display=None; schedules=None
    report={'passed':False,'checks':checks}
    async with BleakClient(address,timeout=15,winrt={'use_cached_services':False}) as client:
        p=Protocol(client,events.append); await p.start()

        async def request(operation):
            result=await p.request(operation,timeout=90)
            assert result.get('ok'),result
            return result

        async def navigate(action):
            await request({'op':'navigate','action':action})
            await asyncio.sleep(.12)

        async def capture(name):
            frame=await request({'op':'frame_get'})
            image=image_from_frame(frame)
            assert image.size==(640,172)
            image.save(ROOT/f'logs/touch349-companion-{name}.png')
            return image

        async def select_note(identifier):
            await request({'op':'mode','mode':0})
            for _ in range(21):
                state=await request({'op':'state'})
                if state.get('current_note_id')==identifier: return
                await navigate('item_next')
            raise AssertionError('Fixture note not reachable')

        try:
            initial=await request({'op':'state'})
            assert initial['hardware']=='waveshare-touch-lcd-3.49-v2'
            assert len(initial['notes'])+2<=initial['note_limit'],'No free fixture slots; no user notes changed'
            assert not initial['reminder_active'],'User reminder is active'
            display={key:initial['display'][key] for key in ('theme','show_hints','font_size','line_spacing')}
            await request({'op':'time_sync','unix':int(time.time())})
            for index,value in enumerate(('中英文触屏迁移测试。正文完整分页，左右滑动阅读。\n'*28,'临时操作测试：置顶、取消和删除确认。')):
                note_id='t349-'+uuid.uuid4().hex[:30]; owned.append(note_id)
                result=await request({'op':'add','id':note_id,'text':value,'created':int(time.time())+index})
                assert not result.get('evicted')
            checks.append('fragmented long UTF-8 note preserved without eviction')
            await navigate('pin')
            assert any(e.get('event')=='note_pinned' and e.get('id')==owned[1] for e in events)
            await navigate('menu'); assert (await request({'op':'state'}))['touch']['menu']
            await navigate('delete')
            state=await request({'op':'state'}); assert state['touch']['delete_confirmation'] and len(state['notes'])==len(initial['notes'])+2
            await capture('delete-confirmation')
            await navigate('cancel'); await navigate('confirm_delete')
            assert len((await request({'op':'state'}))['notes'])==len(initial['notes'])+2
            await navigate('delete'); await navigate('confirm_delete')
            assert owned[1] not in [n['id'] for n in (await request({'op':'state'}))['notes']]
            checks.append('pin event, delete confirmation, cancel, and confirmed deletion')
            await select_note(owned[0])
            await request({'op':'display_config','theme':'light','font_size':16,'line_spacing':4})
            await navigate('controls')
            normal=(await request({'op':'state'}))['touch']
            assert normal['text_zoom']==172 and normal['layout_width']==616
            light=await capture('reading-light')
            actual=light.crop((81,34,495,139)).convert('L').point(lambda p:255 if p<200 else 0)
            assert actual.histogram()[255]>250,'scaled body is blank'
            await navigate('controls')
            await asyncio.sleep(9)
            assert not (await request({'op':'state'}))['touch']['focus']
            await asyncio.sleep(1.4)
            state=await request({'op':'state'})
            assert state['touch']['focus'] and state['touch']['scroll_max']>0,state['touch']
            assert state['touch']['text_zoom']==256
            assert state['touch']['line_breaks_hash']==normal['line_breaks_hash']
            assert state['touch']['line_count']==normal['line_count']
            assert state['touch']['content_height']==normal['content_height']
            assert state['touch']['scroll_y']==0,state['touch']
            assert state['touch']['auto_focus_after_ms']==10000
            assert state['touch']['start_hold_ms']==5000 and state['touch']['bottom_hold_ms']==12000
            await asyncio.sleep(2)
            assert (await request({'op':'state'}))['touch']['scroll_y']==0,'initial five-second hold skipped'
            focus=await capture('focus')
            expected=focus.crop((12,8,628,164)).resize((414,105),Image.Resampling.BILINEAR).convert('L').point(lambda p:255 if p<200 else 0)
            actual_count=actual.histogram()[255]; expected_count=expected.histogram()[255]
            near_expected=ImageChops.multiply(actual,expected.filter(ImageFilter.MaxFilter(3)))
            near_actual=ImageChops.multiply(expected,actual.filter(ImageFilter.MaxFilter(3)))
            assert near_expected.histogram()[255]/actual_count>.95,'normal glyphs moved relative to full-page layout'
            assert near_actual.histogram()[255]/expected_count>.95,'full-page content is missing from scaled view'
            state=await request({'op':'state'})
            await asyncio.sleep(state['touch']['hold_remaining_ms']/1000+1)
            state=await request({'op':'state'})
            assert state['touch']['scroll_y']>0 and state['current_note_id']==owned[0],state['touch']
            assert state['touch']['auto_scroll_px_s']==10
            assert state['touch']['playback']=='forward-loop'
            before=state['touch']['scroll_y']
            await navigate('scroll_down')
            manual=(await request({'op':'state'}))['touch']['scroll_y']
            assert manual>=before+35,(before,manual)
            await asyncio.sleep(1)
            assert (await request({'op':'state'}))['touch']['scroll_y']==manual,'manual interaction did not pause autoplay'
            await navigate('controls')
            scaled=(await request({'op':'state'}))['touch']
            assert scaled['scroll_y']==manual and scaled['text_zoom']==172
            await capture('scaled-position')
            await navigate('focus')
            same=(await request({'op':'state'}))['touch']
            assert same['scroll_y']==manual and same['line_breaks_hash']==scaled['line_breaks_hash']
            while True:
                await navigate('scroll_down')
                state=await request({'op':'state'})
                if state['touch']['scroll_y']==state['touch']['scroll_max']: break
            bottom=state['touch']['scroll_y']
            await asyncio.sleep(10.5)
            state=await request({'op':'state'})
            assert state['touch']['scroll_y']==bottom and state['touch']['auto_direction']==1
            await asyncio.sleep(1.8)
            state=await request({'op':'state'})
            assert state['touch']['scroll_y']==0 and state['touch']['auto_direction']==1,state['touch']
            await asyncio.sleep(3)
            state=await request({'op':'state'})
            assert state['touch']['scroll_y']==0,'restart five-second hold skipped'
            await asyncio.sleep(state['touch']['hold_remaining_ms']/1000+1)
            assert (await request({'op':'state'}))['touch']['scroll_y']>0
            await navigate('controls'); assert not (await request({'op':'state'}))['touch']['focus']
            await navigate('menu'); await asyncio.sleep(10.5)
            state=await request({'op':'state'})
            assert state['touch']['menu'] and not state['touch']['focus'],'idle hid an open menu'
            await navigate('cancel')
            checks.append('10-second fullscreen, initial/repeated five-second hold, twelve-second bottom dwell, forward-only loop, continuous scroll, manual/popup pause')
            await navigate('theme')
            assert any(e.get('event')=='display_changed' and e.get('theme')=='dark' for e in events)
            dark=await capture('reading-dark')
            assert light.getpixel((475,134))!=dark.getpixel((475,134))
            pages={}
            for size in (12,16,24,32):
                await request({'op':'display_config','font_size':size})
                state=await request({'op':'state'}); pages[size]=state['content_pages']
            assert pages[32]>=pages[12] and pages[32]>1
            await request({'op':'display_config','font_size':16})
            await navigate('font_up'); assert (await request({'op':'state'}))['display']['font_size']==24
            await navigate('font_down'); assert (await request({'op':'state'}))['display']['font_size']==16
            await navigate('scroll_up')
            while (await request({'op':'state'}))['touch']['scroll_y']:
                await navigate('scroll_up')
            await navigate('next'); assert (await request({'op':'state'}))['page']==1
            await navigate('previous'); assert (await request({'op':'state'}))['page']==0
            current=(await request({'op':'state'}))['current_note_id']
            await navigate('item_next'); assert (await request({'op':'state'}))['current_note_id']!=current
            await navigate('item_previous'); assert (await request({'op':'state'}))['current_note_id']==current
            checks.append('actual RGB frames, four font sizes, theme events, physical-style paging and direct item navigation')
            # Exercise a PC-open event without opening another application.
            await navigate('open')
            assert any(e.get('event')=='open_note' and e.get('id')==owned[0] for e in events)
            await navigate('news'); assert (await request({'op':'state'}))['mode']==1
            await capture('news')
            await navigate('notes'); assert (await request({'op':'state'}))['mode']==0
            checks.append('note/news tabs and device-to-PC open-note event')
            state=await request({'op':'state'})
            assert state['imu']['gestures_enabled'] and state['imu']['ready'],state['imu']
            assert state['imu']['samples']>30 and .7<sum(a*a for a in state['imu']['accel'])<1.4,state['imu']
            report['imu']=state['imu']
            checks.append('normal/fullscreen share exact line breaks and scroll offsets; real accelerometer/gyro sampling active')
            report['clock']=state['clock']; report['battery']=state['battery']; report['font_pages']=pages
            assert state['clock']['rtc_available'],'RTC was not detected on shared I2C bus'
            checks.append('shared-bus RTC detected and synchronized')
        finally:
            if initial and owned:
                state=await request({'op':'state'})
                if state['reminder_active']: await navigate('dismiss')
                await navigate('controls')
                await navigate('cancel')
                for note_id in owned:
                    reply=await p.request({'op':'delete','id':note_id})
                    assert reply['ok'] or reply.get('error')=='not_found'
                if display: await request({'op':'display_config',**display})
                await request({'op':'mode','mode':initial['mode']})
                final=await request({'op':'state'})
                assert final['notes']==initial['notes']
                assert final['news_meta']==initial['news_meta']
                checks.append('test notes removed; original notes/news/display preserved')
    report.update(passed=True,finished=datetime.now().astimezone().isoformat())
    (ROOT/'logs/touch349-companion-device-tests.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--address',required=True)
    args=parser.parse_args(); asyncio.run(main(args.address))
