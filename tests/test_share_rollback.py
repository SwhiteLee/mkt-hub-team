"""本机验证真实备份文件、失败停点与重试；真实挂载和进程由 Linux 专项验证。"""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import share_rollback as rb


class RollbackTests(unittest.TestCase):
    hub = "mkt-hub.service"
    a = "mkt-app-aa.service"
    b = "mkt-app-bb.service"

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.lib, self.deploy, self.backup = root / "live", root / "deploy", root / "units-backup"
        self.units, self.state = root / "units", root / "state.json"
        old = self.deploy / "lib"
        baseline = self.deploy / "app-units"
        for p in (self.lib, self.units, self.backup, old, baseline):
            p.mkdir(parents=True)
        (old / "hubd.py").write_bytes(b"old")
        (self.lib / "hubd.py").write_bytes(b"new")
        for name in (self.a, self.b):
            (self.units / name).write_bytes(b"new unit")
            (baseline / name).write_bytes(b"old unit\r\n")
        # 重建只来得及备份 A，B 的原件要从部署时的整组备份取。
        (self.backup / self.a).write_bytes(b"old unit\r\n")
        self.state.write_text(json.dumps({"apps": {
            "aa": {"id": "aa", "port": 9100}, "bb": {"id": "bb", "port": 9101}}}))
        self.states = {self.hub: ("active", 10), self.a: ("active", 20), self.b: ("inactive", 0)}
        self.commands = []
        self.output = stack.enter_context(redirect_stdout(io.StringIO()))
        self.errors = stack.enter_context(redirect_stderr(io.StringIO()))
        stack.enter_context(patch.object(rb, "UNITS", self.units))
        stack.enter_context(patch.object(rb, "service_state", side_effect=self.states.__getitem__))
        stack.enter_context(patch.object(rb, "ctl", side_effect=self.systemctl))
        stack.enter_context(patch.object(rb, "mount_plan", return_value=({}, [], [])))
        self.unmount = stack.enter_context(patch.object(rb, "remove_mounts", side_effect=self.unmount_all))
        self.verify = stack.enter_context(patch.object(rb, "verify_running"))
        stack.enter_context(patch.object(rb.time, "sleep"))

    def systemctl(self, *args):
        self.commands.append(args)
        if args[0] == "stop":
            self.states[args[1]] = ("inactive", 0)
        if args[0] in ("start", "restart"):
            self.states[args[1]] = ("active", 99)

    def unmount_all(self, *args):
        self.assertEqual(self.states[self.hub], ("inactive", 0))
        self.states[self.a] = ("inactive", 0)  # 模拟 systemd 连带停应用

    def restore(self, dry=False):
        rb.restore_services(self.hub, self.lib, self.state, self.deploy, self.backup, dry)

    def test_dry_run_and_wrong_backup_leave_services_and_files_alone(self):
        self.restore(dry=True)
        self.assertIn("重启并检查 HTTP", self.output.getvalue())
        (self.backup / self.a).write_bytes(b"wrong run")
        with self.assertRaisesRegex(ValueError, "备份不一致"):
            self.restore()
        self.assertEqual(self.commands, [])
        self.unmount.assert_not_called()
        self.assertFalse((self.deploy / ".share-rollback-running.json").exists())
        self.assertEqual((self.units / self.a).read_bytes(), b"new unit")
        self.assertEqual((self.lib / "hubd.py").read_bytes(), b"new")

    def test_http_failure_leaves_hub_down_and_retry_keeps_original_running_list(self):
        self.verify.side_effect = RuntimeError("没有 HTTP 应答")
        with self.assertRaisesRegex(RuntimeError, "HTTP"):
            self.restore()
        self.assertIn(f"核实 {self.a}", self.errors.getvalue())
        self.assertNotIn(("start", self.hub), self.commands)
        self.assertEqual((self.lib / "hubd.py").read_bytes(), b"old")
        for name in (self.a, self.b):
            self.assertEqual((self.units / name).read_bytes(), b"old unit\r\n")
        journal = self.deploy / ".share-rollback-running.json"
        self.assertEqual(json.loads(journal.read_text()), {self.a: 20, self.b: 0})
        self.states[self.a] = ("failed", 0)
        self.verify.side_effect = None
        self.restore()
        self.verify.assert_called_with(self.a, 9100, 20)
        self.assertNotIn(("restart", self.b), self.commands)
        self.assertEqual(self.commands[-1], ("start", self.hub))
        self.assertFalse(journal.exists())
