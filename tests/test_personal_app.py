"""个人使用的上传、访问和上架边界，只在本机模拟中枢运行。"""
import concurrent.futures
import json
import unittest
from unittest import mock

import test_hub as base


class PersonalAppTests(unittest.TestCase):
    setUp = base.ServerTests.setUp
    tearDown = base.ServerTests.tearDown
    req = base.ServerTests.req

    def session(self, email):
        token = self.srv.sessions.create(email, email)
        return {"Cookie": "hub_sid=" + token, "X-CSRF": self.srv.sessions.get(token)["csrf"]}

    def upload(self, slug="weekly", kind="static", stage=None, key=None, path="/hub/api/publish", **manifest):
        headers = {"Authorization": "Bearer " + (key or self.key)}
        if stage:
            headers["X-Publish-Stage"] = stage
        data = {"name": "项目", "desc": "演示", "slug": slug, "type": kind, **manifest}
        files = {"app.json": json.dumps(data), "index.html": "hello"}
        if kind == "download":
            files["manual.txt"] = "guide"
        elif kind == "python":
            files["app.py"] = "pass"
        elif kind == "node":
            files["package.json"] = json.dumps({"scripts": {"start": "node app.js"}})
        code, _, body = self.req(path, base.make_zip(files), headers)
        return code, json.loads(body) if body.startswith("{") else {}

    def action(self, session, path, **request):
        code, _, body = self.req(path, json.dumps(request).encode(), session)
        return code, json.loads(body)

    def gate(self, path, session):
        return self.req("/hub/auth", headers={**session, "X-Original-URI": path})[0]

    def test_private_upload_and_republish_preserve_admins_live_version(self):
        st = self.srv.state
        admin = "boss@bolegames.com"
        st.add_person(admin, "作者", "boss")
        key = st.set_publish(admin, True)
        self.assertEqual(self.upload(key=key)[0], 200)
        live = dict(st.app("weekly"))
        self.assertEqual(self.upload(key=key, path="/hub/api/publish-personal")[0], 200)
        code, result = self.upload(key=key)
        self.assertEqual(code, 200)
        self.assertTrue(result.get("personal"))
        self.assertIn("/lab/boss/weekly/", result["url"])
        self.assertIn("个人使用", result["message"])
        self.assertEqual(st.app("weekly"), live)
        self.assertTrue(base.core.State(st.path).app("lab-boss-weekly")["personal"])

    def test_first_private_backend_still_requests_resources(self):
        self.srv.state.data["share_libs"] = {"media": {"name": "素材", "enabled": True}}
        options = {"kind": "python", "personal": True, "shares": ["media"], "directory": ["bj-overseas"]}
        with mock.patch.object(self.srv, "notify") as notify:
            code, data = self.upload(**options)
            self.assertEqual(code, 200)
            self.assertEqual(data["shares"][0]["state"], "pending")
            self.assertEqual(data["directory"][0]["state"], "pending")
            self.assertEqual({call.args[1] for call in notify.call_args_list},
                             {"「项目」申请使用素材库", "「项目」申请通讯录名单"})
            notify.reset_mock()
            self.assertEqual(self.upload(**options)[0], 200)
            notify.assert_not_called()
        app = self.srv.state.app("lab-xiaowang-weekly")
        self.srv.notice_audit.change(base.hubd.notice_group(app), "off", "on", "test")
        data = json.loads(self.req("/hub/api/status", headers={"Authorization": "Bearer " + self.key})[2])
        self.assertEqual(data["apps"][0]["notice_state"], "on")

    def test_download_page_remains_accurate_after_switch_without_redeploy(self):
        self.assertEqual(self.upload(kind="download")[0], 200)
        app = self.srv.state.app("lab-xiaowang-weekly")
        page = base.core.download_page(app, self.tmp.name)
        self.assertNotIn("上架", page)
        self.assertNotIn("个人使用", page)

    def test_upload_header_manifest_and_status(self):
        for slug, options in (("from-header", {"stage": "personal"}), ("from-manifest", {"personal": True})):
            with self.subTest(slug=slug):
                code, result = self.upload(slug, **options)
                self.assertEqual(code, 200)
                self.assertIs(result.get("personal"), True)
        self.assertEqual(self.upload("invalid", personal="true")[0], 400)
        data = json.loads(self.req("/hub/api/status", headers={"Authorization": "Bearer " + self.key})[2])
        self.assertIs(data.get("supports_personal"), True)
        self.assertEqual({a["slug"] for a in data["apps"]}, {"from-header", "from-manifest"})
        self.assertTrue(all(a["personal"] and "个人使用" in a["diagnosis"] for a in data["apps"]))
        owner = self.session("wang@bolegames.com")
        mine = json.loads(self.req("/hub/api/mine", headers=owner)[2])
        self.assertTrue(all(a["personal"] for a in mine["apps"]))
        admin = self.session("boss@bolegames.com")
        admin_apps = json.loads(self.req("/admin/api/state", headers=admin)[2])["apps"]
        self.assertTrue(all(a["personal"] for a in admin_apps if a["id"].startswith("lab-")))

    def test_direct_access_all_app_types_and_legacy_draft(self):
        owner = self.session("wang@bolegames.com")
        admin = self.session("boss@bolegames.com")
        colleague = self.session("reader@bolegames.com")
        for kind in ("static", "python", "node", "relay", "download"):
            with self.subTest(kind=kind):
                options = {"relay_to": "http://10.0.0.1:9000"} if kind == "relay" else {}
                code, _ = self.upload(kind, kind=kind, personal=True, **options)
                self.assertEqual(code, 200)
                app = self.srv.state.app("lab-xiaowang-" + kind)
                app["perm"] = {"default": "edit"}
                url = "/lab/xiaowang/" + kind + ("/manual.txt" if kind == "download" else "/")
                self.assertEqual(self.gate(url, colleague), 403)
                self.assertEqual(self.gate(url, {}), 401)
                self.assertEqual(self.gate(url, owner), 204)
                self.assertEqual(self.gate(url, admin), 204)
        self.assertEqual(self.upload("ordinary")[0], 200)
        self.assertEqual(self.gate("/lab/xiaowang/ordinary/", colleague), 204)
        self.assertEqual(self.gate("/lab/xiaowang/missing/", colleague), 403)

    def test_only_author_can_switch_draft_and_private_cannot_be_listed(self):
        owner = self.session("wang@bolegames.com")
        admin = self.session("boss@bolegames.com")
        self.srv.state.person("wang@bolegames.com")["super"] = True
        self.assertEqual(self.upload()[0], 200)
        aid = "lab-xiaowang-weekly"
        endpoint = "/hub/api/mine?op=personal"
        self.assertEqual(self.action(admin, endpoint, id=aid)[0], 404)
        self.assertEqual(self.action({**owner, "X-CSRF": ""}, endpoint, id=aid)[0], 403)
        self.assertEqual(self.action(owner, endpoint, id=aid, personal="false")[0], 400)
        self.assertEqual(self.action(owner, endpoint, id=aid)[0], 200)
        with mock.patch.object(self.srv, "notify") as notify:
            self.assertFalse(self.action(owner, "/hub/api/mine?op=submit", id=aid)[1]["ok"])
            self.assertFalse(self.action(owner, "/hub/api/mine?op=self", act="approve", id=aid)[1]["ok"])
            self.assertFalse(self.action(admin, "/admin/api/action", act="approve", id=aid)[1]["ok"])
            notify.assert_not_called()
        self.assertIsNone(self.srv.state.app("weekly"))
        self.assertEqual(self.action(owner, endpoint, id=aid, personal=False)[0], 200)
        self.assertEqual(self.srv.state.app(aid)["status"], "draft")
        self.assertIsNone(self.srv.state.app("weekly"))
        self.assertTrue(self.action(owner, "/hub/api/mine?op=submit", id=aid)[1]["ok"])
        self.assertEqual(self.action(owner, endpoint, id=aid)[0], 400)
        self.assertTrue(self.action(admin, "/admin/api/action", act="approve", id=aid)[1]["ok"])
        self.assertEqual(self.action(owner, endpoint, id="weekly")[0], 404)

    def test_submit_and_private_conversion_cannot_both_succeed(self):
        self.assertEqual(self.upload()[0], 200)
        owner = self.session("wang@bolegames.com")
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(self.action, owner, "/hub/api/mine?op=" + op, id="lab-xiaowang-weekly")
                       for op in ("submit", "personal")]
            self.assertEqual(sorted(f.result()[0] for f in futures), [200, 400])
        app = self.srv.state.app("lab-xiaowang-weekly")
        self.assertIn((bool(app.get("personal")), app["status"]), ((True, "draft"), (False, "pending")))

    def test_colliding_same_owner_live_and_lab_ids_do_not_replace_each_other(self):
        st = self.srv.state
        st.add_person("boss@bolegames.com", "作者", "boss")
        key = st.set_publish("boss@bolegames.com", True)
        self.assertEqual(self.upload("lab-boss-weekly", key=key)[0], 200)
        self.assertEqual(self.upload(key=key, personal=True)[0], 400)
        self.assertEqual(st.app("lab-boss-weekly")["stage"], "live")
        self.assertEqual(self.upload("report", key=key, personal=True)[0], 200)
        self.assertEqual(self.upload("lab-boss-report", key=key)[0], 400)
        self.assertTrue(st.app("lab-boss-report")["personal"])
        self.assertEqual(self.upload("lab-boss-report", key=key, stage="lab")[0], 200)
        admin = self.session("boss@bolegames.com")
        self.assertFalse(self.action(admin, "/admin/api/action", act="approve", id="lab-boss-lab-boss-report")[1]["ok"])

    def test_failed_deploy_keeps_existing_route_private_after_restart(self):
        st = self.srv.state
        self.assertEqual(self.upload()[0], 200)
        with mock.patch.object(self.srv, "dry", False), mock.patch.object(base.hubd, "ops") as ops:
            ops.return_value.write_nginx.side_effect = RuntimeError("simulated route update failure")
            self.assertEqual(self.upload(stage="personal")[0], 500)
        self.assertTrue(base.core.State(st.path).app("lab-xiaowang-weekly").get("personal"))
        self.assertEqual(self.gate("/lab/xiaowang/weekly/", self.session("reader@bolegames.com")), 403)

    def test_failed_save_does_not_open_personal_route(self):
        self.assertEqual(self.upload(personal=True)[0], 200)
        owner = self.session("wang@bolegames.com")
        with mock.patch.object(self.srv.state, "save", side_effect=OSError("injected storage failure")):
            self.assertEqual(self.action(owner, "/hub/api/mine?op=personal", id="lab-xiaowang-weekly", personal=False)[0], 500)
        self.assertEqual(self.gate("/lab/xiaowang/weekly/", self.session("reader@bolegames.com")), 403)
