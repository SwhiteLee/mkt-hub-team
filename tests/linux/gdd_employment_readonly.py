"""仅限中枢专用 testvm：使用临时进程身份及挂载，测试结束自动回收。"""
import fcntl
import contextlib
import json
import os
import select
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import gdd_employment as feed
import dingtalk
import hubd


def write(path, value):
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    path.chmod(0o600)
    return raw


def expect_line(proc, wanted):
    if not select.select([proc.stdout], [], [], 12)[0] or proc.stdout.readline().strip() != wanted:
        raise RuntimeError(f"临时应用没有确认 {wanted}")


PROBE = """
import json, os, sys
from pathlib import Path
path = Path('/tmp/hub-directory/_gdd_employment.json')
assert os.geteuid() != 0 and os.statvfs(path.parent).f_flag & os.ST_RDONLY
print('mounted', flush=True)
assert sys.stdin.readline().strip() == 'published'
assert json.loads(path.read_bytes())['people'][0]['email'] == 'user@example.invalid'
try:
    path.open('ab').close()
except OSError:
    pass
else:
    raise AssertionError('测试应用可以写入')
print('read-only', flush=True)
assert sys.stdin.readline().strip() == 'revoked'
assert not path.exists()
print('withdrawn', flush=True)
"""



def publish_fixture(root):
    def fetch(method, url, body=None, headers=None):
        if "oauth2/accessToken" in url:
            return 200, {"accessToken": "fixture"}
        if "/auth/scopes?" in url:
            return 200, {"errcode": 0, "auth_org_scopes": {"authed_dept": [1]}}
        if "/department/listsub?" in url:
            result = []
        elif "/user/list?" in url:
            result = {"has_more": False, "list": [{"userid": "fixture", "org_email": "user@example.invalid"},
                                                 {"userid": "manual-fixture", "org_email": ""}]}
        else:
            raise AssertionError("意外的外部请求")
        return 200, {"errcode": 0, "result": result}
    ding = dingtalk.DingTalk("fixture", "fixture", "fixture-company", "", fetch)
    hubd.configure_employment(SimpleNamespace(ding=ding, state_dir=root), enabled=True)
    ding.directory()
    proof = json.loads((ding.employment_folder / "attestation.json").read_bytes())
    assert (proof["company_count"], proof["count"], proof["unmatched_count"]) == (2, 1, 1)
    return proof


@contextlib.contextmanager
def watch_service(root):
    # 使用正式单元的权限、命令参数和 ExecStopPost，仅替换到测试实例的路径和依赖名。
    repo = Path(__file__).resolve().parents[2]
    hub = "mkt-gdd-hub-fixture-" + str(os.getpid())
    name = "mkt-gdd-watch-fixture-" + str(os.getpid()) + ".service"
    unit = Path("/run/systemd/system") / name
    lib = root / "lib"
    lib.mkdir(mode=0o700)
    for module in (repo / "hub").glob("*.py"):
        shutil.copyfile(module, lib / module.name)
    shutil.copyfile(repo / "tools/gdd_employment.py", lib / "gdd_employment.py")
    entry = root / "fixture_paths.py"
    entry.write_text(
        "import sys\nfrom pathlib import Path\n" +
        f"sys.path.insert(0, {str(lib)!r})\n" +
        "import gdd_employment as f\nroot = Path(__file__).parent\n" +
        "f.STATE_DIR = f.PRIVATE = root\nf.APPROVAL = root/'grant.json'\n" +
        "f.SOURCE = root/f.employment_source.FOLDER\nf.OUTPUT = root/'export'\nsys.exit(f.main())\n")
    contents = (repo / "deploy/mkt-gdd-employment.service").read_text()
    contents = contents.replace("mkt-hub.service", hub + ".service").replace(
        "/usr/local/lib/mkt-hub/gdd_employment.py", str(entry)).replace(
        "StateDirectory=mkt-hub/gdd-employment", "ReadWritePaths=" + str(root))
    assert not unit.exists()
    subprocess.run(["systemd-run", "--quiet", "--collect", "--unit", hub,
                    "-p", "RuntimeMaxSec=90", "/usr/bin/sleep", "90"], check=True)
    try:
        unit.write_text(contents)
        subprocess.run(["systemctl", "daemon-reload"], check=True)
        subprocess.run(["systemctl", "start", name], check=True)
        yield hub
    finally:
        subprocess.run(["systemctl", "stop", name, hub], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        unit.unlink(missing_ok=True)
        subprocess.run(["systemctl", "daemon-reload"], check=True)


def wait_published(path, present):
    until = time.monotonic() + 8
    while path.exists() != present and time.monotonic() < until:
        time.sleep(0.1)
    assert path.exists() == present, "测试服务未按时发布或撤回"


def run(root):
    import grp
    # 不读取真实钉钉、应用或中枢配置。
    port = 9186
    group = f"mktapp{port}"
    try:
        grp.getgrnam(group)
    except KeyError:
        pass
    else:
        raise RuntimeError("测试身份已在使用")
    unit = f"mkt-gdd-readonly-test-{os.getpid()}"
    output = root / "export"
    proof = publish_fixture(root)
    output.mkdir(mode=0o750)
    app = dict(id=feed.APP_ID, slug=feed.APP_ID, stage="live", status="listed", type="python",
               port=port, owner_email="owner@example.invalid")
    state, approval = root / "state.json", root / "grant.json"
    write(state, {"apps": {feed.APP_ID: app}, "admins": []})
    write(approval, dict(app_id=feed.APP_ID, owner_email=app["owner_email"], port=port, approved=True,
                         source_id=proof["source_id"], scope_id=proof["scope_id"]))
    cmd = ["systemd-run", "--quiet", "--collect", "--pipe", "--wait", "--unit", unit,
           "-p", "RuntimeMaxSec=60", "-p", "PrivateNetwork=yes", "-p", "DynamicUser=yes",
           "-p", "User=" + group, "-p", "TemporaryFileSystem=/tmp",
           "-p", f"BindReadOnlyPaths={output}:/tmp/hub-directory", "/usr/bin/python3", "-B", "-c", PROBE]
    try:
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1) as proc, watch_service(root) as hub:
            expect_line(proc, "mounted")
            file = output / feed.OUTPUT_NAME
            wait_published(file, True)
            assert stat.S_IMODE(file.stat().st_mode) == 0o640
            assert (file.stat().st_uid, file.stat().st_gid) == (0, grp.getgrnam(group).gr_gid)
            other = subprocess.run(["runuser", "-u", "nobody", "--", "test", "-r", str(file)])
            assert other.returncode == 1
            proc.stdin.write("published\n")
            proc.stdin.flush()
            expect_line(proc, "read-only")
            saved_grant = approval.read_bytes()
            approval.unlink()
            wait_published(file, False)
            approval.write_bytes(saved_grant)
            approval.chmod(0o600)
            wait_published(file, True)
            subprocess.run(["systemctl", "stop", hub], check=True)
            wait_published(file, False)
            proc.stdin.write("revoked\n")
            proc.stdin.flush()
            expect_line(proc, "withdrawn")
            assert proc.wait(timeout=10) == 0
    finally:
        subprocess.run(["systemctl", "stop", unit], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("PASS: root:应用组 0640、挂载只读、其他账号不可读、原进程可见撤回")


if __name__ == "__main__":
    if os.geteuid() or socket.gethostname() != "testvm" or Path("/usr/local/lib/mkt-hub/hubd.py").exists():
        sys.exit("只允许专用虚拟机 testvm；未开始")
    # 与既有 tests/linux/share_test_fixture.sh 使用同一 inode 上的互斥锁。
    lock = os.open("/usr/local/lib", os.O_RDONLY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    with tempfile.TemporaryDirectory(prefix="mkt-gdd-fixture-", dir="/run") as work:
        run(Path(work))
