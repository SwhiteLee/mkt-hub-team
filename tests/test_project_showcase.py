"""信息编辑、发布包图片、版本隔离和功能申请。只使用临时站。"""
import base64
import hashlib
import os
import struct
import json
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

import test_management as management

base = management.base
core, hubd = base.core, base.hubd


def png(color):
    header = struct.pack(">IIBBBBB", 72, 48, 8, 2, 0, 0, 0)
    pixel = hashlib.sha256(color.encode()).digest()[:3]
    return hubd.showcase._png(header, (b"\0" + pixel * 72) * 48)


def upload(color):
    return "data:image/png;base64," + base64.b64encode(png(color)).decode()


class ProjectTests(unittest.TestCase):
    setUp = base.ServerTests.setUp
    tearDown = base.ServerTests.tearDown
    req = base.ServerTests.req
    publish = base.ServerTests.publish
    login_admin = base.ServerTests.login_admin
    dev_login = base.ServerTests.dev_login
    _all_cookies = staticmethod(base.ServerTests._all_cookies)
    raw_action = management.ManagementTests.action
    seed = management.ManagementTests.seed

    def action(self, body, *args, **kwargs):
        prefix, _, verb = body.get("act", "").partition("_")
        if prefix in ("share", "directory") and verb in ("grant", "deny", "open", "revoke"):
            versions = hubd.project_access.revisions(self.srv.state.data, self.srv.state.app(body["id"]))
            body = {"expected_revision": versions["shares" if prefix == "share" else "directory"], **body}
        return self.raw_action(body, *args, **kwargs)

    def mine(self, sid):
        return json.loads(self.req("/hub/api/mine", headers={"Cookie": sid})[2])

    def send(self, creds, body, op="metadata"):
        if op == "request-access":
            versions = hubd.project_access.revisions(self.srv.state.data, self.srv.state.app(body["id"]))
            body = {"access_revisions": versions, **body}
        return self.action(body, *creds, path="/hub/api/mine?op=" + op)

    def software(self, version, **files):
        package = {"app.json": json.dumps(dict(name="导出工具", slug="exporter", desc="导出视频",
                                                type="download", how="解压使用", version=version)), "tool.zip": "test"}
        return self.publish({**package, **files})

    def restart(self):
        """用同一临时目录重新启动，覆盖项目迁移及钉钉权限数据库重载。"""
        self.srv.shutdown()
        self.srv.server_close()
        self.srv.activity.db.close()
        self.srv = hubd.Server(("127.0.0.1", 0), self.tmp.name, base.FakeBole(), dry=True)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def test_standard_library_publish_gallery_and_edit(self):
        with patch.multiple(hubd.showcase, Image=None, HAS_WEBP=False):
            _, live = self.seed()
            self.assertTrue(live["icon_asset"].endswith(".png"))
            self.assertEqual(self.software("1", **{"hub-assets/screen-1.png": png("red")})[0], 200)
            credentials = self.dev_login()
            app = next(x for x in self.mine(credentials[0])["apps"] if x["type"] == "download")
            self.assertEqual(app["upload_format"], "png")
            self.assertTrue(app["screenshots"][0]["url"].endswith(".png"))
            req = dict(id=app["id"], name="剪辑", group="视频", icon=upload("green"),
                       versions=[dict(id=app["id"], revision=app["revision"], screenshots=[upload("blue")])])
            self.assertTrue(self.send(credentials, req)[1]["ok"])
            read = hubd.showcase.fields(self.srv.state.app(app["id"]))
            for path in (read["icon"], read["screenshots"][0]["url"]):
                with urllib.request.urlopen(urllib.request.Request(self.base + path, headers={"Cookie":credentials[0]})) as res:
                    self.assertEqual(res.headers["Content-Type"], "image/png")
                    self.assertTrue(res.read().startswith(hubd.showcase.PNG))

    def test_basic_png_rejects_invalid_payloads(self):
        valid = png("blue")
        pack = hubd.showcase._png
        ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
        with patch.object(hubd.showcase, "Image", None):
            for payload in (b"bad", valid + b"extra", valid[:-1], valid[:21] + b"x" + valid[22:],
                            pack(ihdr, b"\0"*50000), pack(ihdr, b"\5"+b"\0"*4),
                            pack(struct.pack(">IIBBBBB", 8192, 8192, 8, 6, 0, 0, 0), b"\0")):
                with self.assertRaises(core.Refuse):
                    hubd.showcase.normalise(payload, False)
            self.assertTrue(hubd.showcase.normalise(pack(ihdr, b"\0"*5), False).startswith(hubd.showcase.PNG))

    def test_fixed_edit_follows_access_and_no_lifecycle(self):
        visitor = "hub_sid=" + self.srv.sessions.create("someone@example.test", "访客")
        for key in ("fixed-insight", "fixed-reports"):
            app = next(f for f in self.srv.fixed_apps() if f["id"] == key)
            req = dict(act="set_metadata", id=key, name="新名称", group="新分类", in_nav=True, icon=upload("blue"),
                       versions=[dict(id=key, revision=hubd.showcase.fields(app)["revision"], desc="用途说明")])
            self.assertTrue(self.action(req)[1]["ok"])
            get = lambda: json.loads(self.req("/hub/whoami", headers={"Cookie": visitor})[2])
            self.assertIn(self.srv.main_origin + app["url_path"], [r["url"] for r in get()["navigation"]])
            self.assertEqual(get()["fixed_display"][app["url_path"]]["desc"], "用途说明")
            self.assertTrue(self.action(dict(act="set_perm", id=key, default="none"))[1]["ok"])
            self.assertNotIn(app["url_path"], get()["fixed_display"])
            self.assertEqual(get()["navigation"], [])
            for action in ("unlist", "delete"):
                self.assertFalse(self.action(dict(act=action, id=key))[1]["ok"])

    def test_fixed_ids_and_paths_reserved_for_all_listing_routes(self):
        st = self.srv.state
        st.add_person("boss@bolegames.com", "模拟管理员", "boss")
        key = st.set_publish("boss@bolegames.com", True)
        for slug in ("fixed-software", "software", "fixed-insight", "fixed-reports"):
            with self.subTest(slug=slug):
                files = {"app.json": base.APP.replace("weekly", slug), "index.html": "test"}
                self.assertEqual(self.publish(files)[0], 200)  # 独立的内测网址仍可用
                lab = "lab-xiaowang-" + slug
                self.assertFalse(self.action(dict(act="approve", id=lab))[1]["ok"])
                self.assertEqual(self.publish(files, key)[0], 400)
                self.assertIsNone(st.app(slug))
                st.data["apps"][slug] = dict(st.app(lab), id=slug, stage="live", status="unlisted")
                self.assertFalse(self.action(dict(act="relist", id=slug))[1]["ok"])
                self.assertEqual(st.app(slug)["status"], "unlisted")
                self.assertTrue(self.action(dict(act="delete", id=slug))[1]["ok"])

    def test_legacy_fixed_software_collision_requires_explicit_permission_target(self):
        st = self.srv.state
        aid = "fixed-software"
        lab = "lab-xiaowang-" + aid
        self.assertEqual(self.publish({"app.json": base.APP.replace("weekly", aid), "index.html": "test"})[0], 200)
        st.data["apps"][aid] = dict(st.app(lab), id=aid, stage="live", status="listed", name="软件下载")
        st.save()
        req = dict(act="set_perm", id=aid, default="none")
        for extra in ({}, {"target_type": "unknown"}, {"target_type": None}):
            self.assertFalse(self.action({**req, **extra})[1]["ok"])
        self.assertNotIn("software", st.data.get("fixed_perm", {}))
        self.assertNotIn("perm", st.app(aid))
        self.assertTrue(self.action(dict(req, target_type="app"))[1]["ok"])
        self.assertNotIn("software", st.data.get("fixed_perm", {}))
        employee = {"Cookie": "hub_sid=" + self.srv.sessions.create("staff@example.test", "模拟员工")}
        def auth(path):
            return self.req("/hub/auth", headers={**employee, "X-Original-URI": path})[0]
        self.assertEqual((auth("/fixed-software/"), auth("/software/")), (403, 204))
        self.assertTrue(self.action(dict(req, target_type="fixed"))[1]["ok"])
        self.assertTrue(self.action(dict(req, target_type="app", default="view"))[1]["ok"])
        self.assertEqual((auth("/fixed-software/"), auth("/software/")), (204, 403))
        self.assertEqual(self.req("/software/", headers=employee)[0], 403)
        self.restart()
        for key in (lab, aid):
            self.assertEqual(self.srv.state.app(key)["perm"]["default"], "view")
        self.assertEqual(self.srv.state.data["fixed_perm"]["software"]["default"], "none")

    def test_legacy_software_path_uses_fixed_access(self):
        _, live = self.seed()
        self.srv.state.data["apps"]["software"] = dict(live, slug="software", id="software")
        self.assertTrue(self.action(dict(act="set_perm", id="fixed-software", default="none"))[1]["ok"])
        employee = {"Cookie": "hub_sid=" + self.srv.sessions.create("staff@example.test", "模拟员工")}
        for path in ("/software", "/software/", "/software/?app=weekly"):
            self.assertEqual(self.req("/hub/auth", headers={**employee, "X-Original-URI": path})[0], 403)
        self.assertNotIn("perm", self.srv.state.app("software"))

    def test_ordinary_fixed_prefix_and_same_display_name_are_allowed(self):
        slug = "fixed-gallery"
        manifest = dict(json.loads(base.APP), slug=slug, name="软件下载")
        self.assertEqual(self.publish({"app.json": json.dumps(manifest), "index.html": "test"})[0], 200)
        self.assertTrue(self.action(dict(act="approve", id="lab-xiaowang-" + slug))[1]["ok"])
        req = dict(act="set_perm", default="none")
        self.assertFalse(self.action(dict(req, id=slug, target_type="fixed"))[1]["ok"])
        self.assertFalse(self.action(dict(req, id="fixed-software", target_type="app"))[1]["ok"])
        self.assertTrue(self.action(dict(req, id=slug))[1]["ok"])
        self.assertEqual(self.srv.state.app(slug)["perm"]["default"], "none")
        self.assertNotIn("software", self.srv.state.data.get("fixed_perm", {}))

    def test_live_software_media_follows_download_access_in_same_session(self):
        self.assertEqual(self.software("1", **{"hub-assets/screen-1.png": png("red"),
                                               "hub-assets/illustration-2.png": png("green")})[0], 200)
        lab = "lab-xiaowang-exporter"
        self.assertTrue(self.action(dict(act="approve", id=lab))[1]["ok"])
        live = hubd.showcase.fields(self.srv.state.app("exporter"))
        urls = [item["url"] for item in live["screenshots"]] + [live["icon"]]
        self.assertEqual(len(urls), 3)
        preview = hubd.showcase.fields(self.srv.state.app(lab))["screenshots"][0]["url"]
        email = "employee@bolegames.com"
        employee = {"Cookie": "hub_sid=" + self.srv.sessions.create(email, "模拟员工")}
        admin = {"Cookie": self.login_admin()[0]}
        root = Path(self.tmp.name) / "apps"
        release = root / "exporter" / "release"
        release.mkdir(parents=True)
        (release / "tool.zip").write_bytes(b"test")
        detail = "/software/?app=exporter"

        def grant(level):
            self.assertTrue(self.action(dict(act="set_perm", id="fixed-software",
                                             default="edit", users={email: level}))[1]["ok"])

        with patch.dict(os.environ, {"MKT_APPS_ROOT": str(root)}):
            status, _, html = self.req(detail, headers=employee)
            self.assertEqual(status, 200)
            for url in urls:
                self.assertIn(url, html)
                self.assertEqual(self.req(url, headers=employee, method="HEAD")[0], 200)
            grant("none")
            self.assertEqual(self.req(detail, headers=employee)[0], 403)
            for url in urls:
                self.assertEqual(self.req(url, headers=employee, method="HEAD")[0], 403)
                self.assertEqual(self.req(url, headers=employee)[0], 403)
                self.assertEqual(self.req(url, headers=admin, method="HEAD")[0], 200)
            self.assertEqual(self.req(preview, headers=employee, method="HEAD")[0], 200)
            grant("view")
            self.assertEqual(self.req(detail, headers=employee)[0], 200)
            for url in urls:
                self.assertEqual(self.req(url, headers=employee, method="HEAD")[0], 200)

    def test_gallery_upload_order_clear_persist_and_isolation(self):
        self.assertEqual(self.software("1", **{"hub-assets/screen-1.png": png("red"),
                                                "hub-assets/illustration-2.png": png("green")})[0], 200)
        lab = "lab-xiaowang-exporter"
        self.assertTrue(self.action(dict(act="approve", id=lab))[1]["ok"])
        self.assertEqual(self.software("2")[0], 200)
        credentials = self.dev_login()
        read = lambda: {a["id"]: a for a in self.mine(credentials[0])["apps"]}
        original = read()
        shots = original["exporter"]["screenshots"]
        self.assertEqual([p["illustration"] for p in shots], [False, True])
        req = dict(id="exporter", name="新工具", group="视频", icon=upload("green"),
                   versions=[dict(id=lab, revision=original[lab]["revision"], desc="新版", how="安装新版",
                                  screenshots=[upload("yellow")])])
        self.assertTrue(self.send(credentials, req)[1]["ok"])
        updated = read()
        self.assertEqual(updated["exporter"]["screenshots"], shots)
        self.assertEqual(updated["exporter"]["how"], "解压使用")
        self.assertEqual(updated[lab]["how"], "安装新版")
        self.assertEqual(updated[lab]["name"], updated["exporter"]["name"])
        self.assertEqual(updated["exporter"]["icon"].split("/")[-1], updated[lab]["icon"].split("/")[-1])
        self.assertFalse(self.send(credentials, req)[1]["ok"])
        def change(values):
            return self.send(credentials, dict(id="exporter", name="新工具", group="视频", versions=[
                dict(id="exporter", revision=read()["exporter"]["revision"], screenshots=values)]))[1]["ok"]
        self.assertFalse(change([upload("blue")]*6))
        self.assertFalse(change(["data:image/png;base64,ZmFrZQ=="]))
        self.assertFalse(change([updated[lab]["screenshots"][0]["url"]]))
        self.assertTrue(change([p["url"] for p in shots[::-1]]))
        self.assertEqual(read()["exporter"]["screenshots"], shots[::-1])
        self.assertTrue(change([]))
        self.assertFalse(read()["exporter"]["auto_screens"])
        self.assertTrue(self.action(dict(act="approve", id=lab))[1]["ok"])
        self.assertEqual(len(read()["exporter"]["screenshots"]), 1)
        self.assertTrue(change([]))
        self.assertEqual(self.software("3", **{"hub-assets/screen-1.png": png("black")})[0], 200)
        self.assertEqual(read()[lab]["screenshots"], [])
        self.assertEqual(read()[lab]["name"], "新工具")

    def test_image_authorization_and_invalid_writes(self):
        _, live = self.seed()
        owner = self.dev_login()
        other = self.dev_login("other@example.test")
        live["perm"] = {"default":"none"}
        image = self.mine(owner[0])["apps"][-1]["icon"]
        self.assertTrue(image)
        self.assertEqual(self.req(image, headers={"Cookie":other[0]})[0], 403)
        self.assertEqual(self.req(image)[0], 401)
        request = urllib.request.Request(self.base + image, headers={"Cookie":owner[0]})
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.headers["Content-Type"], "image/webp" if hubd.showcase.HAS_WEBP else "image/png")
        req = dict(id="weekly", name="周报", group="分析")
        self.assertEqual(self.send(other, req)[0], 403)
        self.assertEqual(self.send((owner[0],"wrong"), req)[0], 403)
        self.assertEqual(self.send(owner, dict(req, in_nav=True))[0], 403)
        self.assertFalse(self.send(owner, dict(req, icon="https://example.invalid"))[1]["ok"])
        self.assertTrue(self.send(owner, dict(req, icon=None))[1]["ok"])
        self.assertEqual(self.req(image, headers={"Cookie":owner[0]})[0], 404)
        prepare = self.srv.media.prepare
        def revoke(body):
            data = prepare(body)
            self.srv.sessions.drop_email("wang@bolegames.com")
            return data
        with patch.object(self.srv.media, "prepare", revoke):
            self.assertEqual(self.send(owner, dict(req, name="未授权变更", icon=upload("blue")))[0], 403)
        self.assertEqual(self.srv.state.app("weekly")["name"], "周报")

    def test_preapply_waits_for_backend_and_separate_approval(self):
        self.srv.state.data["share_libs"] = {"assets": dict(name="素材", enabled=True)}
        def package(kind):
            manifest = dict(name="预申请", slug="prepare", desc="素材查询", type=kind)
            files = {}
            if kind == "relay":
                manifest["relay_to"] = "http://10.0.0.1:9000"
            else:
                files["index.html" if kind == "static" else "app.py"] = "test"
            return {"app.json": json.dumps(manifest), **files}

        self.assertEqual(self.publish(package("static"))[0], 200)
        aid = "lab-xiaowang-prepare"
        owner = self.dev_login()
        request = dict(id=aid, shares=["assets"], directory=["bj-overseas"], notice=["group"], reason="测试预申请")
        self.assertEqual(self.send(self.login_admin(), request, "request-access")[0], 403)
        self.assertTrue(self.send(owner, request, "request-access")[1]["ok"])
        self.assertFalse(self.send(owner, dict(request, notice=[]), "request-access")[1]["ok"])
        share = dict(act="share_grant", id=aid, share="assets")
        directory = dict(act="directory_grant", id=aid, list="bj-overseas")

        def waiting():
            row = self.mine(self.dev_login()[0])["apps"][0]
            self.assertEqual(row["notice"]["group"], "pending")
            for field in ("shares", "directory"):
                self.assertEqual(row[field][0]["state"], "waiting_backend")
                self.assertFalse(self.srv.state.app(aid).get(field))
            for action in (share, directory):
                self.assertFalse(self.action(action)[1]["ok"])
            app = self.srv.state.app(aid)
            self.assertFalse(core.effective_shares(self.srv.state.data, app))
            self.assertFalse(core.effective_directory(self.srv.state.data, app))
        waiting()
        self.restart()
        self.assertEqual(self.publish(package("relay"))[0], 200)
        waiting()
        self.assertEqual(self.publish(package("python"))[0], 200)
        owner = self.dev_login()
        row = self.mine(owner[0])["apps"][0]
        for field in ("shares", "directory"):
            self.assertEqual(row[field][0]["state"], "pending")
        self.assertTrue(self.action(share)[1]["ok"])
        row = self.mine(owner[0])["apps"][0]
        self.assertEqual(row["shares"][0]["state"], "active")
        self.assertEqual(row["directory"][0]["state"], "pending")
        self.assertTrue(self.action(directory)[1]["ok"])
        self.assertTrue(self.action(dict(share, act="share_revoke"))[1]["ok"])
        self.assertTrue(self.action(dict(directory, act="directory_revoke"))[1]["ok"])
        self.restart()
        self.assertEqual(self.publish(package("python"))[0], 200)
        row = self.mine(self.dev_login()[0])["apps"][0]
        for field in ("shares", "directory"):
            self.assertEqual(row[field][0]["state"], "pending")

    def test_admin_selects_scopes_without_application(self):
        data = self.srv.state.data
        data["share_libs"] = {i: dict(name=i, enabled=i!="off") for i in ("studio", "art", "off")}
        directory = list(data["dirlists"])[:2]
        self.assertEqual(len(directory), 2)
        def package(kind):
            return {"app.json": json.dumps(dict(name="权限测试", slug="scope", desc="管理", type=kind)),
                    "app.py" if kind=="python" else "index.html": "demo"}
        lab = "lab-xiaowang-scope"
        self.assertEqual(self.publish(package("static"))[0], 200)
        key = core.share_key(self.srv.state.app(lab))
        request = dict(act="share_open", id=lab, project=key, resources=["studio", "art"])
        self.assertFalse(self.action(request)[1]["ok"])
        self.assertEqual(self.publish(package("python"))[0], 200)
        self.assertTrue(self.action(dict(act="approve", id=lab))[1]["ok"])
        # 管理入口要求管理员会话，普通开发者按 need_admin 的约定返回 401。
        status, denied = self.action(request, *self.dev_login())
        self.assertEqual(status, 401)
        self.assertFalse(denied["ok"])
        self.assertIn("管理员", denied["message"])
        self.assertEqual(self.action(request, self.login_admin()[0], "wrong")[0], 403)
        for invalid in [[], "studio", ["studio", "off"], ["studio", "other"], [123]]:
            self.assertFalse(self.action(dict(request, resources=invalid))[1]["ok"])
        self.assertFalse(self.action(dict(request, project="other|scope"))[1]["ok"])
        self.assertNotIn(key, data.get("share_grants", {}))
        with patch.object(self.srv.state, "save", side_effect=OSError("模拟保存失败")):
            with self.assertRaises(OSError):
                revision = hubd.project_access.revisions(data, self.srv.state.app(lab))["shares"]
                hubd.project_access.open_resources(self.srv, self.srv.state.app(lab), "boss@bolegames.com",
                                                   "shares", dict(request, expected_revision=revision))
        self.assertEqual(hubd.project_access.revisions(data, self.srv.state.app(lab))["shares"], revision)
        self.assertNotIn(key, data.get("share_grants", {}))
        for aid in (lab, "scope"):
            self.assertFalse(self.srv.state.app(aid)["shares"])
            self.assertFalse(self.srv.state.app(aid)["share_applied"])
        with patch.object(self.srv, "share_sync", wraps=self.srv.share_sync) as sync:
            self.assertTrue(self.action(request)[1]["ok"])
            self.assertEqual(sync.call_count, 1)
        self.assertFalse(self.action(request)[1]["ok"])
        dr = dict(request, act="directory_open", id="scope", resources=directory)
        self.assertFalse(self.action(dict(dr, resources=[directory[0],"missing"]))[1]["ok"])
        self.assertNotIn(key, data.get("directory_grants", {}))
        self.assertTrue(self.action(dr)[1]["ok"])
        self.assertNotIn(key, data.get("project_requests", {}))
        self.restart()
        self.assertEqual(self.publish(package("python"))[0], 200)
        for aid in (lab, "scope"):
            app = self.srv.state.app(aid)
            self.assertEqual(app["share_applied"], ["art", "studio"])
            self.assertEqual(app["directory_applied"], sorted(directory))
        self.assertTrue(self.action(dict(act="share_revoke", id=lab, share="studio"))[1]["ok"])
        self.assertTrue(self.action(dict(act="directory_revoke", id="scope", list=directory[1]))[1]["ok"])
        self.restart()
        self.assertEqual(self.publish(package("python"))[0], 200)
        saved=core.State(self.srv.state.path)
        for aid in (lab, "scope"):
            app=saved.app(aid)
            self.assertEqual(core.effective_shares(saved.data,app),["art"])
            self.assertEqual(core.effective_directory(saved.data,app),directory[:1])
            self.assertNotIn("studio",app["shares"])
            self.assertNotIn(directory[1],app["directory"])
        self.assertTrue(self.action(dict(act="dirlist_del", list=directory[0]))[1]["ok"])
        self.assertTrue(self.action(dict(act="dirlist_add", list=directory[0], name="新名单", depts=[1]))[1]["ok"])
        for aid in (lab, "scope"):
            self.assertFalse(self.srv.state.app(aid)["directory"])
            self.assertEqual(self.srv.state.app(aid)["share_applied"], ["art"])

    def test_direct_grant_can_be_revoked_while_backend_is_absent(self):
        self.srv.state.data["share_libs"] = {"studio": dict(name="设计素材", enabled=True)}
        def publish(kind):
            return self.publish({"app.json": json.dumps(dict(name="资料工具", slug="scoped", desc="查询", type=kind)),
                                 "app.py" if kind=="python" else "index.html": "demo"})[0]
        self.assertEqual(publish("python"), 200)
        aid = "lab-xiaowang-scoped"
        key = core.share_key(self.srv.state.app(aid))
        for action, sid in (("share_open", "studio"), ("directory_open", "bj-overseas")):
            self.assertTrue(self.action(dict(act=action, id=aid, project=key, resources=[sid]))[1]["ok"])
        self.assertEqual(publish("static"), 200)
        admin = self.login_admin()
        state = json.loads(self.req("/admin/api/state", headers={"Cookie": admin[0]})[2])
        self.assertEqual(state["share_orphans"][0]["share"], "studio")
        self.assertTrue(self.action(dict(act="share_revoke", id=aid, share="studio"))[1]["ok"])
        self.assertTrue(self.action(dict(act="directory_revoke", id=aid, list="bj-overseas"))[1]["ok"])
        self.restart()
        self.assertEqual(publish("python"), 200)
        app = self.srv.state.app(aid)
        self.assertFalse(app["share_applied"])
        self.assertFalse(app["directory_applied"])

    def test_manual_permissions_share_and_revoke(self):
        libs = {f"art{i}": dict(name=f"素材{i}", enabled=True) for i in range(8)}
        self.srv.state.data["share_libs"] = libs
        app = {"app.json": json.dumps(dict(name="视频助手", slug="video", desc="转码", type="python")), "app.py":"x"}
        self.assertEqual(self.publish(app)[0], 200)
        lab = "lab-xiaowang-video"
        self.assertTrue(self.action(dict(act="approve", id=lab))[1]["ok"])
        owner = self.dev_login()
        req = dict(id="video", shares=list(libs), directory=["bj-overseas"], notice=["group","personal"], reason="示例")
        self.assertFalse(self.send(owner, dict(req, shares=["bad"]), "request-access")[1]["ok"])
        self.assertTrue(self.send(owner, req, "request-access")[1]["ok"])
        for p in self.mine(owner[0])["apps"]:
            self.assertEqual(len(p["shares"]), 8)
            self.assertTrue(all(x["state"]=="pending" for x in p["shares"]))
            self.assertEqual(p["notice"], {"group":"pending", "personal":"pending"})
        self.assertFalse(self.send(owner, req, "request-access")[1]["ok"])
        self.assertEqual(self.srv.notice_audit.permissions()[0], {})
        self.assertTrue(self.action(dict(act="share_grant", id=lab, share="art1"))[1]["ok"])
        self.assertTrue(self.action(dict(act="directory_grant", id="video", list="bj-overseas"))[1]["ok"])
        self.assertEqual(self.publish(app)[0], 200)
        for aid in [lab, "video"]:
            self.assertEqual(self.srv.state.app(aid)["share_applied"], ["art1"])
            self.assertEqual(self.srv.state.app(aid)["directory_applied"], ["bj-overseas"])
        self.assertTrue(self.action(dict(act="share_revoke", id="video", share="art1"))[1]["ok"])
        data=core.State(self.srv.state.path).data
        self.assertTrue(all(not core.effective_shares(data,p) for p in data["apps"].values()))

    def test_existing_project_grants_migrate_once_and_stay_revoked(self):
        def package(slug):
            manifest = dict(name="视频", slug=slug, type="python", desc="转码",
                            shares=["assets", "pending"], directory=["bj-overseas", "cd-overseas"])
            return {"app.json": json.dumps(manifest), "app.py": "x"}

        lab, live = "lab-xiaowang-video", "video"
        state = self.srv.state
        state.data["share_libs"] = {i: dict(name=i, enabled=True) for i in ("assets", "pending")}
        self.assertEqual(self.publish(package(live))[0], 200)
        self.assertTrue(self.action(dict(act="approve", id=lab))[1]["ok"])
        self.assertTrue(self.action(dict(act="share_grant", id=lab, share="assets"))[1]["ok"])
        self.assertTrue(self.action(dict(act="directory_grant", id=lab, list="bj-overseas"))[1]["ok"])
        self.assertEqual(self.publish(package("other"))[0], 200)
        state.add_person("other@bolegames.com", "小李", "xiaoli")
        self.assertEqual(self.publish(package(live), state.set_publish("other@bolegames.com", True))[0], 200)
        versions = self.admin_app(live)["access_revisions"]
        self.assertEqual(versions, self.admin_app(lab)["access_revisions"])
        for aid in ("lab-xiaoli-video", "lab-xiaowang-other"):
            for field, act, params in (("shares", "share_grant", dict(share="assets")),
                                       ("directory", "directory_grant", dict(list="bj-overseas"))):
                result = self.raw_action(dict(act=act, id=aid, expected_revision=versions[field], **params))[1]
                self.assertFalse(result["ok"])
                self.assertIn("刷新", result["message"])

        # 旧数据已有项目授权，只有内测版声明过库和名单，人员访问设置各自保留。
        for aid in (lab, live):
            state.app(aid).pop("declared_shares")
            state.app(aid).pop("declared_directory")
        state.app(live).update(shares=[], directory=[], share_applied=[], directory_applied=[],
                               perm={"default": "none"})
        self.assertEqual(core.effective_shares(state.data, state.app(live)), [])
        self.assertEqual(core.effective_directory(state.data, state.app(live)), [])
        state.save()

        def check(granted):
            st = self.srv.state
            self.assertEqual(st.app(live)["perm"], {"default": "none"})
            self.assertNotIn("perm", st.app(lab))
            for aid in (lab, live, "lab-xiaowang-other", "lab-xiaoli-video"):
                app = st.app(aid)
                allowed = granted and aid in (lab, live)
                shares = ["assets"] if allowed else []
                directory = ["bj-overseas"] if allowed else []
                self.assertEqual(core.effective_shares(st.data, app), shares, aid)
                self.assertEqual(core.effective_directory(st.data, app), directory, aid)
                self.assertEqual(app["share_applied"], shares, aid)
                self.assertEqual(app["directory_applied"], directory, aid)

        self.restart()
        check(True)
        self.assertTrue(self.action(dict(act="share_revoke", id=live, share="assets"))[1]["ok"])
        self.assertTrue(self.action(dict(act="directory_revoke", id=lab, list="bj-overseas"))[1]["ok"])
        check(False)
        self.restart()
        check(False)
        self.assertEqual(self.publish(package(live))[0], 200)
        self.assertTrue(self.action(dict(act="approve", id=lab))[1]["ok"])
        check(False)
        self.restart()
        check(False)

    def test_notice_approval_denial_and_reapplication(self):
        package = {"app.json": json.dumps(dict(name="申请测试", slug="demo", desc="测试", type="python")), "app.py":"x"}
        self.assertEqual(self.publish(package)[0], 200)
        aid = "lab-xiaowang-demo"
        developer = self.dev_login()
        apply = lambda *channels: self.send(developer, dict(id=aid, notice=list(channels)), "request-access")
        self.assertTrue(apply("personal", "group")[1]["ok"])
        key = hubd.notice_group(self.srv.state.app(aid))
        admin = self.login_admin()
        manage = lambda **fields: self.action(dict(source=key, **fields), *admin, path="/admin/api/notices")
        self.assertEqual(manage(expected="off", state="on")[0], 403)
        self.assertEqual(manage(action="deny_request", channel="personal")[0], 403)
        self.assertTrue(self.action(dict(act="set_super_admin", email="boss@bolegames.com", on=True),
                                    *self.dev_login(core.OWNER_ADMIN))[1]["ok"])
        admin = self.login_admin()
        def pending_revision():
            result = self.req("/admin/api/notices?view=access", headers={"Cookie": admin[0]})
            apps = json.loads(result[2])["apps"]
            return next(a for a in apps if a["source"] == key)["requests"]["personal"]["revision"]
        revision = pending_revision()
        self.assertTrue(manage(action="deny_request", channel="personal", request_revision=revision)[1]["ok"])
        self.assertEqual(self.mine(developer[0])["apps"][0]["notice"]["personal"], "rejected")
        self.assertTrue(apply("personal")[1]["ok"])
        self.assertEqual(manage(expected="off", state="on", request_revision=revision)[0], 400)
        self.assertEqual(manage(action="deny_request", channel="personal", request_revision=revision)[0], 400)
        self.assertTrue(manage(expected="off", state="on", request_revision=pending_revision())[1]["ok"])
        self.assertEqual(self.mine(developer[0])["apps"][0]["notice"], dict(personal="on", group="pending"))
        self.assertTrue(manage(action="group_permission", expected=False, enabled=True)[1]["ok"])
        self.assertTrue(self.action(dict(act="approve", id=aid))[1]["ok"])

        def check(personal, group):
            apps = self.mine(self.dev_login()[0])["apps"]
            self.assertCountEqual([p["id"] for p in apps], [aid, "demo"])
            for p in apps:
                self.assertEqual(p["notice"], dict(personal=personal, group=group))

        check("on", "on")
        self.assertTrue(manage(expected="on", state="paused")[1]["ok"])
        self.assertFalse(apply("personal")[1]["ok"])
        check("paused", "on")
        self.assertTrue(manage(action="group_permission", expected=True, enabled=False)[1]["ok"])
        check("paused", "off")
        self.restart()
        check("paused", "off")
        self.assertEqual(self.publish(package)[0], 200)
        self.assertTrue(self.action(dict(act="approve", id=aid))[1]["ok"])
        self.restart()
        check("paused", "off")

    def test_existing_notice_grants_are_project_scoped_after_restart(self):
        def publish(slug, key=None):
            manifest = dict(name="通知应用", slug=slug, type="python", desc="通知")
            self.assertEqual(self.publish({"app.json": json.dumps(manifest), "app.py": "x"}, key)[0], 200)

        publish("demo")
        lab = self.srv.state.app("lab-xiaowang-demo")
        self.assertTrue(self.action(dict(act="approve", id=lab["id"]))[1]["ok"])
        publish("other")
        self.srv.state.add_person("other@bolegames.com", "小李", "xiaoli")
        publish("demo", self.srv.state.set_publish("other@bolegames.com", True))
        # 旧个人通知只开通过内测版，群通知按项目开通。
        self.srv.notice_audit.change(hubd.notice_source(lab), "off", "on", "test")
        self.srv.group_notices.set_enabled(hubd.notice_group(lab), True, False)
        self.restart()
        apps = self.mine(self.dev_login()[0])["apps"] + self.mine(self.dev_login("other@bolegames.com")[0])["apps"]
        self.assertCountEqual([p["id"] for p in apps], [lab["id"], "demo", "lab-xiaowang-other", "lab-xiaoli-demo"])
        for app in apps:
            expected = "on" if app["id"] in (lab["id"], "demo") else "off"
            self.assertEqual(app["notice"], dict(personal=expected, group=expected), app["id"])

    def test_package_is_required_and_filled_only_when_missing(self):
        self.assertNotEqual(self.publish({"app.json": json.dumps(dict(name="示例", slug="demo", desc="导出", type="download")),
                                          "icon.png": png("green"), "hub-assets/screen-1.png": png("red")})[0], 200)
        self.assertEqual(self.software("1", **{"hub-assets/icon.png": png("blue")})[0], 200)
        aid = "lab-xiaowang-exporter"
        self.assertTrue(self.action(dict(act="approve", id=aid))[1]["ok"])
        live = self.srv.state.app("exporter")
        row = dict(id="exporter", revision=hubd.showcase.fields(live)["revision"], desc="手动编辑", how="手动说明")
        self.assertTrue(self.send(self.dev_login(), dict(id="exporter", name="示例", group="测试", versions=[row]))[1]["ok"])
        self.assertEqual(self.software("2", **{"hub-assets/icon.png": png("yellow"),
                                               "hub-assets/screen-1.png": png("red")})[0], 200)
        lab = self.srv.state.app(aid)
        self.assertEqual((lab["desc"], lab["how"], lab["icon_asset"]), ("手动编辑", "手动说明", live["icon_asset"]))
        self.assertEqual(len(lab["screens"]), 1)
        self.assertFalse(live.get("screens"))
        self.assertIn("软件截图：1 张", hubd.publisher_diagnosis(lab, "off", "", [], []))
        self.assertEqual(self.software("3", **{"hub-assets/screen-1.png": png("green")})[0], 200)
        self.assertEqual(self.srv.state.app(aid)["screens"], lab["screens"])

    def admin_app(self, aid):
        sid = self.login_admin()[0]
        state = json.loads(self.req("/admin/api/state", headers={"Cookie": sid})[2])
        return next(a for a in state["apps"] if a["id"] == aid)

    def access_package(self, **fields):
        manifest = dict(name="授权回归", type="python", slug="scopes", desc="验证", **fields)
        self.assertEqual(self.publish({"app.json": json.dumps(manifest), "app.py": "x"})[0], 200)

    def test_stale_decisions_cannot_regrant_or_remove_new_access(self):
        lab, live = "lab-xiaowang-scopes", "scopes"
        self.srv.state.data["share_libs"] = {"art": dict(enabled=True, name="美术")}
        self.access_package(shares=["art"], directory=["bj-overseas"])
        self.assertTrue(self.action(dict(act="approve", id=lab))[1]["ok"])
        for field, prefix, param, sid in (("shares", "share", "share", "art"),
                                          ("directory", "directory", "list", "bj-overseas")):
            with self.subTest(field=field):
                def form(aid, verb):
                    row = self.admin_app(aid)
                    return dict(act=prefix+"_"+verb, id=aid, expected_revision=row["access_revisions"][field],
                                **{param: sid})
                def stale(body):
                    result = self.raw_action(body)[1]
                    self.assertFalse(result["ok"], result)
                    self.assertIn("刷新", result["message"])
                original = form(lab, "grant")
                self.assertTrue(self.action(original)[1]["ok"])
                old_revoke = form(lab, "revoke")
                self.assertTrue(self.action(form(live, "revoke"))[1]["ok"])
                stale(original)
                stale(dict(original, act=prefix+"_deny", reason="过期"))
                stale({k:v for k,v in original.items() if k!="expected_revision"})
                self.restart()
                stale(dict(original, id=live))
                self.access_package()
                stale(original)
                for aid in (lab, live):
                    self.assertEqual(self.admin_app(aid)[field][0]["state"], "pending")
                    self.assertFalse(self.srv.state.app(aid)[prefix+"_applied"])
                self.assertTrue(self.action(form(live, "grant"))[1]["ok"])
                stale(old_revoke)
                for aid in (lab, live):
                    self.assertEqual(self.srv.state.app(aid)[prefix+"_applied"], [sid])

    def test_direct_access_stays_separate_on_listing_revoke_and_republish(self):
        lab, live = "lab-xiaowang-scopes", "scopes"
        self.srv.state.data["share_libs"] = {i: dict(enabled=True, name=i) for i in ("art", "studio")}
        self.access_package(shares=["studio"], directory=["cd-overseas"])
        key = core.share_key(self.srv.state.app(lab))
        kinds = [("shares", "share", "share", "art", "studio"),
                 ("directory", "directory", "list", "bj-overseas", "cd-overseas")]
        for field, prefix, param, sid, other in kinds:
            row = self.admin_app(lab)
            body = dict(act=prefix+"_open", id=lab, project=key, resources=[sid, other],
                        expected_revision=row["access_revisions"][field])
            self.assertTrue(self.action(body)[1]["ok"])
        self.assertTrue(self.action(dict(act="approve", id=lab))[1]["ok"])
        self.restart()
        for field, prefix, param, sid, other in kinds:
            row = self.admin_app(live)
            self.assertEqual({x["id"]:x["direct"] for x in row[field]}, {sid:True, other:False})
            revoke = dict(act=prefix+"_revoke", id=live, expected_revision=row["access_revisions"][field],
                          **{param:sid})
            self.assertTrue(self.action(revoke)[1]["ok"])
        self.access_package()
        self.assertTrue(self.action(dict(act="approve", id=lab))[1]["ok"])
        self.restart()
        for a in self.mine(self.dev_login()[0])["apps"]:
            for field, prefix, param, sid, other in kinds:
                with self.subTest(field=field, aid=a["id"]):
                    self.assertEqual([x["id"] for x in a[field]], [other])
                    self.assertEqual([x["id"] for x in self.admin_app(a["id"])[field]], [other])
                    self.assertEqual(self.srv.state.app(a["id"])[prefix+"_applied"], [other])

    def test_author_resubmission_invalidates_old_review_and_batch_open(self):
        aid = "lab-xiaowang-scopes"
        self.srv.state.data["share_libs"] = {i: dict(enabled=True, name=i) for i in ("art", "studio")}
        self.access_package()
        owner = self.dev_login()
        key = core.share_key(self.srv.state.app(aid))
        def submit(body):
            return self.raw_action(body, *owner, path="/hub/api/mine?op=request-access")
        for field, prefix, param, sid, other in (("shares", "share", "share", "art", "studio"),
                                                ("directory", "directory", "list", "bj-overseas", "cd-overseas")):
            with self.subTest(field=field):
                versions = self.mine(owner[0])["apps"][0]["access_revisions"]
                request = dict(id=aid, **{field: [sid]})
                self.assertIn("刷新", submit(request)[1]["message"])
                request["access_revisions"] = versions
                self.assertTrue(submit(request)[1]["ok"])
                old = self.admin_app(aid)["access_revisions"][field]
                grant = dict(act=prefix+"_grant", id=aid, expected_revision=old, **{param: sid})
                deny = dict(grant, act=prefix+"_deny", reason="范围不符")
                self.assertTrue(self.raw_action(deny)[1]["ok"])
                self.assertIn("刷新", submit(request)[1]["message"])
                request["access_revisions"] = self.mine(owner[0])["apps"][0]["access_revisions"]
                self.assertTrue(submit(request)[1]["ok"])
                self.assertIn("刷新", self.raw_action(grant)[1]["message"])
                batch = dict(act=prefix+"_open", id=aid, project=key, resources=[sid, other],
                             expected_revision=self.admin_app(aid)["access_revisions"][field])
                self.assertTrue(self.raw_action(batch)[1]["ok"])
                for resource in (sid, other):
                    self.assertTrue(self.action(dict(act=prefix+"_revoke", id=aid, **{param: resource}))[1]["ok"])
                self.assertIn("刷新", self.raw_action(batch)[1]["message"])
                self.assertNotIn(key, self.srv.state.data[prefix+"_grants"])
                self.assertEqual([x["id"] for x in self.admin_app(aid)[field]], [sid])

    def test_legacy_listing_corrects_only_confirmed_direct_scopes(self):
        lab, live = "lab-xiaowang-scopes", "scopes"
        self.srv.state.data["share_libs"] = {i: dict(enabled=True, name=i) for i in ("art", "studio")}
        self.access_package(shares=["studio"], directory=["cd-overseas"])
        key = core.share_key(self.srv.state.app(lab))
        kinds = (("shares", "share", "share", "art", "studio"),
                 ("directory", "directory", "list", "bj-overseas", "cd-overseas"))
        for field, prefix, param, sid, other in kinds:
            self.assertTrue(self.action(dict(act=prefix+"_open", id=lab, project=key, resources=[sid]))[1]["ok"])
        self.assertTrue(self.action(dict(act="approve", id=lab))[1]["ok"])
        # 模拟旧版把全部运行范围写成正式版声明的存档。
        state = self.srv.state
        state.data["project_access_revisions"].pop(key)
        for field, *_ in kinds:
            state.app(live)["declared_"+field] = list(state.app(live)[field])
        state.save()
        self.restart()
        for field, prefix, param, sid, other in kinds:
            self.assertEqual(self.srv.state.app(live)["declared_"+field], [other])
            self.assertEqual(self.srv.state.app(live)[prefix+"_applied"], [sid])
            self.assertTrue(self.action(dict(act=prefix+"_revoke", id=lab, **{param: sid}))[1]["ok"])
        self.restart()
        for aid in (lab, live):
            for field, prefix, param, sid, other in kinds:
                self.assertEqual(self.srv.state.app(aid)[field], [other])
                self.assertFalse(self.srv.state.app(aid)[prefix+"_applied"])

    def test_historical_requests_survive_approval_and_reload(self):
        def package(**options):
            obj = dict(name="转换", slug="video", desc="转码", type="python", **options)
            return {"app.json":json.dumps(obj), "app.py":"x"}
        lab = "lab-xiaowang-video"
        libs = {"assets": dict(name="素材", enabled=True), "videos": dict(name="视频", enabled=True)}
        self.srv.state.data["share_libs"] = libs
        self.assertEqual(self.publish(package(shares=["assets"], directory=["bj-overseas"]))[0], 200)
        self.assertTrue(self.action(dict(act="approve", id=lab))[1]["ok"])
        self.assertEqual(self.publish(package(shares=["videos"], directory=["cd-overseas"]))[0], 200)
        self.assertTrue(self.action(dict(act="share_grant", id="video", share="assets"))[1]["ok"])
        self.assertTrue(self.action(dict(act="approve", id=lab))[1]["ok"])
        self.assertEqual(self.publish(package())[0], 200)
        self.assertTrue(self.action(dict(act="share_revoke", id=lab, share="assets"))[1]["ok"])
        data = core.State(self.srv.state.path).data
        hubd.project_access.migrate(data)
        for p in data["apps"].values():
            self.assertCountEqual(p["shares"], libs)
            self.assertCountEqual(p["directory"], ["bj-overseas", "cd-overseas"])
            self.assertEqual(core.effective_shares(data, p), [])

    def test_migration_is_idempotent_and_owner_scoped(self):
        def app(aid, owner, name):
            return dict(id=aid, type="python", owner_email=owner, slug="one", shares=[name], directory=[name])
        data = {"apps":{"a":app("a","one@example.test","a1"),"b":app("b","one@example.test","b1"),
                        "c":app("c","two@example.test","c1")}}
        hubd.project_access.migrate(data)
        self.assertEqual(hubd.project_access.migrate(data), [])
        for k in ("shares","directory"):
            self.assertEqual(data["apps"]["b"][k], ["a1","b1"])
            self.assertEqual(data["apps"]["c"][k], ["c1"])
        self.assertEqual(core.effective_directory(data,data["apps"]["a"]), [])
