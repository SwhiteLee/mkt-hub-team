#!/bin/bash
# 只在 systemd 测试机运行：sudo bash tests/linux/s3b_share_extra_test.sh /path/to/hub
# 两个真实应用；挂载用本轮独有的 mount.<类型> 代替 NAS，无须联网或装 NFS。
source "$(dirname "$0")/share_test_fixture.sh"
export A=sxb-a$$ B=sxb-b$$
new_app "$A" 9255 share
new_app "$B" 9256 share
systemctl daemon-reload
systemctl start "mkt-app-$A" "mkt-app-$B"
for name in "$MOUNT_NAME" "${MOUNT_NAME%.mount}.automount"; do
    [[ $(systemctl show -p LoadState --value "$name") == not-found &&
       -z $(find "$UNITS" -name "$name" -print) ]] || die "$name 已存在"
done
[[ ! -e /mnt/hub-share/$SLOW && ! -L /mnt/hub-share/$SLOW ]] || die "慢库路径已存在"
slow_owned=1
[[ ! -e /sbin/mount.$FSTYPE && ! -L /sbin/mount.$FSTYPE ]] || die "测试挂载程序名被占用"
helper=1
cat > "/sbin/mount.$FSTYPE" <<EOF
#!/bin/sh
echo \$\$ > "$WORK/mount.pid"
exec /bin/sleep 300
EOF
chmod 755 "/sbin/mount.$FSTYPE"
export MKT_SHARE_EXPORTS="$WORK/share-exports.json"
echo '[{"server":"10.0.0.1","export":"/test"}]' > "$MKT_SHARE_EXPORTS"
export MOUNT_NAME
timeout -k 5 150 python3 - <<'PY'
import functools
import os
import signal
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import core, hubd, ops

a, b, sid, slow = (os.environ[k] for k in ("A", "B", "SID", "SLOW"))
work = Path(os.environ["WORK"])
state = Path(os.environ["MKT_STATE_DIR"])
name = os.environ["MOUNT_NAME"]
admin = {"email": "admin@example.invalid"}

def wait(predicate, seconds, failure):
    end = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() >= end:
            raise AssertionError(failure)
        time.sleep(.1)

def child_pid(aid):
    return int((ops.APPS_ROOT / aid / "data/child.pid").read_text())

def started(aid):
    return ops.health(9255 if aid == a else 9256, tries=1)

def launch():
    # 与 hubd.main 相同的 Server 构造入口：重新读磁盘、启动两个工作队列、执行 share_reconcile。
    return hubd.Server(("127.0.0.1", 0), state, None, dry=False)

def phase(srv, aid, expected):
    with hubd.LOCK:
        app = srv.state.app(aid)
        states = core.share_status(srv.state.data, app)
        return (not app.get("share_busy") and not app.get("share_uncertain")
                and not app.get("share_error") and not app.get("share_msg")
                and [(s["id"], s["state"]) for s in states] == [(sid, expected)])

def decide(srv, aid, action):
    with hubd.LOCK:
        revision = hubd.project_access.revisions(srv.state.data, srv.state.app(aid))["shares"]
        answer = hubd.Handler.share_decide(SimpleNamespace(server=srv), action, srv.state.app(aid),
                                           {"share": sid, "expected_revision": revision}, admin)
    assert answer["ok"], answer

def readable(aid, expected):
    port = 9255 if aid == a else 9256
    pid = ops._svc(aid, "MainPID")
    prefix = ["nsenter", "-t", pid, "-m", "--", "setpriv", f"--reuid=mktapp{port}",
              f"--regid=mktapp{port}", "--clear-groups"]
    path = f"/share/{sid}/sample"
    if expected:
        assert subprocess.check_output(prefix + ["cat", path]) == b"sample\n"
    else:
        subprocess.run(prefix + ["test", "!", "-r", path], check=True)
    assert ops._proc_shares(pid) == ([sid] if expected else [])

wait(lambda: started(a) and started(b), 10, "原应用没有启动")
readable(a, True)
readable(b, True)
old = [int(ops._svc(b, "MainPID")), child_pid(b)]
assert all(Path(f"/proc/{p}").exists() for p in old)
child = os.fork()
if child == 0:
    signal.alarm(40)
    srv = launch()
    wait(lambda: phase(srv, a, "active") and phase(srv, b, "active"), 15, "启动复核未完成")
    original_stop = ops._stop_checked
    def crash_after_stop(svc, *args, **kwargs):
        original_stop(svc, *args, **kwargs)
        if svc == f"mkt-app-{b}":
            # 真正的撤权 worker 已落盘、已停旧服务组，尚未启动替代进程。
            os.kill(os.getpid(), signal.SIGKILL)
    ops._stop_checked = crash_after_stop
    decide(srv, b, "share_revoke")
    signal.pause()
    os._exit(1)

_, status = os.waitpid(child, 0)
assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, status
disk = core.State(state / "state.json")
assert disk.app(b)["share_busy"] and sid in disk.app(b)["share_uncertain"]
assert sid not in core.share_grants(disk.data, disk.app(b))
assert ops._restart_marker(b).exists() and not ops._still_running(f"mkt-app-{b}")
srv = launch()
wait(lambda: phase(srv, a, "active") and phase(srv, b, "pending"), 25, "重启后撤权状态未收敛")
assert started(b) and not ops._restart_marker(b).exists()
readable(a, True)
readable(b, False)
assert all(not Path(f"/proc/{p}").exists() for p in old), old
print("通过  撤权途中杀掉中枢后，A 可读、B 不可读，B 旧主进程和子进程已退出")

# 仅替换测试库的文件系统类型。启用开机项、挂载、超时后的停止/清理全部走真实 systemd。
render = core.share_mount_unit
def slow_unit(lib):
    assert lib["id"] == slow
    return render(lib).replace("Type=nfs\n", f"Type={os.environ['FSTYPE']}\n")

with patch.object(core, "share_mount_unit", slow_unit), \
     patch.object(ops, "share_mount", functools.partial(ops.share_mount, timeout=24)):
    handler = object.__new__(hubd.Handler)
    handler.server = srv
    with hubd.LOCK:
        answer = handler.share_lib_action("share_lib_add", {"name": "慢库", "share": slow,
                                          "server": "10.0.0.1", "export": "/test"}, admin)
    assert answer["ok"], answer
    marker = work / "mount.pid"
    wait(lambda: marker.exists() and marker.read_text().strip(), 12, "挂载程序没有运行")
    helper_pid = int(marker.read_text())
    boot_link = ops.UNIT_DIR / "remote-fs.target.wants" / name
    assert boot_link.is_symlink() and (ops.UNIT_DIR / name).is_file()
    start = time.monotonic()
    decide(srv, a, "share_revoke")
    wait(lambda: phase(srv, a, "pending"), 15, "慢挂载挡住了另一个应用的撤权")
    elapsed = time.monotonic() - start
    readable(a, False)
    assert elapsed < 15 and Path(f"/proc/{helper_pid}").exists()
    with hubd.LOCK:
        assert srv.state.data["share_libs"][slow]["mounting"]
    def cleaned():
        with hubd.LOCK:
            lib = srv.state.data["share_libs"][slow]
            return not lib.get("mounting") and not lib["enabled"] and not lib.get("cleanup")
    wait(cleaned, 60, "挂载超时后没有清理完")
    assert "TimeoutExpired" in srv.state.data["share_libs"][slow]["mount_error"]
    assert not Path(f"/proc/{helper_pid}").exists()
    print(f"通过  挂载仍卡住时，另一个应用已在 {elapsed:.1f} 秒内完成撤权")
PY
if findmnt -rn -M "/mnt/hub-share/$SLOW"; then die "还有真实挂载"; else [[ $? == 1 ]] || die "无法查询挂载表"; fi
[[ ! -e /mnt/hub-share/$SLOW ]] || die "挂载目录残留"
for name in "$MOUNT_NAME" "${MOUNT_NAME%.mount}.automount"; do
    [[ -z $(find "$UNITS" /run/systemd/system -name "$name" -print) ]] || die "$name 文件或开机链接残留"
    [[ $(systemctl show -p LoadState --value "$name") == not-found ]] || die "$name 仍已加载"
done
echo "通过  超时后无挂载、挂载配置、自动挂载配置或开机项残留"
