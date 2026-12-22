#!/bin/bash
# S0 应用门禁实测（只在测试机跑，要 root，要 systemd + nftables）。
# 用法：sudo bash tests/linux/s0_guard_test.sh /path/to/hub   （hub 目录里要有 guard.py）
# 做的事：建两个假应用账号 mktapp9190/9191 + 一个无关账号，各起一个本机网页服务；
#         装门禁后逐项检查“该通的通、该拦的拦”，最后把假账号、服务、规则全部清掉。
set -uo pipefail
HUB="${1:?请给出 hub 目录}"
PASS=0; FAIL=0
ok()  { echo "  通过  $1"; PASS=$((PASS+1)); }
bad() { echo "  失败  $1"; FAIL=$((FAIL+1)); }
LANIP=$(ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1 | head -1)

cleanup() {
  for u in mktapp9190 mktapp9191; do systemctl stop "s0-$u" 2>/dev/null; done
  systemctl stop s0-hub s0-other s0-web s0-simplay 2>/dev/null
  python3 "$HUB/guard.py" --remove >/dev/null 2>&1
  for u in mktapp9190 mktapp9191 s0other; do userdel "$u" 2>/dev/null; done
}
trap cleanup EXIT
cleanup

for u in mktapp9190 mktapp9191 s0other; do useradd --system --no-create-home --shell /usr/sbin/nologin "$u"; done
srv() { # 单元名 账号 地址 端口
  systemd-run --quiet --unit="$1" --uid="$2" -p RestrictAddressFamilies="AF_INET AF_INET6 AF_UNIX" \
    python3 -m http.server --bind "$3" "$4" --directory /tmp >/dev/null
}
srv s0-mktapp9190 mktapp9190 127.0.0.1 9190
srv s0-mktapp9191 mktapp9191 0.0.0.0 9191      # 故意监听所有网卡，测本机网卡地址也拦
srv s0-hub root 127.0.0.1 8100                  # 假中枢
srv s0-other s0other 127.0.0.1 8090             # 别的本机服务
srv s0-web root 0.0.0.0 443                      # 假 nginx（正规网址入口）
srv s0-simplay root 0.0.0.0 8443                 # 假 SimPlay（非网址端口，应拦）
sleep 1.5

# 以某账号去连 地址:端口，返回 0=连上
try() { # 账号 地址 端口 [udp]
  if [ "${4:-}" = udp ]; then
    runuser -u "$1" -- python3 -c "import socket,sys;s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);s.settimeout(2);s.sendto(b'x',('$2',$3))
try: s.recv(10)
except socket.timeout: sys.exit(0)
except OSError: sys.exit(1)"
  else
    runuser -u "$1" -- python3 -c "import socket,sys;fam=socket.AF_INET6 if ':' in '$2' else socket.AF_INET;s=socket.socket(fam);s.settimeout(3);s.connect(('$2',$3))" 2>/dev/null
  fi
}
expect() { # 说明 期望(open/closed) 账号 地址 端口
  if try "$3" "$4" "$5"; then r=open; else r=closed; fi
  [ "$r" = "$2" ] && ok "$1" || bad "$1（实际 $r）"
}

echo "== 装门禁前（基线：应用之间能互连）"
expect "装前：应用A能连应用B" open mktapp9190 127.0.0.1 9191

python3 "$HUB/guard.py" || { echo "门禁加载失败"; exit 1; }
echo "== 装门禁后"
expect "nginx 角色(root)仍能连应用A"        open   root       127.0.0.1 9190
expect "无关账号仍能连应用A"                open   s0other    127.0.0.1 9190
expect "应用A能连中枢 8100（上报）"         open   mktapp9190 127.0.0.1 8100
expect "应用A能连自己的端口"                open   mktapp9190 127.0.0.1 9190
expect "应用A不能连应用B（回环）"           closed mktapp9190 127.0.0.1 9191
expect "应用A不能连 127.0.0.2 上的应用B"    closed mktapp9190 127.0.0.2 9191
[ -n "$LANIP" ] && expect "应用A不能连本机网卡地址 $LANIP:9191" closed mktapp9190 "$LANIP" 9191
expect "应用A不能连 IPv4映射地址"           closed mktapp9190 ::ffff:127.0.0.1 9191
expect "应用A不能连别的本机服务 8090"       closed mktapp9190 127.0.0.1 8090
expect "应用B不能连应用A"                   closed mktapp9191 127.0.0.1 9190
expect "应用A能走正规网址（本机 443）"       open   mktapp9190 127.0.0.1 443
[ -n "$LANIP" ] && expect "应用A能走正规网址（$LANIP:443，即 mkt.bolegames.com）" open mktapp9190 "$LANIP" 443
[ -n "$LANIP" ] && expect "应用A不能连本机 8443 等非网址端口" closed mktapp9190 "$LANIP" 8443
# 经“nginx”转发：root 连应用A能拿到完整网页（回复方向放行）
if curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:9190/ | grep -q 200; then ok "经转发能完整打开应用A网页"; else bad "经转发打不开应用A网页"; fi
# DNS
if runuser -u mktapp9190 -- getent hosts localhost >/dev/null && runuser -u mktapp9190 -- python3 -c "import socket;socket.getaddrinfo('ubuntu.com',443)" 2>/dev/null; then ok "应用A能查域名（DNS）"; else bad "应用A查域名失败（无外网时可忽略）"; fi
if runuser -u mktapp9190 -- python3 -c "import urllib.request;urllib.request.urlopen('https://pypi.org',timeout=8)" 2>/dev/null; then ok "应用A能上外网（装依赖要用）"; else bad "应用A上不了外网（测试机无外网时可忽略）"; fi
# 装依赖沙盒：同账号 systemd-run 也被拦
if systemd-run --quiet --wait --pipe --uid=mktapp9190 python3 -c "import socket;s=socket.socket();s.settimeout(3);s.connect(('127.0.0.1',9191))" 2>/dev/null; then bad "装依赖沙盒能连应用B"; else ok "装依赖沙盒也连不上应用B"; fi
# 新账号：加了账号重载后立刻生效
useradd --system --no-create-home --shell /usr/sbin/nologin mktapp9192 && python3 "$HUB/guard.py" >/dev/null
expect "新应用账号重载后也被拦"             closed mktapp9192 127.0.0.1 9190
userdel mktapp9192; python3 "$HUB/guard.py" >/dev/null
# 撤回
python3 "$HUB/guard.py" --remove >/dev/null
expect "撤回后恢复原样（应用A能连应用B）"   open   mktapp9190 127.0.0.1 9191

echo "== 结果：通过 $PASS，失败 $FAIL"
[ "$FAIL" -eq 0 ]
