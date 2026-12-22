"""通知审计、并发限额与管理边界。临时数据库和模拟钉钉。"""
import concurrent.futures
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

import test_hub as base
import notice_audit as audit


class LedgerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "notices.sqlite3"
        self.log = audit.Audit(self.path)
        for source in ("a","b"):
            self.log.change(source, "off", "on", "operator")

    def test_atomic_quota_across_apps_and_restart(self):
        def reserve(i):
            return self.log.reserve(("a","b")[i%2],"recipient","任意私密内容")[1]
        with concurrent.futures.ThreadPoolExecutor(12) as pool:
            results = list(pool.map(reserve,range(24)))
        self.assertEqual(results.count("pending"),5)
        self.assertEqual(results.count("person_limit"),19)
        self.log = audit.Audit(self.path)
        self.assertEqual(reserve(0),"person_limit")
        self.assertEqual(len(self.log.records({"result":"结果未知"})["rows"]),5)
        self.assertNotIn("任意私密内容".encode(),self.path.read_bytes())
        self.assertEqual(self.log.reserve(audit.SYSTEM,"recipient","系统")[1],"pending")

    def test_stage_migration_preserves_history_and_shared_quota(self):
        db = self.log
        sources = ["app:person:lab-person-news", "app:person:news"]
        group = "project:person:news"
        db.change(sources[0], "off", "on", "old operator")
        db.reserve(sources[0], "old", "")
        db.merge_sources(dict.fromkeys(sources, group))
        db.merge_sources(dict.fromkeys(sources, group))
        states, _ = db.permissions()
        self.assertEqual(states[group], "on")
        self.assertNotIn(sources[0], states)
        for i in range(29):
            self.assertEqual(db.reserve(sources[i % 2], str(i), "", scope=group)[1], "pending")
        self.assertEqual(db.reserve(sources[1], "next", "", scope=group)[1], "app_limit")
        db.change(group, "on", "paused", "tester")
        with db.transaction(False) as conn:
            self.assertEqual(conn.execute("select count(*) from notices where result='pending'").fetchone()[0], 0)
            self.assertEqual({r[0] for r in conn.execute("select distinct source from notices")}, set(sources))
        db.change(sources[1], "off", "on", "legacy")
        db.merge_sources(dict.fromkeys(sources, group))
        self.assertEqual(db.permissions()[0][group], "paused")

    def test_app_rate_rolling_and_pagination(self):
        with mock.patch.object(audit.time,"time",return_value=1000):
            for i in range(30):
                self.assertEqual(self.log.reserve("a",str(i),"")[1],"pending")
        with mock.patch.object(audit.time,"time",return_value=1599):
            for _ in range(25):
                self.assertEqual(self.log.reserve("a","extra","")[1],"app_limit")
            first=self.log.records({"source":"a"})
            second=self.log.records({"source":"a","before":first["next"]})
            self.assertEqual(len(first["rows"])+len(second["rows"]),55)
            self.assertGreater(first["rows"][-1]["id"],second["rows"][0]["id"])
        with mock.patch.object(audit.time,"time",return_value=1600):
            self.assertEqual(self.log.reserve("a","extra","")[1],"pending")

    def test_identity_search_and_local_midnight(self):
        start = 100000
        with mock.patch.object(audit.time,"time",return_value=start-1):
            self.log.reserve("a","one@example.test","",name="林同事",work_id="DEMO-01")
        with mock.patch.object(audit.time,"time",return_value=start+60):
            self.log.reserve("b","two@example.test","",name="林同事",work_id="DEMO-02")
            for term in ("林同事","demo-02","two@example.test"):
                rows = self.log.records({"recipient":term,"days":"1","midnight":str(start)})["rows"]
                self.assertEqual([r["work_id"] for r in rows],["DEMO-02"])

    def test_deleted_app_does_not_inherit_access(self):
        row,_ = self.log.reserve("a","user","demo")
        self.log.forget_access("a","system")
        self.assertEqual(self.log.reserve("a","user","demo")[1],"off")
        self.assertEqual(self.log.begin_send(row),"paused")
        self.assertEqual(self.log.permissions()[1][0]["action"],"remove")

    def test_retention_and_pause_cancels_waiting_even_after_resume(self):
        row,_=self.log.reserve("a","example","text")
        inflight,_=self.log.reserve("a","example","text")
        self.assertEqual(self.log.begin_send(inflight),"pending")
        self.log.change("a","on","paused","operator")
        self.log.change("a","paused","on","operator")
        self.assertEqual(self.log.begin_send(row),"paused")
        self.log.finish([inflight],"accepted")
        self.assertEqual(self.log.permissions()[1][0]["action"],"resume")
        with self.assertRaises(ValueError):
            self.log.change("a","off","on","operator")
        with mock.patch.object(audit.time,"time",return_value=time.time()+audit.RETENTION+2):
            self.log.clean()
            self.assertEqual(self.log.records({})["rows"],[])
            self.assertEqual(self.log.permissions(),({"a":"on","b":"on"},[]))


class NotificationHTTPTests(unittest.TestCase):
    setUp = base.ServerTests.setUp
    tearDown = base.ServerTests.tearDown
    req = base.ServerTests.req

    def session(self,email):
        token=self.srv.sessions.create(email,"示例管理员")
        return {"Cookie":"hub_sid="+token,"X-CSRF":self.srv.sessions.get(token)["csrf"]}

    def post(self,path,data,headers=None):
        code,_,body=self.req(path,json.dumps(data).encode(),headers)
        return code,json.loads(body)

    def change(self,old,new):
        return self.post("/admin/api/notices",{"source":"service:workbench","expected":old,"state":new},self.owner)

    def test_shared_switch_controls_both_senders_and_preserves_record_source(self):
        owner = self.session(base.core.OWNER_ADMIN)
        self.assertEqual(base.ServerTests.publish(self, {"app.json": base.APP, "index.html": "test"})[0], 200)
        lab = self.srv.state.app("lab-xiaowang-weekly")
        group = base.hubd.notice_group(lab)
        access = "/admin/api/notices"
        def change(expected, state):
            return self.post(access, {"source": group, "expected": expected, "state": state}, owner)[0]

        self.assertEqual(change("off", "on"), 200)
        self.assertEqual(self.post("/admin/api/action", {"act":"approve","id": lab["id"]}, owner)[0],200)
        live = self.srv.state.app("weekly")
        data = json.loads(self.req(access+"?view=access",headers=owner)[2])
        self.assertEqual([r["source"] for r in data["apps"] if r["name"] == lab["name"]], [group])
        self.srv.ding, self.srv.ding_mode = mock.Mock(agent_id="test"), "on"
        self.srv.ding.userid.return_value = "test"
        self.srv.ding.send_card.return_value = True
        def send(app):
            with mock.patch.object(base.hubd.activity,"peer_user",return_value="mktapp"+str(app["port"])):
                return self.post("/hub/api/notify", {"to":"me@example.test","wait":True})
        for app in (lab,live):
            self.assertEqual(send(app)[1]["notification"]["status"],"accepted")
        self.assertEqual(change("on", "paused"), 200)
        for app in (lab,live):
            self.assertEqual(send(app)[1]["notification"]["status"],"paused")
        rows = json.loads(self.req(access,headers=owner)[2])["rows"]
        self.assertEqual({r["source"] for r in rows if r["source"] != "system"},
                         {base.hubd.notice_source(lab),base.hubd.notice_source(live)})
        # 删除内测副本不会撤销剩余正式版的权限；最后一份删除后同名重建须重新开通。
        lab["status"] = "draft"
        self.assertEqual(self.post("/admin/api/action", {"act":"delete","id":lab["id"]}, owner)[0],200)
        self.assertEqual(self.srv.notice_audit.permissions()[0][group],"paused")
        live["status"] = "unlisted"
        self.assertEqual(self.post("/admin/api/action", {"act":"delete","id":live["id"]}, owner)[0],200)
        self.assertNotIn(group,self.srv.notice_audit.permissions()[0])

    def test_pc_browser_option_on_outgoing_card(self):
        ding = base.hubd.dingtalk.DingTalk("test", "test", "123", "")
        ding.agent_id = "123"
        self.srv.ding, self.srv.ding_mode = ding, "on"
        self.srv.notice_audit.change("service:workbench", "off", "on", "operator")
        path = "/insight/reports/本周?topic=A%26B&week=1#详情"
        payload = {"to": "me@example.test", "path": path, "wait": True}
        target = self.srv.main_origin + path
        with (mock.patch.object(base.hubd.activity, "peer_user", return_value="workbench"),
              mock.patch.object(ding, "userid", return_value="test"),
              mock.patch.object(ding, "app_token", return_value="test"),
              mock.patch.object(ding, "_call", return_value=(200, {"errcode": 0, "task_id": 1})) as send):
            for option in ({}, {"open_in_browser": False}, {"open_in_browser": True}):
                with self.subTest(option=option):
                    status, reply = self.post("/hub/api/notify", {**payload, **option})
                    self.assertEqual((status, reply["notification"]["status"]), (200, "accepted"))
                    url = send.call_args.args[2]["msg"]["action_card"]["single_url"]
                    link = urllib.parse.urlsplit(url)
                    self.assertEqual((link.scheme, link.netloc, link.path),
                                     ("https", "applink.dingtalk.com", "/page/link"))
                    self.assertEqual(urllib.parse.parse_qs(link.query), {"url": [target]})
                    self.assertFalse(link.fragment)
                    self.assertIn(target, send.call_args.args[2]["msg"]["action_card"]["markdown"])
            for bad in ({"open_in_browser": "false"}, {"open_in_browser": True, "path": "/other/"},
                        {"open_in_browser": True, "path": "/insight/" + chr(0xD800)}):
                with self.subTest(bad=bad):
                    self.assertEqual(self.post("/hub/api/notify", {**payload, **bad})[0], 400)
            self.assertEqual(send.call_count, 3)
            blocked = self.srv.notice_audit.records({"result": "已拦截"})["rows"]
            self.assertEqual(len(blocked), 3)

    def test_admin_notice_access_and_revocation(self):
        endpoint = "/admin/api/notices"
        ordinary = self.session("boss@bolegames.com")
        owner = self.session(base.core.OWNER_ADMIN)
        enable = {"source": "service:workbench", "state": "on", "expected": "off"}
        self.assertEqual(self.post(endpoint, enable, ordinary)[0], 403)
        role = {"act":"set_super_admin", "email":"boss@bolegames.com", "on":True}
        self.assertTrue(self.post("/admin/api/action", role, owner)[1]["ok"])
        self.assertEqual(self.req(endpoint, headers=ordinary)[0], 401)
        admin = self.session(role["email"])
        for headers in (admin, owner):
            for url in ("/admin/notices", endpoint, endpoint + "?view=access"):
                self.assertEqual(self.req(url, headers=headers)[0], 200)
            self.assertEqual(self.post(endpoint, enable, {**headers, "X-CSRF": "wrong"})[0], 403)
            self.assertEqual(self.post(endpoint, enable, {**headers, "Origin": "https://example.invalid"})[0], 403)
        self.assertEqual(self.post(endpoint, enable, admin)[0], 200)
        changes = json.loads(self.req(endpoint + "?view=access", headers=owner)[2])["changes"]
        self.assertEqual(changes[0]["actor"], "boss@bolegames.com")
        self.assertTrue(self.post("/admin/api/action", {**role, "on":False}, owner)[1]["ok"])
        self.assertEqual(self.req("/admin/notices", headers=admin)[0], 303)
        for url in (endpoint, endpoint + "?view=access"):
            self.assertEqual(self.req(url, headers=admin)[0], 401)
        pause = {**enable, "expected": "on", "state": "paused"}
        self.assertIn(self.post(endpoint, pause, admin)[0], (401, 403))
        self.assertEqual(self.post(endpoint, pause, owner)[0], 200)

    def test_admin_boundary_and_result_lifecycle(self):
        endpoint="/admin/api/notices"
        self.owner=self.session(base.core.OWNER_ADMIN)
        req={"source":"service:workbench","state":"on","expected":"off"}
        for email in ("li@bolegames.com","wang@bolegames.com"):
            headers=self.session(email)
            for path in (endpoint,endpoint+"?view=access","/admin/notices"):
                self.assertIn(self.req(path,headers=headers)[0],(401,403))
            self.assertIn(self.post(endpoint,req,headers)[0],(401,403))
        ding=mock.Mock(agent_id="example")
        self.srv.ding,self.srv.ding_mode=ding,"on"
        ding.userid.return_value="sample"
        notify="/hub/api/notify"
        payload={"to":"example@example.test","text":"private-body","title":"private-caption",
                 "path":"/insight/?sample=private-link","source":"system","wait":True}
        with mock.patch.object(base.hubd.activity,"peer_user",return_value="workbench"):
            self.assertEqual(self.post(notify,payload)[0],403)
            self.assertEqual(self.change("off","on")[0],200)
            self.assertEqual(self.post(notify,{**payload,"path":"/other/"})[0],400)
            self.assertEqual(self.post(notify,[])[0],400)
            for reply,result in [(True,"accepted"),(False,"failed"),(OSError(),"unknown")]:
                ding.send_card.side_effect=[reply]
                self.assertEqual(self.post(notify,payload)[1]["notification"]["status"],result)
            self.assertEqual(self.change("on","paused")[0],200)
            self.assertEqual(self.post(notify,payload)[0],403)
            self.assertEqual(self.change("paused","on")[0],200)
            for i in range(2):
                ding.send_card.side_effect=[True]
                self.assertEqual(self.post(notify,payload)[0],200)
            self.assertEqual(self.post(notify,payload)[0],429)
        result=self.req(endpoint,headers=self.owner)
        self.assertEqual(result[0],200)
        rows=json.loads(result[2])["rows"]
        self.assertEqual(len(rows),10)
        self.assertEqual({r["source"] for r in rows},{"service:workbench"})
        for value in ("private-body","private-caption","private-link"):
            self.assertNotIn(value,result[2])
            self.assertNotIn(value.encode(),self.srv.notice_audit.path.read_bytes())
        self.assertEqual(ding.send_card.call_count,5)

    def test_pending_then_completed_in_place_and_pause_during_lookup(self):
        log=self.srv.notice_audit
        log.change("a","off","on","operator")
        self.srv.ding=mock.Mock(agent_id="example")
        self.srv.ding_mode="on"
        self.srv.dry=False
        for pausing in (False,True):
            with self.subTest(pausing=pausing):
                ready,go=threading.Event(),threading.Event()
                def lookup(_email):
                    ready.set()
                    go.wait(3)
                    return "sample"
                self.srv.ding.userid.side_effect=lookup
                self.srv.ding.send_card.return_value=True
                status=self.srv.notify(["one@example.test"],"hello","body","/x/",source="a")
                self.assertEqual(status["status"],"pending")
                self.assertTrue(ready.wait(3))
                row=log.records({})["rows"][0]
                if pausing:
                    log.change("a","on","paused","operator")
                    log.change("a","paused","on","operator")
                go.set()
                expected="已拦截" if pausing else "钉钉已接收"
                for _ in range(100):
                    current=log.records({})["rows"][0]
                    if current["result"]==expected: break
                    time.sleep(.02)
                self.assertEqual((current["id"],current["result"]),(row["id"],expected))
        self.assertEqual(self.srv.ding.send_card.call_count,1)

    @unittest.skipUnless(sys.platform == "linux","真实连接归属由 Linux 内核提供")
    def test_linux_loopback_client_identity(self):
        import pwd
        account = pwd.getpwuid(os.getuid()).pw_name
        source = "service:" + account
        self.srv.ding = mock.Mock(agent_id="example")
        self.srv.ding_mode = "on"
        with mock.patch.dict(base.hubd.NOTIFY_USERS,{account:"/insight/"}):
            payload = {"to":"demo@example.test","path":"/insight/","wait":True}
            self.assertEqual(self.post("/hub/api/notify",payload)[0],403)
            self.srv.notice_audit.change(source,"off","on","operator")
            self.assertEqual(self.post("/hub/api/notify",payload)[1]["notification"]["status"],"accepted")
        self.assertEqual(self.srv.notice_audit.records({})["rows"][0]["source"],source)
        self.srv.ding.send_card.assert_called_once()

    def test_transport_requires_explicit_receipt(self):
        ding=base.hubd.dingtalk.DingTalk("example","example","example","")
        ding.agent_id="123"
        for token_reply in (None, {"accessToken": 42}, {"accessToken": "example", "expireIn": []}):
            with mock.patch.object(ding,"_call",return_value=(200,token_reply)) as request:
                with self.assertRaises(base.hubd.dingtalk.NotificationNotSent):
                    ding.send_card(["x"],"t","b","/x")
                self.assertEqual(request.call_count,1)
                self.assertIn("/oauth2/accessToken",request.call_args.args[1])
        with mock.patch.object(ding,"app_token",side_effect=ValueError("test")):
            with self.assertRaises(base.hubd.dingtalk.NotificationNotSent): ding.send_card(["x"],"t","b","/x")
        with mock.patch.object(ding,"app_token",return_value="example"), mock.patch.object(ding,"_call") as send:
            for reply in ((502,{}),(200,{}),(200,{"errcode":0})):
                send.return_value=reply
                with self.assertRaises(ValueError): ding.send_card(["x"],"t","b","/x")
            send.return_value=200,{"errcode":1}
            self.assertFalse(ding.send_card(["x"],"t","b","/x"))
            send.return_value=200,{"errcode":0,"task_id":42}
            self.assertTrue(ding.send_card(["x"],"t","b","/x"))
