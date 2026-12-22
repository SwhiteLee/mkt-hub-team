#!/bin/bash
# 正式机 S0 上线：pre = 备份现状 + 预置 10 分钟自动撤回；post = 逐项核对；ok = 取消自动撤回
set -uo pipefail
hc() { python3 - "$1" <<'PY'
import sys, urllib.request as u, urllib.error as e
try: print(u.urlopen(f"http://127.0.0.1:{sys.argv[1]}/", timeout=5).status)
except e.HTTPError as x: print(x.code)
except Exception: print("down")
PY
}
case "${1:-}" in
pre)
  B=/root/s0-before; mkdir -p $B
  nft list ruleset > $B/nft.txt; systemctl list-units 'mkt-*' --all --no-pager > $B/units.txt
  ss -Hltnp > $B/listen.txt; for p in $(seq 9100 9107); do printf '%s %s\n' $p "$(hc $p)"; done > $B/health.txt
  for u in $(systemctl list-units 'mkt-app-*' --no-legend --plain | awk '{print $1}'); do echo "$u $(systemctl show -p MainPID --value $u)"; done > $B/pids.txt
  cat $B/health.txt
  systemctl stop s0-auto-undo.timer 2>/dev/null; systemctl reset-failed s0-auto-undo.service 2>/dev/null
  # 自动撤回只用“新旧版 guard.py 都有的 --remove”加直接删表：升级半路中断、服务器上还是旧版时也不会反把规则装回去
  systemd-run --quiet --on-active=10min --unit=s0-auto-undo /usr/bin/bash -c 'install -d -m 700 /etc/mkt-hub; echo "{\"by\": \"auto-undo\"}" > /etc/mkt-hub/guard.off; python3 /usr/local/lib/mkt-hub/guard.py --remove || nft delete table inet mkt_guard; ! nft list table inet mkt_guard >/dev/null 2>&1'
  systemctl is-active --quiet s0-auto-undo.timer || { echo "!! 10 分钟自动撤回没设上，别往下做"; exit 1; }
  systemctl list-timers s0-auto-undo.timer --no-pager | head -2 ;;
post)
  B=/root/s0-before
  echo "门禁: $(systemctl is-active mkt-guard)  中枢: $(systemctl is-active mkt-hub)  nginx: $(systemctl is-active nginx)"
  echo "规则里应用账号数: $(nft list set inet mkt_guard app_uids | grep -oE '[0-9]+' | wc -l)"
  echo "== 应用健康（之前 → 现在）"
  for p in $(seq 9100 9107); do printf '%s %s → %s\n' $p "$(grep "^$p " $B/health.txt | cut -d' ' -f2)" "$(hc $p)"; done
  echo "== 应用进程是否被重启"
  while read u pid; do now=$(systemctl show -p MainPID --value $u); [ "$pid" = "$now" ] && echo "  没重启 $u" || echo "  !! 变了 $u $pid → $now"; done < $B/pids.txt
  t() { runuser -u mktapp9100 -- python3 -c "import socket;s=socket.socket();s.settimeout(3);s.connect(('$1',$2))" 2>/dev/null && echo open || echo closed; }
  echo "== 门禁效果（用 mktapp9100 账号）"
  echo "  连中枢 8100 上报: $(t 127.0.0.1 8100)（应 open）"
  echo "  走正规网址 192.168.0.76:443: $(t 192.168.0.76 443)（应 open）"
  echo "  连别的应用 9101: $(t 127.0.0.1 9101)（应 closed）"
  echo "  连 SimPlay 8443: $(t 192.168.0.76 8443)（应 closed）"
  echo "  连竞品 8090: $(t 127.0.0.1 8090)（应 closed）"
  runuser -u mktapp9100 -- python3 -c "import socket;socket.getaddrinfo('pypi.org',443)" && echo "  查域名: 正常" || echo "  查域名: 失败"
  systemctl list-timers s0-auto-undo.timer --no-pager | head -2 ;;
ok)
  systemctl stop s0-auto-undo.timer && echo "已取消自动撤回" ;;
esac
