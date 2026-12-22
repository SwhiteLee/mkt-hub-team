"""离线发布与回切验收。无需服务器、钉钉或 systemd。"""
from contextlib import closing
import copy
import hashlib
import importlib.util
import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy/group-notice-release.py"
spec = importlib.util.spec_from_file_location("group_release", SCRIPT)
release = importlib.util.module_from_spec(spec) if SCRIPT.exists() else None
if release:
    spec.loader.exec_module(release)


class Service:
    def __init__(self):
        self.actions = []
        self.fail_once = False

    def stop(self):
        self.actions.append("stop")

    def start(self):
        self.actions.append("start")

    def healthy(self):
        self.actions.append("health")
        if self.fail_once:
            self.fail_once = False
            raise RuntimeError("测试健康失败")


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(release, "缺少定向发布及回切工具")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.lib = self.folder / "lib"
        (self.lib / "template").mkdir(parents=True)
        shutil.copyfile(ROOT / "hub/core.py", self.lib / "core.py")
        (self.lib / "sites.json").write_text('{"domain":"mkt.example.com"}')
        self.state = self.folder / "state.json"
        self.state.write_text('{"apps":{}}')
        self.database = self.folder / "group-notices.sqlite3"
        self.home = self.folder / "index.html"
        self.service = Service()
        self.target = release.Target(self.lib, self.home, self.state, self.folder / "backup", self.service)
        self.files = {}
        for name in release.FILES:
            content = "new <!--HUB-APPS-->" if name=="index.base.html" else "# new"
            old = None if name.startswith("group_") else (
                b"old <!--HUB-APPS-->" if name=="index.base.html" else b"# old")
            if old is not None:
                (self.lib / name).write_bytes(old)
            self.files[name] = {"before": hashlib.sha256(old).hexdigest() if old is not None else None,
                                "text": content}
        self.bundle = {"version":1,"base":"0"*40,"candidate":"1"*40,"files":self.files}
        self.home.write_bytes(self.target.render())

    def test_preflight_and_drift_leave_services_and_data_intact(self):
        self.target.check(self.bundle)
        self.assertEqual(self.service.actions, [])
        for name in ("index.html", "me.html", "group_notices.py"):
            with self.subTest(name=name):
                path = self.home if name=="index.html" else self.lib / name
                old = path.read_bytes() if path.exists() else None
                path.write_bytes(b"local edit")
                with self.assertRaisesRegex(ValueError,"漂移"):
                    self.target.apply(self.bundle)
                self.assertEqual(path.read_bytes(), b"local edit")
                self.assertEqual(self.service.actions, [])
                if old is None:
                    path.unlink()
                else:
                    path.write_bytes(old)

    def test_release_then_rollback_renders_current_apps_and_keeps_database(self):
        backup = self.target.apply(self.bundle)
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("CREATE TABLE permission(app TEXT)")
            db.execute("INSERT INTO permission VALUES (?)",("same-name-app",))
            db.commit()
        self.assertEqual(self.home.read_text(), "new ")
        app = {"id":"live-tool","slug":"fixture","stage":"live","status":"listed","type":"static",
               "name":"上线后新发布","desc":"资料","owner_slug":"owner"}
        self.state.write_text(json.dumps({"apps":{"live-tool":app}}))
        self.home.write_bytes(self.target.render())
        self.target.rollback(backup)
        self.assertTrue(self.home.read_bytes().startswith(b"old "))
        self.assertIn(app["name"],self.home.read_text(encoding="utf-8"))
        self.assertFalse((self.lib / "group_notices.py").exists())
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT app FROM permission").fetchall(),[("same-name-app",)])
        self.target.check_files(self.bundle)
        with self.assertRaisesRegex(ValueError,"历史群通知数据库"):
            self.target.apply(self.bundle)
        self.assertEqual(self.service.actions.count("start"),2)

    def test_historical_database_and_sidecars_block_before_service(self):
        backup=self.target.prepare(self.bundle)
        for suffix in ("","-wal","-shm","-journal"):
            with self.subTest(suffix=suffix):
                path=self.folder / (self.database.name+suffix)
                path.write_bytes(b"retained")
                for operation in (self.target.check,self.target.prepare,self.target.apply,
                                  lambda bundle:self.target.apply(bundle,backup)):
                    with self.assertRaisesRegex(ValueError,"历史群通知数据库"):
                        operation(self.bundle)
                self.assertEqual(path.read_bytes(),b"retained")
                path.unlink()
        self.assertEqual(self.service.actions,[])
        self.assertEqual(list(self.target.backups.iterdir()),[backup])

    def test_broken_database_links_are_detected_without_following(self):
        for suffix in ("","-wal","-shm","-journal"):
            path=self.folder / (self.database.name+suffix)
            try:
                path.symlink_to(self.folder/"missing-target")
            except OSError as error:
                if getattr(error,"winerror",None)==1314:
                    self.skipTest("Windows 当前身份无创建符号链接权限")
                raise
            with self.assertRaisesRegex(ValueError,"历史群通知数据库"):
                self.target.check(self.bundle)
            self.assertTrue(path.is_symlink())
            path.unlink()

    def test_database_appearing_during_stop_leaves_program_and_data_untouched(self):
        backup=self.target.prepare(self.bundle)
        def stop():
            self.service.actions.append("stop")
            self.database.write_bytes(b"arrived during shutdown")
        self.service.stop=stop
        with self.assertRaisesRegex(ValueError,"历史群通知数据库"):
            self.target.apply(self.bundle,backup)
        self.assertEqual(self.service.actions,["stop","start","health"])
        self.assertEqual((self.lib/"hubd.py").read_bytes(),b"# old")
        self.assertEqual(self.database.read_bytes(),b"arrived during shutdown")

    def test_failed_stop_before_copy_restarts_healthy_original(self):
        def incomplete_stop():
            self.service.actions.append("stop")
            raise RuntimeError("未能核实中枢已停止")
        self.service.stop=incomplete_stop
        with self.assertRaisesRegex(RuntimeError,"未能核实"):
            self.target.apply(self.bundle)
        self.assertEqual(self.service.actions,["stop","start","health"])
        self.assertEqual((self.lib / "hubd.py").read_bytes(),b"# old")

    def test_prepare_keeps_service_running_and_apply_reuses_only_backup(self):
        self.assertTrue(hasattr(self.target,"prepare"),"缺少不停服预备份")
        backup=self.target.prepare(self.bundle)
        self.assertEqual(self.service.actions,[])
        self.assertEqual((self.lib / "hubd.py").read_bytes(),b"# old")
        result=self.target.apply(self.bundle,backup)
        self.assertEqual(result,backup)
        self.assertEqual(list(self.target.backups.iterdir()),[backup])
        self.target.rollback(backup)
        self.assertEqual(self.home.read_text(),"old ")

    def test_mismatched_prepared_backup_stops_before_service(self):
        self.assertTrue(hasattr(self.target,"prepare"),"缺少不停服预备份")
        backup=self.target.prepare(self.bundle)
        for field in ("base","candidate","contents"):
            with self.subTest(field=field):
                other=copy.deepcopy(self.bundle)
                if field=="contents":
                    other["files"]["hubd.py"]["text"]="# different candidate"
                else:
                    other[field]="2"*40
                with self.assertRaisesRegex(ValueError,"备份"):
                    self.target.apply(other,backup)
        (self.lib/"me.html").write_bytes(b"drift")
        with self.assertRaisesRegex(ValueError,"漂移"):
            self.target.apply(self.bundle,backup)
        (self.lib/"me.html").write_bytes(b"# old")
        (backup/"index.snapshot.html").write_bytes(b"damaged")
        with self.assertRaisesRegex(ValueError,"备份"):
            self.target.apply(self.bundle,backup)
        self.assertEqual(self.service.actions,[])

    def test_health_failure_restores_old_program(self):
        self.service.fail_once=True
        with self.assertRaisesRegex(RuntimeError,"测试健康失败"):
            self.target.apply(self.bundle)
        self.assertEqual(self.home.read_text(),"old ")
        self.assertEqual((self.lib / "hubd.py").read_bytes(),b"# old")
        self.assertFalse((self.lib / "group_stream.py").exists())
        self.assertEqual(self.service.actions.count("start"),2)

    def test_rollback_refuses_newer_edits_and_corrupted_backup(self):
        backup=self.target.apply(self.bundle)
        (self.lib / "hubd.py").write_bytes(b"later program")
        count=len(self.service.actions)
        with self.assertRaisesRegex(ValueError,"漂移"):
            self.target.rollback(backup)
        (self.lib / "hubd.py").write_bytes(b"# new")
        (backup / "files/hubd.py").write_bytes(b"changed backup")
        with self.assertRaisesRegex(ValueError,"备份"):
            self.target.rollback(backup)
        self.assertEqual(len(self.service.actions),count)

    def test_pack_reads_only_committed_versions_and_compiles_homepage(self):
        repo=self.folder/"repo"
        (repo/"hub").mkdir(parents=True)
        (repo/"template").mkdir()
        (repo/"portal").mkdir()
        def git(*args):
            return subprocess.check_output(["git","-C",str(repo),*args]).strip()
        git("init","-q")
        git("config","user.email","test@example.invalid")
        git("config","user.name","Fixture")
        git("config","core.autocrlf","false")
        for name in ("build_portal.py","sites.json","index.template.html"):
            shutil.copyfile(ROOT/"portal"/name,repo/"portal"/name)
        for name in release.FILES:
            if name.startswith("group_") or name=="index.base.html":
                continue
            file=repo/name if name.startswith("template/") else repo/"hub"/name
            file.write_bytes(b"original\n")
        git("add",".")
        git("commit","-qm","base")
        base=git("rev-parse","HEAD").decode()
        for name in release.FILES:
            if name.startswith("group_"):
                (repo/"hub"/name).write_bytes(b"candidate\n")
        git("add","hub")
        git("commit","-qm","next")
        (repo/"hub/group_stream.py").write_bytes(b"uncommitted")
        path=self.folder/"release.json"
        release.pack(repo,base,"HEAD",path)
        bundle=release.read_bundle(path,release.digest(path.read_bytes()))
        self.assertEqual(set(bundle["files"]),set(release.FILES))
        self.assertEqual(bundle["files"]["group_stream.py"],{"before":None,"text":"candidate\n"})
        index=bundle["files"]["index.base.html"]
        self.assertEqual(index["before"],release.digest(index["text"].encode("utf-8")))
        self.assertIn(release.MARKER,index["text"])

    def test_wrong_package_digest_rejected(self):
        path=self.folder / "release.json"
        path.write_text(json.dumps(self.bundle))
        with self.assertRaisesRegex(ValueError,"校验"):
            release.read_bundle(path,"0"*64)


if __name__=="__main__":
    unittest.main()
