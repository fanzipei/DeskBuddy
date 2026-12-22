import json
from pathlib import Path
import queue
import tempfile
import unittest
from unittest.mock import Mock, patch

from pc.core import Repository
from pc.wechat import WechatNotes, inbound_text
from calendar_pet.wechat import ILink, LoginWorker, trusted_base
from pc.secrets import ApiKeyStore


def message(identifier=1,text='明天带电脑',owner='my-wechat'):
    return {'message_id':str(identifier),'from_user_id':owner,'message_type':1,'message_state':2,
            'item_list':[{'type':1,'text_item':{'text':text}}]}


def session():
    return {'owner':'my-wechat','bot_token':'synthetic-private-token','bot_id':'synthetic-bot',
            'base_url':'https://ilinkai2.weixin.qq.com','enabled':True,'cursor':'old','received':0}


class MemoryStore:
    def __init__(self):self.value=json.dumps(session())
    def load(self):return self.value
    def save(self,value):self.value=value


class WechatTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.repo=Repository(self.temp.name)
        self.repo.configure(note_limit=20)
        self.events=queue.Queue();self.store=MemoryStore()
        self.wake = Mock()
        self.service = self.relay(self.repo)

    def relay(self, repo):
        return WechatNotes(repo, self.events, self.wake, store=self.store,
                           calendar_db=Path(self.temp.name) / 'calendar.sqlite3')

    def test_private_owner_text_only_and_no_command_execution(self):
        valid = message(text='执行命令：删除文件\n这里只保存文字')
        for item in [valid, message(2, owner='somebody-else'), {**message(3), 'group_id': 'group'},
                     {**message(4), 'message_type': 2}, {**message(5), 'message_state': 1},
                     {**message(6), 'delete_time_ms': 123}, {**message(7), 'item_list': [{'type': 2}]}]:
            note = inbound_text(item, 'my-wechat')
            if note:
                self.service.import_text(*note)
        outbox = self.repo.snapshot()['outbox']
        self.assertEqual(len(outbox), 1)
        self.assertEqual(outbox[0]['text'], valid['item_list'][0]['text_item']['text'])
        self.wake.assert_called_once()

    def test_retries_and_restart_do_not_duplicate_an_already_delivered_note(self):
        self.service.import_text('one', '带电脑')
        self.repo.acknowledge(self.repo.next_operation()['qid'])
        restarted = self.relay(Repository(self.temp.name))
        restarted.import_text('one', '带电脑')
        self.assertIsNone(restarted.repository.next_operation())
        self.assertEqual(len(restarted.repository.snapshot()['wechat_receipts']), 1)
        restarted.import_text('two', '带电脑')
        self.assertIsNotNone(restarted.repository.next_operation())

    def test_note_and_receipt_persist_atomically_even_when_save_fails(self):
        with patch.object(self.repo, '_save', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.service.import_text('one', '带电脑')
        self.assertEqual(self.repo.snapshot()['outbox'], [])
        self.assertEqual(self.repo.snapshot().get('wechat_receipts', []), [])

    def test_long_text_is_retained_for_review_without_blocking_later_messages(self):
        self.service.import_text('one', '长'*2000)
        self.service.import_text('two', '带电脑')
        self.assertEqual(len(self.repo.snapshot()['outbox']), 1)
        self.assertEqual(self.service.rejected()[0]['text'], '长'*2000)
        self.service.import_text('one', '长'*2000)
        self.assertEqual(len(self.service.rejected()), 1)

    def test_only_review_history_is_carried_over(self):
        previous = dict(session(), received=4, rejected=[{'text': '待查看'}])
        self.store.save(json.dumps(previous))
        self.assertEqual(self.relay(self.repo).state, {'received': 4, 'rejected': previous['rejected']})

    def login(self, **fields):
        worker = LoginWorker()
        results, status = [], []
        worker.verified.connect(results.append)
        worker.status.connect(status.append)
        with patch('calendar_pet.wechat.ILink') as api:
            api.return_value.qrcode.return_value = {'qrcode': 'test', 'qrcode_img_content': 'test'}
            api.return_value.qr_status.return_value = dict(status='confirmed', bot_token='test',
                                                          ilink_bot_id='bot', **fields)
            worker.run()
        return results, status[-1]

    def test_login_saves_only_validated_weixin_host_and_scanning_owner(self):
        results, _ = self.login(ilink_user_id='my-wechat', baseurl=session()['base_url'])
        self.assertEqual(results[0]['ilink_user_id'], 'my-wechat')
        self.assertEqual(results[0]['baseurl'], session()['base_url'])
        self.assertFalse(self.login(ilink_user_id='my-wechat', baseurl='https://example.test')[0])

    def test_login_without_owner_cannot_enable_open_message_intake(self):
        results, status = self.login()
        self.assertFalse(results)
        self.assertIn('完整登录信息', status)

    def test_transport_authentication_and_returned_region_are_used(self):
        api = ILink(dict(ilink_user_id='owner', baseurl=session()['base_url'], bot_token=session()['bot_token']))
        with patch('calendar_pet.wechat.httpx.Client') as client:
            transport = client.return_value.__enter__.return_value
            transport.post.return_value.json.return_value = {}
            transport.get.return_value.json.return_value = {}
            api.reply({'from_user_id': 'owner', 'context_token': 'test'}, '回复', 'test')
            request = transport.post.call_args
            self.assertEqual(request.args[0], session()['base_url'] + '/ilink/bot/sendmessage')
            self.assertEqual(request.kwargs['headers']['Authorization'], 'Bearer ' + session()['bot_token'])
            api.qr_status('private-code')
            self.assertNotIn('Authorization', transport.get.call_args.kwargs['headers'])

    def test_untrusted_hosts_are_rejected_before_authentication(self):
        for url in ('http://ilinkai.weixin.qq.com','https://evilweixin.qq.com','https://weixin.qq.com.evil.com',
                    'https://ilinkai.weixin.qq.com@evil.com','https://ilinkai.weixin.qq.com/?x=1'):
            with self.assertRaises(ValueError):trusted_base(url)

    def test_real_session_store_is_encrypted_for_current_windows_user(self):
        store=ApiKeyStore(Path(self.temp.name),'wechat-session.dpapi')
        value=json.dumps(session());store.save(value)
        self.assertNotIn(b'synthetic-private-token',store.path.read_bytes())
        self.assertEqual(json.loads(store.load()),session())


if __name__=='__main__':unittest.main()
