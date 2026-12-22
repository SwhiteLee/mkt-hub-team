"""在 Linux 测试机的独立临时 systemd 服务上演练群通知的真实定向发布与回切。"""
import argparse
from contextlib import closing
import http.client
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def template(tree, build):
    build.mkdir()
    for name in ("build_portal.py", "sites.json", "index.template.html"):
        shutil.copyfile(tree / "portal" / name, build / name)
    subprocess.run([sys.executable, "-I", "-B", str(build / "build_portal.py")],
                   cwd=build, check=True, stdout=subprocess.DEVNULL, timeout=30)
    return (build / "out/index.base.html").read_bytes()


def prepare(release, base, candidate, bundle, root):
    lib = root / "lib"
    (lib / "template").mkdir(parents=True)
    for file in (base / "hub").glob("*.py"):
        shutil.copyfile(file, lib / file.name)
    shutil.copyfile(base / "portal/sites.json", lib / "sites.json")
    for name in release.FILES:
        if name == "index.base.html":
            old, new = template(base, root / "base-portal"), template(candidate, root / "candidate-portal")
        else:
            source = Path(name) if name.startswith("template/") else Path("hub") / name
            old = release.contents(base / source)
            new = release.contents(candidate / source)
        record = bundle["files"][name]
        if release.digest(old) != record["before"] or new != record["text"].encode("utf-8"):
            raise ValueError("检出目录与指定发布包不一致：" + name)
        if old is not None:
            (lib / name).write_bytes(old)


def fixture_app(slug):
    return {"id": slug, "slug": slug, "stage": "live", "status": "listed", "type": "static",
            "name": slug, "desc": "隔离演练数据", "owner_slug": "fixture", "owner_email": "owner@example.invalid"}


class IsolatedService:
    def __init__(self, root):
        self.root = root
        self.marker = "rehearsal-" + uuid.uuid4().hex
        self.unit = self.marker + ".service"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]

    def state(self, prop):
        result = subprocess.run(["systemctl", "show", self.unit, "-p", prop, "--value"],
                                capture_output=True, text=True, timeout=10)
        value = result.stdout.strip()
        if result.returncode and not (prop == "LoadState" and value == "not-found"):
            raise RuntimeError("不能查询演练服务：" + self.unit)
        return value

    def start(self):
        if self.state("LoadState") != "not-found":
            if self.state("ActiveState") == "active":
                return
            raise RuntimeError("上一个演练实例尚未卸载：" + self.unit)
        state = self.root / "state"
        subprocess.run([
            "systemd-run", "--quiet", "--collect", "--service-type=exec", "--unit=" + self.unit,
            "--property=WorkingDirectory=" + str(self.root / "lib"), "--property=ProtectSystem=strict",
            "--property=ReadWritePaths=" + str(state), "--property=ProtectHome=yes",
            "--property=NoNewPrivileges=yes", "--property=CapabilityBoundingSet=",
            "--property=InaccessiblePaths=-/etc/mkt-hub -/var/lib/mkt-hub -/usr/local/lib/mkt-hub -/opt/mkt-portal -/data",
            "--property=IPAddressDeny=any", "--property=IPAddressAllow=localhost",
            "--setenv=DINGTALK_GROUP_STREAM=0", "--setenv=DINGTALK_LOGIN=off",
            "--setenv=DINGTALK_ENV=" + str(self.root / "empty.env"), "--setenv=MKT_STATE_DIR=" + str(state),
            "--setenv=TMPDIR=" + str(state), "--setenv=MKT_APPS_ROOT=" + str(self.root / "apps"),
            sys.executable, "-I", "-B", str(self.root / "lib/hubd.py"), "--dry",
            "--state", str(state), "--port", str(self.port),
        ], check=True, timeout=30)

    def stop(self):
        if self.state("LoadState") == "not-found":
            return
        subprocess.run(["systemctl", "stop", self.unit], check=True, timeout=30)
        for _ in range(50):
            if self.state("LoadState") == "not-found":
                return
            time.sleep(.1)
        raise RuntimeError("演练 unit 未卸载：" + self.unit)

    def request(self, method, path, session=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            # 发送伪造代理头的匿名请求应被新版入口在身份验证前明确拦截。
            headers = {"X-Forwarded-For": "192.0.2.1"} if method == "POST" else {}
            if session:
                headers["Cookie"] = "hub_sid=" + session
            conn.request(method, path, body=b"{}" if method == "POST" else None, headers=headers)
            response = conn.getresponse()
            return response.status, response.read(65536)
        finally:
            conn.close()

    def healthy(self):
        for _ in range(60):
            try:
                status, raw = self.request("GET", "/hub/health")
                if (self.state("ActiveState") == "active" and status == 200
                        and "/" + self.marker + "/" in json.loads(raw)):
                    return
            except (OSError, http.client.HTTPException, ValueError):
                pass
            time.sleep(.2)
        raise RuntimeError("演练实例健康检查失败：" + self.unit)

    def group_result(self, expected):
        self.healthy()
        status, body = self.request("POST", "/hub/api/group-notify")
        if status != expected or (expected == 403 and json.loads(body).get("ok") is not False):
            raise RuntimeError(f"群通知入口的预期状态为 {expected}，实际为 {status}")


def check_identity(service, session, email, name, avatar=None):
    status, body = service.request("GET", "/hub/whoami", session=session)
    profile = json.loads(body)
    if status != 200 or (profile.get("role"), profile.get("email"), profile.get("name")) != ("visitor", email, name):
        raise RuntimeError("运行中的程序未识别原演练会话的身份")
    if avatar is not None and profile.get("avatar_url") != avatar:
        raise RuntimeError("新版未读取会话中的头像")


def exercise(release, bundle, root, service):
    state = root / "state"
    state.mkdir()
    (root / "empty.env").touch()
    (root / "apps").mkdir()
    lib = root / "lib"
    app = fixture_app(service.marker)
    data = {"apps": {app["id"]: app}}
    state_file = state / "state.json"
    state_file.write_bytes(release.dump(data))
    target = release.Target(lib, root / "index.html", state_file, root / "backups", service)
    target.home.write_bytes(target.render())
    target.check(bundle)
    database = state / "group-notices.sqlite3"
    try:
        service.start()
        service.group_result(404)
        pid = service.state("MainPID")
        backup = target.prepare(bundle)
        service.group_result(404)
        if not pid.isdecimal() or int(pid) <= 0 or service.state("MainPID") != pid:
            raise RuntimeError("预备份期间基线服务进程发生变化")
        if target.apply(bundle, backup=backup) != backup:
            raise RuntimeError("安装时未复用已核验的预备份")
        service.group_result(403)

        # 由已安装的新版会话实现生成测试登录态，重新启动以从持久化数据加载。
        service.stop()
        email, name = "session@example.invalid", "会话演练同事"
        avatar = "https://images.example.invalid/fixture.png"
        sessions = load("fixture_candidate_hubd", lib / "hubd.py").Sessions(state / "sessions.json")
        session = sessions.create(email, name, avatar_url=avatar)
        service.start()
        service.group_result(403)
        check_identity(service, session, email, name, avatar)

        if not database.is_file():
            raise RuntimeError("新版服务没有创建群通知数据库")
        store = load("installed_group_notices", lib / "group_notices.py").GroupNotices(database)
        source, owner, cid = "fixture-app", "owner@example.invalid", "fixture-cid"
        store.set_enabled(source, True)
        store.bind(source, owner, cid, "演练群")
        store.set_default(source, owner, cid)
        retry_id = "pre-delivery-rehearsal"
        receipt = store.send(source, owner, None, retry_id, "演练", "尚未投递", "/",
                             lambda *_: "retryable")
        if receipt.get("retryable") is not True:
            raise RuntimeError("没有生成可重试的未投递记录")

        # 用新版后的业务记录模拟新增上架。回切必须从当前 state 重建首页和健康信息。
        new_app = fixture_app("after-" + service.marker)
        data = json.loads(state_file.read_bytes())
        data["apps"][new_app["id"]] = new_app
        release.install(state_file, release.dump(data), 0o600)
        release.install(target.home, target.render())
        target.rollback(backup)
        service.group_result(404)
        check_identity(service, session, email, name)
        target.check_files(bundle)
        try:
            target.check(bundle)
        except ValueError as exc:
            if "历史群通知数据库" not in str(exc):
                raise
        else:
            raise RuntimeError("回切后重新升级不能直接接管旧群授权")
        health = json.loads(service.request("GET", "/hub/health")[1])
        if "/" + new_app["slug"] + "/" not in health or new_app["name"].encode() not in target.home.read_bytes():
            raise RuntimeError("旧版程序没有恢复读取新上架记录")
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT name,is_default FROM group_bindings WHERE source=? AND owner=? AND cid=?",
                             (source, owner, cid)).fetchone()
            access = db.execute("SELECT enabled FROM group_access WHERE source=?", (source,)).fetchone()
            retry_status = db.execute("SELECT status FROM group_dispatches WHERE request_id=?", (retry_id,)).fetchone()
        if retry_status != ("retryable",):
            raise RuntimeError("回切后无法保留新版的未投递记录")
        if row != ("演练群", 1) or access != (1,):
            raise RuntimeError("回切后群绑定或授权数据有变化")
    finally:
        service.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "candidate", "bundle"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    if sys.platform != "linux" or os.geteuid() != 0 or not Path("/run/systemd/system").is_dir():
        parser.error("请在独立的 Linux systemd 测试机以 root 运行")
    base, candidate = args.base.resolve(), args.candidate.resolve()
    release = load("fixture_release", candidate / "deploy/group-notice-release.py")
    bundle = release.read_bundle(args.bundle, args.sha256)
    def interrupted(_signal, _frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    with tempfile.TemporaryDirectory(prefix="group-notice-systemd-", dir="/var/tmp") as folder:
        root = Path(folder)
        prepare(release, base, candidate, bundle, root)
        service = IsolatedService(root)
        if service.state("LoadState") != "not-found":
            raise RuntimeError("生成的演练服务名已被使用")
        print("隔离演练", service.unit, "端口", service.port, flush=True)
        exercise(release, bundle, root, service)
    print("通过：不停服预备份、指定备份安装、群接口拒绝匿名请求、回切后沿用新版登录会话并保留新上架应用和群数据、清理演练实例")


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    main()
