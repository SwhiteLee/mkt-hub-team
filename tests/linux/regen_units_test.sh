#!/bin/bash
# 只在 systemd 测试机运行：sudo bash tests/linux/regen_units_test.sh /path/to/hub
source "$(dirname "$0")/share_test_fixture.sh"
export MKT_REGEN_TEST_HUB="$HUB" MKT_REGEN_TEST_CONFIG="$WORK/config"
tool="$(dirname "$0")/../../deploy/share-regen-units"
regen() { python3 "$tool" "$@"; }
a=reg-a$$; b=reg-b$$; c=reg-c$$; d=reg-d$$
new_app "$a" 9251 old-share
new_app "$b" 9252 old
new_app "$c" 9253 old
new_app "$d" 9254 old
unit() { echo "$UNITS/mkt-app-$1.service"; }
for aid in "$a" "$b" "$c" "$d"; do cp "$(unit "$aid")" "$WORK/$aid.old"; done
touch "$MKT_APPS_ROOT/$a/release/return-503" "$MKT_APPS_ROOT/$c/release/requires-old"
systemctl daemon-reload
systemctl start "mkt-app-$a" "mkt-app-$c"
http_code() {
    python3 - "$1" <<'PY'
import sys, time, urllib.error, urllib.request
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for _ in range(30):
    try:
        with opener.open("http://127.0.0.1:" + sys.argv[1], timeout=1) as r:
            print(r.status)
        break
    except urllib.error.HTTPError as r:
        print(r.code)
        break
    except OSError:
        time.sleep(.2)
else:
    sys.exit("测试应用没有 HTTP 响应")
PY
}
[[ $(http_code 9251) == 503 && $(http_code 9253) == 200 ]] || die "旧配置启动失败"
old_a=$(pid "$a"); old_c=$(pid "$c")
snapshot() {
    for aid in "$a" "$b" "$c" "$d"; do
        sha256sum "$(unit "$aid")"
        stat -c '%i %y %z %a' "$(unit "$aid")"
        systemctl show -p ActiveState -p InvocationID -p MainPID "mkt-app-$aid"
    done
    sha256sum "$MKT_STATE_DIR/state.json"
    find "$WORK/config" -mindepth 1 -print | sort
}
snapshot > "$WORK/before"
regen --dry-run > "$WORK/diff"
grep -q '^+InaccessiblePaths=.*-/mnt' "$WORK/diff" || die "预览没有隔离差异"
snapshot > "$WORK/after"
cmp "$WORK/before" "$WORK/after" || die "预览改变了文件或应用状态"
echo "通过  预览不改文件、进程、备份或状态"

regen --only "$a"
[[ $(pid "$a") != "$old_a" && ! -e /proc/$old_a && $(http_code 9251) == 503 ]] || die "旧进程或 HTTP 核实失败"
grep -q '^InaccessiblePaths=.*-/mnt' "$(unit "$a")" || die "新隔离没写入"
grep -Fqx "BindReadOnlyPaths=/mnt/hub-share/$SID:/share/$SID:norbind" "$(unit "$a")" || die "绑定缺失"
tr '\0' '\n' < "/proc/$(pid "$a")/environ" | grep -Fx "HUB_SHARE_${SID^^}=/share/$SID" >/dev/null || die "进程里缺少环境变量"
[[ $(read_share "$a" 9251) == sample ]] || die "应用读不到已批准的库"
cmp "$WORK/$a.old" "$WORK"/config/unit-backup-*/"mkt-app-$a.service"
for aid in "$b" "$c" "$d"; do cmp "$(unit "$aid")" "$WORK/$aid.old"; done
echo "通过  单个应用换进程、保留素材绑定和环境变量，503 也算端口有应答"

regen --only "$b"
grep -q '^InaccessiblePaths=.*-/mnt' "$(unit "$b")" || die "停止应用没重建"
[[ $(pid "$b") == 0 && $(systemctl show -p ActiveState --value "mkt-app-$b") == inactive ]] || die "停止应用被拉起"
echo "通过  原来停止的应用仍然停止"

if regen > "$WORK/failure" 2>&1; then die "坏应用竟然通过"; fi
cat "$WORK/failure"
grep -F "$c：" "$WORK/failure" | grep -q '已恢复旧配置' || die "失败没有定位到预期应用或未核实恢复"
cmp "$(unit "$c")" "$WORK/$c.old"
cmp "$(unit "$d")" "$WORK/$d.old"
[[ ! -e /proc/$old_c && $(pid "$c") -gt 0 && $(http_code 9253) == 200 ]] || die "旧版没有恢复"
[[ $(pid "$d") == 0 && -z $(find "$WORK/config" -name "mkt-app-$d.service" -print) ]] || die "失败后还处理了后面的应用"
echo "通过  失败应用恢复原配置并可访问，后续应用未动"
