"""Coverage for the public appearance, shared save and asset delivery contracts."""
import base64
from html import unescape
import json
import re
import unittest
from unittest import mock
from urllib import request

import test_hub as fixtures


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==")


class AppearanceTests(unittest.TestCase):
    def setUp(self):
        self.hub = fixtures.ServerTests()
        self.hub.setUp()
        self.addCleanup(self.hub.tearDown)
        sid, csrf = self.hub.login_admin()
        self.headers = {"Cookie": sid, "X-CSRF": csrf, "Content-Type": "application/json"}

    def save(self, settings, revision=0, headers=None):
        return self.hub.req("/hub/appearance", json.dumps({"revision": revision, "settings": settings}).encode(),
                            self.headers if headers is None else headers)

    def test_requires_admin_same_origin_and_form_token(self):
        self.assertEqual(self.save({}, headers={})[0], 401)
        self.assertEqual(self.save({}, headers={**self.headers, "X-CSRF": ""})[0], 403)
        self.assertEqual(self.save({}, headers={**self.headers, "Origin": "https://example.invalid"})[0], 403)
        self.assertEqual(json.loads(self.hub.req("/hub/appearance")[2])["revision"], 0)

    def test_recheck_original_login_and_admin_after_reading_request(self):
        srv = self.hub.srv
        handler = fixtures.hubd.Handler
        read_body = handler.body
        email = srv.state.data["admins"][0]

        def read_then_remove(request, limit):
            body = read_body(request, limit)
            with fixtures.hubd.LOCK:
                srv.state.remove_admin(email)
                srv.state.save()
            return body

        with mock.patch.object(handler, "body", read_then_remove):
            self.assertEqual(self.save({"accent": "#123456"})[0], 403)
        self.assertEqual(srv.appearance.read()["revision"], 0)
        self.assertFalse(srv.appearance.path.exists())

    def test_session_revoked_while_processing_media_cannot_commit(self):
        srv = self.hub.srv
        settings = srv.appearance._settings
        image = {"name": "test.png", "data": base64.b64encode(PNG).decode()}

        def process_then_logout(*args):
            result = settings(*args)
            srv.sessions.drop_email(srv.state.data["admins"][0])
            return result

        with mock.patch.object(srv.appearance, "_settings", process_then_logout):
            self.assertEqual(self.save({"logo": image})[0], 403)
        self.assertEqual(srv.appearance.read()["revision"], 0)
        self.assertFalse(srv.appearance.path.exists())
        self.assertFalse(any(srv.appearance.folder.rglob("*.*")))
        sid, csrf = self.hub.login_admin()
        self.assertEqual(self.save({"logo": image}, headers={"Cookie": sid, "X-CSRF": csrf})[0], 200)

    def test_published_settings_visible_to_others_and_revision_conflicts(self):
        initial = {"accent": "#b45c39", "homeBackground": {"lightBacklightColor": "#ffa077", "darkBacklightColor": "#552aa1"},
                   "pages": {"home": {"title": "placeholder", "subtitle": "共享副标题",
                                      "titleRuns": [{"text": "共享标题", "marks": {"size": 140, "italic": True}}]}}}
        code, _, payload = self.save(initial)
        self.assertEqual(code, 200)
        response = json.loads(payload)
        published = json.loads(self.hub.req("/hub/appearance")[2])
        self.assertEqual(response["settings"], published["settings"])
        self.assertEqual(published["settings"]["pages"]["home"]["title"], "共享标题")
        self.assertEqual(published["settings"]["pages"]["home"]["titleRuns"][0]["marks"]["size"], 140)
        self.assertEqual(self.save({"accent": "#3249dc"})[0], 409)
        self.assertEqual(json.loads(self.hub.req("/hub/appearance")[2]), published)

    def test_home_backlight_opacity_keeps_zero_and_rejects_out_of_range_values(self):
        home = {"lightBacklightColor": "#fffaaa", "darkBacklightColor": "#222888", "glowColor": "#550000"}
        code, _, payload = self.save({"homeBackground": {**home, "backlightOpacity": 0}})
        self.assertEqual(code, 200)
        published = json.loads(self.hub.req("/hub/appearance")[2])
        self.assertEqual(published["settings"]["homeBackground"], {**home, "background": None, "backlightOpacity": 0})
        self.assertEqual(json.loads(payload)["settings"], published["settings"])
        for value in (-1, 101, True, None):
            with self.subTest(opacity=value):
                self.assertEqual(self.save({"homeBackground": {**home, "backlightOpacity": value}}, revision=1)[0], 400)
        self.assertEqual(json.loads(self.hub.req("/hub/appearance")[2]), published)

    def test_media_published_for_the_site_and_kept_during_other_edits(self):
        image = {"name": "brand.png", "data": base64.b64encode(PNG).decode()}
        code, _, payload = self.save({"logo": image})
        self.assertEqual(code, 200)
        persisted = json.loads(payload)["settings"]
        asset = persisted["logo"]["url"]
        self.assertNotIn("data", persisted["logo"])
        partial = request.Request(self.hub.base + asset, headers={"Range": "bytes=0-7"})
        with request.urlopen(partial) as response:
            self.assertEqual(response.status, 206)
            self.assertEqual(response.headers["Content-Type"], "image/png")
            self.assertEqual(response.read(), PNG[:8])
        self.assertEqual(self.save({**persisted, "accent": "#3249dc"}, revision=1)[0], 200)
        self.assertEqual(self.save({"logo": {"name": "brand.svg", "data": "PHN2Zz4="}}, revision=2)[0], 400)
        self.assertEqual(json.loads(self.hub.req("/hub/appearance")[2])["revision"], 2)

    def test_software_covers_are_served_as_webp(self):
        for slug in ("insight", "reports", "type", "toolbox", "simplay", "pack"):
            with self.subTest(slug=slug):
                status, headers, _ = self.hub.req(f"/hub/ui/cover-{slug}.webp", method="HEAD")
                self.assertEqual(status, 200)
                self.assertEqual(headers["Content-Type"], "image/webp")

    def test_console_embeds_the_session_profile_as_data(self):
        name = '测试 "<>& {{HUB_ASSETS}}'
        sid = self.hub.srv.sessions.create("boss@bolegames.com", name, avatar_url="https://example.invalid/face.png")
        status, headers, html = self.hub.req("/admin/", headers={"Cookie": f"hub_sid={sid}"})
        data = json.loads(unescape(re.search(r' data-account="([^"]+)"', html)[1]))
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(data["name"], name)
        self.assertEqual(data["avatar_url"], "https://example.invalid/face.png")
        self.assertNotIn("csrf", data)

    def test_bole_profile_avatar_reaches_whoami(self):
        provider = fixtures.hubd.bole.BoleAuth("a" * 32, self.hub.base + "/login/sso",
            fetch=lambda _token: (200, b'{"data":{"email":"boss@bolegames.com","name":"Boss","avatarUrl":"https://example.invalid/avatar.png"}}'))
        self.hub.srv.bole = provider
        sid, _ = self.hub.login_admin()
        _, _, payload = self.hub.req("/hub/whoami", headers={"Cookie": sid})
        self.assertEqual(json.loads(payload)["avatar_url"], "https://example.invalid/avatar.png")


if __name__ == "__main__":
    unittest.main()
