import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hub"))
import core
import dingtalk
import dirlists
import hubd
import ops
import test_hub as th
import test_share as ts

BJ = "bj-overseas"
DEPT = 43508191
APP = dict(id="unit-demo", owner_slug="dev", slug="unit-demo", port=9101, type="python", stage="live")


def fake_directory():
    ding = dingtalk.DingTalk("fake", "fake", "fake", "")
    tree = {1: [(DEPT, "北京"), (99, "外部")], DEPT: [(2, "甲组"), (3, "乙组")]}
    person = dict(userid="hidden", org_email=" X@example.org ", name="张三", title="  " + "岗" * 65 + "  ",
                  active=True, dept_id_list=[2, 3, 99], avatar="hidden", mobile="hidden", job_number="hidden")

    def fetch(path, body):
        dept = body["dept_id"]
        if path.endswith("listsub"):
            return [dict(dept_id=i, name=n) for i, n in tree.get(dept, [])]
        rows = [dict(person)] if dept in (2, 3, 99) else []
        if dept == 2:
            rows += [dict(person, org_email="quit@example.org", active=False)]
        return {"list": rows, "has_more": False}
    ding._oapi = fetch
    ding.directory()
    return ding


class DirectoryTests(unittest.TestCase):
    def test_whitelist_hierarchy_title_and_duplicates(self):
        ding = fake_directory()
        self.assertEqual(ding.directory()["x@example.org"]["title"], "岗" * 60)
        self.assertEqual(dirlists.expand(ding, ding.snapshot, [DEPT]), [
            dict(name="张三", email="x@example.org", dept="北京 / 乙组;北京 / 甲组", title="岗" * 60)])

    def test_refuses_incomplete_directory_and_keeps_snapshot(self):
        ding = fake_directory()
        previous = ding.snapshot
        original = ding._oapi
        for missing in ("user/list", "listsub"):
            ding._oapi = lambda path, body: None if path.endswith(missing) else original(path, body)
            with self.assertRaises(ValueError):
                ding._load_directory()
            self.assertIs(ding.snapshot, previous)
            self.assertTrue(ding.directory_error)

    def test_manifest_and_legacy_units(self):
        for bad in ("abc", ["a"], ["foo/bar"], [".."], ["UPPER"], ["x" * 33], [1]):
            with self.assertRaises(core.Refuse):
                core.manifest_directory(bad, "node")
        with self.assertRaisesRegex(core.Refuse, "python 或 node"):
            core.read_manifest(ts.PY([], type="static", directory=[BJ]))
        self.assertEqual(core.manifest_directory(["2a", "2a"], "node"), ["2a"])
        # 从改动前的 9ee2cae 生成，覆盖有 Share 和无 Share 两种完整的 UTF-8 配置。
        expected = ["35af63dad4188581f57290dbece3c4956117d2b4d7f3bdf2a6e79fca32017341",
                    "ba914133920ed33914dcd9285a9e5d1c170861b8c41910edfba047f16a5914ce"]
        for shares, digest in zip([[], ["market"]], expected):
            legacy = core.systemd_unit(dict(APP, directory=[BJ]), shares=shares)
            self.assertEqual(hashlib.sha256(legacy.encode()).hexdigest(), digest)
            bind = "BindReadOnlyPaths=/var/lib/mkt-hub/directory/unit-demo:/hub-directory\n"
            bound = core.systemd_unit(APP, shares=shares, directory=True)
            self.assertEqual(bound.count(bind), 1)
            self.assertEqual(bound.replace(bind, ""), legacy)

    def test_defaults_not_resurrected_after_deletion(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text('{"apps":{}}')
            st = core.State(path)
            self.assertEqual(set(st.data["dirlists"]), {BJ, "cd-overseas"})
            st.data["dirlists"].clear()
            st.save()
            self.assertEqual(core.State(path).data["dirlists"], {})


class DirectoryServerTests(unittest.TestCase):
    setUp_base = th.ServerTests.setUp
    tearDown = th.ServerTests.tearDown
    req = th.ServerTests.req
    publish = th.ServerTests.publish
    login_admin = th.ServerTests.login_admin
    _all_cookies = staticmethod(th.ServerTests._all_cookies)
    act = ts.ShareServerTests.act
    audit = ts.ShareServerTests.audit

    def setUp(self):
        self.setUp_base()
        self.sid, self.csrf = self.login_admin()
        self.srv.ding = fake_directory()
        with hubd.LOCK:
            self.srv.directory_refresh()

    def test_actions_status_twins_and_audit(self):
        for bad in ([], [0], [True], ["2"], [-1]):
            self.assertFalse(self.act(act="dirlist_add", list="other", name="新", depts=bad)["ok"])
        self.assertTrue(self.act(act="dirlist_add", list="other", name="新", depts=[2])["ok"])
        self.assertTrue(self.act(act="dirlist_edit", list="other", name="改", depts=[3])["ok"])
        response = self.publish({"app.json": ts.PY([], directory=[BJ, "other"]), "app.py": "x"})
        self.assertEqual(response[0], 200)
        self.assertIn("等管理员批准", json.loads(response[2])["message"])
        self.assertEqual(json.loads(response[2])["directory"][0]["state"], "pending")
        old = hubd.project_access.revisions(self.srv.state.data, self.srv.state.app(ts.LAB))
        self.assertTrue(self.act(act="dirlist_edit", list="other", name="改", depts=[2])["ok"])
        stale = self.act(act="directory_grant", id=ts.LAB, list="other", expected_revision=old["directory"])
        self.assertFalse(stale["ok"])
        self.assertIn("刷新", stale["message"])
        self.assertEqual(hubd.project_access.revisions(self.srv.state.data, self.srv.state.app(ts.LAB))["shares"],
                         old["shares"])
        args = dict(id=ts.LAB, list=BJ)
        self.assertFalse(self.act(act="directory_deny", **args)["ok"])
        self.assertTrue(self.act(act="directory_deny", reason="范围太大", **args)["ok"])
        self.assertTrue(self.act(act="directory_grant", **args)["ok"])
        self.assertTrue(self.act(act="approve", id=ts.LAB)["ok"])
        app = self.srv.state.app(ts.LIVE)
        def status():
            return core.directory_status(self.srv.state.data, app)[0]
        self.assertEqual(status()["state"], "active")
        self.assertTrue(self.act(act="directory_revoke", **args)["ok"])
        self.assertEqual(status()["state"], "pending")
        self.act(act="directory_grant", **args)
        s = json.loads(self.req("/hub/whoami", headers={"Cookie": self.sid})[2])
        self.assertEqual(s["directory_apps"][ts.LAB][0]["approved"], True)
        state = json.loads(self.req("/admin/api/state", headers={"Cookie": self.sid})[2])
        self.assertEqual(next(x["count"] for x in state["dirlists"] if x["id"] == BJ), 1)
        self.assertTrue(self.act(act="dirlist_del", list=BJ)["ok"])
        self.assertEqual(status()["state"], "missing")
        self.assertFalse(self.srv.state.data["directory_grants"])
        self.assertEqual(self.srv.state.app(ts.LAB)["directory_applied"], [])
        self.assertEqual(app["directory_applied"], [])
        events = {act for act, target in self.audit()}
        self.assertTrue({"新增通讯录名单", "修改通讯录名单", "删除通讯录名单", "批准使用名单", "拒绝使用名单",
                         "撤回名单授权", "拒绝使用名单（没成功）"} <= events)

    def test_admin_csrf_origin_and_anonymous_whoami(self):
        body = json.dumps(dict(act="dirlist_del", list=BJ)).encode()
        headers = {"Cookie": self.sid, "Content-Type": "application/json", "X-CSRF": self.csrf}
        for extra in ({"X-CSRF": ""}, {"Origin": "https://foreign.example"}, {"Origin": "null"}):
            self.assertEqual(self.req("/admin/api/action", body, {**headers, **extra})[0], 403)
        self.assertIn(BJ, self.srv.state.data["dirlists"])
        self.assertEqual(self.req("/admin/api/action", body, {})[0], 401)
        self.assertEqual(json.loads(self.req("/hub/whoami")[2]), {"role": "anonymous"})
        self.assertEqual(self.req("/admin/api/action", body, dict(headers, Origin=self.srv.main_origin))[0], 200)

    def test_refresh_replaces_file_without_restart_and_guards_previous_bytes(self):
        srv = self.srv
        app = dict(APP, owner_email="test@example.org", directory=[BJ], directory_applied=[BJ])
        srv.state.data["apps"][app["id"]] = app
        srv.state.data["directory_grants"] = {core.share_key(app): {BJ: {}}}
        root = Path(self.tmp.name) / "directory"
        with mock.patch.object(core, "DIRECTORY_ROOT", str(root)), \
                mock.patch.object(dirlists.shutil, "chown", create=True), mock.patch.object(ops, "run") as systemctl:
            srv.dry = False
            srv.directory_refresh()
            folder = root / app["id"]
            path, meta = folder / (BJ + ".json"), folder / "_meta.json"
            self.assertEqual(json.loads(meta.read_text(encoding="utf-8"))["lists"][BJ]["count"], 1)
            people, tree, stamp = srv.ding.snapshot
            seed = people["x@example.org"]
            many = {f"{i}@example.org": dict(seed, name=str(i)) for i in range(6)}
            srv.ding.snapshot = many, tree, stamp + 1
            srv.directory_refresh()
            rows = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual([p["name"] for p in rows], list("012345"))
            previous = path.read_bytes(), meta.read_bytes()
            srv.catalog = dirlists.Catalog(srv.state_dir, srv.state.data["dirlists"])
            for reduced in ({}, {"x@example.org": seed}, {**many, **{k:dict(v, depts=[99]) for k,v in list(many.items())[1:]}}):
                srv.ding.snapshot = reduced, tree, stamp + 2
                with mock.patch.object(dirlists, "atomic_json", wraps=dirlists.atomic_json) as write:
                    srv.directory_refresh()
                    self.assertFalse(any(c.args[0].parent == folder for c in write.call_args_list))
                self.assertEqual((path.read_bytes(), meta.read_bytes()), previous)
                self.assertTrue(srv.state.data["directory_refresh"]["warning"])
            srv.ding.directory_error = "拉取中断"
            srv.directory_refresh()
            self.assertEqual((path.read_bytes(), meta.read_bytes()), previous)
            self.assertIn(("通讯录名单告警", "通讯录"), self.audit())
            dirlists.sync_files(app, {})
            self.assertFalse(path.exists() or meta.exists())
            systemctl.assert_not_called()


class DirectoryUnitChanges(unittest.TestCase):
    setUp_base = ts.ApplySharesTests.setUp
    tearDown = ts.ApplySharesTests.tearDown
    fake_run = ts.ApplySharesTests.fake_run
    write = ts.ApplySharesTests.write
    APP = ts.ApplySharesTests.APP

    def setUp(self):
        self.setUp_base()
        for patch in (mock.patch.object(core, "DIRECTORY_ROOT", str(Path(self.tmp.name) / "directory")),
                      mock.patch.object(dirlists.shutil, "chown", create=True),
                      mock.patch.object(ops, "_proc_shares", return_value=[]),
                      mock.patch.object(ops, "directory_matches", return_value=True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.plan = {BJ: ("北京", {"updated_at": "2026-11-27T00:00:00+00:00", "rows": []})}
        self.write([])

    def test_first_grant_and_last_revoke_restart_then_reconcile_is_idle(self):
        for plan in (self.plan, {}):
            before = self.pid
            with mock.patch.object(ops, "health", return_value=True):
                self.assertTrue(ops.apply_shares(self.APP, [], directory=plan)[0])
                self.assertNotEqual(before, self.pid)
                checked = self.pid
                self.assertTrue(ops.apply_shares(self.APP, [], directory=plan)[0])
                self.assertEqual(self.pid, checked)
            self.assertEqual(dirlists.installed(self.APP), set(plan))
            self.assertEqual(":/hub-directory" in self.unit.read_text(encoding="utf-8"), bool(plan))

    def test_failed_grant_removes_new_files_before_restarting_old_unit(self):
        with mock.patch.object(ops, "health", side_effect=[False, True]):
            self.assertFalse(ops.apply_shares(self.APP, [], directory=self.plan)[0])
        self.assertFalse(dirlists.installed(self.APP))
        self.assertNotIn(":/hub-directory", self.unit.read_text(encoding="utf-8"))
        self.assertTrue(self.active)

    def test_missing_snapshot_does_not_interrupt_running_service(self):
        ok, msg, _ = ops.apply_shares(self.APP, [], directory={BJ: ("北京", None)})
        self.assertFalse(ok)
        self.assertIn("等待刷新", msg)
        self.assertEqual(self.pid, 100)
        self.assertTrue(self.active)

    def test_failed_release_removes_new_grant_before_old_code_restarts(self):
        base = Path(self.tmp.name) / "deploy"
        new, old = base / "release.new", base / "release"
        new.mkdir(parents=True)
        old.mkdir()
        (old / "old-version").touch()
        dirlists.sync_files(self.APP, self.plan)
        new_unit = core.systemd_unit(self.APP, directory=True)
        seen = []

        def command(*cmd, **kwargs):
            if cmd[1] == "restart":
                seen.append(((old / "old-version").exists(), dirlists.installed(self.APP)))
            return mock.Mock(returncode=0)

        with mock.patch.object(ops, "run", side_effect=command), mock.patch.object(ops, "_stop_checked"), \
                mock.patch.object(ops, "_verify", return_value=(False, "健康检查失败")):
            with self.assertRaisesRegex(core.Refuse, "退回"):
                ops._activate_release(self.APP, base, new, old, new_unit, {}, self.plan)
        self.assertEqual(seen, [(True, set())])
