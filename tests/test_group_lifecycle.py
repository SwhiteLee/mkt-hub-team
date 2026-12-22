"""群绑定监听的启停和发布文件清单。"""
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_hub import hubd


class GroupLifecycleTests(unittest.TestCase):
    def test_dry_and_disabled_login_leave_listener_off(self):
        for dry, mode in ((True, "on"), (False, "test"), (False, "off")):
            with self.subTest(dry=dry, mode=mode):
                server = Mock(ding_mode=mode, group_stream=None)
                hubd.serve_with_group_stream(server, dry)
                self.assertIsNone(server.group_stream)
                server.serve_forever.assert_called_once()

    def test_listener_lifecycle_including_server_failure(self):
        server = Mock(ding_mode="on", group_stream=None)
        server.serve_forever.side_effect = RuntimeError("stop")
        with patch.object(hubd.group_stream, "GroupBindingStream") as stream:
            with self.assertRaises(RuntimeError):
                hubd.serve_with_group_stream(server, False)
            stream.assert_called_once_with(server.ding, server.group_notices)
            stream.return_value.start.assert_called_once()
            stream.return_value.stop.assert_called_once()

    def test_full_install_includes_group_runtime(self):
        root = Path(__file__).resolve().parents[1]
        script = (root / "deploy" / "deploy.sh").read_text(encoding="utf-8")
        for name in ("group_stream.py", "group_stream.mjs", "group_notices.py", "group_endpoints.py"):
            with self.subTest(name=name):
                self.assertIn(name, next(line for line in script.splitlines() if 'cp "$HERE"/hub/{' in line))
                self.assertIn("$D/" + name, next(line for line in script.splitlines() if "install -m 644 $D/notice_audit" in line))
