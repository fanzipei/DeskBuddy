"""Before/after glyph screenshots; temporary own note only, preserving real data."""
import asyncio
from datetime import datetime
import json
from pathlib import Path
import shutil
import sys
import time
import uuid

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from bleak import BleakClient
from pc.protocol import Protocol
from tests.touch_companion_device import image_from_frame

REPORT=ROOT/'logs/touch-font-deployment.json'
SAMPLE='人名：约翰·史密斯 伊丽莎白·娅·梅\n常用：深圳 娅 辍 – — · ‧ •\n姓名：臺灣 蘭 祎 喆 𠮷\n空格：A\u00a0B\u202fC\u200bD  问号：?？'

async def main():
    before_phase='--before' in sys.argv
    pc=json.loads((ROOT/'data/state.json').read_text(encoding='utf8'))
    address=pc['config']['device_address'];assert address.upper()=='7C:0C:5F:56:0E:F2'
    async with BleakClient(address,timeout=15,winrt={'use_cached_services':False}) as client:
        protocol=Protocol(client,lambda value:None);await protocol.start()
        async def request(value):
            reply=await protocol.request(value,timeout=90);assert reply.get('ok'),reply;return reply
        async def state():return await request({'op':'state'})
        async def navigate(action):await request({'op':'navigate','action':action})
        async def select_note(identifier):
            await request({'op':'mode','mode':0})
            for _ in range(22):
                if (await state()).get('current_note_id')==identifier:return
                await navigate('item_next')
            raise AssertionError('Cannot select own font test note')
        async def capture(name):
            image_from_frame(await request({'op':'frame_get'})).save(ROOT/'logs'/name)
        initial=await state();news=await request({'op':'news_get'})
        assert initial.get('hardware')=='waveshare-touch-lcd-3.49-v2','Wrong hardware'
        if before_phase:
            backup=ROOT/'backups'/('touch-font-before-'+datetime.now().strftime('%Y%m%d-%H%M%S'))
            backup.mkdir(parents=True,exist_ok=False)
            shutil.copy2(ROOT/'data/state.json',backup/'pc-state.json')
            (backup/'device-before.json').write_text(json.dumps({'state':initial,'news':news},ensure_ascii=False,indent=2),encoding='utf8')
            report={'backup':str(backup),'hardware':initial['hardware'],'ble':address,'usb_mac':'7c:0c:5f:56:0e:f0',
                    'authorized_font_fix':True,'deployed':False}
            REPORT.write_text(json.dumps(report,indent=2),encoding='utf8')
        else:
            report=json.loads(REPORT.read_text(encoding='utf8'));backup=Path(report['backup'])
            original=json.loads((backup/'device-before.json').read_text(encoding='utf8'))
            assert initial['touch']['font_fallback_glyphs']==44714
            assert initial['notes']==original['state']['notes']
            assert initial['news_meta']==original['state']['news_meta']
            assert initial['display']==original['state']['display']
            assert news['items']==original['news']['items']
            assert set(initial['news_read_ids'])==set(original['state']['news_read_ids'])
            assert initial['news_arrival_pending']==original['state']['news_arrival_pending']
            assert initial['news_arrival_count']==original['state']['news_arrival_count']
        if '--persist' in sys.argv:
            assert initial['touch']['font_fallback_glyphs']==44714
            report.update(reboot_verified=True,read_progress_preserved=True)
            REPORT.write_text(json.dumps(report,indent=2),encoding='utf8')
            print(json.dumps({'reboot_verified':True,'notes':len(initial['notes']),'news':initial['news_count'],
                              'read':len(initial['news_read_ids']),'fallback_glyphs':44714}));return
        assert len(initial['notes'])<initial['note_limit'],'No free slot: preserve all user notes'
        own='font-'+uuid.uuid4().hex[:30]
        saved_display={k:initial['display'][k] for k in ('theme','font_size','line_spacing','show_hints')}
        created=False
        try:
            await request({'op':'add','id':own,'text':SAMPLE,'created':int(time.time())});created=True
            await select_note(own)
            if (await state()).get('news_arrival_pending'):
                # Do not dismiss a real user's cumulative arrival popup.
                raise AssertionError('Arrival popup is pending; no automatic acknowledgement allowed')
            for size in ((16,) if before_phase else (12,16,24,32)):
                await request({'op':'display_config','font_size':size})
                await navigate('controls')
                await navigate('focus');await asyncio.sleep(.15)
                current=await state()
                assert current['touch']['focus']
                if not before_phase:assert current['touch']['font_missing_renders']==0,current['touch']['font_missing_last']
                await capture(f'touch-font-{"before" if before_phase else "after"}-{size}.png')
                if size==16:
                    wraps=current['touch']['line_breaks_hash']
                    await navigate('controls')
                    controls=await state()
                    assert not controls['touch']['focus'] and controls['touch']['line_breaks_hash']==wraps
                    await capture(f'touch-font-{"before" if before_phase else "after"}-controls.png')
        finally:
            if created:await request({'op':'delete','id':own})
            await request({'op':'display_config',**saved_display})
            if initial.get('current_note_id'):await select_note(initial['current_note_id'])
            await request({'op':'mode','mode':initial['mode']})
        final=await state()
        assert final['notes']==initial['notes']
        assert final['news_meta']==initial['news_meta']
        assert final['display']==initial['display']
        assert set(final['news_read_ids'])==set(initial['news_read_ids'])
        assert (await request({'op':'news_get'}))['items']==news['items']
        if not before_phase:
            report.update(deployed=True,notes_preserved=len(final['notes']),news_preserved=final['news_count'],
                          missing_renders=final['touch']['font_missing_renders'],glyphs=44714,
                          screenshots_verified_sizes=[12,16,24,32],test_note_removed=True,data_preserved=True)
            (backup/'device-after.json').write_text(json.dumps(final,ensure_ascii=False,indent=2),encoding='utf8')
            REPORT.write_text(json.dumps(report,indent=2),encoding='utf8')
        print(json.dumps({'before':before_phase,'notes':len(final['notes']),'news':final['news_count'],
                          'data_preserved':True,'test_note_removed':True},ensure_ascii=False))

asyncio.run(main())
