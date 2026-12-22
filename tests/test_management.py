"""管理与更新回归；只用临时服务和假通知，不部署。"""
import json
import unittest
from unittest import mock
import test_hub as base

core, hubd = base.core, base.hubd


class ManagementTests(unittest.TestCase):
    setUp = base.ServerTests.setUp
    tearDown = base.ServerTests.tearDown
    req = base.ServerTests.req
    publish = base.ServerTests.publish
    login_admin = base.ServerTests.login_admin
    dev_login = base.ServerTests.dev_login
    _all_cookies = staticmethod(base.ServerTests._all_cookies)

    def action(self, data, sid=None, csrf=None, path='/admin/api/action'):
        if sid is None:
            sid, csrf = self.login_admin()
        s, _, text = self.req(path, json.dumps(data).encode(), {'Cookie':sid, 'X-CSRF':csrf or '', 'Content-Type':'application/json'})
        return s, json.loads(text)

    def seed(self):
        self.publish({'app.json':base.APP, 'index.html':'v1'})
        lab = self.srv.state.app('lab-xiaowang-weekly')
        lab['status']='pending'
        self.assertTrue(self.action({'act':'approve','id':lab['id']})[1]['ok'])
        return lab, self.srv.state.app('weekly')

    def test_update_preserves_identity_metadata_permission_and_dates(self):
        lab, live = self.seed()
        first = live['first_published_at']
        live.update(perm={'default':'view','users':{'wang@bolegames.com':'edit'},'depts':{}}, allow=['boss@bolegames.com'])
        self.assertTrue(self.action({'act':'set_metadata','id':'weekly','name':'新显示名','group':'团队自选','in_nav':True})[1]['ok'])
        self.publish({'app.json':base.APP, 'index.html':'v2'})
        self.assertEqual(self.srv.state.app(lab['id'])['status'], 'draft')
        self.assertTrue(self.action({'act':'approve','id':lab['id']})[1]['ok'])
        updated=self.srv.state.app('weekly')
        self.assertIs(updated['in_nav'], True)
        for field in ('id','slug','port','owner_email','allow','perm'):
            self.assertEqual(updated[field], live[field])
        self.assertEqual((updated['name'],updated['group'],updated['first_published_at']),('新显示名','团队自选',first))
        self.assertIsNotNone(updated['updated_at'])
        sid,_=self.dev_login()
        mine=json.loads(self.req('/hub/api/mine', headers={'Cookie':sid})[2])
        row=next(a for a in mine['apps'] if a['stage']=='live')
        self.assertEqual((row['slug'],row['owner_slug'],row['first_published_at'],row['updated_at']),('weekly','xiaowang',first,updated['updated_at']))

    def test_navigation_uses_access_and_live_url_and_follows_listing(self):
        lab, live = self.seed()
        admin, csrf = self.login_admin()
        visitor = 'hub_sid=' + self.srv.sessions.create('visitor@example.test', '测试访客')

        def read(sid, path='/hub/whoami'):
            return json.loads(self.req(path, headers={'Cookie': sid})[2])

        def edit(**changes):
            data = dict(act='set_metadata', id='weekly', name='周报', group='报告')
            return self.action({**data, **changes}, admin, csrf)[1]['ok']

        self.assertEqual(read(visitor)['navigation'], [])
        self.assertFalse(edit(id=lab['id'], in_nav=True))
        self.assertFalse(edit(in_nav='true'))
        self.assertTrue(edit(in_nav=True, url='https://example.invalid/'))
        saved = core.State(self.srv.state.path)
        self.assertTrue(saved.app('weekly')['in_nav'])
        self.assertNotIn('/weekly/', core.homepage_cards(saved.data['apps'], 'example.test'))
        self.assertTrue(edit(name='新周报'))  # 旧版编辑表单没有开关，也不能清掉已有设置
        expected = [{'name': '新周报', 'url': self.srv.main_origin + '/weekly/'}]
        self.assertEqual(read(visitor)['navigation'], expected)
        self.assertEqual(read(admin, '/admin/api/state')['navigation'], expected)
        self.assertFalse(read('').get('navigation'))
        live['perm'] = {'default': 'none', 'users': {}, 'depts': {}}
        self.assertEqual(read(visitor)['navigation'], [])
        self.assertEqual(read(admin, '/hub/ui-account')['navigation'], expected)
        live['perm']['users']['visitor@example.test'] = 'view'
        self.assertEqual(read(visitor)['navigation'], expected)
        self.assertTrue(self.action(dict(act='unlist', id='weekly'), admin, csrf)[1]['ok'])
        self.assertEqual(read(visitor)['navigation'], [])
        self.assertFalse(edit(in_nav=True))
        self.assertTrue(self.action(dict(act='relist', id='weekly'), admin, csrf)[1]['ok'])
        self.assertEqual(read(visitor)['navigation'], expected)
        self.assertTrue(edit(in_nav=False))
        self.assertEqual(read(visitor)['navigation'], [])
        cards = core.homepage_cards(core.State(self.srv.state.path).data['apps'], 'example.test')
        self.assertIn('data-category="报告"', cards)
        self.assertIn('打开应用：周报', cards)
        live['type'] = 'download'
        self.assertFalse(edit(in_nav=True))
        self.assertTrue(edit(name='软件'))

    def test_unlisted_update_requires_explicit_confirmation(self):
        lab,live=self.seed()
        self.action({'act':'unlist','id':'weekly'})
        self.publish({'app.json':base.APP,'index.html':'v2'})
        self.assertFalse(self.action({'act':'approve','id':lab['id']})[1]['ok'])
        self.assertEqual(self.srv.state.app('weekly')['status'],'unlisted')
        self.assertTrue(self.action({'act':'approve','id':lab['id'],'relist_confirm':True})[1]['ok'])
        self.assertEqual(self.srv.state.app('weekly')['status'],'listed')
        self.assertEqual(len(self.srv.state.data['apps']),2)

    def test_ordinary_developer_cannot_approve_or_edit_metadata(self):
        lab,_=self.seed()
        sid,csrf=self.dev_login()
        self.assertIn(self.action({'act':'set_metadata','id':'weekly','name':'冒名','group':'x','in_nav':True},sid,csrf)[0],(401,403))
        self.assertEqual(self.action({'act':'approve','id':lab['id']},sid,csrf,path='/hub/api/self')[0],403)
        self.assertIn(self.action({'act':'set_metadata','id':'weekly'},sid,'wrong')[0],(401,403))

    def test_metadata_invalid_and_failed_save_does_not_change_record(self):
        _,live=self.seed()
        old=dict(live)
        for text in ('','   ','a\n','a\u2028','a'*41):
            self.assertFalse(self.action({'act':'set_metadata','id':'weekly','name':text,'group':'合法'})[1]['ok'])
        with mock.patch.object(self.srv.state,'save',side_effect=[OSError('fake disk failure'),None]):
            self.assertEqual(self.action({'act':'set_metadata','id':'weekly','name':'新名','group':'标签','in_nav':True})[0],500)
        self.assertEqual(live,old)

    def test_notifications_are_single_recipient_and_name_the_actor(self):
        self.seed()
        with mock.patch.object(self.srv,'notify',return_value={'status':'accepted','message':'钉钉已接收（不代表已读）'}) as send:
            out=self.action({'act':'unlist','id':'weekly'})[1]
            self.assertEqual(out['notification']['status'],'accepted')
            self.assertEqual(send.call_args.args[0],['wang@bolegames.com'])
            self.assertIn('操作人：',send.call_args.args[2])
            self.assertIn('北京时间',send.call_args.args[2])
            self.action({'act':'relist','id':'weekly'})
            self.assertIn('重新上架',send.call_args.args[1])

    def test_notification_receipts_do_not_claim_read_or_retry(self):
        ding=mock.Mock(agent_id='fake')
        self.srv.ding=ding
        self.srv.ding_mode='on'
        ding.userid.return_value='uid'
        ding.send_card.return_value=True
        self.assertEqual(self.srv.notify(['wang@bolegames.com'],'x','y','/hub/me',wait=True)['status'],'accepted')
        ding.userid.return_value=None
        self.assertEqual(self.srv.notify(['wang@bolegames.com'],'x','y','/hub/me',wait=True)['status'],'unmapped')
        ding.userid.side_effect=OSError('fake disconnect')
        self.assertEqual(self.srv.notify(['wang@bolegames.com'],'x','y','/hub/me',wait=True)['status'],'failed')
        self.srv.ding_mode='test'
        self.assertEqual(self.srv.notify(['wang@bolegames.com'],'x','y','/hub/me',wait=True)['status'],'disabled')
        self.assertEqual(ding.send_card.call_count,1)

    def test_old_publication_time_is_not_invented(self):
        a={'published_at':1700000000}
        text=core.publication_line(a)
        self.assertTrue(text.startswith('最近发布/更新 '))   # 没记首次发布时间：不冒充“发布”
        self.assertIn('时间未记录',core.publication_line({'published_at':'bad'}))
        self.assertEqual(core.publication_line({}),'发布时间未记录')

    def test_publication_line_update_wins_and_beijing_time(self):
        # 用户 11-27：有更新时间只显示更新时间；北京时间。1700000000 = 2023-11-15 06:13 北京时间
        self.assertEqual(core.publication_line({'first_published_at':1600000000,'updated_at':1700000000}),'更新 2023-11-15 06:13 北京时间')
        self.assertEqual(core.publication_line({'first_published_at':1700000000}),'发布 2023-11-15 06:13 北京时间')
