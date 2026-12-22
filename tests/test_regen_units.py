"""不需要 systemd 的迁移回归。真实进程、挂载、回退在 linux/regen_units_test.sh 验证。"""
from contextlib import redirect_stdout
import importlib.machinery
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hub"))
import core
import ops

loader = importlib.machinery.SourceFileLoader("regen_units", str(ROOT / "deploy/share-regen-units"))
regen = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(regen)


class RegenTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.unit = self.root / "mkt-app-demo.service"
        self.backup = self.root / "backup"
        self.app = dict(id="demo", slug="demo", type="static", port=9101, owner_slug="me", stage="live")
        self.data = {"apps": {"demo": self.app}}
        for key, value in (("UNIT_DIR", self.root), ("APPS_ROOT", Path("/data/apps"))):
            patcher = mock.patch.object(ops, key, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_one(self, dry=False):
        output = io.StringIO()
        with redirect_stdout(output):
            regen.regenerate(core, ops, self.data, "demo", self.backup, dry)
        return output.getvalue()

    def test_static_with_unit_gets_isolation_preview_without_writes(self):
        original = b"[Service]\nEnvironment=LOCAL_SETTING=private-value\n"
        self.unit.write_bytes(original)
        with mock.patch.object(regen, "ctl", side_effect=AssertionError("dry-run changed systemd")):
            diff = self.run_one(dry=True)
            self.assertIn("+InaccessiblePaths=", diff)
            self.assertNotIn("private-value", diff)
            self.assertEqual(self.unit.read_bytes(), original)
            self.unit.unlink()
            self.app.pop("port")
            self.assertIn("跳过", self.run_one())
            self.app["type"] = "download"
            self.assertIn("跳过", self.run_one())
        self.assertFalse(self.backup.exists())

    def test_failed_restart_restores_exact_bytes_and_verifies_old_service(self):
        original = b"# previous\r\n[Service]\r\n"
        self.unit.write_bytes(original)
        unit = self.unit.name
        reloads = []
        def systemctl(*args):
            if args[0] == "show":
                return {"ActiveState": "active", "MainPID": "123"}[args[2]]
            if args[0] == "daemon-reload":
                reloads.append(self.unit.read_bytes())
            return ""
        with mock.patch.object(regen, "ctl", side_effect=systemctl) as ctl, \
             mock.patch.object(regen, "verify_running", side_effect=[RuntimeError("HTTP 超时"), "456"]) as verify:
            with self.assertRaisesRegex(RuntimeError, "HTTP 超时.*已恢复"):
                self.run_one()
        self.assertIn(b"InaccessiblePaths=", reloads[0])
        self.assertEqual(reloads[1:], [original])
        self.assertEqual((self.backup / unit).read_bytes(), original)
        self.assertEqual(self.unit.read_bytes(), original)
        self.assertEqual(verify.call_args_list, [mock.call(unit, 9101, 123), mock.call(unit, 9101, 0)])
        self.assertEqual(ctl.call_args_list.count(mock.call("restart", unit)), 2)
