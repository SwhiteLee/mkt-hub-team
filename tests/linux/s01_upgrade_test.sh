#!/bin/bash
# S0.1 上线前演练：模拟正式机“旧版门禁（Requires）在跑 → 升级到新版（Wants）”，以及升级半路中断时的自动撤回。
# 只在测试机跑。用法：sudo bash tests/linux/s01_upgrade_test.sh <旧版 hub 目录> <新版 hub 目录> <新版 deploy 目录>
set -uo pipefail
OLD="${1:?旧版 hub 目录}"; NEW="${2:?新版 hub 目录}"; DEP="${3:?新版 deploy 目录}"
LIB=/usr/local/lib/mkt-hub
DROP=/etc/systemd/system/mkt-app-.service.d
OFF=/etc/mkt-hub/guard.off
if [ -e "$LIB/hubd.py" ]; then echo "这台机器装着中枢，像是正式机，拒绝运行"; exit 2; fi
PASS=0; FAIL=0
ok()  { echo "  通过  $1"; PASS=$((PASS+1)); }
bad() { echo "  失败  $1"; FAIL=$((FAIL+1)); }
pid() { systemctl show -p MainPID --value mkt-app-9190; }
has_table() { nft list table inet mkt_guard >/dev/null 2>&1; }
# 和 deploy/guard-golive.sh pre 里定时器执行的命令一字不差
UNDO='install -d -m 700 /etc/mkt-hub; echo "{\"by\": \"auto-undo\"}" > /etc/mkt-hub/guard.off; python3 /usr/local/lib/mkt-hub/guard.py --remove || nft delete table inet mkt_guard; ! nft list table inet mkt_guard >/dev/null 2>&1'

cleanup() {
  systemctl disable --now mkt-app-9190 2>/dev/null; systemctl stop mkt-guard 2>/dev/null
  systemctl disable mkt-guard 2>/dev/null
  rm -f /etc/systemd/system/mkt-app-9190.service /etc/systemd/system/mkt-guard.service
  rm -rf /etc/systemd/system/mkt-guard.service.d "$DROP" "$LIB"; rm -f "$OFF" /var/lib/mkt-hub/guard-status.json
  [ -f /etc/mkt-hub/.s0test ] && rm -rf /etc/mkt-hub
  [ -f /var/lib/mkt-hub/.s0test ] && rm -rf /var/lib/mkt-hub
  systemctl daemon-reload; nft delete table inet mkt_guard 2>/dev/null; userdel mktapp9190 2>/dev/null; true
}
install_old() {
  install -d "$LIB" && install -m 644 "$OLD/guard.py" "$LIB/guard.py"
  install -m 644 "$OLD/mkt-guard.service" /etc/systemd/system/mkt-guard.service
  install -d "$DROP" && install -m 644 "$OLD/mkt-app-guard.conf" "$DROP/10-guard.conf"
  systemctl daemon-reload; systemctl enable --quiet mkt-guard mkt-app-9190
}
trap cleanup EXIT
cleanup
[ -d /etc/mkt-hub ] || { install -d -m 700 /etc/mkt-hub; touch /etc/mkt-hub/.s0test; }
[ -d /var/lib/mkt-hub ] || { install -d -m 700 /var/lib/mkt-hub; touch /var/lib/mkt-hub/.s0test; }
useradd --system --no-create-home --shell /usr/sbin/nologin mktapp9190
cat > /etc/systemd/system/mkt-app-9190.service <<'EOF'
[Unit]
Description=S0.1 升级演练假应用
[Service]
User=mktapp9190
ExecStart=/usr/bin/python3 -m http.server --bind 127.0.0.1 9190 --directory /tmp
[Install]
WantedBy=multi-user.target
EOF

echo "== 1 装旧版（和正式机现在一样：Requires）"
install_old
systemctl start mkt-app-9190; sleep 1
grep -q Requires "$DROP/10-guard.conf" && ok "旧版 drop-in 是 Requires" || bad "旧版 drop-in 不对"
has_table && systemctl is-active --quiet mkt-app-9190 && ok "旧版门禁和应用都在跑" || bad "旧版没跑起来"

echo "== 2 升级半路中断（服务器上还是旧版 guard.py）时，10 分钟自动撤回"
P=$(pid)
bash -c "$UNDO" && ok "自动撤回命令成功退出" || bad "自动撤回命令报失败"
has_table && bad "旧版下自动撤回反把规则装回去了" || ok "旧版下自动撤回确实删了规则"
[ "$(pid)" = "$P" ] && ok "自动撤回没动应用（$P）" || bad "自动撤回动了应用 $P -> $(pid)"
rm -f "$OFF"; python3 "$LIB/guard.py" >/dev/null; has_table || bad "旧版重新加载失败"

echo "== 3 旧版下跑后路脚本 guard-off.sh"
P=$(pid)
tr -d '\r' < "$DEP/guard-off.sh" | GUARD_OFF_BY=testbox bash -s >/dev/null && ok "guard-off.sh 成功" || bad "guard-off.sh 失败"
has_table && bad "旧版下 guard-off.sh 后规则还在" || ok "旧版下 guard-off.sh 删了规则"
[ "$(pid)" = "$P" ] && ok "guard-off.sh 没动应用" || bad "guard-off.sh 动了应用"
rm -f "$OFF"; python3 "$LIB/guard.py" >/dev/null

echo "== 4 正式升级：按 deploy.sh 的顺序换文件 → daemon-reload → reload 门禁"
P=$(pid)
install -m 644 "$NEW/guard.py" "$LIB/guard.py"
install -m 644 "$NEW/mkt-guard.service" /etc/systemd/system/mkt-guard.service
install -m 644 "$NEW/mkt-app-guard.conf" "$DROP/10-guard.conf"
systemctl daemon-reload; systemctl enable --quiet mkt-guard
if systemctl is-active --quiet mkt-guard; then systemctl reload mkt-guard || true; else systemctl start mkt-guard || true; fi
sleep 1
[ "$(pid)" = "$P" ] && ok "升级后应用进程没变（$P）" || bad "升级把应用重启了 $P -> $(pid)"
has_table && ok "升级后规则在" || bad "升级后规则没了"
systemctl show -p Requires --value mkt-app-9190 | grep -q mkt-guard && bad "升级后应用仍 Requires 门禁" || ok "升级后应用不再 Requires 门禁"
grep -q '"state": "on"' /var/lib/mkt-hub/guard-status.json && ok "新版写了状态文件（on）" || bad "没写状态文件"

echo "== 5 升级后 restart 门禁、自动撤回都不动应用"
systemctl restart mkt-guard; sleep 1
[ "$(pid)" = "$P" ] && ok "restart 门禁不重启应用" || bad "restart 门禁重启了应用"
bash -c "$UNDO" && ! has_table && ok "新版下自动撤回删了规则" || bad "新版下自动撤回失败"
systemctl reload mkt-guard; has_table && bad "撤回后 reload 装回去了" || ok "撤回后 reload 不会装回"
[ "$(pid)" = "$P" ] && ok "全程应用没重启" || bad "应用重启过"

echo "== 结果：通过 $PASS，失败 $FAIL"
[ "$FAIL" -eq 0 ]
