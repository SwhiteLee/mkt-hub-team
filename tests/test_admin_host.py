"""独立管理网址。用真正的 HTTP 请求检查主机、凭证、跳转和写入边界。"""
import concurrent.futures
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

import test_hub as base

core, hubd = base.core, base.hubd
MAIN = "http://127.0.0.1:18080"
ADMIN = "http://localhost:18080"
NAV = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}


class StateTests(unittest.TestCase):
    def test_invalid_main_origin_rejected_at_startup(self):
        with tempfile.TemporaryDirectory() as tmp:
            for value in (MAIN + '"', MAIN + "\n", "https://UPPER.example", "javascript:alert", ""):
                with self.subTest(value=value), mock.patch.dict(os.environ, HUB_MAIN_ORIGIN=value):
                    with self.assertRaisesRegex(ValueError, "HUB_MAIN_ORIGIN"):
                        hubd.Server(("127.0.0.1", 0), tmp, base.FakeBole(), dry=True)

    def test_reading_legacy_or_absent_state_never_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "state.json")
            self.assertIn("dirlists", core.State(path).data)
            self.assertFalse(path.exists())
            raw = b'{"apps":{}, "admins": []}\n'
            path.write_bytes(raw)
            os.utime(path, (1000000000, 1000000000))
            mtime = path.stat().st_mtime_ns
            state = core.State(path)
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), (raw, mtime))
            self.assertFalse(state.data["admin_split"])
            state.save()
            self.assertEqual(json.loads(path.read_bytes())["dirlists"], state.data["dirlists"])
            state.save(admin_split=True)
            with mock.patch.object(core.os, "replace", side_effect=OSError("磁盘写入失败")), self.assertRaises(OSError):
                state.save(admin_split=False)
            self.assertTrue(state.data["admin_split"])
            self.assertTrue(core.State(path).data["admin_split"])


class AdminHostTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.dict(os.environ, HUB_MAIN_ORIGIN=MAIN, HUB_ADMIN_ORIGIN=ADMIN):
            self.srv = hubd.Server(("127.0.0.1", 0), tmp.name, base.FakeBole(), dry=True)
        self.addCleanup(self.srv.activity.db.close)
        self.addCleanup(self.srv.server_close)
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(self.srv.shutdown)
        self.sid = self.srv.sessions.create(core.OWNER_ADMIN, "管理员")
        self.main_cookie = {"Cookie": "hub_sid=" + self.sid}

    def req(self, origin, path, headers=None, body=None, method=None):
        conn = http.client.HTTPConnection(*self.srv.server_address, timeout=4)
        try:
            conn.request(method or ("GET" if body is None else "POST"), path, body=body,
                         headers={"Host": urllib.parse.urlsplit(origin).netloc, **(headers or {})})
            resp = conn.getresponse()
            if origin.lower() == ADMIN:
                self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
                self.assertEqual(resp.getheader("Content-Security-Policy"), "frame-ancestors 'none'")
            return resp.status, resp.headers, resp.read()
        finally:
            conn.close()

    def issue(self, nxt="/hub/me", cookie=None):
        s, h, body = self.req(MAIN, "/hub/admin-ticket?" + urllib.parse.urlencode({"next": nxt}),
                              {**(cookie or self.main_cookie), **NAV})
        self.assertEqual((s, body), (302, b""))
        self.assertTrue(h["Location"].startswith(ADMIN + "/hub/admin-login?"))
        self.assertEqual(h["Referrer-Policy"], "no-referrer")
        return h["Location"][len(ADMIN):]

    def redeem(self, url):
        s, h, _ = self.req(ADMIN, url)
        self.assertEqual(s, 302)
        cookie = h["Set-Cookie"]
        self.assertEqual(set(cookie.split("; ")[1:]), {"Path=/", "HttpOnly", "Secure", "SameSite=Lax",
                                                      f"Max-Age={hubd.SESSION_DAYS*86400}"})
        self.assertTrue(cookie.startswith("hub_asid="))
        self.assertEqual((h["Cache-Control"], h["Referrer-Policy"]), ("no-store", "no-referrer"))
        return {"Cookie": cookie.split(";")[0]}, h["Location"]

    def action(self, origin, cookie, **payload):
        csrf = json.loads(self.req(origin, "/hub/api/mine", cookie)[2])["csrf"]
        return self.req(origin, "/admin/api/action", {**cookie, "X-CSRF": csrf, "Origin": origin},
                        json.dumps(payload).encode())

    def test_login_round_trip_and_root(self):
        dest = "/admin/?tab=people&filter=a%20b"
        status, h, _ = self.req(ADMIN.upper(), dest)
        self.assertEqual(status, 302)
        back = h["Location"]
        self.assertTrue(back.startswith(MAIN + "/hub/admin-ticket?"))
        self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(back).query)["next"], [dest])
        s, h, _ = self.req(MAIN, back[len(MAIN):])
        login = h["Location"]
        self.assertEqual((s, urllib.parse.parse_qs(urllib.parse.urlsplit(login).query)["next"]), (302, [back[len(MAIN):]]))
        s, h, _ = self.req(MAIN, login)
        self.assertEqual((s, h["Location"]), (303, "https://auth.example/nav"))
        s, h, _ = self.req(MAIN, "/login/sso?token=good-token-123456789012345",
                           {"Cookie": h["Set-Cookie"].split(";")[0]})
        self.assertEqual((s, h["Location"]), (303, back[len(MAIN):]))
        cookie = next(v.split(";")[0] for v in h.get_all("Set-Cookie") if v.startswith("hub_sid="))
        s, h, _ = self.req(MAIN, h["Location"], {"Cookie": cookie, **NAV})
        self.assertEqual(s, 302)
        visitor, nxt = self.redeem(h["Location"][len(ADMIN):])
        self.assertEqual(nxt, dest)
        self.assertEqual(self.req(ADMIN, "/", visitor)[1]["Location"], "/hub/me")
        self.assertEqual(self.req(ADMIN, "/admin/", visitor)[0], 403)
        admin, _ = self.redeem(self.issue())
        self.assertEqual(self.req(ADMIN, "/", admin)[1]["Location"], "/admin/")

    def test_ticket_only_on_top_level_navigation_and_designated_hosts(self):
        for headers in ({}, {"Sec-Fetch-Dest": "document"}, {"Sec-Fetch-Mode": "navigate"},
                        dict(NAV, **{"Sec-Fetch-Mode": "cors"}), dict(NAV, **{"Sec-Fetch-Dest": "iframe"})):
            self.assertEqual(self.req(MAIN, "/hub/admin-ticket", {**self.main_cookie, **headers})[0], 403)
        self.assertEqual(self.req(MAIN, "/hub/admin-ticket", {**self.main_cookie, **NAV}, method="HEAD")[0], 405)
        self.assertFalse(self.srv.sessions.admin_tickets)
        for origin in (ADMIN, "http://other.invalid"):
            self.assertEqual(self.req(origin, "/hub/admin-ticket", {**self.main_cookie, **NAV})[0], 404)
        url = self.issue()
        self.assertEqual(self.req(MAIN, url)[0], 404)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.req(ADMIN, url), range(2)))
        self.assertEqual(sorted(s for s, _, _ in results), [302, 410])
        s, h, body = self.req(ADMIN, url)
        self.assertEqual((s, h["Cache-Control"], h["Referrer-Policy"]), (410, "no-store", "no-referrer"))
        self.assertIn("登录链接已失效，请重新打开管理页", body.decode())
        self.assertIn(MAIN + "/", body.decode())

    def test_ticket_expiration_revocation_and_redirect_validation(self):
        with mock.patch.object(hubd.time, "monotonic", return_value=50):
            url = self.issue()
        with mock.patch.object(hubd.time, "monotonic", return_value=110):
            self.assertEqual(self.req(ADMIN, url)[0], 410)
        for bad in ("https://other.invalid", "//other.invalid", "/\\other.invalid", "/\r\nLocation: x"):
            url = self.issue(bad)
            self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["next"], ["/hub/me"])
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            changed = "/hub/admin-login?" + urllib.parse.urlencode({"t": query["t"][0], "next": bad})
            self.assertEqual(self.redeem(changed)[1], "/hub/me")
        url = self.issue()
        self.srv.sessions.drop_email(core.OWNER_ADMIN)
        self.assertEqual(self.req(ADMIN, url)[0], 410)

    def test_super_admin_is_explicit_and_only_owner_can_change_it(self):
        st = self.srv.state
        target, other = "ops@example.test", "new@example.test"
        st.add_admin(target)
        st.add_person(target, "模拟开发者", "sample")
        st.person(target)["super"] = True
        st.save()
        legacy = json.loads(st.path.read_text(encoding="utf-8"))
        legacy.pop("super_admins")
        st.path.write_text(json.dumps(legacy), encoding="utf-8")
        self.srv.state = st = core.State(st.path)
        self.assertFalse(st.can_audit(target))
        self.assertEqual(st.role(target), "admin")
        cookie = {"Cookie": "hub_sid=" + self.srv.sessions.create(target, "普通管理员")}
        def change(by, email, on, **extra):
            code, _, body = self.action(MAIN, by, act="set_super_admin", email=email, on=on, **extra)
            return code, json.loads(body)["ok"]
        self.assertEqual(change(cookie, target, True, actor=core.OWNER_ADMIN, owner=True), (403, False))
        for invalid, on in ((core.OWNER_ADMIN.upper(), True), (other, True), (target, "false"), (target, 1)):
            self.assertFalse(change(self.main_cookie, invalid, on)[1])
        self.assertTrue(json.loads(self.action(MAIN, cookie, act="add_admin", email=other,
                                              super_admin=True, role="owner")[2])["ok"])
        self.assertFalse(st.can_audit(other))
        self.assertEqual(change(self.main_cookie, target.upper(), True), (200, True))
        self.assertTrue(core.State(st.path).is_super_admin(target))
        self.assertEqual(self.req(MAIN, "/admin/api/state", cookie)[0], 401)
        elevated = {"Cookie": "hub_sid=" + self.srv.sessions.create(target, "超级管理员")}
        info = json.loads(self.req(MAIN, "/admin/api/state", elevated)[2])
        self.assertTrue(info["can_log"])
        self.assertFalse(info["can_manage_super_admins"])
        self.assertEqual([row["email"] for row in info["admins"] if row["permanent"]], [core.OWNER_ADMIN])
        self.assertEqual(change(elevated, target, False), (403, False))
        self.assertEqual(change(elevated, other, True), (403, False))
        ordinary = {"Cookie": "hub_sid=" + self.srv.sessions.create(other, "普通管理员")}
        for by in (ordinary, elevated, self.main_cookie):
            self.assertEqual(self.action(MAIN, by, act="remove_admin", email=target.upper())[0], 403)
        for act in ("kick", "new_key", "toggle", "set_super", "add_person"):
            self.assertEqual(self.action(MAIN, elevated, act=act, email=core.OWNER_ADMIN, on=True)[0], 403)
        self.assertTrue(st.can_audit(core.OWNER_ADMIN))
        self.assertTrue(st.is_super_admin(target))
        self.assertEqual(change(self.main_cookie, target, False), (200, True))
        self.assertTrue(st.is_admin(target))
        self.assertTrue(st.person(target)["super"])
        self.assertFalse(core.State(st.path).can_audit(target))
        self.assertTrue(json.loads(self.action(MAIN, ordinary, act="remove_admin", email=target)[2])["ok"])
        st.add_admin(target)
        self.assertFalse(st.can_audit(target))

    def test_audit_access_split_host_and_revoke_all_sessions(self):
        email = "audit@example.test"
        st = self.srv.state
        st.add_admin(email)
        st.save(admin_split=True)
        owner, _ = self.redeem(self.issue())
        def set_role(on):
            result = self.action(ADMIN, owner, act="set_super_admin", email=email, on=on)
            self.assertTrue(json.loads(result[2])["ok"])
        def login():
            main = {"Cookie": "hub_sid=" + self.srv.sessions.create(email, "测试人员")}
            return main, self.redeem(self.issue(cookie=main))[0]
        def check(admin, allowed):
            status = 200 if allowed else 403
            state = json.loads(self.req(ADMIN, "/admin/api/state", admin)[2])
            self.assertIs(state["can_log"], allowed)
            html = self.req(ADMIN, "/admin/", admin)[2]
            for key in (b'data-console-key="log"', b'data-console-key="notices"', b'id="noticerow"', b'id="logrow"'):
                self.assertIs(key in html, allowed)
            for path in ("/log", "/log/", "/log/api", "/log/export.csv?q=x", "/admin/notices",
                         "/admin/api/notices", "/admin/api/notices?view=access"):
                self.assertEqual(self.req(ADMIN, path, admin)[0], status, path)
            for path in ("/log/", "/admin/notices"):
                self.assertEqual(self.req(ADMIN, path, {**admin, "Accept": hubd.webui.VIEW_TYPE})[0], status)
            if not allowed:
                csrf = json.loads(self.req(ADMIN, "/hub/api/mine", admin)[2])["csrf"]
                hdr = {**admin, "Origin": ADMIN, "X-CSRF": csrf}
                for payload in ({"action":"group_permission","enabled":True},{"state":"on","expected":"off"}):
                    self.assertEqual(self.req(ADMIN, "/admin/api/notices", hdr, json.dumps(payload).encode())[0], 403)
        main, ordinary = login()
        check(ordinary, False)
        set_role(True)
        self.assertEqual(self.req(ADMIN, "/admin/api/state", ordinary)[0], 401)
        main, elevated = login()
        second_main, second = login()
        check(elevated, True)
        ticket = self.issue(cookie=main)
        set_role(False)
        self.assertEqual(self.req(ADMIN, ticket)[0], 410)
        for client in (main, second_main):
            self.assertEqual(json.loads(self.req(MAIN, "/hub/whoami", client)[2])["role"], "anonymous")
        for client in (elevated, second):
            for path in ("/admin/api/state", "/log/api", "/log/export.csv", "/admin/api/notices"):
                self.assertEqual(self.req(ADMIN, path, client)[0], 401)
        check(login()[1], False)
        set_role(True)
        self.assertEqual(self.req(ADMIN, "/log/export.csv", elevated)[0], 401)
        self.assertTrue(st.can_audit(core.OWNER_ADMIN))

    def test_management_pages_render_placeholders(self):
        cookie, _ = self.redeem(self.issue())
        csrf = json.loads(self.req(ADMIN, "/hub/api/mine", cookie)[2])["csrf"]
        pages = (("/admin/", "admin.html"), ("/hub/me", "me.html"), ("/log/", "log.html"))
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(hubd, "HERE", Path(tmp)):
            for path, filename in pages:
                with self.subTest(path=path):
                    source = filename + ' <a href="{{MAIN_ORIGIN}}/">{{MAIN_ORIGIN}}</a>'
                    expected = filename + f' <a href="{MAIN}/">{MAIN}</a>'
                    if filename == "admin.html":
                        source += " {{CSRF}}"
                        expected += " " + csrf
                    Path(tmp, filename).write_text(source, encoding="utf-8")
                    status, _, body = self.req(ADMIN, path, cookie)
                    self.assertEqual((status, body.decode()), (200, expected))

    def test_main_host_cannot_enable_admin_split(self):
        status, _, body = self.action(MAIN, self.main_cookie, act="admin_split", on=False)
        self.assertEqual((status, json.loads(body)["admin_split"]), (200, False))
        state = self.srv.state
        before = state.path.read_bytes()
        status, _, body = self.action(MAIN, self.main_cookie, act="admin_split", on=True)
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body), {"ok": False, "message": "请先用独立管理网址打开管理页，再在那里开启，避免新网址打不开时把大家锁在外面"})
        self.assertFalse(state.data["admin_split"])
        self.assertEqual(state.path.read_bytes(), before)

    def test_split_routes_legacy_and_persistence(self):
        cookie, _ = self.redeem(self.issue())
        for origin, auth in ((MAIN, self.main_cookie), (ADMIN, cookie)):
            for page in ("/admin/", "/hub/me", "/log/"):
                with self.subTest(origin=origin, page=page):
                    status, _, body = self.req(origin, page, auth)
                    self.assertEqual(status, 200)
                    self.assertIn(MAIN.encode(), body)
                    self.assertNotIn(b"{{MAIN_ORIGIN}}", body)
            for api in ("/admin/api/state", "/hub/api/mine", "/log/api", "/log/export.csv"):
                self.assertEqual(self.req(origin, api, auth)[0], 200)
        state = json.loads(self.req(ADMIN, "/admin/api/state", cookie)[2])
        self.assertEqual((state["admin_split"], state["admin_origin"]), (False, ADMIN))
        self.assertFalse(json.loads(self.action(MAIN, self.main_cookie, act="admin_split", on="false")[2])["ok"])
        status, _, body = self.action(ADMIN, cookie, act="admin_split", on=True)
        self.assertEqual((status, json.loads(body)["admin_split"]), (200, True))
        self.assertTrue(core.State(self.srv.state.path).data["admin_split"])
        self.assertNotIn("directory_apps", json.loads(self.req(MAIN, "/hub/whoami", self.main_cookie)[2]))
        self.assertIn("directory_apps", json.loads(self.req(ADMIN, "/hub/api/mine", cookie)[2]))
        for p in ("/admin", "/admin/?tab=a", "/admin/extra", "/hub/me", "/hub/me/", "/log/", "/log/detail?q=x"):
            s, h, _ = self.req(MAIN, p, self.main_cookie)
            self.assertEqual((s, h["Location"]), (302, ADMIN + p))
        for origin in (MAIN, "https://other.invalid"):
            for api in ("/admin/api/state", "/admin/api/action", "/hub/api/mine", "/log/api",
                        "/log/export.csv", *hubd.LEGACY_MINE_API):
                for method in ("GET", "POST"):
                    s, _, body = self.req(origin, api, self.main_cookie, method=method)
                    self.assertEqual((s, json.loads(body)), (403, {"error": "管理页已搬到 " + ADMIN}))
        self.assertEqual(self.req(ADMIN, "/admin/", cookie)[0], 200)
        status, _, body = self.action(ADMIN, cookie, act="admin_split", on=False)
        self.assertEqual((status, json.loads(body)["admin_split"]), (200, False))
        self.assertFalse(core.State(self.srv.state.path).data["admin_split"])
        self.assertEqual(self.req(MAIN, "/admin/", self.main_cookie)[0], 200)

    def test_scope_legacy_sessions_logout_and_block(self):
        user = "example@bolegames.com"
        token = self.srv.sessions.create(user, "同事")
        self.srv.sessions.get(token).pop("scope")  # 升级前的主站会话
        main_cookie = {"Cookie": "hub_sid=" + token}
        cookie, _ = self.redeem(self.issue(cookie=main_cookie))
        asid = cookie["Cookie"].partition("=")[2]
        self.assertEqual(self.srv.sessions.get(asid, "admin")["scope"], "admin")
        for origin, wrong in ((MAIN, cookie), (ADMIN, main_cookie), (MAIN, {"Cookie": "hub_sid=" + asid}),
                              (ADMIN, {"Cookie": "hub_asid=" + token})):
            self.assertEqual(self.req(origin, "/hub/api/mine", wrong)[0], 401)
        self.req(ADMIN, "/hub/logout", {"Cookie": "hub_asid=" + token})
        s, h, _ = self.req(ADMIN, "/hub/logout", cookie)
        self.assertIn("hub_asid=; Path=/; Max-Age=0", h["Set-Cookie"])
        self.assertIn("SameSite=Lax", h["Set-Cookie"].split("; "))
        self.assertEqual(self.req(ADMIN, "/hub/api/mine", cookie)[0], 401)
        cookie, _ = self.redeem(self.issue(cookie=main_cookie))
        self.srv.sessions.get(cookie["Cookie"].split("=")[1], "admin")["exp"] = time.time() - 1
        self.assertEqual(self.req(ADMIN, "/hub/api/mine", cookie)[0], 401)
        cookie, _ = self.redeem(self.issue(cookie=main_cookie))
        self.assertTrue(json.loads(self.action(MAIN, self.main_cookie, act="kick", email=user)[2])["ok"])
        self.assertEqual(self.req(ADMIN, "/hub/api/mine", cookie)[0], 401)
        self.assertEqual(self.req(MAIN, "/hub/api/mine", main_cookie)[0], 401)

    def test_old_request_cannot_reopen_main_during_cutover(self):
        read_body = hubd.Handler.body

        def switch_while_reading(handler, limit):
            with hubd.LOCK:
                self.srv.state.save(admin_split=True)
            return read_body(handler, limit)

        with mock.patch.object(hubd.Handler, "body", switch_while_reading):
            s, _, _ = self.action(MAIN, self.main_cookie, act="admin_split", on=False)
        self.assertEqual(s, 403)
        self.assertTrue(self.srv.state.data["admin_split"])

    def test_management_allowlist_and_post_origin(self):
        cookie, _ = self.redeem(self.issue())
        for p in ("/insight/", "/software/", "/weekly/", "/hub/auth", "/login/sso", "/hub/login", "/hub/whoami",
                  "/hub/api/event", "/hub/api/notify", *hubd.LEGACY_MINE_API):
            for method in ("GET", "POST"):
                self.assertEqual(self.req(ADMIN, p, cookie, method=method)[0], 404)
        for origin, auth, other in ((MAIN, self.main_cookie, ADMIN), (ADMIN, cookie, MAIN)):
            csrf = json.loads(self.req(origin, "/hub/api/mine", auth)[2])["csrf"]
            hdr = {**auth, "X-CSRF": csrf}
            for p in ("/admin/api/action", "/hub/api/mine?op=mykey"):
                for extra in ({}, {"Sec-Fetch-Site": "same-site"}, {"Origin": other}, {"Origin": "null"},
                              {"Origin": other, "Sec-Fetch-Site": "same-origin"}):
                    self.assertEqual(self.req(origin, p, {**hdr, **extra}, b"{}")[0], 403)
            self.assertEqual(self.req(origin, "/hub/api/mine?op=mykey", {**hdr, "Sec-Fetch-Site": "same-origin"}, b"")[0], 200)
            self.assertEqual(self.req(origin, "/hub/api/mine?op=mykey", {**auth, "Origin": origin}, b"")[0], 403)
            for op in ("relaykey", "self", "submit"):
                s, _, body = self.req(origin, "/hub/api/mine?op=" + op, {**hdr, "Origin": origin}, b"{}")
                self.assertEqual((s, json.loads(body)["message"]), (404, "找不到你的这个中转应用" if op == "relaykey" else "找不到你的这个应用"))

    def test_workbench_only_adds_read_only_hub_views_to_the_management_host(self):
        visitor = self.srv.sessions.create("visitor@bolegames.com", "访客")
        visitor_cookie, _ = self.redeem(self.issue(cookie={"Cookie": "hub_sid=" + visitor}))
        admin_cookie, _ = self.redeem(self.issue())
        path = "/hub/workbench/"
        self.srv.state.save(admin_split=True)
        catalogue = '<main><a class="site" href="https://127.0.0.1:18080/insight/">入口</a><!--HUB-APPS--></main>'
        with mock.patch.object(hubd.Handler, "portal_template", return_value=catalogue):
            self.assertEqual(self.req(ADMIN, path)[0], 302)
            status, _, body = self.req(ADMIN, path, {**admin_cookie, "Accept": hubd.webui.VIEW_TYPE})
            view = json.loads(body)
            self.assertEqual((status, view["page"], view["profile"]["workbench_origin"]), (200, "portal", ADMIN))
            self.assertIn(MAIN + "/insight/", view["main"])
        for suffix, public in (("", "/"), ("software/", "/software/"), ("guide", "/hub/guide")):
            self.assertEqual(self.req(MAIN, path + suffix, self.main_cookie)[0], 404)
            status, headers, _ = self.req(ADMIN, path + suffix, visitor_cookie)
            self.assertEqual((status, headers["Location"]), (302, MAIN + public))
            self.assertEqual(self.req(ADMIN, path + suffix, {**admin_cookie, "Origin": ADMIN}, b"{}")[0], 404)
        status, _, body = self.req(ADMIN, path + "guide", admin_cookie)
        self.assertEqual(status, 200)
        self.assertIn((MAIN + "/hub/template.zip").encode(), body)
        self.assertEqual(self.req(ADMIN, path + "health", visitor_cookie)[0], 403)
        for suffix in ("software/simplay-dl/queue/join", "forward", "../auth"):
            self.assertEqual(self.req(ADMIN, path + suffix, admin_cookie)[0], 404)
        with mock.patch.dict(os.environ, MKT_APPS_ROOT=str(self.srv.state_dir / "apps")):
            release = self.srv.state_dir / "apps" / "packages" / "release"
            release.mkdir(parents=True)
            (release / "setup.exe").write_bytes(b"test Windows")
            (release / "setup.pkg").write_bytes(b"test Mac")
            self.srv.state.data["apps"]["packages"] = {"id": "packages", "slug": "packages", "name": "测试包",
                                                      "type": "download", "stage": "live", "status": "listed"}
            status, _, body = self.req(ADMIN, path + "software/?app=packages", admin_cookie)
            self.assertEqual(status, 200)
            for ext in ("exe", "pkg"):
                self.assertIn(f'href="{MAIN}/packages/setup.{ext}"'.encode(), body)

    def test_bearer_publish_and_status_on_both_hosts(self):
        st = self.srv.state
        st.add_person("dev@bolegames.com", "开发", "dev")
        key = st.set_publish("dev@bolegames.com", True)
        package = base.make_zip({"app.json": base.APP, "index.html": "ok"})
        for split in (False, True):
            st.data["admin_split"] = split
            for origin in (MAIN, ADMIN):
                for path, data in (("/hub/api/publish", package), ("/hub/api/status", None)):
                    for auth, expected in (({"Authorization": "Bearer " + key}, 200), (self.main_cookie, 401)):
                        status, _, body = self.req(origin, path, auth, data)
                        payload = json.loads(body)
                        self.assertEqual(status, expected)
                        if origin == MAIN:
                            self.assertEqual(payload["notice"], "请更新 publish.py 到新地址")
                        else:
                            self.assertNotIn("notice", payload)

    def test_generated_nginx_servers(self):
        from importlib.util import module_from_spec, spec_from_file_location
        spec = spec_from_file_location("admin_nginx", base.ROOT / "portal/build_portal.py")
        bp = module_from_spec(spec)
        spec.loader.exec_module(bp)
        reg = json.loads((base.ROOT / "portal/sites.json").read_bytes())
        servers = [s for s in bp.nginx(reg).split("\nserver {") if "server_name mkt-admin.bolegames.com;" in s]
        self.assertEqual(len(servers), 2)
        self.assertIn("return 301 https://mkt-admin.bolegames.com$request_uri;", servers[0])
        for line in ("listen 443 ssl;", f'ssl_certificate {reg["tls"]["cert"]};',
                     f'ssl_certificate_key {reg["tls"]["key"]};', f'proxy_pass {reg["hub"]["target"]};',
                     "proxy_set_header Host $host;", "proxy_set_header X-Forwarded-Proto https;",
                     "/var/log/mkt-hub/activity.log mkt_activity;"):
            self.assertIn(line, servers[1])
        self.assertNotIn("mkt-apps.conf", servers[1])
        self.assertNotIn("access_log /var/log/nginx/access.log;", servers[1])
