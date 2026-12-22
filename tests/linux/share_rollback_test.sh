#!/bin/bash
# 专用 systemd 测试机：sudo bash tests/linux/share_rollback_test.sh /path/to/hub
source "$(dirname "$0")/share_test_fixture.sh"
deploy=$(cd "$(dirname "$0")/../../deploy" && pwd)
export MKT_REGEN_TEST_HUB="$HUB" MKT_REGEN_TEST_CONFIG="$WORK/config"
export MKT_ROLLBACK_TEST_HUB="$WORK/installed"
export PYTHONPATH="$deploy:$PYTHONPATH"
hubunit=mkt-share-rollback-test.service
bk=$WORK/deploy-backup
a=roll-a$$; b=roll-b$$
mountpath="/mnt/hub-share/$SLOW"
auto=${MOUNT_NAME%.mount}.automount

# 撤回会处理整个素材根目录和全部应用。发现测试之外的资源就先停。
python3 - <<'PY'
import share_rollback as r
if any(r.mount_plan()) or any(r.UNITS.glob("mkt-app-*.service")):
    raise SystemExit("请使用没有其他应用或 Share 挂载配置的专用测试机")
PY
for name in "$hubunit" "$MOUNT_NAME" "$auto"; do
    [[ $(systemctl show -p LoadState --value "$name") == not-found &&
       ! -e $UNITS/$name && ! -L $UNITS/$name ]] || die "$name 已存在"
done
[[ ! -e $mountpath && ! -L $mountpath ]] || die "$mountpath 已存在"
mkdir -p "$bk/lib" "$bk/app-units" "$MKT_ROLLBACK_TEST_HUB"
cp "$HUB"/*.py "$HUB/run-app" "$bk/lib/"
# 用两个可识别的服务进程替身验证停新、换目录、启旧，避免启动真实中枢的后台任务。
cat > "$bk/lib/hubd.py" <<'PY'
from pathlib import Path
import time
Path(__file__).resolve().parents[1].joinpath("booted").write_text("old")
time.sleep(600)
PY
cp -a "$bk/lib/." "$MKT_ROLLBACK_TEST_HUB/"
sed -i 's/"old"/"new"/' "$MKT_ROLLBACK_TEST_HUB/hubd.py"
touch "$MKT_ROLLBACK_TEST_HUB/new-only"
rollback_hub_owned=1
cat > "$UNITS/$hubunit" <<EOF
[Service]
ExecStart=/usr/bin/python3 -B $MKT_ROLLBACK_TEST_HUB/hubd.py
EOF
new_app "$a" 9257 old
new_app "$b" 9258 old
cp "$UNITS/mkt-app-$a.service" "$UNITS/mkt-app-$b.service" "$bk/app-units/"
systemctl daemon-reload
systemctl start "mkt-app-$a.service"
python3 "$deploy/share-regen-units"
backups=("$MKT_REGEN_TEST_CONFIG"/unit-backup-*)
[[ ${#backups[@]} == 1 && -d ${backups[0]} ]] || die "需要本次重建的备份"
rb() { bash "$deploy/share-rollback.sh" "$@" "$bk" "${backups[0]}"; }
for aid in "$a" "$b"; do
    name=mkt-app-$aid.service
    cmp "$bk/app-units/$name" "${backups[0]}/$name"
    if cmp -s "$UNITS/$name" "$bk/app-units/$name"; then die "$name 没有经历重建"; fi
done

# 本地 bind 挂载，无须联网或安装 NFS。再给 A 真实绑定，覆盖卸载连带停应用的路径。
slow_owned=1
mkdir -m 755 "$WORK/library"
echo material > "$WORK/library/sample"
cat > "$UNITS/$MOUNT_NAME" <<EOF
# 由中枢生成，测试素材库
[Mount]
What=$WORK/library
Where=$mountpath
Type=none
Options=bind
[Install]
WantedBy=remote-fs.target
EOF
cat > "$UNITS/$auto" <<EOF
# 由中枢生成，测试自动挂载
[Automount]
Where=$mountpath
[Install]
WantedBy=remote-fs.target
EOF
systemctl daemon-reload
systemctl enable "$auto" "$MOUNT_NAME"
systemctl start "$auto" "$MOUNT_NAME"
[[ $(cat "$mountpath/sample") == material ]] || die "假库没有挂上"
python3 - "$a" "$SLOW" <<'PY'
import os, sys
from pathlib import Path
import core, ops
aid, sid = sys.argv[1:]
s = core.State(Path(os.environ["MKT_STATE_DIR"], "state.json"))
a = s.data["apps"][aid]
a["shares"] = [sid]
s.data.setdefault("share_libs", {})[sid] = {"enabled": True}
s.data.setdefault("share_grants", {})[core.share_key(a)] = {sid: {}}
s.save()
ok, msg, seen = ops.apply_shares(a, [sid])
if not ok or seen != [sid]:
    raise SystemExit(msg)
PY
systemctl start "$hubunit"
for _ in {1..30}; do [[ -s $WORK/booted ]] && break; sleep .1; done
[[ $(cat "$WORK/booted") == new ]] || die "模拟的新中枢没有运行"
pid_a=$(pid "$a")
child=$(cat "$MKT_APPS_ROOT/$a/data/child.pid")
snapshot() {
    for name in "$hubunit" "$MOUNT_NAME" "$auto" "mkt-app-$a.service" "mkt-app-$b.service"; do
        systemctl show -p ActiveState -p InvocationID -p MainPID "$name"
        stat -c '%i %y %z %a' "$UNITS/$name"
        sha256sum "$UNITS/$name"
    done
    find "$bk" "$MKT_ROLLBACK_TEST_HUB" "${backups[0]}" -printf '%p %i %T@ %m\n' | sort
    sha256sum "$MKT_STATE_DIR/state.json" "$MKT_ROLLBACK_TEST_HUB/hubd.py"
    for name in "$MOUNT_NAME" "$auto"; do readlink "$UNITS/remote-fs.target.wants/$name"; done
    awk -v p="$mountpath" '$5 == p' /proc/self/mountinfo
}
snapshot > "$WORK/before"
rb --dry-run
snapshot > "$WORK/after"
cmp "$WORK/before" "$WORK/after" || die "预览改变了配置、挂载或进程"
echo "通过  撤回预览不改文件、服务、进程或挂载"

state_before=$(sha256sum "$MKT_STATE_DIR/state.json")
rb
for aid in "$a" "$b"; do
    name=mkt-app-$aid.service
    cmp "$UNITS/$name" "${backups[0]}/$name"
done
python3 -c 'import share_rollback as r; assert not any(r.mount_plan()), "挂载、配置或开机项有残留"'
for name in "$MOUNT_NAME" "$auto"; do
    [[ ! -L $UNITS/remote-fs.target.wants/$name && ! -e $UNITS/$name ]] || die "$name 残留"
done
[[ ! -e /proc/$pid_a && ! -e /proc/$child && $(pid "$a") -gt 0 ]] || die "A 的进程未换干净"
systemctl is-active --quiet "mkt-app-$a.service" && [[ $(pid "$b") == 0 ]] || die "应用运行状态不对"
[[ $(systemctl show -p ActiveState --value "mkt-app-$b.service") == inactive ]] || die "B 被拉起"
python3 -c 'import http.client; c=http.client.HTTPConnection("127.0.0.1",9257,timeout=3); c.request("GET","/"); assert c.getresponse().status == 200'
cmp "$bk/lib/hubd.py" "$MKT_ROLLBACK_TEST_HUB/hubd.py"
[[ ! -e $MKT_ROLLBACK_TEST_HUB/new-only && $(cat "$WORK/booted") == old ]] || die "未切回旧中枢"
[[ $(sha256sum "$MKT_STATE_DIR/state.json") == "$state_before" ]] || die "撤回改了业务状态"
echo "通过  应用配置逐字节恢复，挂载和开机项清除，A 换进程且 HTTP 200，B 保持停止，旧中枢已启动"
