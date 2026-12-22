#!/bin/bash
# Share 素材 S1：应用和装依赖的沙盒都看不到 /mnt /media /run/media；批准后只读看到自己的库（只在测试机跑，要 root + systemd）。
# 用法：sudo bash tests/linux/s1_isolation_test.sh /path/to/hub
# 查的事：
#   1. 用 core.systemd_unit 生成的真实服务（内测、正式各一个，未批准）读不到 /mnt/hub-share、/media、/run/media 里的东西
#   2. 装依赖的沙盒（ops.install_deps 同款参数）也读不到，即使这个应用已获批
#   3. 批准库 x 后：/share/x 能读、写不进、/share 下没有别的库、/mnt 仍看不到、有环境变量 HUB_SHARE_X
#   4. 批准的库没挂上（目录不存在）时，服务明确启动失败，不会给个空目录
set -uo pipefail
HUB="${1:?请给出 hub 目录}"
LIB=/usr/local/lib/mkt-s1test
ROOT=/data/s1test-apps
if [ -e /usr/local/lib/mkt-hub/hubd.py ]; then echo "这台机器装着中枢，像是正式机，拒绝运行"; exit 2; fi
PASS=0; FAIL=0
ok()  { echo "  通过  $1"; PASS=$((PASS+1)); }
bad() { echo "  失败  $1"; FAIL=$((FAIL+1)); }
IDS="s1live lab-tester-s1lab s1ok s1miss"

cleanup() {
  for a in $IDS; do systemctl stop "mkt-app-$a" 2>/dev/null; rm -f "/etc/systemd/system/mkt-app-$a.service"; done
  systemctl daemon-reload; for a in $IDS; do systemctl reset-failed "mkt-app-$a" 2>/dev/null; done
  rm -rf "$LIB" "$ROOT" /mnt/hub-share/s1x /mnt/hub-share/s1y /media/s1-mark.txt /run/media/s1-mark.txt
  rmdir /mnt/hub-share 2>/dev/null; [ -f /data/.s1test ] && rm -rf /data
  for p in 9191 9192 9193 9194; do userdel "mktapp$p" 2>/dev/null; done
  true
}
trap cleanup EXIT
cleanup

[ -d /data ] || { mkdir /data; touch /data/.s1test; }
install -d -m 700 /mnt/hub-share; install -d -m 755 /mnt/hub-share/s1x /mnt/hub-share/s1y /media /run/media
echo SECRET-X > /mnt/hub-share/s1x/a.txt; echo SECRET-Y > /mnt/hub-share/s1y/b.txt
echo SECRET-M > /media/s1-mark.txt; echo SECRET-R > /run/media/s1-mark.txt
chmod 644 /mnt/hub-share/s1x/a.txt /mnt/hub-share/s1y/b.txt /media/s1-mark.txt /run/media/s1-mark.txt
# 为了测“本来就读得到”：让外层目录对所有人可进（隔离生效时也必须读不到）
chmod 755 /mnt/hub-share

# 假的 run-app：把看到的东西写进自己的 data 目录
install -d "$LIB"
cat > "$LIB/run-app" <<'EOF'
#!/bin/sh
o="$APP_DATA_DIR/seen.txt"
{
  for f in /mnt/hub-share/s1x/a.txt /mnt/hub-share/s1y/b.txt /media/s1-mark.txt /run/media/s1-mark.txt /share/s1x/a.txt /share/s1y/b.txt; do
    if cat "$f" >/dev/null 2>&1; then echo "READ $f"; else echo "DENY $f"; fi
  done
  ls /share 2>/dev/null | sed 's/^/SHARE /'
  if touch /share/s1x/new 2>/dev/null; then echo "WRITE /share/s1x"; else echo "NOWRITE /share/s1x"; fi
  echo "ENV ${HUB_SHARE_S1X:-none}"
} > "$o"
echo done >> "$o"
EOF
chmod 755 "$LIB/run-app"

mk() {  # 端口 id stage owner slug
  useradd --system --no-create-home --shell /usr/sbin/nologin "mktapp$1"
  install -d "$ROOT/$2"; install -d -o "mktapp$1" -g "mktapp$1" "$ROOT/$2/release" "$ROOT/$2/deps" "$ROOT/$2/data" "$ROOT/$2/tmp"
}
unit() {  # 端口 id stage owner slug shares(逗号)
  (cd "$HUB" && python3 - "$@" "$ROOT" "$LIB" <<'PY'
import sys, core
port, aid, stage, owner, slug, shares, root, lib = sys.argv[1:]
app = {"id": aid, "owner_slug": owner, "slug": slug, "stage": stage, "type": "python", "port": int(port)}
txt = core.systemd_unit(app, apps_root=root, lib=lib, shares=[s for s in shares.split(",") if s])
open(f"/etc/systemd/system/mkt-app-{aid}.service", "w").write(txt)
PY
  )
}
run_app() {  # id → 等结果
  rm -f "$ROOT/$1/data/seen.txt"; systemctl daemon-reload; systemctl start "mkt-app-$1" 2>/dev/null
  for _ in $(seq 20); do grep -q done "$ROOT/$1/data/seen.txt" 2>/dev/null && return 0; sleep 0.3; done
  return 1
}
seen() { grep -qx "$2" "$ROOT/$1/data/seen.txt"; }

echo "== 1 未批准的应用（正式 + 内测）看不到挂载目录"
mk 9191 s1live live tester s1live; unit 9191 s1live live tester s1live ""
mk 9192 lab-tester-s1lab lab tester s1lab; unit 9192 lab-tester-s1lab lab tester s1lab ""
grep -q -- "-/mnt -/media -/run/media" /etc/systemd/system/mkt-app-s1live.service && ok "服务里写了挡 /mnt /media /run/media" || bad "服务里没挡这些目录"
grep -q "/share" /etc/systemd/system/mkt-app-s1live.service && bad "未批准的服务里出现了 /share" || ok "未批准的服务里没有 /share"
for a in s1live lab-tester-s1lab; do
  if run_app "$a"; then
    n=$(grep -c '^READ' "$ROOT/$a/data/seen.txt"); [ "$n" = 0 ] && ok "$a 一个标记文件都读不到" || bad "$a 读到了：$(grep '^READ' "$ROOT/$a/data/seen.txt" | tr '\n' ' ')"
    seen "$a" "ENV none" && ok "$a 没有素材库环境变量" || bad "$a 有素材库环境变量"
  else bad "$a 没跑起来：$(journalctl -u mkt-app-$a -n 5 --no-pager -o cat | tr '\n' ' ')"; fi
done

echo "== 2 装依赖的沙盒（ops.install_deps 同款）也看不到"
OUT=$(cd "$HUB" && python3 - "$ROOT" <<'PY'
import sys, pathlib, ops
root = pathlib.Path(sys.argv[1])
real = ops.run
res = []
def fake(*a, **k):
    a = list(a)
    i = a.index("/bin/sh")
    chk = ("for f in /mnt/hub-share/s1x/a.txt /mnt/hub-share/s1y/b.txt /media/s1-mark.txt /run/media/s1-mark.txt; do "
           "cat $f >/dev/null 2>&1 && echo READ $f || echo DENY $f; done")
    r = real(*(a[:i] + ["/bin/sh", "-c", chk]), **k)
    res.append((r.stdout or "") + (r.stderr or ""))
    return r
ops.run = fake
rel = root / "s1live" / "release"; (rel / "requirements.txt").write_text("")
app = {"id": "s1live", "port": 9191, "type": "python"}
try:
    ops.install_deps(app, rel, root / "s1live" / "deps")
except Exception as e:
    print("ERR", e)
print("".join(res))
PY
)
echo "$OUT" | grep -q "^DENY /mnt/hub-share/s1x/a.txt" || bad "装依赖沙盒没跑出结果：$OUT"
echo "$OUT" | grep -q "^READ" && bad "装依赖沙盒读到了：$(echo "$OUT" | grep '^READ' | tr '\n' ' ')" || ok "装依赖沙盒一个标记文件都读不到"

echo "== 3 批准库 s1x 后只读看到自己的库"
mk 9193 s1ok live tester s1ok; unit 9193 s1ok live tester s1ok "s1x"
grep -q "RequiresMountsFor=/mnt/hub-share/s1x" /etc/systemd/system/mkt-app-s1ok.service && ok "服务要求库已挂上（RequiresMountsFor）" || bad "缺 RequiresMountsFor"
if run_app s1ok; then
  seen s1ok "READ /share/s1x/a.txt" && ok "能读 /share/s1x" || bad "读不到 /share/s1x"
  seen s1ok "NOWRITE /share/s1x" && ok "写不进 /share/s1x" || bad "居然能写 /share/s1x"
  seen s1ok "DENY /share/s1y/b.txt" && ok "看不到没批准的库 s1y" || bad "看到了 s1y"
  [ "$(grep -c '^SHARE' "$ROOT/s1ok/data/seen.txt")" = 1 ] && ok "/share 下只有一个库" || bad "/share 下不止一个库：$(grep '^SHARE' "$ROOT/s1ok/data/seen.txt" | tr '\n' ' ')"
  seen s1ok "DENY /mnt/hub-share/s1x/a.txt" && seen s1ok "DENY /mnt/hub-share/s1y/b.txt" && ok "/mnt 下仍然看不到" || bad "/mnt 下能看到"
  seen s1ok "ENV /share/s1x" && ok "环境变量 HUB_SHARE_S1X=/share/s1x" || bad "环境变量不对"
else bad "s1ok 没跑起来：$(journalctl -u mkt-app-s1ok -n 5 --no-pager -o cat | tr '\n' ' ')"; fi

echo "== 4 批准的库没挂上时明确失败"
mk 9194 s1miss live tester s1miss; unit 9194 s1miss live tester s1miss "s1zz"
run_app s1miss && bad "库不存在时居然启动成功了" || ok "库不存在时服务启动失败（不会给空目录）"

echo "== systemd 版本：$(systemctl --version | head -1)"
echo "== 结果：通过 $PASS，失败 $FAIL"
[ "$FAIL" -eq 0 ]
