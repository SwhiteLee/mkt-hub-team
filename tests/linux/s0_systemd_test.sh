#!/bin/bash
# S0 / S0.1 门禁服务的“启动顺序 / 重载 / 撤掉 / 恢复”实测（只在测试机跑，要 root + systemd + nftables）。
# 用法：sudo bash tests/linux/s0_systemd_test.sh /path/to/hub
# 查的事（S0.1：用户 11-27 定 1a，门禁出错不拦应用；管理页一键撤掉/恢复）：
#   1. 应用启动时会自动先把门禁拉起来
#   2. reload 门禁不会重启应用
#   3. restart 门禁也不会重启应用（应用对门禁是 Wants）
#   4. 门禁起不来时，应用照常启动，管理页状态显示 alarm
#   5. 管理页“撤掉门禁”（ops.guard_set False）：应用不停，规则删掉；之后发布(guard.py)、reload、restart 都不会装回
#   6. 撤掉时把“开机自启但没在跑”的应用拉起来
#   7. 管理页“恢复门禁”：规则回来，应用不重启
#   8. deploy/guard-off.sh（管理页打不开时的后路）同样效果，并且出错会报失败
set -uo pipefail
HUB="${1:?请给出 hub 目录}"
LIB=/usr/local/lib/mkt-hub
DROP=/etc/systemd/system/mkt-app-.service.d
OFF=/etc/mkt-hub/guard.off
if [ -e "$LIB/hubd.py" ]; then echo "这台机器装着中枢（$LIB/hubd.py），像是正式机，拒绝运行"; exit 2; fi
PASS=0; FAIL=0
ok()  { echo "  通过  $1"; PASS=$((PASS+1)); }
bad() { echo "  失败  $1"; FAIL=$((FAIL+1)); }
pid() { systemctl show -p MainPID --value mkt-app-9190; }
has_table() { nft list table inet mkt_guard >/dev/null 2>&1; }
OPS() { (cd "$HUB" && python3 -c "import ops,json,sys; $1"); }

cleanup() {
  systemctl disable --now mkt-app-9190 2>/dev/null; systemctl stop mkt-guard 2>/dev/null
  systemctl disable mkt-guard 2>/dev/null
  rm -f /etc/systemd/system/mkt-app-9190.service /etc/systemd/system/mkt-guard.service
  rm -rf /etc/systemd/system/mkt-guard.service.d "$DROP"
  rm -rf "$LIB"; rm -f "$OFF" /var/lib/mkt-hub/guard-status.json
  [ -f /etc/mkt-hub/.s0test ] && rm -rf /etc/mkt-hub
  [ -f /var/lib/mkt-hub/.s0test ] && rm -rf /var/lib/mkt-hub
  systemctl daemon-reload
  nft delete table inet mkt_guard 2>/dev/null
  userdel mktapp9190 2>/dev/null
  true
}
trap cleanup EXIT
cleanup

[ -d /etc/mkt-hub ] || { install -d -m 700 /etc/mkt-hub; touch /etc/mkt-hub/.s0test; }
[ -d /var/lib/mkt-hub ] || { install -d -m 700 /var/lib/mkt-hub; touch /var/lib/mkt-hub/.s0test; }
useradd --system --no-create-home --shell /usr/sbin/nologin mktapp9190
install -d "$LIB" && install -m 644 "$HUB/guard.py" "$LIB/guard.py"
install -m 644 "$HUB/mkt-guard.service" /etc/systemd/system/mkt-guard.service
install -d "$DROP" && install -m 644 "$HUB/mkt-app-guard.conf" "$DROP/10-guard.conf"
cat > /etc/systemd/system/mkt-app-9190.service <<'EOF'
[Unit]
Description=S0 测试假应用
[Service]
User=mktapp9190
ExecStart=/usr/bin/python3 -m http.server --bind 127.0.0.1 9190 --directory /tmp
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --quiet mkt-guard mkt-app-9190

echo "== 1 启动顺序"
systemctl start mkt-app-9190; sleep 1
systemctl is-active --quiet mkt-guard && has_table && ok "启动应用时门禁被自动拉起、规则已在" || bad "启动应用没有带起门禁"
systemctl is-active --quiet mkt-app-9190 && ok "应用在跑" || bad "应用没起来"
systemctl show -p Wants --value mkt-guard | grep -q mkt-guard && bad "门禁服务依赖了自己" || ok "门禁服务没有自依赖"
OPS 'print(json.dumps(ops.guard_status()))' | grep -q '"alarm": false' && ok "状态：生效、不告警" || bad "状态不对：$(OPS 'print(ops.guard_status())')"

echo "== 2 reload 不重启应用"
P1=$(pid); systemctl reload mkt-guard; sleep 1; P2=$(pid)
[ "$P1" = "$P2" ] && [ "$P1" != 0 ] && ok "reload 后应用进程没变（$P1）" || bad "reload 后应用进程变了 $P1 -> $P2"
has_table && ok "reload 后规则还在" || bad "reload 后规则没了"

echo "== 3 restart 门禁也不重启应用（Wants）"
systemctl restart mkt-guard; sleep 1; P3=$(pid)
[ "$P3" = "$P2" ] && ok "restart 门禁后应用进程没变" || bad "restart 门禁把应用重启了 $P2 -> $P3"
has_table && ok "restart 后规则还在" || bad "restart 后规则没了"

echo "== 4 门禁起不来时应用照常启动，状态告警"
install -d /etc/systemd/system/mkt-guard.service.d
printf '[Service]\nExecStart=\nExecStart=/bin/false\nExecStop=\n' > /etc/systemd/system/mkt-guard.service.d/zz-test-fail.conf
systemctl daemon-reload
systemctl stop mkt-app-9190 mkt-guard 2>/dev/null; nft delete table inet mkt_guard 2>/dev/null
systemctl start mkt-app-9190 2>/dev/null; sleep 1
systemctl is-active --quiet mkt-app-9190 && ok "门禁失败时应用照常起来了" || bad "门禁失败时应用没起来"
OPS 'print(json.dumps(ops.guard_status()))' | grep -q '"alarm": true' && ok "状态：告警（管理页会标红）" || bad "门禁失败但状态没告警"
rm -rf /etc/systemd/system/mkt-guard.service.d; systemctl daemon-reload; systemctl reset-failed mkt-guard 2>/dev/null
systemctl start mkt-guard; sleep 1
has_table && ok "修好后门禁重新生效" || bad "修好后门禁没生效"

echo "== 5 管理页撤掉门禁"
P5=$(pid)
OPS 'print(ops.guard_set(False, "tester@x.com"))' && ok "guard_set(False) 返回成功" || bad "guard_set(False) 报错"
sleep 1
systemctl is-active --quiet mkt-app-9190 && [ "$(pid)" = "$P5" ] && ok "撤掉后应用没停、没重启" || bad "撤掉把应用停了/重启了"
has_table && bad "撤掉后规则还在" || ok "撤掉后规则已删"
[ -f "$OFF" ] && grep -q tester@x.com "$OFF" && ok "开关文件记了是谁撤的" || bad "开关文件不对"
python3 "$LIB/guard.py" >/dev/null; has_table && bad "发布（guard.py）把规则装回去了" || ok "撤掉后发布不会装回"
systemctl reload mkt-guard; has_table && bad "reload 把规则装回去了" || ok "撤掉后 reload 不会装回"
systemctl restart mkt-guard; has_table && bad "restart 把规则装回去了" || ok "撤掉后 restart（相当于重启服务器）不会装回"
OPS 'print(json.dumps(ops.guard_status()))' | grep -q '"alarm": false' && ok "撤掉后不告警" || bad "撤掉后还在告警"

echo "== 6 撤掉时不擅自拉起停着的应用（可能有人故意停下维护），只列出来"
systemctl stop mkt-app-9190; rm -f "$OFF"; systemctl reload mkt-guard
OPS 'print(ops.guard_set(False, "tester@x.com"))' | grep -q "1 个应用现在没在跑" && ok "提示有 1 个应用没在跑" || bad "没有提示没在跑的应用"
sleep 2; systemctl is-active --quiet mkt-app-9190 && bad "停着的应用被擅自拉起了" || ok "停着的应用没被动"
systemctl start mkt-app-9190; sleep 1

echo "== 6b 状态核对：旧规则还在但更新失败要告警；撤掉但规则还在要告警"
rm -f "$OFF"; systemctl reload mkt-guard
echo '{"state":"error","error":"测试：加载失败","time":1}' > /var/lib/mkt-hub/guard-status.json
OPS 'print(json.dumps(ops.guard_status()))' | grep -q '"alarm": true' && ok "旧规则在+最近失败 → 告警" || bad "旧规则在+最近失败没告警"
echo '{}' > "$OFF"
OPS 'print(json.dumps(ops.guard_status()))' | grep -q '"alarm": true' && ok "开关已关但规则还在 → 告警" || bad "开关已关但规则还在没告警"
rm -f "$OFF"; systemctl reload mkt-guard
OPS 'print(json.dumps(ops.guard_status()))' | grep -q '"level": "ok"' && ok "重新加载成功后不再告警" || bad "重新加载后仍告警"

echo "== 6c 恢复失败要如实报失败"
OPS 'print(ops.guard_set(False, "t"))' >/dev/null
install -d /etc/systemd/system/mkt-guard.service.d
printf '[Service]\nExecStart=\nExecStart=/bin/false\nExecReload=\nExecReload=/bin/false\n' > /etc/systemd/system/mkt-guard.service.d/zz-test-fail.conf
systemctl daemon-reload
OPS 'ops.guard_set(True, "t")' 2>/dev/null && bad "恢复失败却报成功" || ok "恢复失败时报失败"
rm -rf /etc/systemd/system/mkt-guard.service.d; systemctl daemon-reload; systemctl reset-failed mkt-guard 2>/dev/null

echo "== 7 管理页恢复门禁"
P7=$(pid)
OPS 'print(ops.guard_set(True, "tester@x.com"))' && ok "guard_set(True) 返回成功" || bad "guard_set(True) 报错"
has_table && ok "恢复后规则回来了" || bad "恢复后没有规则"
[ -f "$OFF" ] && bad "恢复后开关文件还在" || ok "开关文件已删"
[ "$(pid)" = "$P7" ] && ok "恢复时应用没重启" || bad "恢复时应用重启了"

echo "== 8 后路脚本 deploy/guard-off.sh"
P8=$(pid)
tr -d '\r' < "$HUB/../deploy/guard-off.sh" | GUARD_OFF_BY=testbox bash -s >/dev/null && ok "guard-off.sh 成功退出" || bad "guard-off.sh 失败"
has_table && bad "guard-off.sh 后规则还在" || ok "guard-off.sh 后规则已删"
[ "$(pid)" = "$P8" ] && ok "guard-off.sh 没动应用" || bad "guard-off.sh 动了应用"
grep -q testbox "$OFF" && ok "开关文件记了 testbox" || bad "开关文件没记来源"
OPS 'print(ops.guard_set(True, "t"))' >/dev/null; has_table && ok "之后还能从管理页恢复" || bad "之后恢复失败"

echo "== 结果：通过 $PASS，失败 $FAIL"
[ "$FAIL" -eq 0 ]
