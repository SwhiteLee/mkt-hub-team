#!/bin/bash
# 只在测试机：装好门禁+假应用并设开机自启，用于验证“重启后顺序正确”。参数 setup | check | clean
set -uo pipefail
HUB=~test/hubtest/hub; LIB=/usr/local/lib/mkt-hub; DROP=/etc/systemd/system/mkt-app-.service.d
case "$1" in
setup)
  [ -e "$LIB/hubd.py" ] && { echo "像正式机，拒绝"; exit 2; }
  id mktapp9190 >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin mktapp9190
  install -d "$LIB" "$DROP"; install -m 644 "$HUB/guard.py" "$LIB/"; install -m 644 "$HUB/mkt-guard.service" /etc/systemd/system/
  install -m 644 "$HUB/mkt-app-guard.conf" "$DROP/10-guard.conf"
  printf '[Unit]\nDescription=S0 test app\n[Service]\nUser=mktapp9190\nExecStart=/usr/bin/python3 -m http.server --bind 127.0.0.1 9190 --directory /tmp\n[Install]\nWantedBy=multi-user.target\n' > /etc/systemd/system/mkt-app-9190.service
  systemctl daemon-reload; systemctl enable --quiet mkt-guard mkt-app-9190; echo setup-ok ;;
check)
  systemctl is-active mkt-guard mkt-app-9190
  nft list table inet mkt_guard | grep -c 192.168.200 | sed 's/^/规则里本机网卡地址条数: /'
  g=$(systemctl show -p ActiveEnterTimestampMonotonic --value mkt-guard); a=$(systemctl show -p ExecMainStartTimestampMonotonic --value mkt-app-9190)
  [ "$g" -le "$a" ] && echo "顺序正确：门禁先于应用（$g <= $a）" || echo "顺序错误：应用先起（$g > $a）"
  runuser -u mktapp9190 -- python3 -c "import socket;s=socket.socket();s.settimeout(2);s.connect(('127.0.0.1',22))" 2>/dev/null && echo "失败：应用能连 22" || echo "通过：重启后应用连不上本机 22" ;;
clean)
  systemctl disable --now mkt-app-9190 mkt-guard 2>/dev/null
  rm -rf /etc/systemd/system/mkt-app-9190.service /etc/systemd/system/mkt-guard.service "$DROP" "$LIB"; systemctl daemon-reload
  nft delete table inet mkt_guard 2>/dev/null; userdel mktapp9190 2>/dev/null; echo clean-ok ;;
esac
