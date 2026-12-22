"""群消息只通过模拟回执投递。"""
import concurrent.futures
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

HUB = Path(__file__).resolve().parents[1] / "hub"
sys.path.insert(0, str(HUB))
import group_notices as gn


class GroupNoticeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "groups.sqlite3"
        self.store = gn.GroupNotices(self.path)
        self.source = "project:art:mail"
        self.owner = "dev@example.com"
        self.sent = []

    def deliver(self, *args):
        self.sent.append(args)
        return "accepted"

    def ready(self):
        self.store.set_enabled(self.source, True)
        self.store.bind(self.source, self.owner, "cid1", "同名群")

    def send(self, key="id", cid="cid1", **overrides):
        args = dict(source=self.source, owner=self.owner, request_id=key, title="标题",
                    text="通知正文不可保存", path="/reports/1?private=123", deliver=self.deliver)
        args.update(overrides)
        return self.store.send(cid_or_None=cid, **args)

    def error(self, code, call, *args, **kwargs):
        with self.assertRaises(gn.GroupNoticeError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def test_permission_cas_revoke_and_recreate(self):
        self.assertFalse(self.store.enabled(self.source))
        self.error("disabled", self.store.bind, self.source, self.owner, "cid1", "g")
        self.assertTrue(self.store.set_enabled(self.source, True, expected=False))
        self.error("conflict", self.store.set_enabled, self.source, False, expected=False)
        self.ready()
        self.store.set_default(self.source, self.owner, "cid1")
        self.store.set_enabled(self.source, False, expected=True)
        self.error("disabled", self.send)
        self.error("disabled", self.send, cid=None)
        self.assertFalse(self.sent)
        self.store.forget(self.source)
        self.assertFalse(self.store.enabled(self.source))
        self.ready()
        self.assertIsNone(self.store.list_groups(self.source, self.owner)["default_cid"])

    def test_deleted_app_preserves_audit_and_recreation_has_fresh_request_namespace(self):
        self.ready()
        self.send()
        self.store.forget(self.source)
        self.assertEqual(self.store.list_groups(self.source, self.owner), {"groups": [], "default_cid": None})
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT status FROM group_dispatches").fetchall(), [("accepted",)])
        self.ready()
        self.assertFalse(self.send()["replayed"])
        self.assertEqual(len(self.sent), 2)

    def test_groups_and_defaults_are_private_and_persistent(self):
        self.ready()
        self.store.bind(self.source, self.owner, "cid2", "同名群")
        self.store.bind(self.source, self.owner.upper(), "cid1", "改名群")
        self.store.set_default(self.source, self.owner, "cid2")
        self.store = gn.GroupNotices(self.path)
        data = self.store.list_groups(self.source, self.owner)
        self.assertCountEqual(data["groups"], [{"cid":"cid1","name":"改名群"},{"cid":"cid2","name":"同名群"}])
        self.assertEqual(data["default_cid"], "cid2")
        self.send(cid=None)
        self.send("test", "cid1")
        self.assertEqual([a[0] for a in self.sent], ["cid2","cid1"])
        self.assertEqual(self.store.list_groups(self.source, self.owner)["default_cid"], "cid2")
        self.store.set_enabled("other", True)
        for source, owner in [(self.source, "other@example.com"), ("other", self.owner)]:
            self.assertEqual(self.store.list_groups(source,owner), {"groups":[], "default_cid":None})
            self.error("no_default", self.send, cid=None, source=source, owner=owner)
            self.error("unbound", self.send, source=source, owner=owner)
            self.error("unbound", self.store.set_default, source, owner, "cid1")
        self.assertEqual(len(self.sent), 2)

    def test_idempotency_survives_restart_and_default_change(self):
        self.ready()
        self.store.set_default(self.source, self.owner, "cid1")
        self.assertEqual(self.send(cid=None), {"status":"accepted", "request_id":"id", "replayed":False})
        self.store.bind(self.source, self.owner, "cid2", "第二群")
        self.store.set_default(self.source, self.owner, "cid2")
        self.store = gn.GroupNotices(self.path)
        self.assertEqual(self.send(cid=None), {"status":"accepted", "request_id":"id", "replayed":True})
        self.error("conflict", self.send, cid=None, title="另外一条")
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("通知正文不可保存".encode(), self.path.read_bytes())
        self.assertNotIn(b"private=123", self.path.read_bytes())

    def test_uncertain_dispatch_is_durable_even_if_worker_dies(self):
        self.ready()
        script = ("import os,sys;sys.path.insert(0,sys.argv[1]);from group_notices import GroupNotices;"
                  "GroupNotices(sys.argv[2]).send(sys.argv[3],sys.argv[4],'cid1','id','标题',"
                  "'通知正文不可保存','/reports/1?private=123',lambda *args:os._exit(17))")
        worker = subprocess.run([sys.executable, "-B", "-c", script, str(HUB), str(self.path),
                                 self.source, self.owner], timeout=15)
        self.assertEqual(worker.returncode, 17)
        self.assertEqual(self.send(), {"status":"unknown", "request_id":"id", "replayed":True})
        self.assertFalse(self.sent)

    def test_ambiguous_and_negative_receipts_are_not_retried(self):
        self.ready()

        def lost(*_):
            raise TimeoutError()

        for key, deliver, status in [("timeout", lost, "unknown"), ("bad", lambda *_: None, "unknown"),
                                    ("refused", lambda *_: "failed", "failed")]:
            self.assertEqual(self.send(key, deliver=deliver)["status"], status)
            self.assertEqual(self.send(key)["status"], status)
        self.assertFalse(self.sent)

    def test_parallel_duplicates_only_post_once(self):
        self.ready()
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            receipts = list(pool.map(lambda _: self.send(), range(12)))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(sum(not r["replayed"] for r in receipts), 1)

    def test_rolling_quota_is_atomic_shared_across_owners_and_survives_restart(self):
        self.ready()
        self.store.bind(self.source, "other@example.com", "cid1", "同名群")

        def run(i):
            try:
                owner = self.owner if i % 2 else "other@example.com"
                return self.send(str(i), owner=owner)["status"]
            except gn.GroupNoticeError as exc:
                return exc.code

        with patch.object(gn.time, "time", return_value=1000):
            with concurrent.futures.ThreadPoolExecutor(8) as pool:
                results = list(pool.map(run, range(35)))
            self.assertEqual(results.count("accepted"), 30)
            self.assertEqual(results.count("rate_limit"), 5)
        self.store = gn.GroupNotices(self.path)
        with patch.object(gn.time, "time", return_value=1599):
            self.error("rate_limit", self.send, "later")
            self.store.set_enabled("other", True)
            self.store.bind("other", self.owner, "cid1", "同名群")
            self.assertEqual(self.send("later", source="other")["status"], "accepted")
        with patch.object(gn.time, "time", return_value=1600):
            self.assertEqual(self.send("later")["status"], "accepted")

    def test_sender_waiting_for_write_lock_observes_revocation(self):
        self.ready()
        # 事务持锁时提交发送，模拟跨进程排队；撤权落库后才允许发送方读权限。
        with closing(sqlite3.connect(self.path)) as db, concurrent.futures.ThreadPoolExecutor(1) as pool:
            db.execute("BEGIN IMMEDIATE")
            entered = threading.Event()
            def dispatch():
                entered.set()
                self.error("disabled", self.send)
            result = pool.submit(dispatch)
            self.assertTrue(entered.wait(5))
            db.execute("UPDATE group_access SET enabled=0 WHERE source=?", (self.source,))
            db.commit()
            result.result(timeout=10)
        self.assertFalse(self.sent)

    def test_challenge_is_private_short_lived_and_atomic(self):
        self.ready()
        def issue():
            result = self.store.issue_challenge(self.source, self.owner, "staff1")
            cmd, token = result["command"].split()
            self.assertEqual(cmd, "绑定")
            self.assertGreater(len(token), 20)
            self.assertNotIn(token.encode(), self.path.read_bytes())
            return token, result["expires_in"]
        with patch.object(gn.time, "time", return_value=1000):
            token, ttl = issue()
            self.error("invalid_challenge", self.store.consume_challenge, token, "staff2", "cid2", "朋友群")
            def consume(_):
                try:
                    return self.store.consume_challenge(token, "staff1", "cid2", "朋友群")
                except gn.GroupNoticeError as err:
                    return err.code
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                results = list(pool.map(consume, range(2)))
            self.assertEqual(results.count("invalid_challenge"), 1)
            data = self.store.list_groups(self.source, self.owner)
            self.assertIn({"cid":"cid2","name":"朋友群"}, data["groups"])
            token, ttl = issue()
        with patch.object(gn.time, "time", return_value=1000+ttl):
            self.error("invalid_challenge", self.store.consume_challenge, token, "staff1", "cid3", "超时群")
        for action in (lambda: self.store.set_enabled(self.source, False), lambda: self.store.forget(self.source)):
            token, _ = issue()
            action()
            self.store.set_enabled(self.source, True)
            self.error("invalid_challenge", self.store.consume_challenge, token, "staff1", "cid3", "旧码群")

    def test_empty_ids_and_non_boolean_permissions_are_rejected(self):
        self.ready()
        self.error("invalid", self.store.set_enabled, self.source, "false")
        self.error("invalid", self.store.set_enabled, self.source, True, expected=1)
        self.error("invalid", self.send, "")
        self.error("invalid", self.send, owner="")
        self.error("invalid", self.store.issue_challenge, self.source, self.owner, "")

    def test_retryable_uses_original_group_and_keeps_attempts_across_restart(self):
        self.ready()
        self.store.set_default(self.source, self.owner, "cid1")
        first = self.send(cid=None, deliver=lambda *_: "retryable")
        self.assertEqual(first, {"status":"failed", "request_id":"id", "replayed":False, "retryable":True})
        self.store.bind(self.source, self.owner, "cid2", "新群")
        self.store.set_default(self.source, self.owner, "cid2")
        self.store = gn.GroupNotices(self.path)
        self.error("conflict", self.send, cid=None, title="另一条")
        self.error("conflict", self.send, cid="cid2")
        self.store.set_enabled(self.source, False)
        self.error("disabled", self.send, cid=None)
        self.store.set_enabled(self.source, True)
        self.assertEqual(self.send(cid=None)["status"], "accepted")
        self.assertTrue(self.send(cid=None)["replayed"])
        self.assertEqual([args[0] for args in self.sent], ["cid1"])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT cid,status FROM group_dispatches ORDER BY id").fetchall(),
                             [("cid1","retryable"), ("cid1","accepted")])

    def test_retryable_parallel_requests_reserve_once_and_unknown_stays_terminal(self):
        self.ready()
        self.send(deliver=lambda *_: "retryable")
        started, finish = threading.Event(), threading.Event()
        def uncertain(*args):
            self.sent.append(args)
            started.set()
            finish.wait(10)
            return "unknown"
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            first = pool.submit(self.send, deliver=uncertain)
            try:
                self.assertTrue(started.wait(3))
                pending = list(pool.map(lambda _: self.send(), range(5)))
                self.assertTrue(all(r["replayed"] and r["status"] == "unknown" for r in pending))
            finally:
                finish.set()
            self.assertEqual(first.result()["status"], "unknown")
        self.assertTrue(self.send()["replayed"])
        self.assertEqual(len(self.sent), 1)

    def test_retryable_attempts_share_quota_and_can_resume_after_window(self):
        self.ready()
        with patch.object(gn.time, "time", return_value=1000):
            for _ in range(30):
                self.assertTrue(self.send(deliver=lambda *_: "retryable")["retryable"])
            self.error("rate_limit", self.send)
            self.error("rate_limit", self.send, "other")
        with patch.object(gn.time, "time", return_value=1600):
            self.assertEqual(self.send()["status"], "accepted")
