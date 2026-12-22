"""应用门禁（S0）规则生成的本机测试。真正的拦截效果在 Linux 上跑 tests/linux/s0_guard_test.sh。"""
import json
import sys
import unittest
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hub"))
import guard  # noqa: E402

P = namedtuple("P", "pw_name pw_uid")


class GuardRules(unittest.TestCase):
    def test_only_mktapp_accounts(self):
        acc = guard.app_accounts([P("mktapp9100", 993), P("mktapp9101", 992), P("www-data", 33),
                                  P("root", 0), P("mktapp91", 900), P("mktappx9102", 901), P("mktapp9100", 993)])
        self.assertEqual(acc, [(992, 9101), (993, 9100)])

    def test_local_addrs_skip_loopback_and_bad(self):
        data = json.dumps([{"addr_info": [{"local": "127.0.0.1"}, {"local": "::1"}]},
                           {"addr_info": [{"local": "192.168.0.76"}, {"local": "fe80::1%ens160"}, {"local": "x"}]}])
        self.assertEqual(guard.local_addrs(data), (["192.168.0.76"], ["fe80::1"]))

    def test_rules_text(self):
        t = guard.rules([(993, 9100), (992, 9101)], ["192.168.0.76"], [], hub_port=8100)
        self.assertTrue(t.startswith("table inet mkt_guard\ndelete table inet mkt_guard\n"))
        self.assertIn("elements = { 993, 992 }", t)
        self.assertIn("elements = { 993 . 9100, 992 . 9101 }", t)
        self.assertIn("127.0.0.0/8, 192.168.0.76", t)
        self.assertIn("ct direction reply return", t)
        self.assertIn("tcp dport 8100 return", t)
        self.assertIn("th dport 53 return", t)
        # 放行必须写在拒绝前面
        self.assertLess(t.index("tcp dport 8100 return"), t.index("reject"))
        self.assertLess(t.index("@self_ports return"), t.index("reject"))

    def test_empty_accounts_still_valid_shape(self):
        t = guard.rules([], [], [])
        self.assertNotIn("elements = {  }", t)
        self.assertIn("type uid . inet_service", t)


class WebPortsTest(unittest.TestCase):
    def test_nginx_ports_allowed_before_reject(self):
        text = guard.rules([(990, 9100)], ["192.168.0.76"], [])
        allow = text.index("ip daddr @local4 tcp dport { 80, 443 } return")
        self.assertLess(allow, text.index("reject with tcp reset"))
        self.assertNotIn("8443", text)


class OffSwitchTest(unittest.TestCase):
    """S0.1：管理员撤掉门禁后，guard.py 不装规则；出错写状态。"""
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.old = (guard.OFF_FLAG, guard.STATUS, guard.LOCK_FILE, guard._remove, guard._apply)
        guard.OFF_FLAG, guard.STATUS, guard.LOCK_FILE = str(d / "off"), str(d / "st.json"), str(d / "lock")
        self.calls = []
        guard._remove = lambda: self.calls.append("remove") or True
        guard._apply = lambda: self.calls.append("apply") or 3

    def tearDown(self):
        guard.OFF_FLAG, guard.STATUS, guard.LOCK_FILE, guard._remove, guard._apply = self.old
        self.tmp.cleanup()

    def status(self):
        return json.loads(Path(guard.STATUS).read_text(encoding="utf-8"))

    def test_on(self):
        guard.apply()
        self.assertEqual(self.calls, ["apply"])
        self.assertEqual(self.status()["state"], "on")
        self.assertEqual(self.status()["accounts"], 3)

    def test_off_flag_skips_rules(self):
        Path(guard.OFF_FLAG).write_text("{}")
        guard.apply()
        self.assertEqual(self.calls, ["remove"])
        self.assertEqual(self.status()["state"], "off")

    def test_error_written(self):
        def boom():
            raise FileNotFoundError("nft")
        guard._apply = boom
        with self.assertRaises(SystemExit):
            guard.apply()
        self.assertEqual(self.status()["state"], "error")
        self.assertIn("nft", self.status()["error"])

    def test_no_address_refuses(self):
        guard._apply = self.old[4]
        old = guard.local_addrs, guard.app_accounts
        guard.local_addrs, guard.app_accounts = (lambda: ([], [])), (lambda: [])
        try:
            with self.assertRaises(SystemExit):
                guard.apply()
        finally:
            guard.local_addrs, guard.app_accounts = old
        self.assertIn("网卡地址", self.status()["error"])


class StatusTest(unittest.TestCase):
    """S0.1 审查 #2/#4：管理页状态要分清“生效 / 撤掉 / 旧规则在但更新失败 / 查不清 / 撤了但规则还在”。"""

    def setUp(self):
        import tempfile
        import ops
        self.ops = ops
        self.d = Path(tempfile.mkdtemp())
        self.old = (ops.GUARD, ops.GUARD_OFF, ops.GUARD_STATUS, ops._guard_table)
        ops.GUARD, ops.GUARD_OFF, ops.GUARD_STATUS = self.d / "guard.py", self.d / "off", self.d / "st.json"
        ops.GUARD.write_text("")
        self.table = "yes"
        ops._guard_table = lambda: self.table

    def tearDown(self):
        self.ops.GUARD, self.ops.GUARD_OFF, self.ops.GUARD_STATUS, self.ops._guard_table = self.old

    def st(self, last=None, off=False, table="yes"):
        self.table = table
        self.ops.GUARD_STATUS.write_text(json.dumps(last or {"state": "on", "accounts": 3}))
        if off:
            self.ops.GUARD_OFF.write_text("{}")
        else:
            self.ops.GUARD_OFF.unlink(missing_ok=True)
        return self.ops.guard_status()

    def test_levels(self):
        self.assertEqual(self.st()["level"], "ok")
        self.assertEqual(self.st(table="no")["level"], "alarm")
        r = self.st({"state": "error", "error": "x"})
        self.assertEqual(r["level"], "alarm")
        self.assertIn("旧规则还在", r["reason"])
        self.assertEqual(self.st(table="unknown")["level"], "alarm")
        self.assertEqual(self.st(off=True, table="no")["level"], "off")
        self.assertEqual(self.st(off=True, table="yes")["level"], "alarm")
        self.assertEqual(self.st(off=True, table="unknown")["level"], "alarm")

    def test_not_installed_no_alarm(self):
        self.ops.GUARD.unlink()
        self.assertFalse(self.ops.guard_status()["alarm"])


if __name__ == "__main__":
    unittest.main()
