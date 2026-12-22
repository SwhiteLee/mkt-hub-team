"""临时中枢上的并发写回测试，下载用临时文件，中转只读模拟响应。"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
from itertools import product
import os
from pathlib import Path
import threading
import unittest
from unittest import mock

import test_hub as fixtures
import software

core, hubd = fixtures.core, fixtures.hubd


class StateWriteTests(unittest.TestCase):
    def setUp(self):
        self.hub = fixtures.ServerTests()
        self.hub.setUp()
        self.addCleanup(self.hub.tearDown)
        self.srv = self.hub.srv
        self.state = self.srv.state
        self.target = "reviewer@example.test"
        self.state.add_admin(self.target)
        self.headers = {"Cookie": "hub_sid=" + self.srv.sessions.create(core.OWNER_ADMIN, "模拟负责人")}
        root = Path(self.hub.tmp.name) / "apps"
        release = root / "installer" / "release"
        release.mkdir(parents=True)
        (release / "setup.zip").write_bytes(b"package")
        env = mock.patch.dict(os.environ, MKT_APPS_ROOT=str(root))
        env.start()
        self.addCleanup(env.stop)

    def prepare(self, kind):
        aid = "installer" if kind == "download" else "relay-demo"
        app = dict(id=aid, slug=aid, name=aid, stage="live", status="listed", type=kind, port=9100)
        self.state.data["apps"][aid] = app
        self.set_role(True)
        return app

    def set_role(self, on):
        with hubd.LOCK:
            self.state.set_super_admin(core.OWNER_ADMIN, self.target, on,
                                       expire_sessions=self.srv.sessions.drop_email)

    def refresh(self, app):
        if app["type"] == "download":
            self.assertEqual(self.hub.req("/software/?app=installer", headers=self.headers)[0], 200)
        else:
            self.srv.track_change(app)

    def check_revoked_and_refreshed(self, app):
        for state in (self.state, core.State(self.state.path)):
            self.assertFalse(state.can_audit(self.target))
            self.assertTrue(state.is_admin(self.target))
            current = state.app(app["id"])
            if app["type"] == "download":
                self.assertEqual(current["files"][0]["sha256"], hashlib.sha256(b"package").hexdigest())
            else:
                self.assertEqual(current["content_hash"], hashlib.sha256(b"relay page").hexdigest())

    def test_background_replace_cannot_roll_back_super_admin_revocation(self):
        # 挂起已经写好临时文件的旧保存，再让撤权尝试写入。不能让旧文件最后覆盖撤权。
        for kind in ("download", "relay"):
            with self.subTest(kind=kind), ThreadPoolExecutor(1) as pool:
                app = self.prepare(kind)
                pending, release = threading.Event(), threading.Event()
                replace = os.replace

                def pause_first(src, dst):
                    if Path(dst) == self.state.path and not pending.is_set():
                        pending.set()
                        self.assertTrue(release.wait(5))
                    return replace(src, dst)

                with mock.patch.object(core.os, "replace", pause_first), \
                        mock.patch("urllib.request.urlopen", return_value=io.BytesIO(b"relay page")):
                    writer = pool.submit(self.refresh, app)
                    try:
                        self.assertTrue(pending.wait(5))
                        # 旧实现此时能拿到锁，以撤权先落盘、后台后覆盖的顺序复现。
                        # 若后台正持有锁，先放行挂起的保存，让撤权按真实顺序排在它后面。
                        if hubd.LOCK.acquire(blocking=False):
                            hubd.LOCK.release()
                        else:
                            release.set()
                        self.set_role(False)
                    finally:
                        release.set()
                    writer.result(timeout=5)
                self.check_revoked_and_refreshed(app)

    def test_slow_refresh_does_not_block_revocation_or_change_new_release(self):
        for kind, new_release in product(("download", "relay"), (False, True)):
            with self.subTest(kind=kind, new_release=new_release), ThreadPoolExecutor(1) as pool:
                app = self.prepare(kind)
                started, resume = threading.Event(), threading.Event()
                original = software.file_infos

                def slow_read(*args, **kwargs):
                    started.set()
                    self.assertTrue(resume.wait(5))
                    return original(*args, **kwargs) if kind == "download" else io.BytesIO(b"relay page")

                target = "software.file_infos" if kind == "download" else "urllib.request.urlopen"
                with mock.patch(target, slow_read), mock.patch.object(self.state, "save", wraps=self.state.save) as save:
                    writer = pool.submit(self.refresh, app)
                    try:
                        self.assertTrue(started.wait(5))
                        self.assertTrue(hubd.LOCK.acquire(timeout=1))
                        try:
                            if new_release:
                                replacement = dict(app, version="new")
                                self.state.data["apps"][app["id"]] = replacement.copy()
                            self.set_role(False)
                            save.reset_mock()
                        finally:
                            hubd.LOCK.release()
                    finally:
                        resume.set()
                    writer.result(timeout=5)
                if new_release:
                    save.assert_not_called()
                    for state in (self.state, core.State(self.state.path)):
                        self.assertFalse(state.can_audit(self.target))
                        self.assertEqual(state.app(app["id"]), replacement)
                else:
                    self.check_revoked_and_refreshed(app)
