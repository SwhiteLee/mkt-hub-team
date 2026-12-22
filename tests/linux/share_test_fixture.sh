# Share 的 systemd 测试共用，只清理本轮创建的资源。
set -euo pipefail
die() { echo "失败：$*" >&2; exit 1; }
LIB=/usr/local/lib/mkt-hub
UNITS=/etc/systemd/system
[[ $EUID == 0 ]] || die "请用 sudo bash 运行"
[[ ! -e $LIB/hubd.py && ! -L $LIB/hubd.py ]] || die "这台机器装着正式中枢，拒绝运行"
[[ -d /run/systemd/system && -f /sys/fs/cgroup/cgroup.controllers ]] || die "需要 systemd 和 cgroup v2 测试机"
# 两份测试共用系统启动器和素材根目录，不能一边测试、一边被另一份的 trap 收走。
exec {fixture_lock}</usr/local/lib
flock -n "$fixture_lock" || die "另一份 Share 测试正在运行"
HUB=$(cd "${1:?请给出 hub 目录}" && pwd)
[[ -f $HUB/hubd.py && -f $HUB/run-app ]] || die "hub 目录不完整"
export PYTHONPATH="$HUB" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
export SID="tlib$$" SLOW="tslow$$" FSTYPE="mkttest$$"
MOUNT_NAME=$(systemd-escape -p --suffix=mount "/mnt/hub-share/$SLOW")
WORK=$(mktemp -d /var/tmp/mkt-share-test-XXXXXXXX)
export WORK MKT_APPS_ROOT="$WORK/apps" MKT_STATE_DIR="$WORK/state"
declare -a apps=() users=() dirs=() fixture_files=()
launcher=0
helper=0
slow_owned=0
share_owned=0
rollback_hub_owned=0
cleanup() {
    local result=$? cleanup_failed=0
    trap - EXIT
    set +e
    if (( rollback_hub_owned )); then
        systemctl stop mkt-share-rollback-test.service || cleanup_failed=1
        rm -f "$UNITS/mkt-share-rollback-test.service" || cleanup_failed=1
    fi
    for aid in "${apps[@]}"; do
        systemctl stop "mkt-app-$aid.service" >/dev/null 2>&1
        rm -f "$UNITS/mkt-app-$aid.service" "$UNITS/.mkt-app-$aid.share-restart" || cleanup_failed=1
        systemctl reset-failed "mkt-app-$aid.service" >/dev/null 2>&1
    done
    if (( slow_owned )); then
        for name in "$MOUNT_NAME" "${MOUNT_NAME%.mount}.automount"; do
            systemctl disable --now "$name" >/dev/null 2>&1
            rm -f "$UNITS/$name"
            systemctl reset-failed "$name" >/dev/null 2>&1
        done
        if findmnt -rn -M "/mnt/hub-share/$SLOW" >/dev/null; then
            umount "/mnt/hub-share/$SLOW" || cleanup_failed=1
        fi
        [[ ! -d /mnt/hub-share/$SLOW ]] || rmdir "/mnt/hub-share/$SLOW" || cleanup_failed=1
    fi
    systemctl daemon-reload || cleanup_failed=1
    (( helper == 0 )) || rm -f "/sbin/mount.$FSTYPE"
    (( launcher == 0 )) || rm -f "$LIB/run-app"
    if (( share_owned )); then
        rm -f "/mnt/hub-share/$SID/sample"
        rmdir "/mnt/hub-share/$SID" || cleanup_failed=1
    fi
    for file in "${fixture_files[@]}"; do rm -f -- "$file" || cleanup_failed=1; done
    for ((i=${#dirs[@]}-1; i>=0; i--)); do rmdir "${dirs[i]}" || cleanup_failed=1; done
    for user in "${users[@]}"; do userdel "$user" || cleanup_failed=1; done
    rm -rf -- "$WORK" || cleanup_failed=1
    (( cleanup_failed == 0 )) || die "测试资源未全部清理，请检查上面的报错"
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
make_dir() {
    if [[ ! -d $1 ]]; then mkdir -m "$2" "$1"; dirs+=("$1"); fi
}
chmod 755 "$WORK"
mkdir -m 755 "$MKT_APPS_ROOT"
mkdir -m 700 "$MKT_STATE_DIR" "$WORK/config"
make_dir /data 755
make_dir "$LIB" 755
if [[ -e $LIB/run-app || -L $LIB/run-app ]]; then
    cmp -s "$HUB/run-app" "$LIB/run-app" || die "已有其他启动器，拒绝覆盖"
else
    launcher=1
    install -m 755 "$HUB/run-app" "$LIB/run-app"
fi
make_dir /mnt/hub-share 700
[[ $(stat -c '%u:%g:%a' /mnt/hub-share) == 0:0:700 ]] || die "测试素材根目录权限与中枢要求不符"
mkdir -m 755 "/mnt/hub-share/$SID"
share_owned=1
echo sample > "/mnt/hub-share/$SID/sample"
chmod 644 "/mnt/hub-share/$SID/sample"

new_app() {
    local aid=$1 port=$2 user=mktapp$2 unit="mkt-app-$1.service" base="$MKT_APPS_ROOT/$1"
    [[ $(systemctl show -p LoadState --value "$unit") == not-found &&
       ! -e "$UNITS/$unit" && ! -L "$UNITS/$unit" && ! -e "$UNITS/.${unit%.service}.share-restart" &&
       ! -e "/etc/mkt-hub/secrets/$aid.env" ]] || die "$aid 已被使用"
    if getent passwd "$user" >/dev/null || getent group "$user" >/dev/null; then die "$user 已存在"; fi
    python3 -c 'import socket, sys; s=socket.socket(); s.bind(("127.0.0.1",int(sys.argv[1])))' "$port"
    useradd --system --user-group --no-create-home --shell /usr/sbin/nologin "$user"
    users+=("$user")
    apps+=("$aid")
    install -d -m 755 "$base" "$base/release"
    install -d -m 700 -o "$user" -g "$user" "$base/tmp" "$base/data"
    cat > "$base/release/app.py" <<'PY'
import os
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

if Path("requires-old").exists() and "OLD_UNIT" not in os.environ:
    raise SystemExit("模拟旧配置能启动、新配置起不来")
child = subprocess.Popen(["sleep", "600"])
Path(os.environ["APP_DATA_DIR"], "child.pid").write_text(str(child.pid))

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(503 if Path("return-503").exists() else 200)
        self.end_headers()

HTTPServer(("127.0.0.1", int(os.environ["PORT"])), Handler).serve_forever()
PY
    chmod 644 "$base/release/app.py"
    python3 - "$aid" "$port" "${3:-}" <<'PY'
import os, sys
from pathlib import Path
import core, ops

aid, port, mode = sys.argv[1:]
st = core.State(Path(os.environ["MKT_STATE_DIR"], "state.json"))
app = dict(id=aid, name=aid, owner_email="test@example.invalid", owner_slug="tester",
           slug=aid, stage="live", type="python", port=int(port), status="live")
sid = os.environ["SID"]
if "share" in mode:
    app.update(shares=[sid], share_applied=[sid])
    st.data.setdefault("share_libs", {})[sid] = {"enabled": True, "name": sid}
    st.data.setdefault("share_grants", {})[core.share_key(app)] = {sid: {}}
st.data["apps"][aid] = app
st.save()
text = core.systemd_unit(app, str(ops.APPS_ROOT), shares=core.effective_shares(st.data, app))
if "old" in mode:
    text = "".join(line for line in text.splitlines(True) if not line.startswith("InaccessiblePaths="))
    text = text.replace("[Service]\n", "[Service]\nEnvironment=OLD_UNIT=yes\n")
(ops.UNIT_DIR / f"mkt-app-{aid}.service").write_text(text)
PY
}
pid() { systemctl show -p MainPID --value "mkt-app-$1.service"; }
read_share() {
    local main uid gid
    main=$(pid "$1") && [[ $main -gt 0 ]] || return 2
    uid=$(id -u "mktapp$2") && gid=$(id -g "mktapp$2") || return 2
    nsenter -t "$main" -m -- setpriv --reuid="$uid" --regid="$gid" --clear-groups cat "/share/$SID/sample"
}
