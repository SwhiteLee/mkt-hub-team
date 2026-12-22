"""Group notifications through the same HTTP entry points used by web and app clients."""
import json
import unittest
from unittest.mock import Mock, patch

import test_hub as base


class GroupHTTPTests(unittest.TestCase):
    setUp = base.ServerTests.setUp
    tearDown = base.ServerTests.tearDown
    req = base.ServerTests.req
    publish = base.ServerTests.publish

    def account(self, email, staff=None):
        sid = self.srv.sessions.create(email, "开发者", ding_uid=staff)
        return {"Cookie": "hub_sid=" + sid, "X-CSRF": self.srv.sessions.get(sid)["csrf"]}

    def post(self, path, obj, headers=None):
        status, _, data = self.req(path, json.dumps(obj).encode(), headers)
        return status, json.loads(data)

    def test_native_picker_binds_verified_group_only_without_sending(self):
        self.publish({"app.json": base.APP, "index.html": "ok"})
        app = self.srv.state.app("lab-xiaowang-weekly")
        source = base.hubd.notice_group(app)
        owner = app["owner_email"]
        api = "/hub/api/mine?op=group-notices&app=" + app["id"]
        dev = self.account(owner, "staff-a")
        self.srv.ding = bot = Mock()
        self.srv.ding_mode = "on"
        bot.loaded.return_value = False
        request = {"action": "bind_selected", "chat_id": "chat123", "group_id": "cidABC"}
        self.srv.group_notices.set_enabled(source, True)
        self.assertIs(json.loads(self.req(api, headers=dev)[2]).get("native_picker"), False)
        self.assertEqual(self.post(api, request, dev)[0], 403)
        self.assertEqual(self.post(api, {"action":"picker_config","url":self.srv.main_origin+"/hub/me"}, dev)[0], 403)
        bot.verified_group_name.assert_not_called()
        app = dict(app, id="ai-weekly", stage="live")
        self.srv.state.data["apps"][app["id"]] = app
        api = "/hub/api/mine?op=group-notices&app=" + app["id"]
        self.assertIs(json.loads(self.req(api, headers=dev)[2]).get("native_picker"), True)
        self.srv.group_notices.set_enabled(source, False)
        self.assertEqual(self.post(api, request, dev)[0], 403)
        self.srv.group_notices.set_enabled(source, True)
        config = {"action": "picker_config", "url": self.srv.main_origin + "/hub/me"}
        bot.picker_config.return_value = {"corpId":"example"}
        self.assertEqual(self.post(api, config, dev)[0], 200)
        for bad in ["https://other.invalid/hub/me", self.srv.main_origin + "/admin/"]:
            self.assertEqual(self.post(api, {**config, "url":bad}, dev)[0], 400)
        bot.picker_config.assert_called_once_with(config["url"])
        bot.verified_group_name.side_effect = ValueError("无法核验群成员")
        self.assertEqual(self.post(api, request, dev)[0], 409)
        self.assertEqual(self.srv.group_notices.list_groups(source, owner)["groups"], [])
        bot.verified_group_name.side_effect = None
        bot.verified_group_name.return_value = "钉钉群名"
        self.assertEqual(self.post(api, request, dev)[0], 200)
        bot.verified_group_name.assert_called_with("chat123", "cidABC", "staff-a")
        self.assertEqual(self.srv.group_notices.list_groups(source, owner)["groups"],
                         [{"cid": "cidABC", "name": "钉钉群名"}])
        self.assertEqual(self.post(api, request, self.account("other@example.com"))[0], 403)
        bot.send_group_card.assert_not_called()

    def test_binding_and_sending_through_real_entry_points(self):
        self.assertEqual(self.publish({"app.json": base.APP, "index.html": "test"})[0], 200)
        app = self.srv.state.app("lab-xiaowang-weekly")
        key = base.hubd.notice_group(app)
        dev = self.account(app["owner_email"], "staff-a")
        owner = self.account(base.core.OWNER_ADMIN)
        other = self.account("li@bolegames.com", "staff-b")
        api = "/hub/api/mine?op=group-notices&app=" + app["id"]
        perm = "/admin/api/notices"
        bot = self.srv.ding = Mock()
        bot.loaded.return_value = False
        bot.userid.return_value = "staff-a"
        self.srv.ding_mode = "on"
        self.srv.group_stream = Mock()
        self.srv.group_stream.available.return_value = True
        bot.send_group_card.return_value = True
        open_req = {"action":"group_permission", "source":key, "expected":False, "enabled":True}
        self.assertIn(self.post(perm,open_req,dev)[0], (401,403))
        self.assertEqual(self.post(perm,open_req,{**owner, "X-CSRF":"bad"})[0], 403)
        self.assertEqual(self.post(perm,open_req,owner)[0], 200)
        self.assertEqual(self.req(api,headers=other)[0], 403)
        self.assertEqual(self.req(api,headers=dev)[0], 200)
        bind = {"action":"bind","app":app["id"]}
        self.assertEqual(self.post(api,bind,{**dev, "X-CSRF":"bad"})[0], 403)
        status, result = self.post(api,bind,dev)
        self.assertEqual(status, 200, result)
        code = result["command"].split()[1]
        self.srv.group_notices.consume_challenge(code, "staff-a", "cid-pilot", "发发发")
        self.assertEqual(json.loads(self.req(api,headers=dev)[2])["groups"], [{"id":"cid-pilot","name":"发发发"}])
        self.assertEqual(self.post(api,{**bind,"action":"default","group_id":"cid-pilot"},dev)[0], 200)
        test = {**bind, "action":"test","group_id":"cid-pilot","request_id":"test-receipt-0001"}
        self.assertEqual(self.post(api,test,dev)[1]["status"], "accepted")
        bot.send_group_card.assert_called_once()
        runtime = {"request_id":"auto-receipt-0001","title":"报告","text":"已生成","path":base.core.url_path(app)}
        with patch.object(base.hubd.activity,"peer_user",return_value="mktapp"+str(app["port"])):
            self.assertEqual(self.post("/hub/api/group-notify",runtime,{"X-Real-IP":"127.0.0.1"})[0], 403)
            self.assertEqual(self.post("/hub/api/group-notify",{**runtime,"path":"/admin/"})[0], 400)
            self.assertEqual(self.post("/hub/api/group-notify",runtime)[1]["status"], "accepted")
            self.assertEqual(self.post("/hub/api/group-notify",runtime)[1]["replayed"], True)
            self.assertEqual(self.post(perm,{**open_req,"expected":True,"enabled":False},owner)[0],200)
            self.assertEqual(self.post("/hub/api/group-notify",{**runtime,"request_id":"after-revoke-0001"})[0],403)
        self.assertEqual(bot.send_group_card.call_count, 2)
        self.assertEqual(self.post(api,test,dev)[0],403)

    def test_policy_list_and_last_version_cleanup(self):
        self.publish({"app.json": base.APP, "index.html": "ok"})
        self.srv.state.set_super_admin(base.core.OWNER_ADMIN, "boss@bolegames.com", True,
                                       expire_sessions=self.srv.sessions.drop_email)
        admin = self.account("boss@bolegames.com")
        lab = self.srv.state.app("lab-xiaowang-weekly")
        key = base.hubd.notice_group(lab)
        perm = "/admin/api/notices"
        def apps():
            return {r["source"]: r for r in json.loads(self.req(perm+"?view=access", headers=admin)[2])["apps"]}
        self.assertIs(apps()[key].get("group_enabled"), False)
        self.assertNotIn("group_enabled", apps()["service:workbench"])
        change = {"action":"group_permission", "source":key, "expected":False, "enabled":True}
        self.assertEqual(self.post(perm, {**change, "source":"service:workbench"}, admin)[0], 400)
        self.assertEqual(self.post(perm, {**change, "expected":None}, admin)[0], 400)
        self.assertEqual(self.post(perm, change, admin)[0], 200)
        self.assertEqual(self.post(perm, change, admin)[0], 409)
        self.assertIs(apps()[key]["group_enabled"], True)
        self.assertEqual(apps()[key]["state"], "off")
        self.srv.group_notices.bind(key, lab["owner_email"], "group", "项目群")
        action = "/admin/api/action"
        self.assertEqual(self.post(action, {"act":"approve","id":lab["id"]}, admin)[0], 200)
        live = self.srv.state.app("weekly")
        lab["status"] = "draft"
        self.assertEqual(self.post(action, {"act":"delete","id":lab["id"]}, admin)[0], 200)
        self.assertTrue(self.srv.group_notices.enabled(key))
        live["status"] = "unlisted"
        self.assertEqual(self.post(action, {"act":"delete","id":live["id"]}, admin)[0], 200)
        self.assertFalse(self.srv.group_notices.enabled(key))
        self.assertEqual(self.srv.group_notices.list_groups(key, lab["owner_email"])["groups"], [])

    def test_bind_requires_connected_bot_and_server_verified_employee(self):
        self.publish({"app.json": base.APP, "index.html": "ok"})
        app = self.srv.state.app("lab-xiaowang-weekly")
        key = base.hubd.notice_group(app)
        api = "/hub/api/mine?op=group-notices&app=" + app["id"]
        request = {"action":"bind", "app":app["id"]}
        self.assertIn("groups", json.loads(self.req(api, headers=self.account(app["owner_email"]))[2]))
        self.srv.group_notices.set_enabled(key, True)
        self.srv.ding_mode = "on"
        self.srv.ding = Mock()
        self.srv.ding.loaded.return_value = False
        dev = self.account(app["owner_email"])
        self.assertEqual(self.post(api, request, dev)[0], 503)
        self.srv.group_stream = Mock()
        self.srv.group_stream.available.return_value = True
        self.srv.ding.userid.return_value = None
        self.assertEqual(self.post(api, request, dev)[0], 403)
        self.srv.ding.userid.return_value = "directory-id"
        self.assertEqual(self.post(api, {**request, "staff_id":"somebody"}, dev)[0], 400)
        status, result = self.post(api, request, dev)
        self.assertEqual(status, 200)
        self.srv.group_notices.consume_challenge(result["command"].split()[1], "directory-id", "cid2", "群")
        self.assertEqual(self.post(api, {**request, "app":"different"}, dev)[0], 400)

    def test_runtime_uses_bound_sender_and_handles_provider_outcomes(self):
        self.publish({"app.json": base.APP, "index.html":"ok"})
        app = self.srv.state.app("lab-xiaowang-weekly")
        source, owner = base.hubd.notice_group(app), app["owner_email"]
        path = base.core.url_path(app)
        api = "/hub/api/group-notify"
        runtime = {"request_id":"business-1", "title":"完成", "text":"报告已生成", "path":path+"详情?a=1"}
        self.assertNotEqual(self.req(api, method="GET")[0], 200)
        ledger = self.srv.group_notices
        ledger.set_enabled(source, True)
        ledger.bind(source, owner, "cid1", "群")
        ledger.set_default(source, owner, "cid1")
        self.srv.ding = Mock()
        self.srv.ding_mode = "test"
        self.srv.ding.loaded.return_value = False
        self.srv.ding.userid.return_value = "staff"
        with patch.object(base.hubd.activity, "peer_user", return_value="mktapp"+str(app["port"])):
            self.assertEqual(self.post(api, runtime)[0], 503)
            self.srv.ding_mode = "on"
            for extra in ({"source":source}, {"owner":owner}, {"app":app["id"]}):
                self.assertEqual(self.post(api, {**runtime, **extra})[0], 400)
            self.assertEqual(self.post(api, {**runtime, "group_id":"not-bound"})[0], 409)
            self.assertEqual(self.post(api, {**runtime, "request_id":"fresh", "group_id":"not-bound"})[0], 404)
            self.srv.ding.send_group_card.return_value = False
            self.assertEqual(self.post(api, runtime)[1]["status"], "failed")
            self.srv.ding.send_group_card.assert_called_once_with("cid1", "完成", "报告已生成",
                                                               self.srv.main_origin+runtime["path"])
            self.srv.ding.send_group_card.side_effect = TimeoutError()
            self.assertEqual(self.post(api, {**runtime, "request_id":"business-2"})[1]["status"], "unknown")
        self.assertEqual(self.srv.ding.send_group_card.call_count, 2)

    def test_static_and_relay_can_send_manually_without_port_but_downloads_are_excluded(self):
        self.publish({"app.json": base.APP, "index.html":"ok"})
        app = self.srv.state.app("lab-xiaowang-weekly")
        app["port"] = None
        source = base.hubd.notice_group(app)
        admin = self.account(base.core.OWNER_ADMIN)
        dev = self.account(app["owner_email"], "staff")
        mine = "/hub/api/mine?op=group-notices&app=" + app["id"]
        self.srv.ding, self.srv.ding_mode = Mock(), "on"
        self.srv.ding.loaded.return_value = False
        self.srv.ding.userid.return_value = "staff"
        self.srv.ding.send_group_card.return_value = True
        admin_api = "/admin/api/notices"
        perm = {"action":"group_permission", "source":source, "expected":False, "enabled":True}
        for app_type in ("static", "relay"):
            app["type"] = app_type
            rows = json.loads(self.req(admin_api+"?view=access", headers=admin)[2])["apps"]
            row = next((r for r in rows if r["source"] == source), {})
            self.assertIs(row.get("personal_supported"), False)
            if not self.srv.group_notices.enabled(source):
                self.assertEqual(self.post(admin_api, perm, admin)[0], 200)
                self.srv.group_notices.bind(source, app["owner_email"], "cid", "群")
            status, data = self.post(mine, {"action":"test","group_id":"cid","request_id":app_type}, dev)
            self.assertEqual((status, data.get("status")), (200, "accepted"))
        app["type"] = "download"
        self.assertEqual(self.req(mine, headers=dev)[0], 403)
        self.assertEqual(self.post(mine, {"action":"test","group_id":"cid","request_id":"download"}, dev)[0], 403)
        self.assertEqual(self.post(admin_api, {**perm,"expected":True,"enabled":False}, admin)[0], 400)
        self.assertEqual(self.srv.ding.send_group_card.call_count, 2)

    def test_queued_runtime_checks_revocation_and_owner_before_contacting_provider(self):
        self.publish({"app.json": base.APP, "index.html":"ok"})
        app = self.srv.state.app("lab-xiaowang-weekly")
        owner, source = app["owner_email"], base.hubd.notice_group(app)
        ledger = self.srv.group_notices
        ledger.set_enabled(source, True)
        ledger.bind(source, owner, "cid", "群")
        ledger.set_default(source, owner, "cid")
        self.srv.ding = bot = Mock()
        self.srv.ding_mode = "on"
        bot.userid.return_value = "staff"
        bot.loaded.return_value = False
        original = ledger.send
        def queued(action):
            def send(*args):
                deliver = args[-1]
                def ready(*fields):
                    action()
                    return deliver(*fields)
                return original(*args[:-1], ready)
            return send
        def auto(key):
            return self.post("/hub/api/group-notify", {"request_id":key, "title":"通知"})[0]
        with patch.object(base.hubd.activity, "peer_user", return_value="mktapp"+str(app["port"])):
            with patch.object(ledger, "send", side_effect=queued(lambda: ledger.set_enabled(source, False))):
                self.assertEqual(auto("switch"), 403)
            ledger.set_enabled(source, True)
            with patch.object(ledger, "send", side_effect=queued(lambda: self.srv.state.set_publish(owner, False))):
                self.assertEqual(auto("owner"), 403)
            self.srv.state.set_publish(owner, True)
            bot.userid.return_value = None
            self.assertEqual(auto("former-employee"), 403)
            bot.userid.side_effect = ValueError("unavailable")
            self.assertEqual(auto("unverified-employee"), 503)
        bot.send_group_card.assert_not_called()

    def test_known_pre_dispatch_failure_retries_same_id_and_permanent_and_ambiguous_do_not(self):
        self.publish({"app.json": base.APP, "index.html":"ok"})
        app = self.srv.state.app("lab-xiaowang-weekly")
        owner, source = app["owner_email"], base.hubd.notice_group(app)
        store = self.srv.group_notices
        store.set_enabled(source, True)
        store.bind(source, owner, "cid1", "原群")
        store.set_default(source, owner, "cid1")
        self.srv.ding = bot = Mock()
        bot.loaded.return_value = False
        self.srv.ding_mode = "on"
        def send(key):
            return self.post("/hub/api/group-notify", {"request_id":key, "title":"进度"})
        with patch.object(base.hubd.activity, "peer_user", return_value="mktapp"+str(app["port"])):
            bot.userid.side_effect = ValueError("lookup unavailable")
            status, data = send("same")
            self.assertEqual((status,data.get("status"),data.get("retryable")), (503,"failed",True))
            bot.send_group_card.assert_not_called()
            bot.userid.side_effect = None
            bot.userid.return_value = "staff"
            bot.send_group_card.side_effect = base.hubd.dingtalk.NotificationNotSent("token unavailable")
            status, data = send("same")
            self.assertEqual((data.get("status"),data.get("retryable")), ("failed",True))
            store.bind(source, owner, "cid2", "新群")
            store.set_default(source, owner, "cid2")
            bot.send_group_card.side_effect = None
            bot.send_group_card.return_value = True
            self.assertEqual(send("same")[1]["status"], "accepted")
            self.assertEqual(bot.send_group_card.call_args.args[0], "cid1")
            self.assertTrue(send("same")[1]["replayed"])
            bot.send_group_card.return_value = False
            self.assertEqual(send("rejected")[1]["status"], "failed")
            self.assertTrue(send("rejected")[1]["replayed"])
            bot.send_group_card.side_effect = TimeoutError()
            self.assertEqual(send("uncertain")[1]["status"], "unknown")
            self.assertTrue(send("uncertain")[1]["replayed"])
        self.assertEqual(bot.send_group_card.call_count, 4)
