#!/bin/bash
# 只在正式机上跑（由 deploy/guard-rollback.sh 通过 ssh 送过去，或管理员直接 sudo bash）：撤掉 S0 应用门禁。
# 做法：留下开关文件 /etc/mkt-hub/guard.off，再删门禁表。不停门禁服务、不停中枢、不停任何同事应用。
# 有开关文件后（新版 guard.py），发布新应用、删除应用、reload、重启服务器都不会把规则装回去；恢复请在管理页点“恢复门禁”。
# 新旧版 guard.py 都认 --remove，所以升级中断、服务器上还是旧版时也能用。
# 默认只列出“开机自启但没在跑”的应用，不擅自拉起（可能是有人故意停下维护）；确认要拉起就加参数 --start-stopped。
# 和 deploy/rollback.sh 不是一回事：那个是整个中枢回退，会停中枢和全部应用。
set -euo pipefail
G=/usr/local/lib/mkt-hub/guard.py
install -d -m 700 /etc/mkt-hub
printf '{"by": "%s", "at": %s}' "${GUARD_OFF_BY:-guard-off.sh}" "$(date +%s)" > /etc/mkt-hub/guard.off
if [ -f "$G" ]; then python3 "$G" --remove || true; fi
nft delete table inet mkt_guard 2>/dev/null || true
if out=$(nft list table inet mkt_guard 2>&1); then echo "!! 门禁规则还在，撤回没成功"; exit 1; fi
if ! grep -qE "No such file|does not exist" <<<"$out"; then echo "!! 没法确认规则删掉了没有：$out"; exit 1; fi
echo "$(date '+%F %T') 撤掉门禁 by ${GUARD_OFF_BY:-guard-off.sh}" >> /var/log/mkt-guard-off.log
for u in $(systemctl list-unit-files 'mkt-app-*.service' --state=enabled --no-legend --plain | awk '{print $1}'); do
  systemctl is-active --quiet "$u" && continue
  if [ "${1:-}" = "--start-stopped" ]; then echo "拉起没在跑的应用：$u"; systemctl start --no-block "$u" || true
  else echo "没在跑的应用（没动它，要拉起请加 --start-stopped）：$u"; fi
done
echo "已撤掉应用门禁：规则已删，中枢和同事应用没停。恢复：管理页“服务器 → 应用门禁”点“恢复门禁”。"
