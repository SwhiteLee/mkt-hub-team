"""发布工具在旧中枢和普通内测入口上都不能误公开个人应用。"""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
CLIENTS = [ROOT / "template/publish.py", ROOT / "publish/publish.py"]


class PersonalPublishClientTests(unittest.TestCase):
    def run_client(self, client, args, manifest, *, old_server=False, status=False, supports_personal=True):
        requests = []

        def request(req, timeout):
            requests.append((req.full_url.split(".test")[-1], req.get_header("X-publish-stage")))
            if old_server:
                raise urllib.error.HTTPError(req.full_url, 404, "not found", {}, io.BytesIO(b"{}"))
            result = {"ok": True, "message": "ok"}
            if status:
                result["supports_personal"] = supports_personal
                result["apps"] = [{"slug": "sample", "name": "Sample", "stage": "lab",
                                   "status": "draft", "url": "/example/", "personal": True}]
            return io.BytesIO(json.dumps(result).encode())

        with tempfile.TemporaryDirectory() as project:
            (Path(project) / "app.json").write_text(json.dumps(manifest), encoding="utf-8")
            output = io.StringIO()
            with contextlib.chdir(project), contextlib.redirect_stdout(output), \
                    patch.dict(os.environ, {"MKT_PUBLISH_KEY": "test", "MKT_HUB_URL": "https://hub.test"}), \
                    patch("urllib.request.urlopen", side_effect=request), patch.object(sys, "argv", ["publish.py", *args]):
                try:
                    runpy.run_path(str(client), run_name="__main__")
                except SystemExit as e:
                    return requests, e.code, output.getvalue()
        return requests, 0, output.getvalue()

    def test_personal_mode_uses_separate_upload_endpoint(self):
        for client in CLIENTS:
            for args, manifest in [(["--personal"], {}), ([], {"personal": True})]:
                with self.subTest(client=client, args=args):
                    sent, code, _ = self.run_client(client, args, manifest)
                    self.assertEqual(sent, [("/hub/api/publish-personal", "personal")])
                    self.assertEqual(code, 0)

    def test_old_server_never_receives_public_upload(self):
        for client in CLIENTS:
            with self.subTest(client=client):
                sent, code, _ = self.run_client(client, ["--personal"], {}, old_server=True)
                self.assertEqual(sent, [("/hub/api/publish-personal", "personal")])
                self.assertNotEqual(code, 0)

    def test_lab_and_ordinary_publish_still_use_existing_endpoint(self):
        for client in CLIENTS:
            for args, stage in [(["--lab"], "lab"), ([], None)]:
                with self.subTest(client=client, args=args):
                    sent, code, _ = self.run_client(client, args, {})
                    self.assertEqual(sent, [("/hub/api/publish", stage)])
                    self.assertEqual(code, 0)

    def test_status_labels_personal_draft(self):
        for client in CLIENTS:
            with self.subTest(client=client):
                _, code, output = self.run_client(client, ["--status"], {}, status=True)
                self.assertEqual(code, 0)
                self.assertIn("个人使用", output)
                self.assertIn("个人发布入口：可用", output)

    def test_status_does_not_claim_personal_on_older_hub(self):
        for client in CLIENTS:
            with self.subTest(client=client):
                _, code, output = self.run_client(client, ["--status"], {}, status=True, supports_personal=False)
                self.assertEqual(code, 0)
                self.assertNotIn("个人发布入口：可用", output)

    def test_unrecognized_option_cannot_publish_an_ordinary_app(self):
        for client in CLIENTS:
            with self.subTest(client=client):
                sent, code, _ = self.run_client(client, ["--private"], {})
                self.assertEqual(sent, [])
                self.assertNotEqual(code, 0)

    def test_invalid_personal_setting_stops_before_upload(self):
        for client in CLIENTS:
            with self.subTest(client=client):
                sent, code, _ = self.run_client(client, [], {"personal": "true"})
                self.assertEqual(sent, [])
                self.assertNotEqual(code, 0)
