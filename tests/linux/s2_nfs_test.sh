#!/bin/bash
# Share 素材 S2：真 NFS 只读挂载（测试机自己当“假 NAS”，不连公司 NAS）。只在测试机跑，要 root + systemd + nfs。
# 用法：sudo bash tests/linux/s2_nfs_test.sh /path/to/hub
# 查的事：
#   1. 用中枢生成的挂载单元挂上，参数是 ro,nosuid,nodev,noexec,soft；目录 /mnt/hub-share 归 root 0700
#   2. 应用账号能读 644 文件、读不了 600 文件（NAS 端 root_squash）、写不进、执行不了库里的程序
#   3. 目录边界：.. 出不去；库里的链接指向别的库或 /mnt 也读不到
#   4. 运行中 NAS 断线：读文件一分钟内报错而不是卡死、应用能停掉；别的应用重启、daemon-reload 不受影响；中枢检查限时报“读不了”
#   5. 恢复后重启应用又能读
#   6. NAS 启动前就不可用：应用明确启动失败，有时间上限；NAS 恢复后能起来
#   7. 导出路径写错：挂载失败并给出原因
#   8. 对比 hard：断线时读文件会一直卡住（所以选 soft）
set -uo pipefail
HUB="${1:?请给出 hub 目录}"
LIB=/usr/local/lib/mkt-s2test
ROOT=/data/s2test-apps
NAS=/srv/s2nas
if [ -e /usr/local/lib/mkt-hub/hubd.py ]; then echo "这台机器装着中枢，像是正式机，拒绝运行"; exit 2; fi
IP=$(hostname -I | awk '{print $1}')
PASS=0; FAIL=0
ok()  { echo "  通过  $1"; PASS=$((PASS+1)); }
bad() { echo "  失败  $1"; FAIL=$((FAIL+1)); }
note() { echo "  记录  $1"; }
OPS() { (cd "$HUB" && python3 -c "import ops,core,json,sys; $1"); }

unblock() { nft delete table inet s2test 2>/dev/null; true; }
block() { nft add table inet s2test; nft add chain inet s2test out '{ type filter hook output priority 0; }'; nft add rule inet s2test out tcp dport 2049 drop; }
cleanup() {
  unblock
  for a in s2app s2plain; do systemctl stop "mkt-app-$a" 2>/dev/null; rm -f "/etc/systemd/system/mkt-app-$a.service"; done
  umount -l /mnt/s2hard 2>/dev/null; rmdir /mnt/s2hard 2>/dev/null
  for s in s2mkt s2other s2bad; do OPS "ops.share_unmount('$s')" >/dev/null 2>&1; done
  systemctl daemon-reload; for a in s2app s2plain; do systemctl reset-failed "mkt-app-$a" 2>/dev/null; done
  rm -f /etc/exports.d/s2test.exports; exportfs -ra 2>/dev/null
  rm -rf "$LIB" "$ROOT" "$NAS"; rmdir /mnt/hub-share 2>/dev/null
  [ -f /data/.s2test ] && rm -rf /data
  userdel mktapp9195 2>/dev/null; userdel mktapp9196 2>/dev/null
  true
}
trap cleanup EXIT

if ! command -v exportfs >/dev/null || ! command -v mount.nfs >/dev/null; then
  echo "== 装 NFS（测试机）"; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq nfs-kernel-server nfs-common >/dev/null || { echo "装 NFS 失败"; exit 2; }
fi
systemctl start nfs-server
cleanup

[ -d /data ] || { mkdir /data; touch /data/.s2test; }
install -d -m 755 "$NAS/market/sub" "$NAS/other"
echo OK-A > "$NAS/market/a.txt"; echo OK-F2 > "$NAS/market/f2.txt"; echo OK-S > "$NAS/market/sub/s.txt"
echo ROOT-ONLY > "$NAS/market/secret.txt"; chmod 600 "$NAS/market/secret.txt"
printf '#!/bin/sh\necho RAN\n' > "$NAS/market/run.sh"; chmod 755 "$NAS/market/run.sh"
echo OTHER > "$NAS/other/b.txt"
ln -s /mnt/hub-share/s2other/b.txt "$NAS/market/link-other"
ln -s ../other/b.txt "$NAS/market/link-up"
chmod 644 "$NAS/market/a.txt" "$NAS/market/f2.txt" "$NAS/market/sub/s.txt" "$NAS/other/b.txt"
mkdir -p /etc/exports.d
cat > /etc/exports.d/s2test.exports <<EOF
$NAS/market $IP(ro,root_squash,no_subtree_check,fsid=4101)
$NAS/other $IP(ro,root_squash,no_subtree_check,fsid=4102)
EOF
exportfs -ra

echo "== 1 用中枢生成的挂载单元挂上"
OUT=$(OPS "print(ops.share_mount({'id':'s2mkt','server':'$IP','export':'$NAS/market'}))")
echo "$OUT" | grep -q "True" && ok "挂上了：$OUT" || bad "没挂上：$OUT"
OPS "print(ops.share_mount({'id':'s2other','server':'$IP','export':'$NAS/other'}))" | grep -q True || bad "第二个库没挂上"
O=$(findmnt -n -o OPTIONS /mnt/hub-share/s2mkt)
for f in ro nosuid nodev noexec soft vers=3; do echo ",$O," | grep -q ",$f," && ok "挂载参数有 $f" || bad "挂载参数缺 $f：$O"; done
[ "$(stat -c '%U %a' /mnt/hub-share)" = "root 700" ] && ok "/mnt/hub-share 归 root、0700" || bad "/mnt/hub-share 权限是 $(stat -c '%U %a' /mnt/hub-share)"
touch /mnt/hub-share/s2mkt/x 2>/dev/null && bad "服务器 root 居然能写进库" || ok "服务器 root 也写不进（只读）"
cat /mnt/hub-share/s2mkt/secret.txt >/dev/null 2>&1 && bad "root_squash 没生效：服务器 root 读到了 600 文件" || ok "NAS 端 root_squash 生效：root 读不了 600 文件"

echo "== 2 应用账号在沙盒里读库"
install -d "$LIB"
cat > "$LIB/run-app" <<'EOF'
#!/bin/sh
o="$APP_DATA_DIR/seen.txt"
{
  for f in /share/s2mkt/a.txt /share/s2mkt/sub/s.txt /share/s2mkt/secret.txt /share/s2mkt/link-other /share/s2mkt/link-up /share/s2mkt/../s2other/b.txt /mnt/hub-share/s2other/b.txt; do
    if cat "$f" >/dev/null 2>&1; then echo "READ $f"; else echo "DENY $f"; fi
  done
  if /share/s2mkt/run.sh >/dev/null 2>&1; then echo "EXEC yes"; else echo "EXEC no"; fi
  if touch /share/s2mkt/new 2>/dev/null; then echo "WRITE yes"; else echo "WRITE no"; fi
  echo done
} > "$o"
exec sleep infinity
EOF
chmod 755 "$LIB/run-app"
mkapp() {  # 端口 id shares
  id "mktapp$1" >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin "mktapp$1"
  install -d "$ROOT/$2"; install -d -o "mktapp$1" -g "mktapp$1" "$ROOT/$2/release" "$ROOT/$2/deps" "$ROOT/$2/data" "$ROOT/$2/tmp"
  (cd "$HUB" && python3 -c "
import core
app={'id':'$2','owner_slug':'tester','slug':'$2','stage':'live','type':'python','port':$1}
open('/etc/systemd/system/mkt-app-$2.service','w').write(core.systemd_unit(app, apps_root='$ROOT', lib='$LIB', shares=[s for s in '$3'.split(',') if s]))")
  systemctl daemon-reload
}
waitseen() { for _ in $(seq 30); do grep -q done "$ROOT/$1/data/seen.txt" 2>/dev/null && return 0; sleep 0.3; done; return 1; }
seen() { grep -qx "$2" "$ROOT/$1/data/seen.txt"; }
mkapp 9195 s2app s2mkt; mkapp 9196 s2plain ""
systemctl start mkt-app-s2app mkt-app-s2plain
if waitseen s2app; then
  seen s2app "READ /share/s2mkt/a.txt" && seen s2app "READ /share/s2mkt/sub/s.txt" && ok "应用能读库里的文件和子目录" || bad "应用读不到库：$(cat $ROOT/s2app/data/seen.txt | tr '\n' ' ')"
  seen s2app "DENY /share/s2mkt/secret.txt" && ok "应用读不了 600 文件" || bad "应用读到了 600 文件"
  seen s2app "WRITE no" && ok "应用写不进" || bad "应用能写"
  seen s2app "EXEC no" && ok "库里的程序执行不了（noexec 带进了应用）" || bad "应用能执行库里的程序"
  seen s2app "DENY /share/s2mkt/link-other" && ok "指向别的库的链接读不到" || bad "链接读到了别的库"
  seen s2app "DENY /share/s2mkt/link-up" && seen s2app "DENY /share/s2mkt/../s2other/b.txt" && ok ".. 和 ../ 链接出不去" || bad "能用 .. 跑到库外"
  seen s2app "DENY /mnt/hub-share/s2other/b.txt" && ok "/mnt 下的别的库看不到" || bad "看到了 /mnt 下别的库"
else bad "应用没跑起来：$(journalctl -u mkt-app-s2app -n 5 --no-pager -o cat | tr '\n' ' ')"; fi
APID=$(systemctl show -p MainPID --value mkt-app-s2app)
asapp() { nsenter -t "$APID" -m -- setpriv --reuid=mktapp9195 --regid=mktapp9195 --clear-groups "$@"; }

echo "== 4 运行中 NAS 断线"
block
T0=$(date +%s); timeout -s KILL 90 nsenter -t "$APID" -m -- setpriv --reuid=mktapp9195 --regid=mktapp9195 --clear-groups cat /share/s2mkt/f2.txt >/dev/null 2>&1; RC=$?; T1=$(date +%s)
note "断线时读一个没读过的文件：退出码 $RC（124/137=90 秒还没结果被强行结束），用了 $((T1-T0)) 秒"
# 实测（测试机）：NFS 4.2 soft 打开没读过的文件会卡 200 秒以上；NFS 3 soft 约 10 秒报错，所以挂载固定用 vers=3。
[ "$RC" != 0 ] && [ "$RC" != 124 ] && [ "$RC" != 137 ] && [ $((T1-T0)) -le 60 ] && ok "断线时读文件 $((T1-T0)) 秒内报错，没有卡死" || bad "断线时读文件没在 60 秒内报错（退出码 $RC）"
T0=$(date +%s); systemctl restart mkt-app-s2plain; systemctl daemon-reload; T1=$(date +%s)
[ $((T1-T0)) -le 10 ] && systemctl is-active --quiet mkt-app-s2plain && ok "断线时别的应用重启、daemon-reload 正常（$((T1-T0)) 秒）" || bad "断线影响了别的应用（$((T1-T0)) 秒）"
T0=$(date +%s); P=$(OPS "print(ops.share_probe('s2mkt'))"); T1=$(date +%s)
echo "$P" | grep -q False && [ $((T1-T0)) -le 35 ] && ok "中枢检查限时报“读不了”（$((T1-T0)) 秒）：$P" || bad "中枢检查结果不对或太久（$((T1-T0)) 秒）：$P"
T0=$(date +%s); timeout 60 systemctl stop mkt-app-s2app; RC=$?; T1=$(date +%s)
[ "$RC" = 0 ] && ok "断线时能正常停掉用库的应用（$((T1-T0)) 秒）" || bad "断线时停应用失败/超时"

echo "== 5 恢复后重新能读"
unblock; sleep 2
rm -f "$ROOT/s2app/data/seen.txt"; systemctl start mkt-app-s2app; waitseen s2app && seen s2app "READ /share/s2mkt/a.txt" && ok "恢复后重启应用能读" || bad "恢复后读不到"
APID=$(systemctl show -p MainPID --value mkt-app-s2app)
asapp cat /share/s2mkt/f2.txt >/dev/null 2>&1 && ok "恢复后之前读失败的文件能读" || bad "恢复后之前的文件还读不了"

echo "== 6 NAS 启动前就不可用"
systemctl stop mkt-app-s2app; OPS "print(ops.share_unmount('s2mkt'))" >/dev/null
OPS "import pathlib; (ops.UNIT_DIR/core.share_mount_name('s2mkt')).write_text(core.share_mount_unit({'id':'s2mkt','server':'$IP','export':'$NAS/market'}))"
systemctl daemon-reload
block
T0=$(date +%s); timeout 150 systemctl start mkt-app-s2app 2>/dev/null; RC=$?; T1=$(date +%s)
note "NAS 不可用时启动应用：退出码 $RC，用了 $((T1-T0)) 秒"
[ "$RC" != 0 ] && [ "$RC" != 124 ] && ok "NAS 不可用时应用明确启动失败（$((T1-T0)) 秒）" || bad "NAS 不可用时应用没有明确失败（退出码 $RC）"
systemctl is-active --quiet mkt-app-s2plain && ok "别的应用照常在跑" || bad "别的应用受影响"
unblock; sleep 2; systemctl reset-failed mkt-app-s2app "$(OPS "print(core.share_mount_name('s2mkt'))")" 2>/dev/null
rm -f "$ROOT/s2app/data/seen.txt"; timeout 90 systemctl start mkt-app-s2app && waitseen s2app && seen s2app "READ /share/s2mkt/a.txt" && ok "NAS 恢复后应用能起来并读到" || bad "NAS 恢复后应用没起来"

echo "== 7 导出路径写错"
OUT=$(OPS "print(ops.share_mount({'id':'s2bad','server':'$IP','export':'$NAS/nope'}, timeout=90))")
echo "$OUT" | grep -q "False" && ok "写错导出路径时挂载失败并说明：$(echo "$OUT" | head -c 150)" || bad "写错导出路径没报失败：$OUT"
BAD_UNIT=$(OPS "print(core.share_mount_name('s2bad'))")
if [ ! -e "/etc/systemd/system/$BAD_UNIT" ] && ! systemctl is-enabled --quiet "$BAD_UNIT" && ! mountpoint -q /mnt/hub-share/s2bad; then
  ok "失败的挂载、服务文件和开机启动均已清理"
else
  bad "挂载失败后还留下了挂载或服务配置"
fi
OPS "print(ops.share_unmount('s2bad'))" >/dev/null

echo "== 8 对比 hard"
mkdir -p /mnt/s2hard
if mount -t nfs -o ro,hard,nosharecache,timeo=30,retrans=2 "$IP:$NAS/market" /mnt/s2hard; then
  block
  timeout -s KILL 90 cat /mnt/s2hard/sub/s.txt >/dev/null 2>&1 &
  reader=$!
  sleep 40
  kill -0 "$reader" 2>/dev/null && ok "hard 读取断线 40 秒仍在等" || bad "hard 读取提前结束"
  unblock
  wait "$reader" && ok "恢复连接后 hard 读取完成" || bad "恢复连接后 hard 读取失败"
else
  bad "hard 对照挂载失败"
fi

echo "== 结果：通过 $PASS，失败 $FAIL"
[ "$FAIL" -eq 0 ]
