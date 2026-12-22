"""本机测试：不碰 systemd 和 nginx（--dry 模式）。运行：python -m unittest discover -s tests"""
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hub"))
import core  # noqa: E402
import hubd  # noqa: E402


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


APP = json.dumps({"name": "周报看板", "desc": "每周素材一起看", "type": "static", "slug": "weekly"})


class FakeBole:
    def __init__(self, email="boss@bolegames.com"):
        self.email = email

    def login_url(self):
        return "https://auth.example/nav"

    def who(self, token):
        if token != "good-token-123456789012345":
            raise ValueError("公司登录系统没有认可这次登录")
        return {"email": self.email, "name": "老板"}


class CoreTests(unittest.TestCase):
    def test_http_portal_redirects_only_home_entry_when_hub_and_tls_are_configured(self):
        sys.path.insert(0, str(ROOT / "portal"))
        import build_portal
        reg = json.loads((ROOT / "portal" / "sites.json").read_text(encoding="utf-8"))

        def default_http(config):
            servers = build_portal.nginx(config).split("\nserver {")
            return next(server for server in servers if "listen 80 default_server;" in server)

        http = default_http(reg)
        self.assertIn(f'server_name {reg["domain"]} _;', http)
        redirect = f'return 301 https://{reg["domain"]}$request_uri;'
        for path in ("/", "/index.html"):
            self.assertIn(f"location = {path} {{ {redirect} }}", http)
        self.assertEqual(http.count(redirect), 2)
        self.assertIn("location / { try_files $uri $uri/ =404; }", http)
        conf = build_portal.nginx(reg)
        self.assertIn("location /hub/ {", conf)
        self.assertIn(f'set $mkt_hub_target {reg["hub"]["target"].rstrip("/")};', conf)
        for config in ({**reg, "tls": None}, {**reg, "hub": None}):
            standalone = default_http(config)
            self.assertIn("location / { try_files $uri $uri/ =404; }", standalone)
            self.assertNotIn(redirect, standalone)

    def test_insight_socket_routes_keep_auth_collector_and_callback(self):
        sys.path.insert(0, str(ROOT / "portal"))
        import build_portal
        reg = json.loads((ROOT / "portal" / "sites.json").read_text(encoding="utf-8"))
        conf = build_portal.nginx(reg)
        self.assertNotIn("127.0.0.1:8091", conf)
        for uri in ("/", "/api/collector/", "/login/sso"):
            self.assertIn("proxy_pass http://unix:/run/competitor-workbench/http.sock:" + uri + ";", conf)
        self.assertIn("auth_request /hub/auth;", conf)
        collector = conf.split("location /insight/api/collector/ {", 1)[1].split("}", 1)[0]
        self.assertIn('proxy_set_header X-Hub-User "";', collector)
        self.assertNotIn("auth_request", collector)
        callback = conf.split("location = /insight/login/sso {", 1)[1].split("}", 1)[0]
        for header in ("User", "Name", "Role", "Access"):
            self.assertIn(f'proxy_set_header X-Hub-{header} "";', callback)

    def test_extract_rejects_escape(self):
        with tempfile.TemporaryDirectory() as d:
            for bad in ("../evil.txt", "/etc/x", "a/../../b"):
                with self.assertRaises(core.Refuse):
                    core.safe_extract(make_zip({"app.json": APP, bad: "x"}), Path(d) / "x")

    def test_extract_requires_manifest(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(core.Refuse) as e:
            core.safe_extract(make_zip({"index.html": "hi"}), d)
        self.assertIn("app.json", str(e.exception))

    def test_manifest_checks(self):
        for bad in ({"desc": "x", "slug": "ab"}, {"name": "x", "slug": "ab"}, {"name": "x", "desc": "y", "slug": "A B"},
                    {"name": "x", "desc": "y", "slug": "ok", "type": "php"}):
            with self.assertRaises(core.Refuse):
                core.read_manifest(json.dumps(bad))

    def test_manifest_rejects_control_characters_before_trimming(self):
        for field in ("name", "desc", "group", "version"):
            for value in ("x\n[Service]", "x\r", "x\x00", "x\x85", "x\u2028", "x\u2029"):
                m = json.loads(APP)
                m[field] = value
                with self.subTest(field=field, value=repr(value)), self.assertRaises(core.Refuse):
                    core.read_manifest(json.dumps(m))

    def test_unit_rejects_untrusted_configuration_fields(self):
        app = dict(id="lab-xw-weekly", name="x", owner_name="y", port=9101, type="python", stage="lab", owner_slug="xw", slug="weekly")
        for field, value in (("id", "x\n[Service]"), ("owner_slug", "x\n"), ("slug", "x\n"),
                             ("port", "9101\nUser=root"), ("memory", "2G\nUser=root"), ("type", "python\n")):
            with self.subTest(field=field), self.assertRaises(core.Refuse):
                core.systemd_unit(app | {field: value})
        # Display text is never interpolated, even for old state with unsafe names.
        self.assertNotIn("User=root", core.systemd_unit(app | {"name": "x\nUser=root", "owner_name": "y\nUser=root"}))

    def test_secret_scan(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "app.py").write_text('KEY = "sk-ant-abcdefghijklmnopqrstuvwxyz1234"\n', encoding="utf-8")
            Path(d, ".env").write_text("KEY=sk-ant-abcdefghijklmnopqrstuvwxyz1234\n", encoding="utf-8")
            Path(d, "ok.py").write_text('key = os.environ["KEY"]\n', encoding="utf-8")
            hits = core.scan_secrets(d)
            self.assertEqual([h[0] for h in hits], ["app.py"])

    def test_unit_isolation(self):
        app = {"id": "lab-xw-weekly", "name": "x", "owner_name": "y", "port": 9101, "type": "static", "stage": "lab",
               "owner_slug": "xw", "slug": "weekly"}
        u = core.systemd_unit(app)
        for must in ("User=mktapp9101", "ProtectSystem=strict", "-/var/lib/private", "-/etc/simplay-release",
                     "BindPaths=/data/apps/lab-xw-weekly/data /data/apps/lab-xw-weekly/tmp:/tmp", "TemporaryFileSystem=/data:ro", "MemoryMax=2G", "NoNewPrivileges=yes"):
            self.assertIn(must, u)
        # Share S1：挂载目录永远看不到；未批准时不出现 /share
        self.assertIn("-/mnt -/media -/run/media", u)
        self.assertNotIn("/share", u)
        self.assertNotIn("RequiresMountsFor", u)

    def test_unit_share_binds(self):
        app = {"id": "weekly", "port": 9101, "type": "python", "stage": "live", "owner_slug": "xw", "slug": "weekly"}
        u = core.systemd_unit(app, shares=["market-art", "ad-video", "ad-video"])
        for must in ("RequiresMountsFor=/mnt/hub-share/ad-video\nRequiresMountsFor=/mnt/hub-share/market-art\n",
                     "TemporaryFileSystem=/share:ro",
                     "BindReadOnlyPaths=/mnt/hub-share/ad-video:/share/ad-video:norbind",
                     "BindReadOnlyPaths=/mnt/hub-share/market-art:/share/market-art:norbind",
                     "Environment=HUB_SHARE_AD_VIDEO=/share/ad-video HUB_SHARE_MARKET_ART=/share/market-art",
                     "-/mnt -/media -/run/media"):
            self.assertIn(must, u)
        self.assertNotIn(":-/mnt", u)  # 来源不加“-”，库没挂上要明确失败
        self.assertLess(u.index("RequiresMountsFor"), u.index("[Service]"))
        for bad in ("../x", "x", "A-b", "x y", "x\nUser=root", "/mnt", "a" * 40, 5):
            with self.subTest(bad=bad), self.assertRaises(core.Refuse):
                core.systemd_unit(app, shares=[bad])

    def test_install_deps_sandbox_hides_mounts(self):
        import ops
        seen = []
        with tempfile.TemporaryDirectory() as d:
            rel = Path(d, "r"); rel.mkdir(); (rel / "requirements.txt").write_text("")
            with mock.patch.object(ops.shutil, "chown"), \
                 mock.patch.object(ops, "run", side_effect=lambda *a, **k: seen.append(a) or mock.Mock(returncode=0)):
                ops.install_deps({"port": 9101, "type": "python"}, rel, Path(d, "deps"))
        prop = [a for a in seen[0] if str(a).startswith("InaccessiblePaths=")][0]
        for p in ("-/mnt", "-/media", "-/run/media", "-/root"):
            self.assertIn(p, prop.split("=", 1)[1].split())
        self.assertNotIn("-/data", prop.split())

    def test_nginx_requires_login(self):
        apps = {"a": {"id": "a", "port": 9101, "stage": "lab", "owner_slug": "xw", "slug": "weekly", "status": "pending"},
                "b": {"id": "b", "port": 9102, "stage": "live", "owner_slug": "xw", "slug": "gone", "status": "rejected"}}
        conf = core.nginx_locations(apps)
        self.assertIn("location /lab/xw/weekly/", conf)
        self.assertIn("auth_request /hub/auth;", conf)
        self.assertNotIn("/gone/", conf)
        # S0 审查 #1：两段转发都要换掉 Cookie，不把中枢登录凭证带给同事应用
        self.assertEqual(conf.count("proxy_set_header Cookie $mkt_app_cookie;"), 2)

    def test_portal_defines_app_cookie_map(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portal"))
        import build_portal
        m = build_portal.APP_COOKIE_MAP
        self.assertIn("map $http_cookie $mkt_ck_nosid", m)
        self.assertIn("map $mkt_ck_nosid $mkt_ck_nonext", m)
        self.assertIn("map $mkt_ck_nonext $mkt_app_cookie", m)   # 兜底层：去不干净就整个不给
        self.assertIn("hub_sid=", m)
        self.assertIn("hub_next=", m)
        self.assertIn("{APP_COOKIE_MAP}", Path(build_portal.__file__).read_text(encoding="utf-8"))

    def test_clean_env(self):
        out = hubd.clean_env("A=1\n# c\nPORT=1\nexport B=x y\nbad line\nMKT_PUBLISH_KEY=z\n")
        self.assertEqual(out, "A=1\nB=x y\n")


class PeopleTests(unittest.TestCase):
    def test_suggest_slug(self):
        with tempfile.TemporaryDirectory() as d:
            st = core.State(Path(d) / "s.json")
            self.assertEqual(st.suggest_slug("liweifan@bolegames.com"), "liweifan")
            st.add_person("liweifan@bolegames.com", "李伟凡", "liweifan")
            self.assertEqual(st.suggest_slug("liweifan@other.com"), "liweifan2")
            self.assertEqual(st.suggest_slug("Li.Wei_Fan@x.com"), "li-wei-fan")


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        st = core.State(Path(self.tmp.name) / "state.json")
        st.data["admins"] = ["boss@bolegames.com"]
        st.add_person("wang@bolegames.com", "小王", "xiaowang")
        self.key = st.set_publish("wang@bolegames.com", True)
        st.save()
        self.srv = hubd.Server(("127.0.0.1", 0), self.tmp.name, FakeBole(), dry=True)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.srv.activity.db.close()
        self.tmp.cleanup()

    def req(self, path, data=None, headers=None, method=None):
        # 模拟浏览器从主站发送的写请求。缺失/错误来源另用原始 HTTP 测试。
        h = {"Origin": self.srv.main_origin} if data is not None else {}
        h.update(headers or {})
        r = urllib.request.Request(self.base + path, data=data, headers=h, method=method)
        opener = urllib.request.build_opener(NoRedirect)
        try:
            with opener.open(r) as resp:
                return resp.status, resp.headers, resp.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read().decode()

    def publish(self, files, key=None):
        return self.req("/hub/api/publish", make_zip(files), {"Authorization": f"Bearer {key or self.key}"})

    def login_admin(self):
        s, h, _ = self.req("/hub/login/bole?next=/admin/")
        self.assertEqual(s, 303)
        nxt = h["Set-Cookie"].split(";")[0]
        s, h, _ = self.req("/login/sso?token=good-token-123456789012345", headers={"Cookie": nxt})
        self.assertEqual(s, 303)
        self.assertEqual(h["Location"], "/admin/")
        sid = [c for c in self._all_cookies(h) if c.startswith("hub_sid=")][0]
        s, _, html = self.req("/admin/", headers={"Cookie": sid})
        self.assertEqual(s, 200)
        csrf = html.split('data-csrf="', 1)[1].split('"', 1)[0]
        return sid, csrf

    @staticmethod
    def _all_cookies(h):
        return [v.split(";")[0] for v in h.get_all("Set-Cookie") or []]

    def test_guard_switch_needs_admin_and_confirm(self):
        h = {"Content-Type": "application/json"}
        s, _, _ = self.req("/admin/api/action", json.dumps({"act": "guard_off", "confirm": True}).encode(), h)
        self.assertEqual(s, 401)                      # 没登录不能动
        sid, csrf = self.login_admin()
        h = {"Content-Type": "application/json", "Cookie": sid, "X-CSRF": csrf}
        s, _, body = self.req("/admin/api/action", json.dumps({"act": "guard_off"}).encode(), h)
        self.assertFalse(json.loads(body)["ok"])     # 没确认不能动
        s, _, body = self.req("/admin/api/action", json.dumps({"act": "guard_off", "confirm": True}).encode(), h)
        self.assertTrue(json.loads(body)["ok"], body)
        s, _, body = self.req("/admin/api/state", headers={"Cookie": sid})
        self.assertIn("guard", json.loads(body))

    def test_bad_key(self):
        s, _, body = self.publish({"app.json": APP, "index.html": "hi"}, key="mkt_wrong")
        self.assertEqual(s, 401)
        self.assertIn("钥匙", json.loads(body)["message"])

    def test_publish_lab_and_secret_refused(self):
        s, _, body = self.publish({"app.json": APP, "index.html": "<h1>hi</h1>", ".env": "TOKEN=abc\n"})
        self.assertEqual(s, 200, body)
        j = json.loads(body)
        self.assertIn("/lab/xiaowang/weekly/", j["url"])
        a = self.srv.state.app("lab-xiaowang-weekly")
        self.assertEqual(a["status"], "draft")          # 发布后是草稿，管理员还看不到
        self.assertIn("提交上架", j["message"])
        s, _, body = self.publish({"app.json": APP, "index.html": "x", "a.js": 'const password = "hunter2hunter2";'})
        self.assertEqual(s, 400)
        self.assertIn("a.js 第 1 行", json.loads(body)["message"])

    def test_publisher_diagnosis_shared_permission_by_owner_and_slug(self):
        self.publish({"app.json": APP, "index.html": "v1"})
        state = self.srv.state
        lab = state.app("lab-xiaowang-weekly")
        ledger = self.srv.notice_audit
        lab_source = hubd.notice_source(lab)
        group = hubd.notice_group(lab)
        ledger.change(group, "off", "on", "tester")

        def status():
            code, _, body = self.req("/hub/api/status", headers={"Authorization": "Bearer " + self.key})
            self.assertEqual(code, 200)
            return json.loads(body)

        result = status()
        self.assertFalse(result["can_self_publish"])
        self.assertEqual(result["apps"][0]["notice_state"], "on")
        self.assertIn("静态", result["apps"][0]["diagnosis"])
        self.assertIn("提交上架", result["apps"][0]["diagnosis"])
        state.person(lab["owner_email"])["super"] = True
        self.assertIn("上架到主页", status()["apps"][0]["diagnosis"])
        sid, csrf = self.login_admin()
        def approve():
            code, _, body = self.req("/admin/api/action", json.dumps({"act":"approve","id":lab["id"]}).encode(),
                                     {"Cookie":sid, "X-CSRF":csrf, "Content-Type":"application/json"})
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(body)["ok"])
        approve()
        apps = {a["stage"]: a for a in status()["apps"]}
        self.assertEqual({k:v["notice_state"] for k,v in apps.items()}, {"lab":"on","live":"on"})
        self.assertIn("共用", apps["live"]["diagnosis"])
        self.assertEqual(list(self.srv.notice_sources(grouped=True)).count(group), 1)
        self.assertIn(lab_source, self.srv.notice_sources())
        ledger.change(group, "on", "paused", "tester")
        self.publish({"app.json": APP, "index.html": "v2"})
        approve()
        self.assertEqual({a["stage"]:a["notice_state"] for a in status()["apps"]}, {"lab":"paused","live":"paused"})
        state.add_person("other@example.test","另一位发布者","other")
        key = state.set_publish("other@example.test",True)
        code, _, body = self.req("/hub/api/status", headers={"Authorization":"Bearer "+key})
        self.assertEqual(code,200)
        self.assertEqual(json.loads(body)["apps"],[])
        self.assertNotIn("weekly",body)
        self.assertEqual(self.req("/hub/api/status")[0],401)

    def test_sso_passthrough_to_insight(self):
        s, h, _ = self.req("/login/sso?token=abc")
        self.assertEqual(s, 307)
        self.assertEqual(h["Location"], "/insight/login/sso?token=abc")

    def test_auth_and_admin_flow(self):
        self.assertEqual(self.req("/hub/auth")[0], 401)
        self.assertEqual(self.req("/admin/")[0], 303)
        self.publish({"app.json": APP, "index.html": "hi"})
        self.srv.state.app("lab-xiaowang-weekly")["status"] = "pending"     # 相当于开发者点了提交
        sid, csrf = self.login_admin()
        self.assertEqual(self.req("/hub/auth", headers={"Cookie": sid})[0], 204)
        # 没带 CSRF 不行
        s, _, _ = self.req("/admin/api/action", json.dumps({"act": "approve", "id": "lab-xiaowang-weekly"}).encode(),
                           {"Cookie": sid, "Content-Type": "application/json"})
        self.assertEqual(s, 403)
        hdr = {"Cookie": sid, "Content-Type": "application/json", "X-CSRF": csrf}
        s, _, body = self.req("/admin/api/action", json.dumps({"act": "approve", "id": "lab-xiaowang-weekly"}).encode(), hdr)
        self.assertTrue(json.loads(body)["ok"], body)
        self.assertEqual(self.srv.state.app("weekly")["status"], "listed")
        s, _, body = self.req("/admin/api/action", json.dumps({"act": "unlist", "id": "weekly"}).encode(), hdr)
        self.assertTrue(json.loads(body)["ok"])
        s, _, body = self.req("/admin/api/state", headers={"Cookie": sid})
        st = json.loads(body)
        self.assertEqual({a["id"]: a["status"] for a in st["apps"]}, {"lab-xiaowang-weekly": "approved", "weekly": "unlisted"})
        # 退回要写原因
        self.publish({"app.json": APP.replace("weekly", "second"), "index.html": "hi"})
        self.srv.state.app("lab-xiaowang-second")["status"] = "pending"
        s, _, body = self.req("/admin/api/action", json.dumps({"act": "reject", "id": "lab-xiaowang-second"}).encode(), hdr)
        self.assertFalse(json.loads(body)["ok"])
        s, _, body = self.req("/admin/api/action", json.dumps({"act": "reject", "id": "lab-xiaowang-second", "reason": "标题错了"}).encode(), hdr)
        self.assertTrue(json.loads(body)["ok"])
        s, _, body = self.req("/hub/api/status", headers={"Authorization": f"Bearer {self.key}"})
        self.assertIn("标题错了", body)

    def test_add_person_friendly(self):
        sid, csrf = self.login_admin()
        hdr = {"Cookie": sid, "Content-Type": "application/json", "X-CSRF": csrf}
        s, _, body = self.req("/admin/api/action", json.dumps({"act": "add_person", "name": "李伟凡", "email": "liweifan@bolegames.com"}).encode(), hdr)
        self.assertTrue(json.loads(body)["ok"], body)
        self.assertEqual(self.srv.state.person("liweifan@bolegames.com")["slug"], "liweifan")
        s, _, body = self.req("/admin/api/action", json.dumps({"act": "add_person", "name": "x", "email": "not-an-email"}).encode(), hdr)
        self.assertEqual(s, 200)
        self.assertIn("邮箱格式不对", json.loads(body)["message"])
        s, _, body = self.req("/admin/api/action", json.dumps({"act": "add_person", "name": "李", "email": "liweifan@bolegames.com"}).encode(), hdr)
        self.assertIn("已经添加过", json.loads(body)["message"])

    def test_guide_template_and_user_header(self):
        s, _, html = self.req("/hub/guide")
        self.assertEqual(s, 200)
        self.assertIn("/hub/template.zip", html)
        r = urllib.request.urlopen(self.base + "/hub/template.zip")
        names = zipfile.ZipFile(io.BytesIO(r.read())).namelist()
        for must in ("mkt-app/AGENTS.md", "mkt-app/app.json", "mkt-app/publish.py", "mkt-app/index.html", "mkt-app/CLAUDE.md"):
            self.assertIn(must, names)
        self.assertFalse(any(".env" == n.split("/")[-1] for n in names))
        sid, _ = self.login_admin()
        s, h, _ = self.req("/hub/auth", headers={"Cookie": sid})
        self.assertEqual(h["X-Hub-User"], "boss@bolegames.com")

    def test_download_type(self):
        man = json.dumps({"name": "素材插件", "desc": "浏览器插件", "type": "download", "slug": "board-plugin",
                          "version": "0.13", "how": "解压后在 Chrome 扩展页加载"})
        s, _, body = self.publish({"app.json": man})
        self.assertEqual(s, 400)
        self.assertIn("没有要下载的文件", json.loads(body)["message"])
        s, _, body = self.publish({"app.json": man, "插件-0.13.zip": "x" * 2000, "AGENTS.md": "规矩"})
        self.assertEqual(s, 200, body)
        a = self.srv.state.app("lab-xiaowang-board-plugin")
        self.assertIsNone(a["port"])
        self.assertEqual(a["group"], "软件下载")
        conf = core.nginx_locations(self.srv.state.data["apps"])
        self.assertIn("alias /data/apps/lab-xiaowang-board-plugin/release/;", conf)
        self.assertIn("location = /lab/xiaowang/board-plugin/ {", conf)
        self.assertIn("location = /lab/xiaowang/board-plugin/index.html {", conf)
        self.assertIn("proxy_pass $mkt_hub_target;", conf)
        with tempfile.TemporaryDirectory() as d:
            Path(d, "插件-0.13.zip").write_text("x" * 2000)
            Path(d, "app.json").write_text(man, encoding="utf-8")
            html = core.download_page(a, d)
            self.assertIn("插件-0.13.zip", html)
            self.assertNotIn(">app.json<", html)
            self.assertIn("版本 0.13", html)
    def test_lab_download_preview_keeps_standalone_page_and_gate(self):
        from unittest.mock import patch

        manifest = json.dumps({"name": "演示软件", "desc": "预览下载", "type": "download", "slug": "pack"})
        self.assertEqual(self.publish({"app.json": manifest, "setup.exe": "installer", "setup.dmg": "mac installer"})[0], 200)
        app = self.srv.state.app("lab-xiaowang-pack")
        app["personal"] = True
        path = core.url_path(app)
        apps = Path(self.tmp.name) / "apps"
        release = apps / app["id"] / "release"
        release.mkdir(parents=True)
        index = release / "index.html"
        old_page = "旧的下载页面"
        index.write_text(old_page, encoding="utf-8")
        package = release / "setup.exe"
        package.write_bytes(b"installer")
        mac_package = release / "setup.dmg"
        mac_package.write_bytes(b"mac installer")
        sid, _ = self.login_admin()
        visitor = self.srv.sessions.create("visitor@bolegames.com", "访客")

        with patch.dict(os.environ, {"MKT_APPS_ROOT": str(apps)}):
            self.assertEqual(self.req(path)[0], 303)
            self.assertEqual(self.req(path, headers={"Cookie": f"hub_sid={visitor}"})[0], 403)
            for preview in (path, path + "index.html"):
                status, _, html = self.req(preview, headers={"Cookie": sid})
                self.assertEqual(status, 200)
                self.assertIn("/hub/ui/cover-pack.webp", html)
                self.assertIn("./setup.exe", html)
            app["status"] = "rejected"
            self.assertEqual(self.req(path, headers={"Cookie": sid})[0], 404)

        self.assertEqual(index.read_text(encoding="utf-8"), old_page)
        self.assertEqual(package.read_bytes(), b"installer")
        self.assertEqual(mac_package.read_bytes(), b"mac installer")
        standalone = core.download_page(app, release, standalone=True)
        self.assertNotIn("/hub/ui/", standalone)
        self.assertIn('href="./setup.exe" data-os="Windows" download', standalone)
        self.assertIn('href="./setup.dmg" data-os="Mac" download', standalone)
        self.assertIn("· 推荐", standalone)
        self.assertIn("SHA-256", standalone)


    def test_web_size_limit(self):
        big = os.urandom(210 * 1024 * 1024)
        with tempfile.TemporaryDirectory() as d, self.assertRaises(core.Refuse) as e:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
                z.writestr("app.json", APP)
                z.writestr("index.html", "x")
                z.writestr("big.bin", big)
            core.safe_extract(buf.getvalue(), d)
        self.assertIn("200MB", str(e.exception))

    def test_agents_md_served(self):
        s, _, body = self.req("/hub/agents.md")
        self.assertEqual(s, 200)
        self.assertIn("先判断这是哪一类", body)

    def test_roles_and_owner_admin(self):
        st = self.srv.state
        self.assertTrue(st.is_admin("yuhanzheng@bolegames.com"))
        self.assertEqual(st.role("wang@bolegames.com"), "developer")
        self.assertEqual(st.role("nobody@bolegames.com"), "visitor")
        with self.assertRaises(ValueError):
            st.remove_admin("yuhanzheng@bolegames.com")
        sid, csrf = self.login_admin()
        hdr = {"Cookie": sid, "Content-Type": "application/json", "X-CSRF": csrf}
        s, _, body = self.req("/admin/api/action", json.dumps({"act": "remove_admin", "email": "yuhanzheng@bolegames.com"}).encode(), hdr)
        self.assertIn("永久", json.loads(body)["message"])
        s, _, body = self.req("/admin/api/action", json.dumps({"act": "add_admin", "email": "lead@bolegames.com"}).encode(), hdr)
        self.assertTrue(json.loads(body)["ok"])
        self.assertTrue(st.is_admin("lead@bolegames.com"))
        s, _, body = self.req("/admin/api/action", json.dumps({"act": "remove_admin", "email": "lead@bolegames.com"}).encode(), hdr)
        self.assertTrue(json.loads(body)["ok"])
        s, _, body = self.req("/admin/api/state", headers={"Cookie": sid})
        admins = json.loads(body)["admins"]
        self.assertEqual([a["email"] for a in admins if a["permanent"]], ["yuhanzheng@bolegames.com"])
        self.assertEqual(json.loads(self.req("/hub/whoami", headers={"Cookie": sid})[2])["role"], "admin")
        self.assertEqual(json.loads(self.req("/hub/whoami")[2])["role"], "anonymous")

    def test_my_page(self):
        self.publish({"app.json": APP, "index.html": "hi"})
        self.srv.bole = FakeBole("wang@bolegames.com")
        s, h, _ = self.req("/hub/login/bole?next=/hub/me")
        s, h, _ = self.req("/login/sso?token=good-token-123456789012345", headers={"Cookie": h["Set-Cookie"].split(";")[0]})
        self.assertEqual(h["Location"], "/hub/me")
        sid = [c for c in self._all_cookies(h) if c.startswith("hub_sid=")][0]
        self.assertEqual(self.req("/hub/me", headers={"Cookie": sid})[0], 200)
        mine = json.loads(self.req("/hub/api/mine", headers={"Cookie": sid})[2])
        self.assertEqual(mine["role"], "developer")
        self.assertEqual([a["name"] for a in mine["apps"]], ["周报看板"])
        self.assertEqual(self.req("/hub/me")[0], 303)

    def test_homepage_static_icon(self):
        app = dict(id="art", slug="art", name="素材", desc="", stage="live", status="listed", type="static")
        folder = Path(self.tmp.name) / "art" / "release"
        folder.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"MKT_APPS_ROOT": self.tmp.name}):
            self.assertNotIn("data-icon", core.homepage_cards({"art": app}, "x"))
            (folder / "icon.png").write_bytes(b"example")
            self.assertIn('data-icon="icon.png"', core.homepage_cards({"art": app}, "x"))
            with mock.patch.object(Path, "is_file", side_effect=PermissionError):
                self.assertNotIn("data-icon", core.homepage_cards({"art": app}, "x"))
            for kind in ("python", "node", "relay"):
                app["type"] = kind
                self.assertNotIn("data-icon", core.homepage_cards({"art": app}, "x"))

    def test_software_page(self):
        man = json.dumps({"name": "局域网键鼠", "desc": "一套键鼠控制两台电脑", "type": "download", "slug": "lan-kb", "version": "1.0"})
        self.publish({"app.json": man, "setup.exe": "x" * 100})
        self.srv.state.app("lab-xiaowang-lan-kb")["status"] = "pending"
        sid, csrf = self.login_admin()
        hdr = {"Cookie": sid, "Content-Type": "application/json", "X-CSRF": csrf}
        s, _, body = self.req("/admin/api/action", json.dumps({"act": "approve", "id": "lab-xiaowang-lan-kb"}).encode(), hdr)
        self.assertTrue(json.loads(body)["ok"], body)
        apps = self.srv.state.data["apps"]
        conf = core.nginx_locations(apps)
        self.assertIn("location = /lan-kb/ { return 302 /software/#lan-kb; }", conf)
        self.assertNotIn("局域网键鼠", core.homepage_cards(apps, "x"))
        rel = Path(self.tmp.name) / "apps" / "lan-kb" / "release"
        rel.mkdir(parents=True)
        (rel / "setup.exe").write_bytes(b"x" * 100)
        (rel / "SHA256SUMS.txt").write_text("abc  setup.exe")
        (rel / "使用说明.txt").write_text("双击安装\n装好后打开", encoding="utf-8")
        os.environ["MKT_APPS_ROOT"] = str(Path(self.tmp.name) / "apps")
        os.environ["SIMPLAY_DOWNLOADS"] = "https://127.0.0.1:1/none"
        hubd._SIMPLAY.update(t=0, data=None)
        self.assertEqual(self.req("/software/")[0], 303)          # 没登录先去扫码
        s, _, html = self.req("/software/", headers={"Cookie": sid})
        self.assertEqual(s, 200)
        self.assertIn('id="lan-kb" href="/software/?app=lan-kb"', html)
        self.assertIn('data-version="1.0" data-owner=', html)
        self.assertNotIn("/lan-kb/setup.exe", html)
        s, _, html = self.req("/software/?app=lan-kb", headers={"Cookie": sid})
        self.assertEqual(s, 200)
        self.assertNotIn("hub-breadcrumb", html)
        self.assertIn('class="hub-icon-action hub-software-back" href="/software/" aria-label="返回软件下载"', html)
        self.assertIn("/lan-kb/setup.exe", html)
        self.assertNotIn("SHA256SUMS.txt", html)
        self.assertIn("<li>双击安装</li>", html)
        self.assertIn("SHA-256", html)
        s, _, html = self.req("/software/?app=simplay", headers={"Cookie": sid})
        self.assertEqual(s, 200)
        self.assertIn("打开 SimPlay 下载页", html)
        self.assertEqual(self.req("/software/?app=missing", headers={"Cookie": sid})[0], 404)


    def test_my_key_self_service(self):
        self.srv.bole = FakeBole("wang@bolegames.com")
        s, h, _ = self.req("/hub/login/bole?next=/hub/me")
        s, h, _ = self.req("/login/sso?token=good-token-123456789012345", headers={"Cookie": h["Set-Cookie"].split(";")[0]})
        sid = [c for c in self._all_cookies(h) if c.startswith("hub_sid=")][0]
        mine = json.loads(self.req("/hub/api/mine", headers={"Cookie": sid})[2])
        self.assertEqual(self.req("/hub/api/mykey", b"", {"Cookie": sid})[0], 403)        # 没带 CSRF
        s, _, body = self.req("/hub/api/mykey", b"", {"Cookie": sid, "X-CSRF": mine["csrf"]})
        new = json.loads(body)["key"]
        self.assertTrue(new.startswith("mkt_"))
        self.assertEqual(self.publish({"app.json": APP, "index.html": "x"})[0], 401)        # 旧钥匙作废
        self.assertEqual(self.publish({"app.json": APP, "index.html": "x"}, key=new)[0], 200)
        self.srv.state.set_publish("wang@bolegames.com", False)
        s, _, body = self.req("/hub/api/mykey", b"", {"Cookie": sid, "X-CSRF": mine["csrf"]})
        self.assertEqual(s, 403)

    def dev_login(self, email="wang@bolegames.com"):
        old = self.srv.bole
        self.srv.bole = FakeBole(email)
        s, h, _ = self.req("/hub/login/bole?next=/hub/me")
        s, h, _ = self.req("/login/sso?token=good-token-123456789012345", headers={"Cookie": h["Set-Cookie"].split(";")[0]})
        self.srv.bole = old
        sid = [c for c in self._all_cookies(h) if c.startswith("hub_sid=")][0]
        return sid, json.loads(self.req("/hub/api/mine", headers={"Cookie": sid})[2])["csrf"]

    def test_submit_new_version_delete_and_permission(self):
        self.publish({"app.json": APP, "index.html": "v1"})
        dsid, dcsrf = self.dev_login()
        body = json.dumps({"id": "lab-xiaowang-weekly"}).encode()
        s, _, out = self.req("/hub/api/submit", body, {"Cookie": dsid, "X-CSRF": dcsrf, "Content-Type": "application/json"})
        self.assertTrue(json.loads(out)["ok"], out)
        sid, csrf = self.login_admin()
        hdr = {"Cookie": sid, "Content-Type": "application/json", "X-CSRF": csrf}
        act = lambda **k: json.loads(self.req("/admin/api/action", json.dumps(k).encode(), hdr)[2])
        self.assertTrue(act(act="approve", id="lab-xiaowang-weekly")["ok"])
        # 第二版：发布后还是草稿，管理员页面看不到；提交后标成“新版本”
        self.publish({"app.json": APP, "index.html": "v2"})
        st = json.loads(self.req("/admin/api/state", headers={"Cookie": sid})[2])
        lab = [a for a in st["apps"] if a["id"] == "lab-xiaowang-weekly"][0]
        self.assertEqual(lab["status"], "draft")
        self.req("/hub/api/submit", body, {"Cookie": dsid, "X-CSRF": dcsrf, "Content-Type": "application/json"})
        st = json.loads(self.req("/admin/api/state", headers={"Cookie": sid})[2])
        lab = [a for a in st["apps"] if a["id"] == "lab-xiaowang-weekly"][0]
        self.assertEqual(lab["status"], "pending")
        self.assertTrue(lab["live_published_at"])
        # 权限：只给 li，可是作者 wang、管理员都还能用，别人不能
        self.assertTrue(act(act="set_allow", id="weekly", emails=["li@bolegames.com"])["ok"])
        osid, _ = self.dev_login("other@bolegames.com")
        self.assertEqual(self.req("/hub/auth", headers={"Cookie": osid, "X-Original-URI": "/weekly/x"})[0], 403)
        self.assertEqual(self.req("/hub/auth", headers={"Cookie": dsid, "X-Original-URI": "/weekly/x"})[0], 204)
        self.assertEqual(self.req("/hub/auth", headers={"Cookie": sid, "X-Original-URI": "/weekly/"})[0], 204)
        self.assertEqual(self.req("/hub/auth", headers={"Cookie": osid, "X-Original-URI": "/insight/"})[0], 204)
        # 删除：在主页上的不能删；下架后能删，内测那份一起删
        self.assertFalse(act(act="delete", id="weekly")["ok"])
        act(act="reject", id="lab-xiaowang-weekly", reason="先不用了")
        act(act="unlist", id="weekly")
        self.assertTrue(act(act="delete", id="weekly")["ok"])
        self.assertIsNone(self.srv.state.app("weekly"))
        self.assertIsNone(self.srv.state.app("lab-xiaowang-weekly"))

    def test_connection_backlog_and_burst(self):
        # 每个 /insight/ 请求都先经中枢 auth_request：排队位默认 5 太小，并发时 Linux 会丢 SYN（客户端约 1 秒后重试）
        self.assertEqual(self.srv.request_queue_size, 128)
        results = []
        def hit():
            results.append(self.req("/hub/health")[0])
        threads = [threading.Thread(target=hit) for _ in range(60)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(results, [200] * 60)

    def test_pc_dependency_health_and_down_page(self):
        self.assertEqual(core.pc_host(["ORIGIN=http://10.19.0.189:8790"]), "10.19.0.189")
        self.assertIsNone(core.pc_host(["X=https://192.168.0.76:8446", "Y=http://127.0.0.1:9"]))
        conf = core.nginx_locations({"a": {"id": "a", "port": 9101, "stage": "live", "owner_slug": "x", "slug": "ads", "status": "listed"}})
        self.assertIn("location = /ads/ {", conf)
        self.assertIn("error_page 502 503 504 = @hub_down;", conf)
        self.publish({"app.json": APP, "index.html": "x"})
        app = self.srv.state.app("lab-xiaowang-weekly")
        app.update(stage="live", status="listed", id="weekly")
        self.srv.state.data["apps"]["weekly"] = app
        self.srv.health["weekly"] = {"ok": False, "since": 1, "fails": 3}
        # 没声明、自动发现的：主页不显示，等管理员确认
        app.update(published_from="10.1.2.3")
        self.srv.pc["weekly"] = {"host": "10.1.2.3", "who": "publisher", "state": "unconfirmed"}
        self.assertFalse(json.loads(self.req("/hub/health")[2])["/weekly/"]["pc"])
        app["relay"] = "10.1.2.3"     # 声明过
        self.srv.pc["weekly"] = hubd.relay_info(app)
        h = json.loads(self.req("/hub/health")[2])
        self.assertEqual(h["/weekly/"], {"ok": False, "since": 1, "pc": True, "relay": "publisher", "owner": "小王"})
        s, _, html = self.req("/hub/down", headers={"X-Original-URI": "/weekly/"})
        self.assertEqual(s, 503)
        self.assertIn("只是通过公司服务器中转", html)
        self.assertIn("发布者小王的电脑", html)
        self.assertIn("不在每日备份里", html)
        app["published_from"] = "10.9.9.9"
        self.assertEqual(hubd.relay_info(app)["who"], "other")
        self.assertEqual(core.read_manifest(json.dumps({"name": "a", "desc": "b", "slug": "ab", "relay": True}))["relay"], True)

    def test_builtin_relay_end_to_end(self):
        """中枢自带中转：签名能被模板代码验证，浏览器的中枢登录凭证不会转给发布者电脑。"""
        import subprocess, socket, http.server
        sys.path.insert(0, str(ROOT / "template"))
        import hub_user
        key = "k" * 40
        got = {}

        class Up(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                got["ok"] = hub_user.verify_relay("POST", self.path, self.headers, body, key)
                got["replay"] = hub_user.verify_relay("POST", self.path, self.headers, body, key)
                got["user"] = hub_user.current_user(self.headers)
                got["cookie"] = self.headers.get("Cookie")
                self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"ok")
        import ops
        up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Up, bind_and_activate=False)
        up.server_bind()   # 先占住宿主端口，领取钥匙后才开始监听
        self.addCleanup(up.server_close)
        s2 = socket.socket(); s2.bind(("127.0.0.1", 0)); port = s2.getsockname()[1]; s2.close()
        env = dict(os.environ, MKT_RELAY_TO=f"http://127.0.0.1:{up.server_address[1]}", MKT_RELAY_KEY=key, PORT=str(port))
        proc = subprocess.Popen([sys.executable, str(ROOT / "hub" / "relay.py")], env=env)
        try:
            for _ in range(50):
                try:
                    socket.create_connection(("127.0.0.1", port), 0.2).close(); break
                except OSError:
                    time.sleep(0.1)
            # 首次接入：发布者服务离线，仍可确认中枢中转就绪。普通首页仍报离线。
            with self.assertRaises(urllib.error.HTTPError) as offline:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=4)
            self.assertEqual(offline.exception.code, 503)
            offline.exception.close()
            self.assertTrue(ops.app_ready({"type": "relay", "port": port}, tries=1))
            # 服务器级 OPTIONS 可带正文。探测不读取正文，完成后应关闭这条连接。
            import http.client
            probe = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            self.addCleanup(probe.close)
            probe.request("OPTIONS", "*", body=b"probe")
            with probe.getresponse() as response:
                self.assertEqual(response.status, 204)
                self.assertTrue(response.will_close)
            self.assertFalse(ops.app_ready({"type": "static", "port": port}, tries=1))
            up.server_activate()
            threading.Thread(target=up.serve_forever, daemon=True).start()
            self.addCleanup(up.shutdown)
            self.assertFalse(ops.app_ready({"type": "relay", "port": up.server_port}, tries=1))
            r = urllib.request.Request(f"http://127.0.0.1:{port}/api/x?q=中".encode("utf-8").decode("latin-1") if False else f"http://127.0.0.1:{port}/api/x?q=1",
                                       data=json.dumps({"a": "中文"}).encode(), method="POST",
                                       headers={"X-Hub-User": "Wang@BoleGames.com", "X-Hub-Name": "%E5%B0%8F%E7%8E%8B", "X-Hub-Role": "developer",
                                                "X-Hub-Owner": "1", "Cookie": "hub_sid=secret; theme=dark", "Content-Type": "application/json"})
            self.assertEqual(urllib.request.urlopen(r).read(), b"ok")
        finally:
            proc.terminate()
            proc.wait(timeout=5)
        self.assertTrue(got["ok"])
        self.assertFalse(got["replay"])                      # 同一个请求不能用两次
        self.assertEqual(got["user"]["email"], "wang@bolegames.com")
        self.assertEqual(got["user"]["name"], "小王")
        self.assertTrue(got["user"]["owner"])
        self.assertEqual(got["cookie"], "theme=dark")        # 中枢登录凭证没转过去

    def test_relay_manifest_and_key(self):
        m = core.read_manifest(json.dumps({"name": "a", "desc": "b", "slug": "ab", "type": "relay", "relay_to": "http://10.19.0.189:8790"}))
        self.assertEqual((m["relay_to"], m["relay"]), ("http://10.19.0.189:8790", "10.19.0.189"))
        for bad in ("http://8.8.8.8:80", "http://192.168.0.76:8443", "http://10.1.1.1:80/path", "ftp://10.1.1.1:21", "http://10.1.1.1"):
            with self.assertRaises(core.Refuse):
                core.read_manifest(json.dumps({"name": "a", "desc": "b", "slug": "ab", "type": "relay", "relay_to": bad}))
        s, _, body = self.publish({"app.json": json.dumps({"name": "转", "desc": "中转测试", "slug": "pc-tool", "type": "relay",
                                                            "relay_to": "http://10.19.0.189:8790"})})
        self.assertEqual(s, 200, body)
        a = self.srv.state.app("lab-xiaowang-pc-tool")
        self.assertEqual(hubd.relay_info(a)["state"], "declared")
        env1 = hubd.relay_env("x-none", "http://10.1.1.1:80", "A=1\n")
        self.assertIn("MKT_RELAY_TO=http://10.1.1.1:80", env1)
        self.assertIn("A=1", env1)
        # 作者能看到自己应用的身份头里 Owner=1
        sid, _ = self.dev_login()
        s, h, _ = self.req("/hub/auth", headers={"Cookie": sid, "X-Original-URI": "/lab/xiaowang/pc-tool/"})
        self.assertEqual((h["X-Hub-Owner"], h["X-Hub-Role"]), ("1", "developer"))
        osid, _ = self.dev_login("other@bolegames.com")
        s, h, _ = self.req("/hub/auth", headers={"Cookie": osid, "X-Original-URI": "/lab/xiaowang/pc-tool/"})
        self.assertEqual((h["X-Hub-Owner"], h["X-Hub-Role"]), ("0", "visitor"))

    def test_activity_log(self):
        """只有站负责人和超级管理员可查全员记录和导出，转发层日志能翻成人话，积分账只读导入。"""
        import activity
        self.publish({"app.json": APP, "index.html": "x"})
        sid, csrf = self.login_admin()
        hdr = {"Cookie": sid, "Content-Type": "application/json", "X-CSRF": csrf}
        self.srv.state.app("lab-xiaowang-weekly")["status"] = "pending"
        self.req("/admin/api/action", json.dumps({"act": "reject", "id": "lab-xiaowang-weekly", "reason": "标题错了"}).encode(), hdr)
        osid, _ = self.dev_login(core.OWNER_ADMIN)
        d = json.loads(self.req("/log/api", headers={"Cookie": osid})[2])
        acts = [(r["action"], r["what"]) for r in d["rows"]]
        self.assertIn(("退回", "周报看板"), acts)
        self.assertIn(("登录", "扫码登录中枢"), acts)
        self.assertTrue(any(a == "发布" for a, _ in acts))
        self.assertEqual([r for r in d["rows"] if r["action"] == "退回"][0]["detail"]["原因"], "标题错了")
        s, h, body = self.req("/log/export.csv", headers={"Cookie": osid})
        self.assertTrue(body.startswith("﻿时间"))
        dsid, _ = self.dev_login()
        self.assertEqual(self.req("/log/api", headers={"Cookie": dsid})[0], 403)
        self.assertEqual(self.req("/log/", headers={"Cookie": dsid})[0], 403)
        self.assertEqual(self.req("/log/export.csv", headers={"Cookie": dsid})[0], 403)
        self.assertFalse(json.loads(self.req("/admin/api/state", headers=hdr)[2])["can_log"])
        for path in ("/log/", "/log/api", "/log/export.csv", "/admin/notices", "/admin/api/notices"):
            self.assertEqual(self.req(path, headers=hdr)[0], 403)
        self.srv.state.set_super_admin(core.OWNER_ADMIN, "boss@bolegames.com", True,
                                       expire_sessions=self.srv.sessions.drop_email)
        elevated, _ = self.login_admin()
        for cookie, is_owner in ((elevated, False), (osid, True)):
            headers = {"Cookie": cookie}
            profile = json.loads(self.req("/hub/whoami", headers=headers)[2])
            self.assertEqual(profile["role"], "admin")
            self.assertIs(profile["owner"], is_owner)
            self.assertTrue(json.loads(self.req("/admin/api/state", headers=headers)[2])["can_log"])
            for page in ("/admin/", "/log/", "/admin/notices"):
                status, _, html = self.req(page, headers=headers)
                self.assertEqual(status, 200)
                self.assertIn('data-console-key="log"', html)
                self.assertIn('data-console-key="notices"', html)
            self.assertIn("退回", self.req("/log/api", headers=headers)[2])
            self.assertIn("周报看板", self.req("/log/export.csv", headers=headers)[2])
        self.srv.state.set_super_admin(core.OWNER_ADMIN, "boss@bolegames.com", False,
                                       expire_sessions=self.srv.sessions.drop_email)
        sid, _ = self.login_admin()
        for path in ("/log/", "/log/api", "/log/export.csv"):
            self.assertEqual(self.req(path, headers={"Cookie": sid})[0], 403)
        # 应用上报：经过 nginx 来的（带 X-Real-IP）一律拒绝
        self.assertEqual(self.req("/hub/api/event", b"{}", {"X-Real-IP": "10.1.1.1"})[0], 403)
        # 转发层日志 → 人话
        app = self.srv.state.app("lab-xiaowang-weekly")
        self.assertEqual(self.srv.describe_path("/lab/xiaowang/weekly/a.pdf")[:3], ("周报看板（内测）", "lab-xiaowang-weekly", "app"))
        self.assertEqual(self.srv.describe_path("/software/simplay-dl/t/abc")[0], "软件下载")
        self.assertIsNone(self.srv.describe_path("/software/simplay-dl/queue/join"))
        with tempfile.TemporaryDirectory() as t:
            log = Path(t) / "a.log"
            lines = [{"t": "2026-11-10T10:00:00+08:00", "u": "wang@bolegames.com", "ip": "10.1.1.2", "m": "GET", "p": "/reports/td/report.pdf", "s": 200, "b": 1024, "d": "document", "r": ""},
                     {"t": "2026-11-10T10:00:01+08:00", "u": "wang@bolegames.com", "ip": "10.1.1.2", "m": "GET", "p": "/reports/td/style.css", "s": 200, "b": 10, "d": "style", "r": ""},
                     {"t": "2026-11-10T10:00:02+08:00", "u": "wang@bolegames.com", "ip": "10.1.1.2", "m": "GET", "p": "/software/simplay-dl/t/xyz", "s": 200, "b": 9, "d": "document", "r": "bytes=500-"}]
            log.write_text("".join(json.dumps(l) + "\n" for l in lines), encoding="utf-8")
            n = self.srv.activity.ingest_nginx(self.srv.describe_path, log)
            self.assertEqual(n, 1)                  # 样式文件、续传后半截都不算
            self.assertEqual(self.srv.activity.ingest_nginx(self.srv.describe_path, log), 0)   # 读过的不重复
            ledger = Path(t) / "l.jsonl"
            ledger.write_text(json.dumps({"at": "2026-11-10T11:00:00", "user": "admin", "kind": "单品报告", "label": "Gossip", "points": 10, "st": 3}) + "\n", encoding="utf-8")
            self.assertEqual(self.srv.activity.ingest_ledgers({"竞品洞察": ledger}), 1)
            self.assertEqual(self.srv.activity.ingest_ledgers({"竞品洞察": ledger}), 0)
        d = json.loads(self.req("/log/api?q=Gossip", headers={"Cookie": osid})[2])
        self.assertEqual(d["rows"][0]["points"], {"广大大": 10, "ST": 3})

    def test_admin_can_publish_to_lab(self):
        st = self.srv.state
        st.add_person("boss@bolegames.com", "老板", "boss")
        key = st.set_publish("boss@bolegames.com", True)
        s, _, body = self.req("/hub/api/publish", make_zip({"app.json": APP, "index.html": "x"}), {"Authorization": f"Bearer {key}"})
        self.assertIn("/weekly/", json.loads(body)["url"])            # 管理员默认直接上主页
        self.assertNotIn("/lab/", json.loads(body)["url"])
        s, _, body = self.req("/hub/api/publish", make_zip({"app.json": APP.replace("weekly", "second"), "index.html": "x"}),
                              {"Authorization": f"Bearer {key}", "X-Publish-Stage": "lab"})
        self.assertIn("/lab/boss/second/", json.loads(body)["url"])
        self.assertEqual(st.app("lab-boss-second")["status"], "draft")
        lab_json = json.dumps({"name": "三", "desc": "x", "slug": "third", "lab": True})
        s, _, body = self.req("/hub/api/publish", make_zip({"app.json": lab_json, "index.html": "x"}), {"Authorization": f"Bearer {key}"})
        self.assertIn("/lab/boss/third/", json.loads(body)["url"])

    def test_login_gates_in_nginx(self):
        apps = {"d": {"id": "d", "type": "download", "stage": "live", "owner_slug": "x", "slug": "tool", "status": "listed"}}
        conf = core.nginx_locations(apps)
        self.assertIn("auth_request /hub/auth;", conf)                  # 下载软件也要登录
        self.assertIn("access_log /var/log/mkt-hub/activity.log mkt_activity;", conf)
        import importlib.util
        spec = importlib.util.spec_from_file_location("bp", ROOT / "portal" / "build_portal.py")
        bp = importlib.util.module_from_spec(spec); spec.loader.exec_module(bp)
        reg = json.loads((ROOT / "portal" / "sites.json").read_text(encoding="utf-8"))
        out = bp.nginx(reg)
        rep = out[out.index("location /reports/ {\n"):]
        self.assertLess(rep.index("auth_request /hub/auth;"), rep.index("}"))   # 竞品素材报告要登录
        sp = out[out.index("location /software/simplay-dl/"):]
        self.assertLess(sp.index("auth_request /hub/auth;"), sp.index("}"))
        self.assertIn("log_format mkt_activity", out)
        self.assertIn("log_format mkt_detail", out)                    # 详细请求日志（查问题用）
        self.assertIn("access_log /var/log/mkt-hub/requests.log mkt_detail;", conf)
        ins = out[out.index("location /insight/ {\n"):]
        self.assertLess(ins.index("requests.log mkt_detail;"), ins.index("}"))   # 竞品洞察也记谁访问了什么
        self.assertNotIn("$args", out); self.assertNotIn("$request_uri\",", out)  # 不记查询参数（可能有令牌）
        self.assertIn("location /log/", out)

    def test_super_developer_self_publish(self):
        self.publish({"app.json": APP, "index.html": "x"})
        dsid, dcsrf = self.dev_login()
        hdr = {"Cookie": dsid, "X-CSRF": dcsrf, "Content-Type": "application/json"}
        post = lambda **k: self.req("/hub/api/self", json.dumps(k).encode(), hdr)
        self.assertEqual(post(id="lab-xiaowang-weekly", act="approve")[0], 403)      # 普通开发者不行
        self.srv.state.person("wang@bolegames.com")["super"] = True
        self.assertEqual(post(id="lab-xiaowang-weekly", act="approve")[0], 200)
        self.assertEqual(self.srv.state.app("weekly")["status"], "listed")
        self.assertEqual(post(id="weekly", act="unlist")[0], 200)
        self.assertEqual(self.srv.state.app("weekly")["status"], "unlisted")
        self.assertEqual(post(id="weekly", act="relist")[0], 200)
        # 别人的应用动不了
        osid, ocsrf = self.dev_login("other@bolegames.com")
        self.srv.state.add_person("other@bolegames.com", "别人", "other")["super"] = True
        s, _, _ = self.req("/hub/api/self", json.dumps({"id": "weekly", "act": "unlist"}).encode(),
                           {"Cookie": osid, "X-CSRF": ocsrf, "Content-Type": "application/json"})
        self.assertEqual(s, 404)
        # 主页：不在名单里的人看不到这个应用
        self.srv.state.app("weekly")["allow"] = ["li@bolegames.com"]
        w = json.loads(self.req("/hub/whoami", headers={"Cookie": osid})[2])
        self.assertEqual(w["hidden"], ["/weekly/"])
        self.assertEqual(json.loads(self.req("/hub/whoami", headers={"Cookie": dsid})[2])["hidden"], [])
        conf = core.nginx_locations(self.srv.state.data["apps"])
        self.assertIn("← 主页</a></body>", conf)

    def test_unified_permissions(self):
        self.publish({"app.json": APP, "index.html": "x"})
        self.srv.state.app("lab-xiaowang-weekly")["status"] = "pending"
        sid, csrf = self.login_admin()
        hdr = {"Cookie": sid, "Content-Type": "application/json", "X-CSRF": csrf}
        act = lambda **k: json.loads(self.req("/admin/api/action", json.dumps(k).encode(), hdr)[2])
        self.assertTrue(act(act="approve", id="lab-xiaowang-weekly")["ok"])
        self.assertTrue(act(act="set_perm", id="weekly", default="view", users={"li@bolegames.com": "edit", "bad@bolegames.com": "none"})["ok"])
        lev = lambda who: self.req("/hub/auth", headers={"Cookie": self.dev_login(who)[0], "X-Original-URI": "/weekly/"})
        s1, h1, _ = lev("other@bolegames.com")
        self.assertEqual((s1, h1["X-Hub-Access"]), (204, "view"))            # 默认只读
        self.assertEqual(lev("li@bolegames.com")[1]["X-Hub-Access"], "edit")  # 单独设成能操作
        self.assertEqual(lev("bad@bolegames.com")[0], 403)                    # 不能用
        self.assertEqual(lev("wang@bolegames.com")[1]["X-Hub-Access"], "edit")  # 作者永远能操作
        st = json.loads(self.req("/admin/api/state", headers={"Cookie": sid})[2])
        app = [x for x in st["apps"] if x["id"] == "weekly"][0]
        self.assertEqual(app["perm"], {"default": "view", "users": {"li@bolegames.com": "edit", "bad@bolegames.com": "none"}, "depts": {}})
        self.assertTrue(any(u["email"] == "bad@bolegames.com" for u in st["users"]))
        self.assertIn("X-Hub-Access $hub_access", core.nginx_locations(self.srv.state.data["apps"]))

    def test_non_admin_forbidden(self):
        self.srv.bole = FakeBole("wang@bolegames.com")
        s, h, _ = self.req("/hub/login/bole?next=/admin/")
        s, h, _ = self.req("/login/sso?token=good-token-123456789012345", headers={"Cookie": h["Set-Cookie"].split(";")[0]})
        sid = [c for c in self._all_cookies(h) if c.startswith("hub_sid=")][0]
        self.assertEqual(self.req("/admin/", headers={"Cookie": sid})[0], 403)
        self.assertEqual(self.req("/hub/auth", headers={"Cookie": sid})[0], 204)

    def fake_ding(self, people):
        """people: userid → 通讯录资料。扫码 code = 'scan-<userid>'，钉钉内 code = 'app-<userid>'。"""
        def fetch(method, url, body=None, headers=None):
            if url.endswith("/v1.0/oauth2/accessToken"):
                return 200, {"accessToken": "apptok", "expireIn": 7200}
            if url.endswith("/v1.0/oauth2/userAccessToken"):
                uid = body["code"].replace("scan-", "")
                corp = "otherCorp" if uid == "outsider" else "dingCorp"
                return (200, {"accessToken": "u-" + uid, "corpId": corp}) if body["code"].startswith("scan-") else (400, {})
            if url.endswith("/v1.0/contact/users/me"):
                return 200, {"unionId": "union-" + headers["x-acs-dingtalk-access-token"][2:]}
            if "/topapi/user/getbyunionid" in url:
                uid = body["unionid"].replace("union-", "")
                return 200, ({"errcode": 0, "result": {"userid": uid}} if uid in people else {"errcode": 60121})
            if "/topapi/v2/user/getuserinfo" in url:
                uid = body["code"].replace("app-", "")
                return 200, ({"errcode": 0, "result": {"userid": uid}} if uid in people else {"errcode": 40078})
            if "/topapi/v2/user/getuserinfo" not in url and "/topapi/v2/user/get?" in url:
                return 200, {"errcode": 0, "result": people[body["userid"]]}
            if "/topapi/v2/department/listsub" in url:
                tree = {1: [{"dept_id": 5, "name": "市场部"}, {"dept_id": 7, "name": "美术部"}], 5: [{"dept_id": 6, "name": "投放组"}]}
                return 200, {"errcode": 0, "result": tree.get(body["dept_id"], [])}
            if "/topapi/v2/user/list" in url:
                us = [dict(p, userid=uid) for uid, p in people.items() if body["dept_id"] in (p.get("dept_id_list") or [])]
                return 200, {"errcode": 0, "result": {"list": us, "has_more": False}}
            if "/microapp/set_visible_scopes" in url:
                self.scopes.append(body)
                return 200, ({"errcode": 66117, "errmsg": "fail"} if 1 in body["deptVisibleScopes"] else {"errcode": 0, "errmsg": "ok"})
            if "/corpconversation/asyncsend_v2" in url:
                self.cards.append(body)
                return 200, {"errcode": 0, "result": {"task_id": 1}}
            return 404, {}
        self.cards, self.scopes = [], []
        return hubd.dingtalk.DingTalk("dingKey", "secret", "dingCorp", "https://x/hub/dingtalk/callback", fetch)

    def ding_scan(self, code, nxt="/admin/"):
        s, h, _ = self.req(f"/hub/login/dingtalk?next={nxt}")
        self.assertEqual(s, 303)
        self.assertIn("login.dingtalk.com", h["Location"])
        state = urllib.parse.parse_qs(urllib.parse.urlsplit(h["Location"]).query)["state"][0]
        dt = h["Set-Cookie"].split(";")[0]
        return self.req(f"/hub/dingtalk/callback?authCode={code}&state={state}", headers={"Cookie": dt})

    def test_dingtalk_login(self):
        boss = {"name": "老板", "org_email": "Boss@bolegames.com", "active": True, "dept_id_list": [1, 2]}
        wang = {"name": "小王", "org_email": "wang@bolegames.com", "active": True, "dept_id_list": [3]}
        left = {"name": "离职", "org_email": "gone@bolegames.com", "active": False}
        noemail = {"name": "没邮箱", "active": True}
        self.srv.ding = self.fake_ding({"u1": boss, "u2": wang, "u3": left, "u4": noemail})
        # 没开通时：钉钉入口不能用，/hub/login 还是原来的公司登录
        self.assertEqual(self.req("/hub/dingtalk/callback?code=x")[0], 404)
        self.srv.ding_mode = "test"
        s, h, _ = self.req("/hub/login?next=/admin/")
        self.assertNotIn("dingtalk", h["Location"])
        # 试用：管理员能用钉钉扫码登录，普通同事不行
        s, h, _ = self.ding_scan("scan-u1")
        self.assertEqual((s, h["Location"]), (303, "/admin/"))
        sid = [c for c in self._all_cookies(h) if c.startswith("hub_sid=")][0]
        self.assertEqual(self.req("/admin/", headers={"Cookie": sid})[0], 200)
        sess = list(self.srv.sessions.data.values())[-1]
        self.assertEqual((sess["email"], sess["ding_uid"], sess["depts"]), ("boss@bolegames.com", "u1", [1, 2]))
        self.assertEqual(self.ding_scan("scan-u2")[0], 403)
        # 正式开：普通同事也能登录；离职、没邮箱、别的公司、不在通讯录、state 不对都不行
        self.srv.ding_mode = "on"
        s, h, _ = self.req("/hub/login?next=/")
        self.assertIn("login.dingtalk.com", h["Location"])
        self.assertEqual(self.ding_scan("scan-u2", "/")[0], 303)
        self.assertIn("离职", self.ding_scan("scan-u3")[2])
        self.assertIn("企业邮箱", self.ding_scan("scan-u4")[2])
        self.assertIn("组织", self.ding_scan("scan-outsider")[2])
        self.assertIn("通讯录", self.ding_scan("scan-u9")[2])
        self.assertEqual(self.req("/hub/dingtalk/callback?authCode=scan-u1&state=forged")[0], 401)
        # 原来的公司登录留着当后路
        s, h, _ = self.req("/hub/login/bole?next=/")
        self.assertNotIn("dingtalk", h["Location"])
        # 在钉钉里打开：给免扫码页面；拿到 code 后登录，next 只能是本站路径
        s, _, html = self.req("/hub/login?next=/x/", headers={"User-Agent": "Mozilla/5.0 DingTalk/7.0"})
        self.assertIn("requestAuthCode", html)
        self.assertIn('"dingCorp"', html)
        s, h, _ = self.req("/hub/dingtalk/inapp?code=app-u2&next=//evil.com")
        self.assertEqual((s, h["Location"]), (303, "/"))
        self.assertEqual(self.req("/hub/dingtalk/inapp?code=app-u9")[0], 401)

    def test_current_employee_avatar(self):
        avatar = "https://example.test/images/employee.png"
        employee = {"name": "小王", "org_email": "wang@bolegames.com", "active": True, "dept_id_list": [3]}
        self.srv.ding = self.fake_ding({"u2": employee})
        self.srv.ding_mode = "on"
        for value, expected in [(avatar, avatar), (None, ""), ("data:invalid", "")]:
            employee["avatar"] = value
            for login in (lambda: self.ding_scan("scan-u2", "/"),
                          lambda: self.req("/hub/dingtalk/inapp?code=app-u2")):
                status, headers, _ = login()
                self.assertEqual(status, 303)
                sid = next(c for c in self._all_cookies(headers) if c.startswith("hub_sid="))
                profile = json.loads(self.req("/hub/whoami", headers={"Cookie": sid})[2])
                self.assertEqual(profile["avatar_url"], expected)
        self.assertNotIn("avatar_url", json.loads(self.req("/hub/whoami")[2]))

    def test_dingtalk_login_list(self):
        people = {"u1": {"name": "老板", "org_email": "boss@bolegames.com", "active": True, "dept_id_list": [1]},
                  "u5": {"name": "投放小李", "org_email": "li@bolegames.com", "active": True, "dept_id_list": [6]},
                  "u7": {"name": "美术小张", "org_email": "zhang@bolegames.com", "active": True, "dept_id_list": [7]},
                  "u8": {"name": "小赵", "org_email": "zhao@bolegames.com", "active": True, "dept_id_list": [7]}}
        self.srv.ding = self.fake_ding(people)
        self.srv.ding.agent_id = "123"
        self.srv.ding_mode = "on"
        # 名单空：只有管理员、开发者能进
        self.assertEqual(self.ding_scan("scan-u5")[0], 403)
        self.assertIn("还没有开通", self.ding_scan("scan-u7")[2])
        sid, csrf = self.login_admin()
        hdr = {"Cookie": sid, "Content-Type": "application/json", "X-CSRF": csrf}
        self.srv.ding._dir = None
        self.assertIn("正在读取", json.loads(self.req("/admin/api/directory?q=x", headers={"Cookie": sid})[2])["message"])
        self.srv.ding.directory()        # 服务器启动时会先在后台读好
        found = json.loads(self.req("/admin/api/directory?q=" + urllib.parse.quote("市场"), headers={"Cookie": sid})[2])
        self.assertEqual(found["depts"][0], {"id": 5, "name": "市场部", "count": 1})
        tree = json.loads(self.req("/admin/api/tree", headers={"Cookie": sid})[2])
        self.assertIn({"id": 6, "name": "投放组", "parent": 5}, tree["depts"])
        self.assertIn({"email": "li@bolegames.com", "name": "投放小李", "depts": [6]}, tree["people"])
        found = json.loads(self.req("/admin/api/directory?q=" + urllib.parse.quote("小赵"), headers={"Cookie": sid})[2])
        self.assertEqual(found["people"][0]["email"], "zhao@bolegames.com")
        self.assertEqual(found["people"][0]["dept"], "美术部")
        out = json.loads(self.req("/admin/api/action", json.dumps({"act": "set_login", "depts": [5], "users": ["zhao@bolegames.com"]}).encode(), hdr)[2])
        self.assertTrue(out["ok"])
        self.assertEqual(out["login"]["depts"][0]["name"], "市场部")
        self.assertEqual(out["login"]["users"][0]["name"], "小赵")
        self.assertEqual(out["login"]["total"], 3)     # 老板（管理员）+ 投放组小李（市场部下级）+ 小赵
        # 保存时自动同步钉钉可见范围：名单部门 + 名单的人 + 管理员 + 开发者（小王不在通讯录，跳过）
        self.assertEqual(self.scopes[-1]["deptVisibleScopes"], [5])
        self.assertEqual(sorted(self.scopes[-1]["userVisibleScopes"]), ["u1", "u8"])
        self.assertTrue(self.scopes[-1]["isHidden"])
        self.assertIn("同步好了", out["message"])
        out = json.loads(self.req("/admin/api/action", json.dumps({"act": "set_login", "depts": [1], "users": []}).encode(), hdr)[2])
        self.assertTrue(out["ok"] and out["warn"])
        self.assertIn("全公司", out["message"])
        self.req("/admin/api/action", json.dumps({"act": "set_login", "depts": [5], "users": ["zhao@bolegames.com"]}).encode(), hdr)
        # 选了市场部：下面投放组的人能进；单独加的小赵能进；美术部其他人不行
        self.assertEqual(self.ding_scan("scan-u5", "/")[0], 303)
        self.assertEqual(self.ding_scan("scan-u8", "/")[0], 303)
        self.assertEqual(self.ding_scan("scan-u7")[0], 403)
        # 不是管理员不能看名单、不能搜
        wsid, _ = self.dev_login("li@bolegames.com")
        self.assertEqual(self.req("/admin/api/directory?q=x", headers={"Cookie": wsid})[0], 401)
        # 手动踢出：马上进不来（已登录的也失效），再登录也不行；恢复后又能进
        s, h, _ = self.ding_scan("scan-u5", "/")
        li = [c for c in self._all_cookies(h) if c.startswith("hub_sid=")][0]
        self.assertEqual(self.req("/hub/auth", headers={"Cookie": li})[0], 204)
        out = json.loads(self.req("/admin/api/action", json.dumps({"act": "kick", "email": "li@bolegames.com"}).encode(), hdr)[2])
        self.assertTrue(out["ok"])
        self.assertEqual(out["login"]["blocked"][0]["name"], "投放小李")
        self.assertNotEqual(self.req("/hub/auth", headers={"Cookie": li})[0], 204)
        self.assertEqual(self.ding_scan("scan-u5")[0], 403)
        self.assertFalse(json.loads(self.req("/admin/api/action", json.dumps({"act": "kick", "email": "boss@bolegames.com"}).encode(), hdr)[2])["ok"])
        # 改名单不会把踢出名单弄丢
        self.req("/admin/api/action", json.dumps({"act": "set_login", "depts": [5], "users": ["zhao@bolegames.com"]}).encode(), hdr)
        self.assertEqual(self.srv.login_list()["blocked"], ["li@bolegames.com"])
        self.req("/admin/api/action", json.dumps({"act": "unblock", "email": "li@bolegames.com"}).encode(), hdr)
        s, h, _ = self.ding_scan("scan-u5", "/")
        li = [c for c in self._all_cookies(h) if c.startswith("hub_sid=")][0]
        self.assertEqual(self.req("/hub/auth", headers={"Cookie": li})[0], 204)
        # 部门被移出名单：已登录的马上失效
        self.req("/admin/api/action", json.dumps({"act": "set_login", "depts": [], "users": ["zhao@bolegames.com"]}).encode(), hdr)
        self.assertNotEqual(self.req("/hub/auth", headers={"Cookie": li})[0], 204)
        # 离职（从通讯录消失）：已登录的也失效
        s, h, _ = self.ding_scan("scan-u8", "/")
        zhao = [c for c in self._all_cookies(h) if c.startswith("hub_sid=")][0]
        self.assertEqual(self.req("/hub/auth", headers={"Cookie": zhao})[0], 204)
        self.srv.ding._dir.pop("zhao@bolegames.com")
        self.srv._allowed_cache.clear()
        self.assertNotEqual(self.req("/hub/auth", headers={"Cookie": zhao})[0], 204)
        # 管理员自己一直能用
        self.assertEqual(self.req("/hub/auth", headers={"Cookie": sid})[0], 204)

    def test_dept_permissions(self):
        people = {"u1": {"name": "老板", "org_email": "boss@bolegames.com", "active": True, "dept_id_list": [1]},
                  "u5": {"name": "市场小周", "org_email": "zhou@bolegames.com", "active": True, "dept_id_list": [5]},
                  "u6": {"name": "投放小李", "org_email": "li@bolegames.com", "active": True, "dept_id_list": [6]},
                  "u7": {"name": "美术小张", "org_email": "zhang@bolegames.com", "active": True, "dept_id_list": [7]},
                  "u9": {"name": "投放小钱", "org_email": "qian@bolegames.com", "active": True, "dept_id_list": [6]}}
        self.srv.ding = self.fake_ding(people)
        self.srv.ding.directory()
        self.srv.ding_mode = "on"
        self.srv.state.data["login"] = {"depts": [1], "users": [], "blocked": []}
        self.publish({"app.json": APP, "index.html": "v1"})
        sid, csrf = self.login_admin()
        hdr = {"Cookie": sid, "Content-Type": "application/json", "X-CSRF": csrf}
        act = lambda **k: json.loads(self.req("/admin/api/action", json.dumps(k).encode(), hdr)[2])
        self.assertTrue(act(act="approve", id="lab-xiaowang-weekly")["ok"])
        # 其他人不能用；市场部只读；下面的投放组能操作；投放组的小钱单独设成不能用
        out = act(act="set_perm", id="weekly", default="none", users={"qian@bolegames.com": "none"}, depts={"5": "view", "6": "edit"})
        self.assertTrue(out["ok"], out)
        def level(email):
            s, h, _ = self.ding_scan("scan-" + [u for u, p in people.items() if p["org_email"] == email][0], "/")
            c = [x for x in self._all_cookies(h) if x.startswith("hub_sid=")][0]
            s, h, _ = self.req("/hub/auth", headers={"Cookie": c, "X-Original-URI": "/weekly/"})
            return "none" if s == 403 else h["X-Hub-Access"]
        self.assertEqual(level("zhou@bolegames.com"), "view")
        self.assertEqual(level("li@bolegames.com"), "edit")
        self.assertEqual(level("qian@bolegames.com"), "none")
        self.assertEqual(level("zhang@bolegames.com"), "none")
        st = json.loads(self.req("/admin/api/state", headers={"Cookie": sid})[2])
        self.assertEqual(st["perm_depts"], [{"id": 5, "name": "市场部"}, {"id": 6, "name": "市场部 / 投放组"}])
        app = [a for a in st["apps"] if a["id"] == "weekly"][0]
        self.assertEqual(app["perm"]["depts"], {"5": "view", "6": "edit"})

    def test_fixed_entries_permissions_and_notify(self):
        sid, csrf = self.login_admin()
        hdr = {"Cookie": sid, "Content-Type": "application/json", "X-CSRF": csrf}
        act = lambda **k: json.loads(self.req("/admin/api/action", json.dumps(k).encode(), hdr)[2])
        st = json.loads(self.req("/admin/api/state", headers={"Cookie": sid})[2])
        self.assertEqual([a["id"] for a in st["fixed_perm_apps"]], ["fixed-insight", "fixed-reports", "fixed-software"])
        # 工作台：其他人不能用，小王只读；素材报告、软件下载：小王不能用
        self.assertTrue(act(act="set_perm", id="fixed-insight", default="none", users={"wang@bolegames.com": "view"})["ok"])
        self.assertTrue(act(act="set_perm", id="fixed-reports", default="edit", users={"wang@bolegames.com": "none"})["ok"])
        self.assertTrue(act(act="set_perm", id="fixed-software", default="edit", users={"wang@bolegames.com": "none"})["ok"])
        self.assertFalse(act(act="set_perm", id="fixed-nope", default="edit")["ok"])
        wsid, _ = self.dev_login("wang@bolegames.com")
        s, h, _ = self.req("/hub/auth", headers={"Cookie": wsid, "X-Original-URI": "/insight/api/reports"})
        self.assertEqual((s, h["X-Hub-Access"]), (204, "view"))
        self.assertEqual(self.req("/hub/auth", headers={"Cookie": wsid, "X-Original-URI": "/reports/x.html"})[0], 403)
        self.assertEqual(self.req("/software/", headers={"Cookie": wsid})[0], 403)
        hidden = json.loads(self.req("/hub/whoami", headers={"Cookie": wsid})[2])["hidden"]
        self.assertEqual(sorted(hidden), ["/reports/", "/software/"])
        osid, _ = self.dev_login("other@bolegames.com")
        self.assertEqual(self.req("/hub/auth", headers={"Cookie": osid, "X-Original-URI": "/insight/"})[0], 403)
        self.assertIn("/insight/", json.loads(self.req("/hub/whoami", headers={"Cookie": osid})[2])["hidden"])
        # 管理员永远能用，身份是 admin
        s, h, _ = self.req("/hub/auth", headers={"Cookie": sid, "X-Original-URI": "/insight/"})
        self.assertEqual((s, h["X-Hub-Access"], h["X-Hub-Role"]), (204, "edit", "admin"))
        # 工作台请中枢发钉钉通知：只认 workbench 系统账号，链接只能指向 /insight/
        sent = []
        def fake_notify(to, title, text, path, *, wait, source, scope):
            self.assertEqual(source, "service:workbench")
            self.assertEqual(scope, source)
            sent.append((to, title, path))
            return {"status": "pending"}
        self.srv.notify = fake_notify
        orig = hubd.activity.peer_user
        try:
            hubd.activity.peer_user = lambda *a: "workbench"
            body = lambda **k: json.dumps(k).encode()
            self.assertEqual(self.req("/hub/api/notify", body(to="wang@bolegames.com", title="报告做好了", path="/insight/#r1"))[0], 200)
            self.assertEqual(sent[-1], (["wang@bolegames.com"], "报告做好了", "/insight/#r1"))
            self.assertEqual(self.req("/hub/api/notify", body(to="wang@bolegames.com", title="x", path="/admin/"))[0], 400)
            self.assertEqual(self.req("/hub/api/notify", body(to="wang@bolegames.com"), {"X-Real-IP": "1.2.3.4"})[0], 403)
            hubd.activity.peer_user = lambda *a: "nobody"
            self.assertEqual(self.req("/hub/api/notify", body(to="wang@bolegames.com", title="x"))[0], 403)
        finally:
            hubd.activity.peer_user = orig

    def test_dingtalk_notices(self):
        boss = {"name": "老板", "org_email": "boss@bolegames.com", "active": True, "dept_id_list": [1]}
        wang = {"name": "小王", "org_email": "wang@bolegames.com", "active": True, "dept_id_list": [5]}
        self.srv.ding = self.fake_ding({"u1": boss, "u2": wang})
        self.srv.ding.agent_id = "123"
        self.srv.ding_mode = "on"
        self.publish({"app.json": APP, "index.html": "v1"})
        dsid, dcsrf = self.dev_login()
        body = json.dumps({"id": "lab-xiaowang-weekly"}).encode()
        self.req("/hub/api/submit", body, {"Cookie": dsid, "X-CSRF": dcsrf, "Content-Type": "application/json"})
        self.assertEqual(self.cards[-1]["userid_list"], "u1")              # 提交上架 → 管理员
        self.assertIn("等你上架", self.cards[-1]["msg"]["action_card"]["title"])
        card = self.cards[-1]["msg"]["action_card"]
        self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(card["single_url"]).query),
                         {"url": ["https://mkt.bolegames.com/admin/"]})
        self.assertIn("https://mkt.bolegames.com/admin/", card["markdown"])
        sid, csrf = self.login_admin()
        hdr = {"Cookie": sid, "Content-Type": "application/json", "X-CSRF": csrf}
        act = lambda **k: json.loads(self.req("/admin/api/action", json.dumps(k).encode(), hdr)[2])
        self.assertTrue(act(act="approve", id="lab-xiaowang-weekly")["ok"])
        self.assertEqual(self.cards[-1]["userid_list"], "u2")              # 上架 → 作者
        self.assertIn("已上架", self.cards[-1]["msg"]["action_card"]["title"])
        act(act="unlist", id="weekly")
        self.assertIn("下架", self.cards[-1]["msg"]["action_card"]["title"])
        # 应用打不开超过 10 分钟 → 作者和管理员各一条；恢复再说一声；只说一次
        a = self.srv.state.app("weekly")
        h = {"ok": False, "fails": 5, "at": time.time() - 700}
        self.srv.tell_health(a, h)
        self.srv.tell_health(a, h)
        self.assertEqual(self.cards[-1]["userid_list"], "u1,u2")
        self.assertIn("打不开", self.cards[-1]["msg"]["action_card"]["title"])
        n = len(self.cards)
        h["ok"] = True
        self.srv.tell_health(a, h)
        self.assertEqual(len(self.cards), n + 1)
        self.assertIn("恢复", self.cards[-1]["msg"]["action_card"]["title"])
        # 试用阶段：只发给管理员
        self.srv.ding_mode = "test"
        n = len(self.cards)
        act(act="relist", id="weekly")
        act(act="unlist", id="weekly")
        self.assertEqual(len(self.cards), n)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


if __name__ == "__main__":
    unittest.main()
