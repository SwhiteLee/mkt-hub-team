"""Share 素材库（S1–S3）本机测试：申请、批准、拒绝、撤回、库启停、身份绑定、审计、服务配置改写和退回。
运行：python -m unittest discover -s tests"""
import json
import os
import shutil
import sys
import tempfile
import subprocess
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hub"))
sys.path.insert(0, str(ROOT / "tests"))
import core  # noqa: E402
import hubd  # noqa: E402
import ops  # noqa: E402
import test_hub as th  # noqa: E402  （只借用工具函数，不重复跑它的测试）

PY = lambda shares, slug="art", **kw: json.dumps({"name": "素材检索", "desc": "查 Share 里的图", "type": "python",
                                                 "slug": slug, "shares": shares, **kw})
NAS = {"server": "10.163.0.55", "export": "/volume3/Share-Market"}
LAB, LIVE = "lab-xiaowang-art", "art"


class ManifestTests(unittest.TestCase):
    def m(self, **kw):
        return core.read_manifest(json.dumps({"name": "x", "desc": "y", "slug": "abc", "type": "python", **kw}))

    def test_shares_field(self):
        self.assertEqual(self.m()["shares"], [])
        self.assertEqual(self.m(shares=["market", "market", "art-2"])["shares"], ["market", "art-2"])
        many = [f"m{i}" for i in range(30)]
        self.assertEqual(self.m(shares=many + many)["shares"], many)
        for bad in ("market", ["Market"], ["a"], ["market/sub"], ["../x"], ["a\\b"], [1]):
            with self.assertRaises(core.Refuse, msg=bad):
                self.m(shares=bad)
        for kind in ("static", "download", "relay"):
            with self.assertRaises(core.Refuse):
                core.manifest_shares(["market"], kind)

    def test_mount_unit_and_lib_check(self):
        u = core.share_mount_unit({"id": "market-art", **NAS})
        self.assertIn("What=10.163.0.55:/volume3/Share-Market\n", u)
        self.assertIn("Where=/mnt/hub-share/market-art\n", u)
        self.assertIn("Options=ro,nosuid,nodev,noexec,vers=3,soft,", u)
        self.assertEqual(core.share_mount_name("market-art"), "mnt-hub\\x2dshare-market\\x2dart.mount")
        for bad in ({"id": "m", **NAS}, {"id": "market", "server": "8.8.8.8", "export": "/a"},
                    {"id": "market", "server": "10.1.1.300", "export": "/a"},
                    {"id": "market", "server": "10.1.1.1", "export": "/a/../b"},
                    {"id": "market", "server": "10.1.1.1", "export": "/a b"},
                    {"id": "market", "server": "10.1.1.1", "export": "/a\nOptions=rw"},
                    {"id": "market", "server": "10.1.1.1,rw", "export": "/a"}):
            with self.assertRaises(core.Refuse, msg=bad):
                core.share_mount_unit(bad)

    def test_effective_and_status(self):
        data = {"share_libs": {"a1": {"enabled": True}, "b1": {"enabled": False}, "c1": {"enabled": True}},
                "share_grants": {"x@b.com|art": {"a1": {}, "b1": {}}},
                "share_denied": {"x@b.com|art": {"c1": {"reason": "太大"}}}}
        app = {"owner_email": "X@b.com", "slug": "art", "type": "python", "shares": ["a1", "b1", "c1", "d1", "e1"],
               "share_applied": ["a1"]}
        data["share_libs"]["e1"] = {"enabled": True}
        self.assertEqual(core.effective_shares(data, app), ["a1"])
        st = {x["id"]: x["state"] for x in core.share_status(data, app)}
        self.assertEqual(st, {"a1": "active", "b1": "disabled", "c1": "rejected", "d1": "missing", "e1": "pending"})
        self.assertEqual(core.effective_shares(data, dict(app, type="static")), [])
        self.assertEqual(core.effective_shares(data, dict(app, slug="art2")), [])     # 换网址算新身份
        app2 = dict(app, shares=[], share_applied=["a1"])                              # 服务里还有、申请里没了
        self.assertEqual(core.share_status(data, app2)[0]["state"], "revoking")


class ShareServerTests(unittest.TestCase):
    setUp_base = th.ServerTests.setUp
    tearDown = th.ServerTests.tearDown
    req = th.ServerTests.req
    publish = th.ServerTests.publish
    login_admin = th.ServerTests.login_admin
    dev_login = th.ServerTests.dev_login
    _all_cookies = staticmethod(th.ServerTests._all_cookies)

    def setUp(self):
        self.exports = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump([dict(NAS, note="市场部素材"), {"server": "1.2.3.4", "export": "/x"}], self.exports)
        self.exports.close()
        self.env = mock.patch.dict(os.environ, {"MKT_SHARE_EXPORTS": self.exports.name})
        self.env.start()
        self.setUp_base()
        self.sid, self.csrf = self.login_admin()

    def tearDown(self):
        th.ServerTests.tearDown(self)
        self.env.stop()
        os.unlink(self.exports.name)

    def act(self, **body):
        prefix, _, verb = body["act"].partition("_")
        if prefix in ("share", "directory") and verb in ("grant", "deny", "revoke", "open"):
            versions = hubd.project_access.revisions(self.srv.state.data, self.srv.state.app(body["id"]))
            body.setdefault("expected_revision", versions["shares" if prefix == "share" else "directory"])
        h = {"Cookie": self.sid, "Content-Type": "application/json", "X-CSRF": self.csrf}
        return json.loads(self.req("/admin/api/action", json.dumps(body).encode(), h)[2])

    def app(self, aid):
        return self.srv.state.app(aid)

    def states(self, aid):
        return {x["id"]: x["state"] for x in core.share_status(self.srv.state.data, self.app(aid))}

    def audit(self):
        return [(a, w) for a, w in self.srv.activity.db.execute("SELECT action, what FROM events ORDER BY id")]

    def add_lib(self, sid="market", name="市场素材", **kw):
        return self.act(act="share_lib_add", share=sid, name=name, **{**NAS, **kw})

    def test_legacy_it_sources_and_duplicates(self):
        r = self.act(act="share_lib_add", share="market", name="市场素材", server="10.163.0.55", export="/volume3/Other")
        self.assertFalse(r["ok"])
        self.assertIn("IT", r["message"])
        self.assertFalse(self.add_lib(server="1.2.3.4", export="/x")["ok"])     # 名单里有但不是内网：名单读取时就丢掉
        self.assertFalse(self.add_lib(sid="Bad!")["ok"])
        self.assertFalse(self.add_lib(name="")["ok"])
        self.assertTrue(self.add_lib()["ok"])
        self.assertFalse(self.add_lib()["ok"])                                    # 编号重复
        self.assertFalse(self.add_lib(sid="market2")["ok"])                       # 同一路径不能登记两次
        st = json.loads(self.req("/admin/api/state", headers={"Cookie": self.sid})[2])
        self.assertEqual([x["id"] for x in st["share_libs"]], ["market"])
        self.assertEqual(st["share_exports"], [dict(NAS, note="市场部素材")])
        acts = self.audit()
        self.assertIn(("登记素材库", "素材库 market"), acts)
        self.assertIn(("登记素材库（没成功）", "素材库 market"), acts)
        self.assertFalse(self.act(act="share_lib_del", share="market")["ok"])   # 启用中不能删

    def test_manual_source_needs_admin_host_and_it_confirmation(self):
        source = {"server": "192.168.0.50", "export": "/volume1/Market-Deer-CM"}
        body = {"act": "share_lib_add", "share": "market-deer", "name": "市场部素材", **source}
        self.assertFalse(self.act(**body, it_confirmed=True)["ok"])

        def admin_host_act(email, **values):
            token = self.srv.sessions.create(email, "测试用户", scope="admin")
            csrf = self.srv.sessions.get(token, "admin")["csrf"]
            headers = {"Host": self.srv.admin_host, "Origin": self.srv.admin_origin,
                       "Cookie": f"hub_asid={token}", "X-CSRF": csrf, "Content-Type": "application/json"}
            status, _, raw = self.req("/admin/api/action", json.dumps(dict(body, **values)).encode(), headers)
            return status, json.loads(raw)

        _, out = admin_host_act("wang@bolegames.com", it_confirmed=True)
        self.assertFalse(out["ok"])
        self.assertFalse(admin_host_act("boss@bolegames.com", it_confirmed="true")[1]["ok"])
        self.assertFalse(admin_host_act("boss@bolegames.com", server="192.168.0.51", it_confirmed=True)[1]["ok"])
        self.assertFalse(admin_host_act("boss@bolegames.com", export="/volume2/../Other", it_confirmed=True)[1]["ok"])
        self.assertNotIn("market-deer", self.srv.state.data.get("share_libs", {}))

        fake_ops = mock.MagicMock()
        fake_ops.share_mount.return_value = (True, "可读")
        fake_ops.share_mounted.return_value = True
        with mock.patch.object(self.srv, "dry", False), mock.patch.object(hubd, "ops", return_value=fake_ops):
            _, out = admin_host_act("boss@bolegames.com", it_confirmed=True)
            self.assertTrue(out["ok"], out)
            job = self.srv.mount_q.get_nowait()
            self.srv.share_run_job(job)
            fake_ops.share_mount.assert_called_once_with({"id": "market-deer", **source})
        saved = core.State(Path(self.tmp.name) / "state.json").data["share_libs"]["market-deer"]
        self.assertEqual(saved["it_confirmed_by"], "boss@bolegames.com")
        self.assertTrue(saved["enabled"])
        self.assertTrue(self.act(act="share_lib_disable", share="market-deer")["ok"])
        self.assertTrue(self.act(act="share_lib_enable", share="market-deer")["ok"])

    def test_request_grant_revoke_deny_flow(self):
        self.add_lib()
        s, _, body = self.publish({"app.json": PY(["market", "nolib"]), "app.py": "x"})
        self.assertEqual(s, 200, body)
        out = json.loads(body)
        self.assertIn("等管理员批准", out["message"])
        self.assertEqual(self.states(LAB), {"market": "pending", "nolib": "missing"})
        self.assertEqual(self.app(LAB)["share_applied"], [])
        self.assertIn(("发布", "素材检索（内测）"), self.audit())
        # 没申请的库不能批
        self.assertFalse(self.act(act="share_grant", id=LAB, share="other")["ok"])
        # 批准 → 生效
        r = self.act(act="share_grant", id=LAB, share="market")
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.app(LAB)["share_applied"], ["market"])
        self.assertEqual(self.states(LAB)["market"], "active")
        self.assertIn(("批准用素材库", "素材检索"), self.audit())
        # 上架到正式：同一个身份，批准自动带上
        self.app(LAB)["status"] = "pending"
        self.assertTrue(self.act(act="approve", id=LAB)["ok"])
        self.assertEqual(self.app(LIVE)["share_applied"], ["market"])
        # 撤回 → 内测和正式一起撤
        self.assertTrue(self.act(act="share_revoke", id=LIVE, share="market")["ok"])
        self.assertEqual(self.app(LAB)["share_applied"], [])
        self.assertEqual(self.app(LIVE)["share_applied"], [])
        self.assertEqual(self.states(LIVE)["market"], "pending")
        # 拒绝要写原因
        self.assertFalse(self.act(act="share_deny", id=LIVE, share="market")["ok"])
        self.assertTrue(self.act(act="share_deny", id=LIVE, share="market", reason="这个库有合同素材")["ok"])
        self.assertEqual(self.states(LAB)["market"], "rejected")
        mine = json.loads(self.req("/hub/api/mine", headers={"Cookie": self.dev_login()[0]})[2])
        lab = [a for a in mine["apps"] if a["id"] == LAB][0]
        self.assertIn("合同素材", [x for x in lab["shares"] if x["id"] == "market"][0]["text"])
        # 再批准（拒绝记录被替换）
        self.assertTrue(self.act(act="share_grant", id=LAB, share="market")["ok"])
        self.assertEqual(self.app(LIVE)["share_applied"], ["market"])
        self.assertNotIn("share_denied", {k for k, v in self.srv.state.data.items() if v})

    def test_disabled_lib_blocks_stale_grant_without_changing_either_version(self):
        self.assertTrue(self.add_lib()["ok"])
        package = {"app.json": PY(["market"]), "app.py": "x"}
        self.assertEqual(self.publish(package)[0], 200)
        self.assertTrue(self.act(act="approve", id=LAB)["ok"])
        old = hubd.project_access.revisions(self.srv.state.data, self.app(LAB))
        self.assertTrue(self.act(act="share_lib_disable", share="market")["ok"])
        key = core.share_key(self.app(LAB))
        with mock.patch.object(self.srv, "share_sync") as sync, mock.patch.object(self.srv, "notify", return_value=None) as notify:
            for aid in (LAB, LIVE):
                result = self.act(act="share_grant", id=aid, share="market")
                self.assertFalse(result["ok"])
                self.assertIn("停用", result["message"])
                self.assertEqual(self.states(aid)["market"], "disabled")
            self.assertFalse(self.act(act="share_open", id=LAB, project=key, resources=["market"])["ok"])
            sync.assert_not_called()
            notify.assert_not_called()
        self.assertNotIn(key, self.srv.state.data.get("share_grants", {}))
        self.assertTrue(self.act(act="share_lib_enable", share="market")["ok"])
        stale = self.act(act="share_grant", id=LIVE, share="market", expected_revision=old["shares"])
        self.assertFalse(stale["ok"])
        self.assertIn("刷新", stale["message"])
        self.assertEqual(hubd.project_access.revisions(self.srv.state.data, self.app(LIVE))["directory"], old["directory"])
        self.assertEqual(self.publish(package)[0], 200)
        saved = core.State(self.srv.state.path)
        for aid in (LAB, LIVE):
            self.assertEqual(self.states(aid)["market"], "pending")
            self.assertFalse(core.effective_shares(saved.data, saved.app(aid)))
        self.assertTrue(self.act(act="share_grant", id=LIVE, share="market")["ok"])
        self.assertTrue(self.act(act="share_lib_disable", share="market")["ok"])
        self.assertTrue(self.act(act="share_revoke", id=LAB, share="market")["ok"])
        self.assertTrue(self.act(act="share_lib_enable", share="market")["ok"])
        for aid in (LAB, LIVE):
            self.assertEqual(self.states(aid)["market"], "pending")
            self.assertFalse(self.app(aid)["share_applied"])

    def test_disabled_lib_cannot_override_rejection(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.assertTrue(self.act(act="share_deny", id=LAB, share="market", reason="范围不符")["ok"])
        self.assertTrue(self.act(act="share_lib_disable", share="market")["ok"])
        self.assertFalse(self.act(act="share_grant", id=LAB, share="market")["ok"])
        self.assertTrue(self.act(act="share_lib_enable", share="market")["ok"])
        saved = core.State(self.srv.state.path)
        self.assertEqual(core.share_denied(saved.data, saved.app(LAB))["market"]["reason"], "范围不符")
        self.assertEqual(self.states(LAB)["market"], "rejected")

    def test_lib_disable_enable_and_delete(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.act(act="share_grant", id=LAB, share="market")
        self.assertTrue(self.act(act="share_lib_disable", share="market")["ok"])
        self.assertEqual(self.app(LAB)["share_applied"], [])
        self.assertEqual(self.states(LAB)["market"], "disabled")
        self.assertTrue(self.act(act="share_lib_enable", share="market")["ok"])
        self.assertEqual(self.app(LAB)["share_applied"], ["market"])
        self.act(act="share_lib_disable", share="market")
        r = self.act(act="share_lib_del", share="market")
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.srv.state.data.get("share_grants"), {})
        self.assertEqual(self.states(LAB)["market"], "missing")

    def test_narrow_relist_rename_delete_and_new_identity(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.act(act="share_grant", id=LAB, share="market")
        # 新版本不再申请 → 服务配置里也去掉
        self.publish({"app.json": PY([]), "app.py": "x"})
        self.assertEqual(self.app(LAB)["share_applied"], [])
        self.assertEqual(core.share_status(self.srv.state.data, self.app(LAB)), [])
        # 再申请：批准还在（按身份记），不用重新批
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.assertEqual(self.app(LAB)["share_applied"], ["market"])
        # 上架、改名、下架、重上：批准都还在
        self.app(LAB)["status"] = "pending"
        self.act(act="approve", id=LAB)
        self.assertTrue(self.act(act="set_metadata", id=LIVE, name="新名字", group="团队工具")["ok"])
        self.assertEqual(self.app(LIVE)["share_applied"], ["market"])
        self.act(act="unlist", id=LIVE)
        self.act(act="share_revoke", id=LIVE, share="market")
        self.act(act="relist", id=LIVE)
        self.assertEqual(self.app(LIVE)["share_applied"], [])                  # 下架期间撤回的，重上后不带
        self.act(act="share_grant", id=LIVE, share="market")
        # 换网址 = 新身份，要重新申请
        self.publish({"app.json": PY(["market"], slug="art-new"), "app.py": "x"})
        self.assertEqual(self.states("lab-xiaowang-art-new")["market"], "pending")
        # 删除：同身份一个实例都不剩才清掉批准
        self.act(act="unlist", id=LIVE)
        self.assertTrue(self.act(act="delete", id=LIVE)["ok"])
        self.assertNotIn("wang@bolegames.com|art", self.srv.state.data.get("share_grants") or {})

    def test_static_and_download_cannot_request(self):
        self.add_lib()
        s, _, body = self.publish({"app.json": json.dumps({"name": "x", "desc": "y", "type": "static", "slug": "st",
                                                           "shares": ["market"]}), "index.html": "x"})
        self.assertEqual(s, 400)
        self.assertIn("python 或 node", json.loads(body)["message"])

    def test_publish_deploys_with_effective_and_stops_old_on_type_change(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.act(act="share_grant", id=LAB, share="market")
        fake = mock.MagicMock()
        self.srv.dry = False
        with mock.patch.object(hubd, "ops", return_value=fake):
            s, _, body = self.publish({"app.json": PY(["market"]), "app.py": "y"})
            self.assertEqual(s, 200, body)
            self.assertEqual(fake.deploy.call_args.kwargs["shares"], ["market"])
            # 换成 download：原来的程序要停掉、删服务
            s, _, body = self.publish({"app.json": json.dumps({"name": "x", "desc": "y", "type": "download", "slug": "art"}),
                                       "tool.zip": "z"})
            self.assertEqual(s, 200, body)
            stopped = fake.stop.call_args
            self.assertEqual(stopped.args[0]["type"], "python")
            self.assertTrue(stopped.kwargs["remove_files"])
            # 发布失败：记录退回旧版，并排队按现在的批准再核一遍
            fake.deploy.side_effect = core.Refuse("起不来")
            rev = self.app(LAB).get("share_rev")
            s, _, body = self.publish({"app.json": PY(["market"]), "app.py": "z"})
            self.assertEqual(s, 400)
            self.assertEqual(self.app(LAB)["type"], "download")
        self.srv.dry = True

    def test_worker_records_result_and_audit(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.srv.dry = False
        fake = mock.MagicMock()
        fake.apply_shares.return_value = (False, "加上素材库后应用起不来", [])
        with mock.patch.object(hubd, "ops", return_value=fake):
            self.act(act="share_grant", id=LAB, share="market")
            self.assertTrue(self.app(LAB)["share_busy"])
            self.assertEqual(self.states(LAB)["market"], "applying")
            aid = self.srv.share_q.get_nowait()
            self.srv.share_apply_one(aid)
            a = self.app(LAB)
            self.assertFalse(a["share_busy"])
            self.assertEqual(a["share_applied"], [])
            self.assertEqual(self.states(LAB)["market"], "failed")
            self.assertIn(("素材库生效失败", "素材检索（内测）"), self.audit())
            # 中途有了更新的改动：旧任务的结果不记
            fake.apply_shares.side_effect = lambda app, shares, still: (still() or None) and (True, "ok", shares)
            self.srv.share_sync([LAB])
            self.srv.share_apply_one(LAB)                 # 自己拍的快照，still 为真 → 记上
            self.assertEqual(self.app(LAB)["share_applied"], ["market"])
        self.srv.dry = True

    def test_idle_app_shows_approved_not_active(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.srv.dry = False
        fake = mock.MagicMock(IDLE_MSG=ops.IDLE_MSG)
        fake.apply_shares.return_value = (True, ops.IDLE_MSG, ["market"])
        with mock.patch.object(hubd, "ops", return_value=fake):
            self.act(act="share_grant", id=LAB, share="market")
            self.srv.share_run_job(self.srv.share_q.get_nowait())
        self.srv.dry = True
        self.assertEqual(self.states(LAB)["market"], "approved")
        self.assertEqual(self.app(LAB)["share_msg"], "")

    def test_worker_error_shows_failed_not_applying(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.srv.dry = False
        fake = mock.MagicMock()
        fake.apply_shares.side_effect = RuntimeError("boom")
        with mock.patch.object(hubd, "ops", return_value=fake):
            self.act(act="share_grant", id=LAB, share="market")
            self.srv.share_run_job(self.srv.share_q.get_nowait())
        self.srv.dry = True
        self.assertFalse(self.app(LAB)["share_busy"])
        self.assertEqual(self.states(LAB)["market"], "failed")
        self.assertIn("RuntimeError", self.app(LAB)["share_msg"])

    def test_idle_status_tracks_external_stop_and_start(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.act(act="share_grant", id=LAB, share="market")
        with mock.patch.object(hubd, "ops") as factory:
            factory.return_value.running_shares.side_effect = [None, ["market"]]
            self.srv.share_check_apps()
            self.assertEqual(self.states(LAB)["market"], "approved")
            self.srv.share_check_apps()
            self.assertEqual(self.states(LAB)["market"], "active")

    def test_revoke_failure_is_visible(self):
        """撤回没撤掉（应用里还看得到库）：要显示失败，不能显示成待批准。"""
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.act(act="share_grant", id=LAB, share="market")
        self.srv.dry = False
        fake = mock.MagicMock()
        fake.apply_shares.return_value = (False, "停不下来", ["market"])
        with mock.patch.object(hubd, "ops", return_value=fake):
            self.act(act="share_revoke", id=LAB, share="market")
            self.srv.share_run_job(self.srv.share_q.get_nowait())
        self.srv.dry = True
        self.assertEqual(self.app(LAB)["share_applied"], ["market"])
        self.assertIn("market", self.app(LAB)["share_error"])
        self.assertEqual(self.states(LAB)["market"], "failed")

    def test_reconcile_after_restart_requeues(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.act(act="share_grant", id=LAB, share="market")
        # 模拟：撤回后还没生效中枢就重启了（队列丢了，share_applied 还是旧的）
        self.srv.state.data["share_grants"] = {}
        self.app(LAB)["share_busy"] = True
        self.srv.state.data["share_libs"]["market"]["mounting"] = "x"
        self.srv.dry = False
        self.srv.share_reconcile()
        self.srv.dry = True
        jobs = []
        while not self.srv.share_q.empty():
            jobs.append(self.srv.share_q.get_nowait())
        self.assertIn(LAB, jobs)
        self.assertIn("__gc__", list(self.srv.mount_q.queue))
        self.assertTrue(self.app(LAB)["share_busy"])
        lib = self.srv.state.data["share_libs"]["market"]
        self.assertFalse(lib["enabled"])
        self.assertIsNone(lib["mounting"])

    def test_mount_runs_in_background(self):
        self.srv.dry = False
        fake = mock.MagicMock()
        fake.share_mount.return_value = (True, "可读")
        fake.share_mounted.return_value = True
        fake.usage.return_value, fake.guard_status.return_value = {}, None
        with mock.patch.object(hubd, "ops", return_value=fake):
            r = self.add_lib()
            self.assertTrue(r["ok"], r)
            self.assertIn("正在挂载", r["message"])
            lib = self.srv.state.data["share_libs"]["market"]
            self.assertFalse(lib["enabled"])
            fake.share_mount.assert_not_called()           # 管理员操作里不等 NAS
            st = json.loads(self.req("/admin/api/state", headers={"Cookie": self.sid})[2])
            self.assertTrue(st["share_libs"][0]["mounting"])
            self.srv.share_run_job(self.srv.mount_q.get_nowait())
            self.assertTrue(lib["enabled"])
            self.assertIsNone(lib["mounting"])
            # 停用后挂载结果作废；还挂着就不能删，先排卸载
            self.act(act="share_lib_disable", share="market")
            r = self.act(act="share_lib_del", share="market")
            self.assertFalse(r["ok"])
            self.assertIn("__gc__", list(self.srv.mount_q.queue))
            # 挂载失败：不启用
            fake.share_mount.return_value = (False, "挂不上")
            self.act(act="share_lib_enable", share="market")
            job = [j for j in list(self.srv.mount_q.queue) if isinstance(j, tuple)][-1]
            self.srv.share_run_job(job)
            self.assertFalse(lib["enabled"])
            self.assertIn("挂不上", lib["mount"]["msg"])
        self.srv.dry = True

    def test_orphan_grant_listed_and_revocable(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.act(act="share_grant", id=LAB, share="market")
        self.publish({"app.json": PY([]), "app.py": "x"})             # 新版本不再申请，批准还在
        st = json.loads(self.req("/admin/api/state", headers={"Cookie": self.sid})[2])
        self.assertEqual([(o["id"], o["share"]) for o in st["share_orphans"]], [(LAB, "market")])
        self.assertTrue(self.act(act="share_revoke", id=LAB, share="market")["ok"])
        st = json.loads(self.req("/admin/api/state", headers={"Cookie": self.sid})[2])
        self.assertEqual(st["share_orphans"], [])

    def test_env_cannot_override_hub_vars(self):
        out = hubd.clean_env("HUB_SHARE_MARKET=/etc\nHUB_TEST_USER=a@b.com\nexport HUB_SHARE_X=1\nAPI=1\n")
        self.assertEqual(out, "API=1\n")
        kept = hubd.drop_hub_vars("MKT_RELAY_KEY=k\nHUB_SHARE_MARKET=/etc\nHUB_TEST_USER=x\nA=1\n")
        self.assertEqual(kept, "MKT_RELAY_KEY=k\nA=1\n")
        self.assertIsNone(hubd.drop_hub_vars(None))
        self.assertNotEqual(core.new_rev(), core.new_rev())

    def test_old_failure_does_not_finish_new_revoke(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.srv.dry = False
        started, finish = threading.Event(), threading.Event()
        fake = mock.MagicMock()

        def slow_apply(app, shares, still):
            started.set()
            if not finish.wait(5):
                raise TimeoutError()
            raise RuntimeError("private diagnostic")

        with mock.patch.object(hubd, "ops", return_value=fake):
            fake.apply_shares.side_effect = slow_apply
            self.act(act="share_grant", id=LAB, share="market")
            job = threading.Thread(target=self.srv.share_run_job, args=(self.srv.share_q.get_nowait(),))
            job.start()
            try:
                self.assertTrue(started.wait(3))
                self.act(act="share_revoke", id=LAB, share="market")
                self.srv.share_sync([LAB])
                self.assertEqual(list(self.srv.share_q.queue), [LAB])
            finally:
                finish.set()
                job.join(5)
            self.assertFalse(job.is_alive())
            self.assertTrue(self.app(LAB)["share_busy"])
            self.assertFalse(self.app(LAB)["share_msg"])
            self.assertIn("market", self.app(LAB)["share_uncertain"])
            fake.apply_shares.side_effect = None
            fake.apply_shares.return_value = True, "已生效", []
            self.srv.share_run_job(self.srv.share_q.get_nowait())
        self.assertFalse(self.app(LAB)["share_busy"])
        self.assertEqual(self.app(LAB)["share_applied"], [])
        self.assertNotIn("share_uncertain", self.app(LAB))

    def test_restart_recovers_rejected_app_from_disk(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.act(act="share_grant", id=LAB, share="market")
        self.app(LAB).update(status="rejected")
        self.srv.dry = False
        self.act(act="share_revoke", id=LAB, share="market")
        resumed = hubd.Server(("127.0.0.1", 0), self.srv.state_dir, th.FakeBole(), dry=True)
        try:
            resumed.dry = False
            resumed.share_reconcile()
            with mock.patch.object(hubd, "ops") as factory:
                factory.return_value.apply_shares.return_value = True, ops.IDLE_MSG, []
                resumed.share_run_job(resumed.share_q.get_nowait())
                self.assertEqual(factory.return_value.apply_shares.call_args.args[1], [])
        finally:
            resumed.activity.db.close()
            resumed.server_close()
        saved = core.State(resumed.state.path).app(LAB)
        self.assertFalse(saved["share_busy"])
        self.assertEqual(saved["share_applied"], [])

    def test_cancelled_mount_cannot_enable_or_delete_reused_id(self):
        self.srv.dry = False
        with mock.patch.object(hubd, "ops") as factory:
            fake = factory.return_value
            self.add_lib()
            _, sid, old = self.srv.mount_q.get_nowait()
            self.act(act="share_lib_disable", share=sid)
            self.srv.share_mount_done(sid, old, True, "可读")
            self.assertFalse(self.act(act="share_lib_del", share=sid)["ok"])
            fake.share_unmount.return_value = False, "仍有挂载"
            self.srv.share_gc()
            self.assertFalse(self.act(act="share_lib_del", share=sid)["ok"])
            fake.share_unmount.return_value = True, "已卸载"
            fake.share_mounted.return_value = False
            self.srv.share_gc()
            self.assertTrue(self.act(act="share_lib_del", share=sid)["ok"])
            self.add_lib()
            current = self.srv.state.data["share_libs"][sid]["mounting"]
            self.srv.share_mount_done(sid, old, True, "过期")
            self.assertEqual(self.srv.state.data["share_libs"][sid]["mounting"], current)

    def test_queued_mount_does_not_block_app_queue_and_old_probe_is_ignored(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.srv.dry = False
        fake = mock.MagicMock()
        def stale_probe(sid, snap):
            self.act(act="share_lib_disable", share=sid)
            self.act(act="share_lib_enable", share=sid)
            self.srv.share_run_job(next(j for j in self.srv.mount_q.queue if isinstance(j, tuple)))
            return False, "上次挂载的结果"
        with mock.patch.object(hubd, "ops", return_value=fake):
            fake.share_mount.return_value = True, "新挂载可读"
            fake.share_probe.side_effect = stale_probe
            self.srv.share_check_mounts()
            self.assertEqual(list(self.srv.share_q.queue), [LAB])
        self.assertEqual(self.srv.state.data["share_libs"]["market"]["mount"]["msg"], "新挂载可读")

    def test_old_grant_can_be_revoked_after_type_change(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.act(act="share_grant", id=LAB, share="market")
        self.publish({"app.json": json.dumps({"name": "x", "desc": "y", "type": "static", "slug": "art"}),
                      "index.html": "x"})
        state = json.loads(self.req("/admin/api/state", headers={"Cookie": self.sid})[2])
        self.assertEqual([(x["id"], x["share"]) for x in state["share_orphans"]], [(LAB, "market")])
        self.assertTrue(self.act(act="share_revoke", id=LAB, share="market")["ok"])
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.assertEqual(self.states(LAB)["market"], "pending")

    def test_gc_skips_only_library_with_uncertain_access(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.app(LAB)["share_uncertain"] = ["market"]
        libs = self.srv.state.data["share_libs"]
        libs["market"].update(enabled=False, cleanup=True)
        libs["other"] = {"enabled": False, "cleanup": True}
        with mock.patch.object(hubd, "ops") as factory:
            factory.return_value.share_unmount.return_value = True, "已卸载"
            self.srv.share_gc()
            factory.return_value.share_unmount.assert_called_once_with("other")
        self.assertTrue(libs["market"]["cleanup"])
        self.assertFalse(libs["other"]["cleanup"])

    def test_admin_state_survives_delete_while_collecting_usage(self):
        self.publish({"app.json": PY([]), "app.py": "x"})
        def usage():
            with hubd.LOCK:
                self.srv.state.data["apps"].pop(LAB)
            return {}
        self.srv.dry = False
        with mock.patch.object(hubd, "ops") as factory:
            factory.return_value.usage.side_effect = usage
            factory.return_value.guard_status.return_value = None
            status, _, body = self.req("/admin/api/state", headers={"Cookie": self.sid})
        self.assertEqual(status, 200)
        self.assertIn(LAB, [a["id"] for a in json.loads(body)["apps"]])
        self.assertIsNone(self.app(LAB))

    def test_failed_stop_preserves_listing_and_partial_delete_preserves_twin(self):
        self.add_lib()
        self.publish({"app.json": PY(["market"]), "app.py": "x"})
        self.act(act="share_grant", id=LAB, share="market")
        self.act(act="approve", id=LAB)
        self.srv.dry = False
        with mock.patch.object(hubd, "ops") as factory:
            fake = factory.return_value
            fake.stop.side_effect = core.Refuse("停止失败")
            self.assertFalse(self.act(act="unlist", id=LIVE)["ok"])
            self.assertEqual(self.app(LIVE)["status"], "listed")
            fake.stop.side_effect = None
            self.assertTrue(self.act(act="unlist", id=LIVE)["ok"])
            fake.start_with_shares.side_effect = core.Refuse("启动失败")
            self.assertFalse(self.act(act="relist", id=LIVE)["ok"])
            self.assertEqual(self.app(LIVE)["status"], "unlisted")
            fake.remove_app.side_effect = [None, core.Refuse("停止失败")]
            self.assertFalse(self.act(act="delete", id=LIVE)["ok"])
            saved = core.State(self.srv.state.path)
            self.assertIsNone(saved.app(LIVE))
            self.assertTrue(saved.app(LAB))
            self.assertIn("market", core.share_grants(saved.data, saved.app(LAB)))


class ApplySharesTests(unittest.TestCase):
    """ops.apply_shares：改服务配置、重启、核实；失败先退掉新加的库，还不行就停掉。"""
    APP = {"id": "art", "port": 9101, "type": "python", "stage": "live", "owner_slug": "xw", "slug": "art"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [mock.patch.object(ops, "UNIT_DIR", Path(self.tmp.name)),
                  mock.patch.object(ops, "SECRETS", Path(self.tmp.name)),
                  mock.patch.object(ops, "run", side_effect=self.fake_run),
                  mock.patch.object(ops, "logs", return_value="log"),
                  mock.patch.object(ops, "_svc", side_effect=lambda aid, prop: str(self.pid))]
        for x in self.p:
            x.start()
        self.calls, self.pid, self.active, self.stuck = [], 100, True, False
        self.unit = Path(self.tmp.name) / "mkt-app-art.service"

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def fake_run(self, *cmd, **kw):
        self.calls.append(cmd[1:3])
        if cmd[1] == "start":
            self.pid += 1
            self.active = True
        if cmd[1] in ("stop", "disable", "kill") and not self.stuck:
            self.active = False
        if cmd[1] == "show":
            state = "active" if self.active else "inactive"
            return mock.Mock(returncode=0, stdout=f"ActiveState={state}\nLoadState=loaded\nControlGroup=\n", stderr="")
        return mock.Mock(returncode=0, stdout="", stderr="")

    def test_stop_verifies_and_kills(self):
        self.stop_calls = []
        ops.stop(self.APP)
        self.assertIn(("disable", "--now"), self.calls)
        self.assertNotIn(("kill", "-s"), self.calls)
        self.active, self.stuck, self.calls = True, True, []
        with self.assertRaises(core.Refuse):          # 怎么都停不下来：不能当成已停
            ops.stop(self.APP)
        self.assertIn(("kill", "-s"), self.calls)

    def test_cannot_stop_reports_old_shares(self):
        self.write(["a1", "b1"])
        self.stuck = True
        with mock.patch.object(ops, "health", return_value=True), mock.patch.object(ops.time, "sleep"), \
                mock.patch.object(ops, "_proc_shares", return_value=["a1", "b1"]):
            ok, msg, applied = ops.apply_shares(self.APP, ["a1"])
        self.assertFalse(ok)
        self.assertIn("停不下来", msg)
        self.assertEqual(applied, ["a1", "b1"])       # 旧进程还看得到 b1，如实报，不假装撤掉了
        self.assertNotIn("log", msg)                  # 不把应用日志原文带进错误信息

    def write(self, shares):
        self.unit.write_text(core.systemd_unit(self.APP, ops.APPS_ROOT.as_posix(), shares=shares), encoding="utf-8")

    def test_revoke_ok(self):
        self.write(["a1", "b1"])
        seen = {}
        with mock.patch.object(ops, "health", return_value=True), \
                mock.patch.object(ops, "_proc_shares", side_effect=lambda pid: seen.get(pid, ["a1", "b1"]) if pid == "100" else ["a1"]):
            ok, msg, applied = ops.apply_shares(self.APP, ["a1"])
        self.assertTrue(ok, msg)
        self.assertEqual(applied, ["a1"])
        self.assertEqual(ops.unit_shares(self.unit.read_text(encoding="utf-8")), ["a1"])
        self.assertLess(self.calls.index(("stop", "mkt-app-art")), self.calls.index(("start", "mkt-app-art")))

    def test_add_fails_then_back_to_old(self):
        self.write(["a1"])
        tries = iter([False, True])
        with mock.patch.object(ops, "health", side_effect=lambda *a, **k: next(tries)), \
                mock.patch.object(ops, "_proc_shares", return_value=["a1"]):
            ok, msg, applied = ops.apply_shares(self.APP, ["a1", "b1"])
        self.assertFalse(ok)
        self.assertEqual(applied, ["a1"])
        self.assertEqual(ops.unit_shares(self.unit.read_text(encoding="utf-8")), ["a1"])
        self.assertTrue(self.active)

    def test_still_failing_stops_app(self):
        self.write(["a1", "b1"])
        with mock.patch.object(ops, "health", return_value=True), \
                mock.patch.object(ops, "_proc_shares", return_value=["a1", "b1"]):   # 进程里还看得到已撤回的库
            ok, msg, applied = ops.apply_shares(self.APP, ["a1"])
        self.assertFalse(ok)
        self.assertIn("已停下", msg)
        self.assertIn(("stop", "mkt-app-art"), self.calls)
        self.assertFalse(self.active)
        self.assertEqual(applied, [])

    def test_stale_job_does_nothing(self):
        self.write(["a1"])
        before = self.unit.read_text(encoding="utf-8")
        self.assertIsNone(ops.apply_shares(self.APP, [], still=lambda: False))
        self.assertEqual(self.unit.read_text(encoding="utf-8"), before)

    def test_not_running_only_rewrites(self):
        self.write(["a1"])
        self.active = False
        ok, msg, applied = ops.apply_shares(self.APP, [])
        self.assertTrue(ok)
        self.assertEqual(applied, [])
        self.assertNotIn(("start", "mkt-app-art"), self.calls)
        self.assertEqual(msg, ops.IDLE_MSG)

    def test_unknown_state_or_remaining_children_cannot_confirm_stop(self):
        self.write(["a1"])
        with mock.patch.object(ops, "run", return_value=mock.Mock(stdout="", returncode=1)):
            with self.assertRaises(core.Refuse):
                ops.stop(self.APP, remove_files=True)
        self.assertTrue(self.unit.exists())
        props = "LoadState=loaded\nActiveState=failed\nControlGroup=/system.slice/test.service"
        with mock.patch.object(ops, "run", return_value=mock.Mock(stdout=props, returncode=0)), \
                mock.patch.object(Path, "read_text", return_value="populated 1\nfrozen 0"):
            with self.assertRaises(core.Refuse):
                ops.stop(self.APP, remove_files=True)
        self.assertTrue(self.unit.exists())

    def test_remove_retries_reload_after_unit_file_was_deleted(self):
        self.write(["a1"])
        def fail_reload(*cmd, **kwargs):
            if cmd[1] == "daemon-reload" and kwargs.get("check", True):
                raise RuntimeError("reload failed")
            return self.fake_run(*cmd, **kwargs)
        with mock.patch.object(ops, "run", side_effect=fail_reload):
            with self.assertRaises(RuntimeError):
                ops.stop(self.APP, remove_files=True)
        self.assertFalse(self.unit.exists())
        self.assertFalse(self.active)
        ops.stop(self.APP, remove_files=True)
        self.assertIn(("daemon-reload",), self.calls)

    def test_resume_after_stop_during_permission_restart(self):
        self.write(["a1"])
        self.active = False
        marker = ops._restart_marker("art")
        marker.touch()
        with mock.patch.object(ops, "health", return_value=True), mock.patch.object(ops, "_proc_shares", return_value=[]):
            ok, msg, applied = ops.apply_shares(self.APP, [])
        self.assertTrue(ok, msg)
        self.assertTrue(self.active)
        self.assertEqual(applied, [])
        self.assertFalse(marker.exists())

    def test_revoke_received_during_stop_never_starts_old_grant(self):
        self.write([])
        current = threading.Event()
        current.set()
        def run_and_revoke(*cmd, **kwargs):
            if cmd[1] == "stop":
                current.clear()
            return self.fake_run(*cmd, **kwargs)
        with mock.patch.object(ops, "run", side_effect=run_and_revoke):
            self.assertIsNone(ops.apply_shares(self.APP, ["a1"], still=current.is_set))
        self.assertEqual(ops.unit_shares(self.unit.read_text(encoding="utf-8")), [])
        self.assertNotIn(("start", "mkt-app-art"), self.calls)
        self.assertTrue(ops._restart_marker("art").exists())

    def test_rejected_app_reconcile_removes_access_without_starting(self):
        self.write(["a1"])
        ops._restart_marker("art").touch()
        ok, msg, applied = ops.apply_shares(dict(self.APP, status="rejected"), [])
        self.assertEqual((ok, msg, applied), (True, ops.IDLE_MSG, []))
        self.assertFalse(self.active)
        self.assertFalse(ops._restart_marker("art").exists())
        self.assertNotIn(("start", "mkt-app-art"), self.calls)

    def test_legacy_reserved_env_is_filtered_without_replacing_other_values(self):
        # 全部是内存中的虚构数据；仅用临时目录模拟回写。
        self.write([])
        source = "A=value\nexport HUB_TEST_USER=demo\nHUB_SHARE_X=/example\n"
        with mock.patch.object(Path, "exists", autospec=True, side_effect=lambda p: p.name == "art.env" or p.is_file()), \
                mock.patch.object(Path, "read_text", return_value=source), mock.patch.object(ops.os, "replace") as replace:
            self.assertTrue(ops.clean_saved_env("art"))
        self.assertEqual(replace.call_args.args[1].parent, Path(self.tmp.name))
        self.assertEqual(core.drop_hub_vars(source), "A=value\n")

    def test_mount_timeout_cleans_unit_and_reports_cleanup_failure(self):
        root = Path(self.tmp.name)
        name = "market.mount"  # Linux 服务名里的反斜线在 Windows 会成为目录分隔符
        def command(*cmd, **kwargs):
            if cmd[1] == "enable":
                raise subprocess.TimeoutExpired("systemctl", 60)
            return mock.Mock(returncode=0)
        with mock.patch.object(core, "share_mount_name", return_value=name), \
                mock.patch.object(ops, "SHARE_ROOT", root), mock.patch.object(ops.os, "chown", create=True), \
                mock.patch.object(ops.os, "chmod"), mock.patch.object(ops, "run", side_effect=command), \
                mock.patch.object(ops, "share_mounted", return_value=False):
            ok, msg = ops.share_mount({"id": "market", **NAS})
            self.assertFalse(ok)
            self.assertIn("TimeoutExpired", msg)
            self.assertFalse((root / name).exists())
            with mock.patch.object(ops, "share_unmount", return_value=(False, "仍有挂载")):
                ok, msg = ops.share_mount({"id": "market", **NAS})
            self.assertFalse(ok)
            self.assertIn("仍有挂载", msg)

    def test_probe_rejects_wrong_export_and_writable_mount(self):
        for output in ("nfs 10.10.0.1:/other ro", f"nfs {NAS['server']}:{NAS['export']} rw"):
            with self.subTest(output=output), mock.patch.object(ops, "share_mounted", return_value=True), \
                    mock.patch.object(ops, "run", return_value=mock.Mock(returncode=0, stdout=output)):
                self.assertFalse(ops.share_probe("market", NAS)[0])


class TemplateAndPageTests(unittest.TestCase):
    """S4：模板给开发者的 share_dir / allowed，以及管理页、我的发布页的 Share 部分。"""

    def setUp(self):
        sys.path.insert(0, str(ROOT / "template"))
        import hub_user
        self.hu = hub_user

    def test_share_dir_matches_hub_env_name(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {core.share_env("mkt-2"): d}):
                self.assertEqual(self.hu.share_dir("mkt-2"), d)
            self.assertIsNone(self.hu.share_dir("mkt-2"))   # 没批准：没有环境变量

    def test_allowed(self):
        u = {"email": "a@bolegames.com"}
        self.assertTrue(self.hu.allowed(u, {"A@bolegames.com "}))
        self.assertFalse(self.hu.allowed(u, {"b@bolegames.com"}))
        self.assertFalse(self.hu.allowed(None, {"a@bolegames.com"}))

    @unittest.skipUnless(shutil.which("node"), "需要 Node 才能执行模板")
    def test_node_template_checks_both_users_and_missing_share(self):
        script = """
const { allowed, currentUser, shareDir } = require('./template/hub_user.js');
const assert = require('assert').strict;
for (const [email, expected] of [['a@example.org', true], ['b@example.org', false]]) {
  assert.equal(allowed(currentUser({'x-hub-user': email}), ['a@example.org']), expected);
}
assert.equal(shareDir('test-library'), null);
process.env.HUB_SHARE_TEST_LIBRARY = process.cwd();
assert.equal(shareDir('test-library'), process.cwd());
"""
        env = os.environ.copy()
        env.pop("HUB_SHARE_TEST_LIBRARY", None)
        subprocess.run(["node", "-e", script], cwd=ROOT, env=env, check=True, timeout=15)

    def test_pages_and_docs(self):
        admin = (ROOT / "hub" / "admin.html").read_text(encoding="utf-8")
        self.assertIn("share-add", admin)
        admin_script = (ROOT / "hub" / "ui" / "admin-page.js").read_text(encoding="utf-8")
        for s in ("renderShares", "share_grant", "share_revoke", "share_lib_enable"):
            self.assertIn(s, admin_script)
        self.assertIn(".shares", (ROOT / "hub" / "ui" / "me-page.js").read_text(encoding="utf-8"))
        js = (ROOT / "template" / "hub_user.js").read_text(encoding="utf-8")
        self.assertIn("shareDir", js)
        self.assertIn("'HUB_SHARE_'", js)
        doc = (ROOT / "template" / "AGENTS.md").read_text(encoding="utf-8")
        for s in ('"shares"', "share_dir", "X-Hub-User", "只读"):
            self.assertIn(s, doc)


if __name__ == "__main__":
    unittest.main()
