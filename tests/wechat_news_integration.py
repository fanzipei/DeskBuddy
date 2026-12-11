import json
from unittest.mock import patch

import pytest
from calendar_pet.wechat import WechatQueue
from calendar_pet import credentials
from calendar_pet.news_routing import news_request as calendar_request
from pc.core import Repository
from pc.wechat_shared import CalendarInbox
from pc.wechat_news import NewsRelay, news_request

def brief(n):
    return {'id':(1<<49)+n,'source':'rss','title':f'Test story {n}', 'title_zh':f'新闻标题{n}',
            'url':f'https://example.com/news/{n}','domain':'example.com','time':100+n,
            'summary':f'中文正文简讯{n}。','summary_basis':'article'}

LOGIN={'ilink_bot_id':'bot','ilink_user_id':'owner'}

def message(n,text,**extra):
    return {'message_id':str(n),'from_user_id':'owner','message_type':1,'message_state':2,
            'context_token':'synthetic-'+str(n),'item_list':[{'type':1,'text_item':{'text':text}}],**extra}

@pytest.fixture
def setup(tmp_path):
    q=WechatQueue(tmp_path/'calendar.sqlite3');q.activate(LOGIN)
    repo=Repository(tmp_path/'companion');repo.configure(news_personalized=True)
    stories=[brief(i) for i in range(1,4)]
    repo.publish_recommendations(stories,stories,100)
    relay=NewsRelay(CalendarInbox(q.path),repo)
    return q,repo,relay

def accept(q,n,text,**extra):
    q.accept(LOGIN,{'msgs':[message(n,text,**extra)]})

def test_send_success_marks_only_sent_then_restart_is_idempotent(setup):
    q,repo,relay=setup
    accept(q,1,'最近推送的未读的新闻发给我')
    assert q.news_preparing('bot')
    assert q.pending('bot') is None and q.pending('bot',True) is None
    relay.step();one=q.news_pending('bot')
    assert not q.news_preparing('bot')
    assert one['message']['context_token']=='synthetic-1'
    assert brief(1)['title_zh'] in one['text'] and brief(1)['summary'] in one['text']
    assert repo.snapshot()['news_read_ids']==[]
    # A network error does not call news_sent: retry the same persisted part.
    assert q.news_pending('bot')==one
    q.news_sent(one['key'],one['part']);relay.step()
    assert repo.snapshot()['news_read_ids']==[brief(1)['id']]
    while (part:=q.news_pending('bot')):
        q.news_sent(part['key'],part['part'])
    relay.step()
    assert set(repo.snapshot()['news_read_ids'])=={brief(i)['id'] for i in range(1,4)}
    assert q.news_pending('bot') is None
    revision=repo.snapshot()['news_revision'];relay.step()
    assert repo.snapshot()['news_revision']==revision
    accept(q,1,'最近推送的未读的新闻发给我');relay.step()
    assert q.news_pending('bot') is None
    accept(q,2,'未读新闻发我');relay.step()
    assert '没有未读' in q.news_pending('bot')['text']

def test_disk_failure_keeps_delivery_receipt_replayable(setup):
    q,repo,relay=setup;accept(q,1,'发我最近1条未读新闻');relay.step()
    part=q.news_pending('bot');q.news_sent(part['key'],part['part'])
    with patch.object(repo,'_save',side_effect=OSError('disk full')):
        with pytest.raises(OSError):relay.step()
    assert repo.snapshot()['news_read_ids']==[]
    relay.step();assert repo.snapshot()['news_read_ids']==[brief(1)['id']]

def test_concurrent_requests_reserve_unsent_and_partial_failure_leaves_rest_unread(setup):
    q,repo,relay=setup
    accept(q,1,'发我最近2条未读新闻');relay.step()
    accept(q,2,'未读新闻发给我');relay.step()
    one=q.news_pending('bot');q.news_sent(one['key'],one['part'])
    failed=q.news_pending('bot');q.sent(failed['key'],failed['sent_parts'],-1)
    relay.step()
    assert repo.snapshot()['news_read_ids']==[brief(1)['id']]
    remaining=q.news_pending('bot');assert brief(3)['title_zh'] in remaining['text']
    q.news_sent(remaining['key'],remaining['part']);relay.step()
    accept(q,3,'未读新闻发我');relay.step()
    assert brief(2)['title_zh'] in q.news_pending('bot')['text']

def test_news_does_not_touch_calendar_draft_or_router_clarification(setup):
    q,repo,relay=setup
    session={'pending':{'title':'existing calendar draft'},'conversation':['keep']}
    with q.connect() as db:
        db.execute('INSERT INTO wechat_sessions VALUES (?,?)',('bot',json.dumps(session)))
    accept(q,1,'这个方案再考虑')
    with q.connect() as db:before=db.execute('SELECT body FROM wechat_route_sessions').fetchone()[0]
    accept(q,2,'把今天最近的未读新闻发给我');relay.step()
    assert q.news_pending('bot') is not None
    assert q.session('bot')==session
    with q.connect() as db:assert db.execute('SELECT body FROM wechat_route_sessions').fetchone()[0]==before
    accept(q,3,'提醒我明天看看新闻')
    assert q.pending('bot')['message']['message_id']=='3'
    accept(q,4,'帮我记下这条新闻的观点')
    assert CalendarInbox(q.path).head()['text']=='这条新闻的观点'

def test_stranger_group_and_other_account_cannot_request_or_receive(setup):
    q,repo,relay=setup
    accept(q,1,'未读新闻发我',from_user_id='stranger')
    accept(q,2,'未读新闻发我',group_id='group')
    relay.step();assert q.news_pending('bot') is None
    accept(q,3,'未读新闻发我');relay.step()
    assert q.news_pending('another-account') is None

def test_long_article_final_part_only_is_marked(setup):
    q,repo,relay=setup
    repo.save_summary(brief(1)['id'],'长简讯内容。'*900,'article','test')
    accept(q,1,'发我最近1条未读新闻');relay.step()
    first=q.news_pending('bot');q.news_sent(first['key'],first['part']);relay.step()
    assert repo.snapshot()['news_read_ids']==[]
    while (part:=q.news_pending('bot')):q.news_sent(part['key'],part['part'])
    relay.step();assert repo.snapshot()['news_read_ids']==[brief(1)['id']]

@pytest.mark.parametrize('text',['最近推送的未读的新闻发给我','所有未读新闻发我','发我最近5条新闻',
    '提醒我明天看新闻','帮我记下新闻观点','看看全部新闻','只要未读新闻的标题',
    '未读信息发送给我','把未读的消息发给我'])
def test_both_apps_have_identical_query_rules(text):
    assert calendar_request(text)==news_request(text)
