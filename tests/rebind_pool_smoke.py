"""Offline smoke test against a reviewed account pool test checkout. No real data or credentials."""
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

if __name__ != "__main__":
    raise ImportError("Run as a standalone test with the account pool source directory")
if len(sys.argv) < 2 or not (Path(sys.argv[1]) / "test_rebind_device_bridge.py").is_file():
    raise SystemExit("Pass the local account pool source directory, then optional test names")

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
sys.path.insert(0, str(Path(__file__).resolve().parent))


class PoolRoundTrip(unittest.TestCase):
    def start_pair(self, protocol):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP") if k in os.environ}
        self.enterContext(patch.dict(os.environ, dict(env, POOL_LOCAL_DATA_DIR=folder), clear=True))
        import test_rebind_device_bridge as pool
        import test_rebind_device as hub

        h = hub.DeviceTests()
        self.addCleanup(h.doCleanups)
        h.setUp()
        if protocol == 2:
            from test_rebind_device_v2 import DeviceBridgeV2Tests
            a = DeviceBridgeV2Tests()
        else:
            a = pool.DeviceBridgeTests()
        self.addCleanup(a.doCleanups)
        a.setUp()
        self.enterContext(patch.object(pool.marketing_notice, "APPLICATION_OWNER_EMAIL", hub.base.core.OWNER_ADMIN))
        h.app["port"] = a.f.http.server_port
        return h, a

    def add_future_accounts(self, pool):
        with pool.s.write_tx() as conn:
            for aid, platform, mode, enabled, archived in [
                    (37, "guangdada", "dedicated", 1, 0), (38, "guangdada", "shared", 1, 0),
                    (39, "guangdada", "private", 1, 0), (40, "st", "shared", 1, 0),
                    (41, "guangdada", "shared", 0, 0), (42, "guangdada", "shared", 1, 1)]:
                login = f"future{aid}@example.invalid"
                conn.execute("""INSERT INTO accounts
                    (id,platform,label,login_key,mode,status,account_epoch,enabled,archived)
                    VALUES(?,?,?,?,?,'needs_reauth',7,?,?)""",
                    (aid, platform, login, login, mode, enabled, archived))

    def test_v2_dynamic_eligibility(self):
        import test_rebind_device as hub
        h, a = self.start_pair(2)
        h.register_v2()
        self.assertEqual(h.post(h.decision, hub.ADMIN, h.admin)[0], 200)
        h.ticket = h.post(h.v2("renew"))[1]["ticket"]
        self.add_future_accounts(a)
        # Membership changes take effect without a new approval or ticket.
        for column, value, normal in [("pending_enabled",0,-1), ("offboard_hold",1,0),
                                      ("pending_mode","private","")]:
            with a.s.write_tx() as conn:
                conn.execute(f"UPDATE accounts SET {column}=? WHERE id=38", (value,))
            status, response = h.post(h.v2())
            self.assertEqual(status, 200)
            for field in ("accounts","catalog"):
                self.assertNotIn(38, [row["account_id"] for row in response[field]], column)
            with a.s.write_tx() as conn:
                conn.execute(f"UPDATE accounts SET {column}=? WHERE id=38", (normal,))
        for aid in (39, 40, 41, 42):
            data = dict(account_id=aid, request_id=secrets.token_hex(16), registered_ids=[aid])
            self.assertIn(h.post(h.v2("claim", data))[0], (403,409))
        shared = secrets.token_hex(16)
        self.assertEqual(h.post(h.v2("claim", dict(account_id=38, request_id=shared, registered_ids=[38])))[0], 200)
        saved = dict(job_id=shared, identity="future38@example.invalid", bundle=a.bundle())
        code, result = h.post(h.v2("save", saved))
        self.assertEqual((code, result.get("account_id"), result.get("status")), (200, 38, "succeeded"))
        job = secrets.token_hex(16)
        claim = dict(account_id=37, request_id=job, registered_ids=[37])
        self.assertEqual(h.post(h.v2("claim", claim))[0], 200)
        with a.s.write_tx() as conn:
            conn.execute("UPDATE accounts SET mode='private' WHERE id=37")
        for op, args in [("heartbeat", {}), ("save", dict(identity="future37@example.invalid", bundle=a.bundle()))]:
            self.assertIn(h.post(h.v2(op, dict(job_id=job, **args)))[0], (403,404,409))
        code, data = h.post(h.v2())
        self.assertEqual(code, 200)
        for field in ["jobs", "accounts", "catalog"]:
            excluded = {37,39,40,41,42}.intersection(item['account_id'] for item in data[field])
            self.assertEqual(excluded, set(), field)
        with a.s.read_conn() as conn:
            self.assertEqual(conn.execute("SELECT account_epoch FROM accounts WHERE id=37").fetchone()[0], 7)
            self.assertEqual(conn.execute("SELECT account_epoch FROM accounts WHERE id=38").fetchone()[0], 8)

    def test_v2_maintenance_delayed_writer_after_bridge_timeout(self):
        # Hold a verified maintenance claim just before the pool acquires its
        # real transaction. Release only after the hub's real HTTP timeout.
        h, a = self.start_pair(2)
        a.seed_plans()
        h.approve_v2()
        self.assertEqual(h.set_maintenance(True)[0], 200)
        h.renew_maintenance()
        original = a.s.write_tx
        waiting, release, finished = threading.Event(), threading.Event(), threading.Event()
        outcomes = []

        @contextmanager
        def delayed():
            waiting.set()
            if not release.wait(16):
                raise TimeoutError("test release")
            with original() as conn:
                yield conn

        import device_rebind
        handle = device_rebind.handle_http
        def observe(handler, *args, **kwargs):
            send = handler._send_json
            def record(status, result, *pos, **kw):
                outcomes.append(status)
                try:
                    return send(status, result, *pos, **kw)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass  # hub has already closed the socket
                finally:
                    finished.set()
            handler._send_json = record
            return handle(handler, *args, **kwargs)

        claim = dict(account_id=19, registered_ids=[19,20], request_id=secrets.token_hex(16))
        with patch.object(a.s, "write_tx", delayed), patch.object(device_rebind, "handle_http", observe):
            try:
                self.assertEqual(h.post(h.maintenance('claim', claim))[0], 503)
                self.assertTrue(waiting.is_set())
                self.assertEqual(h.set_maintenance(False)[0], 200)
                self.assertEqual(h.set_maintenance(True)[0], 200)
            finally:
                release.set()
            self.assertTrue(finished.wait(5))
        self.assertEqual(outcomes, [401])
        with a.s.read_conn() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM auto_rebind_jobs").fetchone()[0], 0)
        self.assertEqual(h.post(h.v2())[0], 200)

    def test_v2_maintenance_with_real_client(self):
        import test_rebind_device as hub
        h, a = self.start_pair(2)
        a.seed_plans()
        h.srv.main_origin = h.base
        client = Path(sys.argv[1]).resolve() / "auto_rebind_local" / "device_client.cjs"
        script = Path(__file__).with_name("rebind_maintenance_smoke.cjs")
        env = {k:os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP") if k in os.environ}
        with subprocess.Popen([str(hub.rd.NODE), str(script), str(client), h.base], env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8") as proc:
            try:
                for stage in ("pending", "approved", "inflight", "restore", "expire", "next", "pooloff", "revoke", "done"):
                    line = proc.stdout.readline()
                    self.assertTrue(line, "Node stopped before " + stage)
                    event = json.loads(line)
                    self.assertEqual(event["stage"], stage)
                    if stage == "pending":
                        decision = dict(device=event["device"], grant=event["grant"], protocol=2,
                                        account_scope="eligible_guangdada")
                    if stage == "expire":
                        with a.s.write_tx() as conn:
                            changed = conn.execute("UPDATE auto_rebind_jobs SET expires_at=1 WHERE account_id=19 AND status='running'")
                            self.assertEqual(changed.rowcount, 1)
                    elif stage == "next":
                        with a.s.write_tx() as conn:
                            self.assertEqual(conn.execute("SELECT status FROM auto_rebind_jobs WHERE account_id=19").fetchone()[0],
                                             "interrupted")
                            self.assertGreater(conn.execute("SELECT value FROM rebind_runtime WHERE key='next_maintenance_at'").fetchone()[0], 0)
                            # Simulate the next window with a new account and a spare.
                            conn.execute("UPDATE rebind_runtime SET value=0 WHERE key='next_maintenance_at'")
                            conn.execute("""INSERT INTO accounts(id,platform,label,login_key,mode,status,account_epoch)
                                VALUES(37,'guangdada','fresh@example.invalid','fresh@example.invalid','shared','needs_reauth',7)""")
                            self.assertEqual(a.s.admin_save_bundle(conn,a.f.admin,37,a.bundle(),'windows')[0], 200)
                            conn.execute("UPDATE rebind_plans SET due_at=1 WHERE account_id=37")
                    elif stage == "pooloff":
                        a.s.rebind_maintenance_enabled = False
                    elif stage == "done":
                        with a.s.read_conn() as conn:
                            self.assertEqual(conn.execute("SELECT status FROM accounts WHERE id=37").fetchone()[0], "idle")
                            self.assertEqual([tuple(row) for row in conn.execute(
                                "SELECT account_id,status FROM auto_rebind_jobs ORDER BY account_id")],
                                [(19,"interrupted"), (37,"succeeded")])
                            self.assertEqual(conn.execute("SELECT count(DISTINCT grant_id) FROM rebind_device_jobs").fetchone()[0], 2)
                    else:
                        action = dict(pending="approve", approved="enable_maintenance", inflight="disable_maintenance",
                                      restore="enable_maintenance", revoke="revoke")[stage]
                        self.assertEqual(h.post(dict(decision,action=action),hub.ADMIN,h.admin)[0], 200)
                    proc.stdin.write("continue\n")
                    proc.stdin.flush()
                self.assertEqual(proc.wait(timeout=10), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()

    def test_device_client_process_restart(self):
        self.process_restart(1)

    def test_v2_device_client_process_restart(self):
        self.process_restart(2)

    def process_restart(self, protocol):
        import test_rebind_device as hub
        h, a = self.start_pair(protocol)
        h.srv.main_origin = h.base
        client = Path(sys.argv[1]).resolve() / "auto_rebind_local" / "device_client.cjs"
        self.assertTrue(client.is_file(), "Supply a pool snapshot including the Node device client")
        script = Path(__file__).with_name("rebind_node_smoke.cjs")
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP") if k in os.environ}
        db = sqlite3.connect(h.srv.state_dir / "rebind-device.sqlite3")
        self.addCleanup(db.close)
        with subprocess.Popen([str(hub.rd.NODE), str(script), str(client), h.base, str(protocol)],
                              env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding="utf-8") as proc:
            try:
                def checkpoint(stage):
                    line = proc.stdout.readline()
                    self.assertTrue(line, "Node exited before " + stage)
                    event = json.loads(line)
                    self.assertEqual(event["stage"], stage)
                    return event

                def resume():
                    proc.stdin.write("continue\n")
                    proc.stdin.flush()

                registration = checkpoint("pending")
                decision = dict(action="approve", device=registration["device"], grant=registration["grant"])
                if protocol == 2:
                    decision.update(protocol=2, account_scope="eligible_guangdada")
                self.assertEqual(h.post(decision, hub.ADMIN, h.admin)[0], 200)
                resume()
                if protocol == 2:
                    checkpoint("catalog")
                    self.add_future_accounts(a)
                    resume()
                checkpoint("held")
                with db:
                    table = "grants_v2" if protocol == 2 else "grants"
                    db.execute(f"UPDATE {table} SET ticket_exp=1 WHERE id=?", (decision["grant"],))
                resume()
                checkpoint("recovered")
                self.assertEqual(h.post(dict(decision, action="revoke"), hub.ADMIN, h.admin)[0], 200)
                resume()
                checkpoint("revoked")
                self.assertEqual(proc.wait(timeout=10), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
        audit = db.execute("SELECT op,outcome FROM audit ORDER BY rowid").fetchall()
        self.assertEqual(audit.count(("register","pending")), 1)
        self.assertEqual(audit.count(("renew","ok")), 3)
        self.assertEqual(audit.count(("claim","expired")), 1)
        self.assertEqual(audit.count(("claim","dispatch")), 1)
        self.assertEqual(audit[audit.index(("revoke","ok"))+1:], [("read","revoked"), ("renew","revoked")])

    def test_recovery(self):
        import test_rebind_device as hub
        h, a = self.start_pair(1)
        h.authorize()
        code, result = h.post(h.msg())
        self.assertEqual(code, 200)
        self.assertEqual([item["account_id"] for item in result["accounts"]], [19])
        self.assertFalse(result["maintenance"]["enabled"])
        self.assertNotEqual(h.post(h.msg("claim", dict(account_id=20, request_id=secrets.token_hex(16))))[0], 200)
        job = secrets.token_hex(16)
        code, result = h.post(h.msg("claim", dict(account_id=19, request_id=job, registered_ids=[19])))
        self.assertEqual(code, 200)
        self.assertEqual(result["job_id"], job)
        self.assertEqual(h.post(h.msg("heartbeat", dict(job_id=job, verification=True)))[0], 200)
        req = h.msg("save", dict(job_id=job, identity="device@example.invalid", bundle=a.bundle()))
        code, result = h.post(req)
        self.assertEqual(code, 200)
        self.assertEqual(result.get("status"), "succeeded")
        self.assertNotIn("cookies", str(result))
        self.assertEqual(h.post(req)[0], 409)
        with a.s.read_conn() as conn:
            epochs = conn.execute("SELECT id,account_epoch FROM accounts WHERE id in (19,20) ORDER BY id")
            self.assertEqual([tuple(row) for row in epochs], [(19, 8), (20, 7)])
        a.s.rebind_device_enabled = False
        self.assertEqual(h.post(h.msg())[0], 404)
        a.s.rebind_device_enabled = True
        self.assertEqual(h.post(dict(h.decision, action="revoke"), hub.ADMIN, h.admin)[0], 200)
        self.assertEqual(h.post(h.msg())[0], 403)
        self.assertEqual(h.post(h.msg("renew"))[0], 403)


unittest.main(argv=[sys.argv[0], *sys.argv[2:]])
