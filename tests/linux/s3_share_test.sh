#!/bin/bash
# Share 素材 S3：用真实 systemd 验证 ops.apply_shares / ops.deploy 改服务配置、重启、核实、退回。只在测试机跑。
# 用法：sudo bash tests/linux/s3_share_test.sh /path/to/hub
# 库用本地目录代替 NFS（S2 已经验过真 NFS），这里只验“放进/撤出/退回”的逻辑。
# 查的事：
#   1. 批准一个库 → 应用重启，进程里只看得到这个库，能读
#   2. 再加一个 → 两个都在；撤回一个 → 新进程里看不到被撤的库
#   3. 加一个“挂不上”的库 → 应用起不来 → 自动退回原来的库，应用照常在跑，返回失败
#   4. 过期的任务（still 为假）→ 什么都不改
#   5. 应用没在跑 → 只改配置，不拉起
#   6. 发布新版本起不来 → 代码和服务配置一起退回（不会让旧代码带着新库跑）
set -uo pipefail
HUB="${1:?请给出 hub 目录}"
if [ -e /usr/local/lib/mkt-hub/hubd.py ]; then echo "这台机器装着中枢，像是正式机，拒绝运行"; exit 2; fi
export MKT_APPS_ROOT=/data/s3test-apps
LIB=/usr/local/lib/mkt-hub
APP=s3app; PORT=9197; UNIT=/etc/systemd/system/mkt-app-$APP.service
PASS=0; FAIL=0
ok()  { echo "  通过  $1"; PASS=$((PASS+1)); }
bad() { echo "  失败  $1"; FAIL=$((FAIL+1)); }
PY() { (cd "$HUB" && python3 -c "
import ops, core, json
app={'id':'$APP','owner_slug':'tester','slug':'$APP','stage':'live','type':'python','port':$PORT}
$1"); }
cleanup() {
  systemctl stop "mkt-app-$APP" 2>/dev/null; systemctl disable "mkt-app-$APP" 2>/dev/null; rm -f "$UNIT"
  systemctl daemon-reload; systemctl reset-failed "mkt-app-$APP" 2>/dev/null
  rm -rf "$MKT_APPS_ROOT" /mnt/hub-share/s3a /mnt/hub-share/s3b; rmdir /mnt/hub-share 2>/dev/null
  rm -f /etc/mkt-hub/secrets/$APP.env
  if [ -f "$LIB/.s3test" ]; then rm -rf "$LIB"; elif [ -f "$LIB/run-app.s3bak" ]; then mv -f "$LIB/run-app.s3bak" "$LIB/run-app"; fi
  [ -f /data/.s3test ] && rm -rf /data
  U=$(PY "print(core.app_user(app))" 2>/dev/null); [ -n "$U" ] && userdel "$U" 2>/dev/null
  true
}
trap cleanup EXIT
cleanup

[ -d /data ] || { mkdir /data; touch /data/.s3test; }
if [ -d "$LIB" ]; then [ -f "$LIB/run-app" ] && cp -p "$LIB/run-app" "$LIB/run-app.s3bak"; else mkdir -p "$LIB"; touch "$LIB/.s3test"; fi
# 测试用启动程序：发布包里有 broken 就直接退出（模拟新版本起不来），否则开个网页服务
cat > "$LIB/run-app" <<'EOF'
#!/bin/sh
[ -e ./broken ] && { echo "坏版本，起不来"; exit 1; }
sleep 600 &
echo "$!" > "$APP_DATA_DIR/test-child.pid"
exec python3 -m http.server "$PORT" --bind 127.0.0.1 --directory /tmp
EOF
chmod 755 "$LIB/run-app"
install -d -m 700 /mnt/hub-share; install -d -m 755 /mnt/hub-share/s3a /mnt/hub-share/s3b
echo A > /mnt/hub-share/s3a/a.txt; echo B > /mnt/hub-share/s3b/b.txt; chmod 644 /mnt/hub-share/s3*/*.txt

STAGE=$(mktemp -d); echo 'print(1)' > "$STAGE/app.py"
PY "import pathlib; print(ops.deploy(app, pathlib.Path('$STAGE'), shares=[]))" | grep -q True && ok "初次发布成功（不带库）" || bad "初次发布失败"
pid() { systemctl show -p MainPID --value "mkt-app-$APP"; }
inside() { PY "print(ops._proc_shares('$(pid)'))"; }
APP_USER=$(PY "print(core.app_user(app))")
APP_UID=$(id -u "$APP_USER") || exit 1
APP_GID=$(id -g "$APP_USER") || exit 1
canread() { nsenter -t "$(pid)" -m -- setpriv --reuid="$APP_UID" --regid="$APP_GID" --clear-groups cat "$1" >/dev/null 2>&1; }
apply() { PY "print(json.dumps(ops.apply_shares(app, $1), ensure_ascii=False))"; }

echo "== 1 批准一个库"
P0=$(pid); R=$(apply "['s3a']"); echo "    $R"
echo "$R" | grep -q '^\[true' && [ "$(inside)" = "['s3a']" ] && [ "$(pid)" != "$P0" ] && ok "应用重启了，进程里只有 s3a" || bad "结果不对：$(inside)"
canread /share/s3a/a.txt && ok "应用能读 /share/s3a" || bad "应用读不到 /share/s3a"
grep -q "HUB_SHARE_S3A=/share/s3a" "$UNIT" && ok "服务配置里带了 HUB_SHARE_S3A" || bad "没有 HUB_SHARE_S3A 环境变量：$(grep Environment= $UNIT)"

echo "== 2 加一个、再撤一个"
R=$(apply "['s3a','s3b']"); [ "$(inside)" = "['s3a', 's3b']" ] && ok "两个库都在" || bad "加库后：$R / $(inside)"
P1=$(pid)
CHILD=$(cat "$MKT_APPS_ROOT/$APP/data/test-child.pid")
[ -n "$CHILD" ] && [ -e "/proc/$CHILD" ] || bad "撤回前找不到测试子进程"
R=$(apply "['s3a']")
echo "$R" | grep -q '^\[true' && [ "$(inside)" = "['s3a']" ] && [ "$(pid)" != "$P1" ] && ok "撤回后新进程里看不到 s3b" || bad "撤回后：$R / $(inside)"
canread /share/s3b/b.txt && bad "撤回后还能读 s3b" || ok "撤回后读不到 s3b"
[ -e /proc/$P1 ] && bad "旧进程还活着" || ok "旧进程已退出"
[ -n "$CHILD" ] && [ ! -e "/proc/$CHILD" ] && ok "撤回后旧子进程已退出" || bad "无法确认旧子进程已退出"

echo "== 3 加一个挂不上的库"
R=$(apply "['s3a','s3gone']"); echo "    $(echo "$R" | head -c 200)"
echo "$R" | grep -q '^\[false' && echo "$R" | grep -q '\["s3a"\]\]$' && ok "返回失败，实际生效的是原来的 s3a" || bad "返回不对：$R"
systemctl is-active --quiet "mkt-app-$APP" && [ "$(inside)" = "['s3a']" ] && ok "应用照常在跑，带着 s3a" || bad "应用没恢复：$(systemctl is-active mkt-app-$APP) $(inside)"
grep -q s3gone "$UNIT" && bad "服务配置里还留着 s3gone" || ok "服务配置已退回"

echo "== 4 过期任务"
B=$(md5sum < "$UNIT"); P2=$(pid)
R=$(PY "print(ops.apply_shares(app, [], still=lambda: False))")
[ "$R" = "None" ] && [ "$(md5sum < "$UNIT")" = "$B" ] && [ "$(pid)" = "$P2" ] && ok "什么都没改" || bad "过期任务改了东西：$R"

echo "== 5 应用没在跑"
systemctl stop "mkt-app-$APP"
R=$(apply "['s3b']")
echo "$R" | grep -q '^\[true' && grep -q "s3b:/share/s3b" "$UNIT" && ! systemctl is-active --quiet "mkt-app-$APP" && ok "只改了配置，没拉起" || bad "没在跑时：$R"
systemctl start "mkt-app-$APP"; sleep 2; [ "$(inside)" = "['s3b']" ] && ok "下次启动时生效" || bad "启动后：$(inside)"

echo "== 6 新版本起不来：代码和配置一起退"
PY "import pathlib; print(ops.deploy(app, pathlib.Path('$STAGE'), shares=['s3a']))" | grep -q True || bad "带 s3a 发布失败"
touch "$STAGE/broken"
R=$(PY "
import pathlib
try: ops.deploy(app, pathlib.Path('$STAGE'), shares=['s3a','s3b']); print('居然成功')
except core.Refuse as e: print('拒绝', str(e)[:60])" 2>&1)
echo "    $R"
echo "$R" | grep -q "已经退回" && ok "发布失败并说明已退回" || bad "发布结果：$R"
grep -q s3b "$UNIT" && bad "服务配置里留下了新库 s3b" || ok "服务配置退回到只有 s3a"
[ -e "$MKT_APPS_ROOT/$APP/release/broken" ] && bad "坏代码留下了" || ok "代码退回旧版"
sleep 2; systemctl is-active --quiet "mkt-app-$APP" && [ "$(inside)" = "['s3a']" ] && ok "旧版本带着 s3a 照常在跑" || bad "退回后：$(systemctl is-active mkt-app-$APP) $(inside)"
rm -rf "$STAGE"

echo "== 7 停止要核实真的停了"
P3=$(pid)
R=$(PY "ops.stop(app); print('stopped')" 2>&1)
[ "$R" = "stopped" ] && ! systemctl is-active --quiet "mkt-app-$APP" && [ ! -e "/proc/$P3" ] && ok "停掉了，旧进程已退出" || bad "停止结果：$R / $(systemctl is-active mkt-app-$APP)"
R=$(PY "ops.stop(app); print('stopped')" 2>&1)
[ "$R" = "stopped" ] && ok "已经停了再停一次也不报错" || bad "重复停止：$R"

echo "== 结果：通过 $PASS，失败 $FAIL"
[ "$FAIL" -eq 0 ]
