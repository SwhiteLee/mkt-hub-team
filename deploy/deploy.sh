#!/bin/bash
# 把中枢装到服务器上。在本机运行：bash deploy/deploy.sh [--no-start] 管理员公司邮箱
# 做的事：
#   1. 安装 python3-venv（Python 应用装依赖要用）
#   2. 中枢程序放到 /usr/local/lib/mkt-hub，服务 mkt-hub（只听 127.0.0.1:8100）
#   3. 建 /data/apps（每个应用一个目录）
#   4. 换上新的网址转发配置（先备份、nginx -t 通过才生效），主页内容不变
# 撤回整个中枢（会停中枢和全部同事应用）：bash deploy/rollback.sh
# 只撤应用门禁（不停任何应用）：管理页“服务器 → 应用门禁”，或 bash deploy/guard-rollback.sh
set -euo pipefail
NO_START=0
case "$#" in
  1) ADMIN=$1 ;;
  2) if [[ $1 == --no-start ]]; then NO_START=1; ADMIN=$2
     elif [[ $2 == --no-start ]]; then NO_START=1; ADMIN=$1
     else echo "用法：bash deploy/deploy.sh [--no-start] 管理员公司邮箱" >&2; exit 2; fi ;;
  *) echo "用法：bash deploy/deploy.sh [--no-start] 管理员公司邮箱" >&2; exit 2 ;;
esac
[[ -n $ADMIN && $ADMIN != -* ]] || { echo "请给出管理员的公司邮箱" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")/.." && pwd)"
SSH="/c/Program Files/Git/usr/bin/ssh.exe"; SCP="/c/Program Files/Git/usr/bin/scp.exe"
[ -x "$SSH" ] || { SSH=ssh; SCP=scp; }
STAMP=$(date +%Y%m%d-%H%M%S)

cd "$HERE/portal" && python build_portal.py >/dev/null
TMP=$(mktemp -d)
cp "$HERE"/hub/{notice_audit.py,group_notices.py,group_endpoints.py,group_stream.py,group_stream.mjs,notices.html,core.py,dirlists.py,ops.py,hubd.py,bole.py,software.py,relay.py,activity.py,dingtalk.py,guard.py,log.html,admin.html,guide.html,me.html,appearance.py,appearance.html,webui.py,run-app,mkt-hub.service,mkt-guard.service,mkt-app-guard.conf} "$TMP/"
cp "$HERE/deploy/share-regen-units" "$HERE/deploy/mkt-gdd-employment.service" "$TMP/"
cp "$HERE"/hub/{project_access.py,showcase.py} "$TMP/"
cp "$HERE"/hub/{rebind_device.py,rebind_verify.mjs} "$TMP/"
cp "$HERE/hub/employment_source.py" "$HERE/tools/gdd_employment.py" "$TMP/"
if (( NO_START )); then cp "$HERE"/deploy/{share-rollback.sh,share_rollback.py} "$TMP/"; fi
(cd "$HERE" && tar -cf "$TMP/template.tar" template)
tar -cf "$TMP/ui.tar" -C "$HERE/hub" ui
cp "$HERE"/portal/out/{mkt.conf,index.base.html} "$HERE/portal/sites.json" "$TMP/"
for f in "$TMP"/*; do case "$f" in *.tar) ;; *) sed -i 's/\r$//' "$f" ;; esac; done
"$SCP" -q "$TMP"/* sp:/tmp/mkt-hub-deploy/ 2>/dev/null || { "$SSH" sp 'mkdir -p /tmp/mkt-hub-deploy'; "$SCP" -q "$TMP"/* sp:/tmp/mkt-hub-deploy/; }
rm -rf "$TMP"

"$SSH" sp "ADMIN=$(printf '%q' "$ADMIN") STAMP='$STAMP' NO_START='$NO_START' bash -s" <<'REMOTE'
set -euo pipefail
D=/tmp/mkt-hub-deploy
check_group_history() {
  local lib=$1 state=$2 sidecar
  if [[ ! -f "$lib/group_notices.py" ]]; then
    for sidecar in "$state/group-notices.sqlite3"{,-wal,-shm,-journal}; do
      if [[ -e "$sidecar" || -L "$sidecar" ]]; then
        echo "发现历史群通知数据库，请先按群通知发布说明归档核验。" >&2
        return 1
      fi
    done
  fi
}
check_group_history /usr/local/lib/mkt-hub /var/lib/mkt-hub
BK=/root/backup-mkt-hub/$STAMP
if (( NO_START )); then
  mkdir -p /root/backup-mkt-hub
  mkdir -m 700 "$BK"  # 不复用同一秒的备份
else
  mkdir -p "$BK"
fi
cp -a /etc/nginx/sites-available/mkt.conf "$BK/"
cp -a /opt/mkt-portal/index.html "$BK/"
[ -f /etc/nginx/mkt-apps.conf ] && cp -a /etc/nginx/mkt-apps.conf "$BK/"   # 应用转发配置也备份，撤回时和 mkt.conf 配套恢复
[ -d /usr/local/lib/mkt-hub ] && cp -a /usr/local/lib/mkt-hub "$BK/lib"
if (( NO_START )) && [[ ! -f "$BK/lib/hubd.py" ]]; then
  echo "备份中没有旧中枢程序，已在停服前中止" >&2; exit 1
fi
echo "备份在 $BK"

dpkg -s python3-pil >/dev/null 2>&1 || DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3-pil >/dev/null
dpkg -s python3-venv >/dev/null 2>&1 || DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3-venv >/dev/null
dpkg -s icoutils >/dev/null 2>&1 || DEBIAN_FRONTEND=noninteractive apt-get install -y -q icoutils >/dev/null   # 从 exe 里取图标

require_stopped() {
  local state
  if state=$(systemctl show --all -p LoadState -p ActiveState -p MainPID mkt-hub); then
    state=$'\n'${state}$'\n'
    if [[ $state == *$'\nLoadState=loaded\n'* && $state == *$'\nActiveState=inactive\n'* &&
          $state == *$'\nMainPID=0\n'* ]]; then return 0; fi
  fi
  echo "无法核实中枢已停止，请检查 mkt-hub；部署已中止" >&2; return 1
}
if (( NO_START )); then
  systemctl stop mkt-hub
  require_stopped
  # 重建脚本逐个备份；中途失败时，这份完整基线可补齐后续应用。
  mkdir -m 700 "$BK/app-units"
  for unit in /etc/systemd/system/mkt-app-*.service; do
    [[ ! -e $unit ]] || cp -a -- "$unit" "$BK/app-units/"
  done
  install -m 700 "$D/share-rollback.sh" "$BK/"
  install -m 600 "$D/share_rollback.py" "$D/share-regen-units" "$BK/"
fi
install -d -m 755 /usr/local/lib/mkt-hub
install -m 644 $D/notice_audit.py $D/group_notices.py $D/group_endpoints.py $D/group_stream.py $D/group_stream.mjs $D/notices.html $D/core.py $D/dirlists.py $D/ops.py $D/hubd.py $D/bole.py $D/software.py $D/relay.py $D/activity.py $D/dingtalk.py $D/guard.py $D/log.html $D/admin.html $D/guide.html $D/me.html $D/sites.json $D/index.base.html /usr/local/lib/mkt-hub/
install -m 644 "$D/project_access.py" "$D/showcase.py" /usr/local/lib/mkt-hub/
install -m 644 "$D/rebind_device.py" "$D/rebind_verify.mjs" /usr/local/lib/mkt-hub/
install -m 644 "$D/appearance.py" "$D/appearance.html" "$D/webui.py" /usr/local/lib/mkt-hub/
tar -xf "$D/ui.tar" -C /usr/local/lib/mkt-hub
rm -rf /usr/local/lib/mkt-hub/template && tar -xf $D/template.tar -C /usr/local/lib/mkt-hub && chmod -R a+rX,go-w /usr/local/lib/mkt-hub/template
install -m 755 $D/run-app /usr/local/lib/mkt-hub/run-app
install -m 755 $D/share-regen-units /usr/local/lib/mkt-hub/
install -m 644 "$D/employment_source.py" "$D/gdd_employment.py" /usr/local/lib/mkt-hub/
install -m 644 "$D/mkt-gdd-employment.service" /etc/systemd/system/
install -m 644 $D/mkt-hub.service /etc/systemd/system/mkt-hub.service
# 应用门禁（S0）：同事应用不能主动连本机其他服务；所有 mkt-app-* 排在门禁之后（Wants，门禁出错不拦应用）。
# 撤掉：管理页“服务器 → 应用门禁”；管理页打不开时 bash deploy/guard-rollback.sh（只撤门禁，不停任何应用）
dpkg -s nftables >/dev/null 2>&1 || DEBIAN_FRONTEND=noninteractive apt-get install -y -q nftables >/dev/null
install -m 644 $D/mkt-guard.service /etc/systemd/system/mkt-guard.service
install -d -m 755 /etc/systemd/system/mkt-app-.service.d
install -m 644 $D/mkt-app-guard.conf /etc/systemd/system/mkt-app-.service.d/10-guard.conf
install -d -m 700 /etc/mkt-hub /etc/mkt-hub/secrets /var/lib/mkt-hub
install -d -m 755 /data/apps
install -d -m 750 -o root -g www-data /var/log/mkt-hub   # 操作记录与详细请求日志（nginx 写，中枢读）；属组 www-data，否则每天切换日志后 nginx 子进程打不开新文件
cat > /etc/logrotate.d/mkt-hub <<'LR'
/var/log/mkt-hub/*.log {
    daily
    rotate 183
    missingok
    notifempty
    compress
    delaycompress
    create 0640 www-data www-data
    postrotate
        [ -s /run/nginx.pid ] && kill -USR1 $(cat /run/nginx.pid)
    endscript
}
LR
install -d -m 700 -o www-data -g www-data /data/nginx-body   # 大文件上传时 nginx 中转用，放资料盘
if [ ! -f /etc/mkt-hub/hub.env ]; then
  printf 'MKT_DOMAIN=mkt.bolegames.com\nBOLE_PROJECT=0d5d08a0fa6ec7b20d8814c124d3abbb\nMKT_HUB_PORT=8100\n' > /etc/mkt-hub/hub.env
  chmod 600 /etc/mkt-hub/hub.env
fi
python3 /usr/local/lib/mkt-hub/hubd.py --add-admin "$ADMIN" >/dev/null
[ -f /etc/nginx/mkt-apps.conf ] || echo "# 由中枢生成" > /etc/nginx/mkt-apps.conf

systemctl daemon-reload
systemctl enable --quiet mkt-guard
# 已在跑就只 reload（重新加载规则）；管理员在管理页撤掉过门禁的话（有 /etc/mkt-hub/guard.off），guard.py 会自己跳过
if systemctl is-active --quiet mkt-guard; then systemctl reload mkt-guard || true; else systemctl start mkt-guard || true; fi
# 用户 11-27 定 1a：门禁出错不拦中枢和应用，只提醒（管理页“服务器 → 应用门禁”会标红，并发钉钉）
systemctl is-active mkt-guard >/dev/null || { echo "!! 应用门禁没起来（中枢和应用照常部署），原因："; journalctl -u mkt-guard -n 20 --no-pager; }
# 先换 mkt.conf 再重启中枢：新中枢一起来就可能有人发布，它写的应用转发会用到 mkt.conf 里新加的变量（Codex 复审 #4）
cp $D/mkt.conf /etc/nginx/sites-available/mkt.conf
if ! nginx -t 2>/tmp/nginx-test.txt; then
  cat /tmp/nginx-test.txt
  cp "$BK/mkt.conf" /etc/nginx/sites-available/mkt.conf
  echo "nginx 配置检查没通过，已恢复原来的配置"; exit 1
fi
systemctl reload nginx
if (( ! NO_START )); then
  systemctl enable --now mkt-hub >/dev/null 2>&1
  systemctl restart mkt-hub
  sleep 1
  systemctl is-active mkt-hub >/dev/null || { journalctl -u mkt-hub -n 20 --no-pager; exit 1; }
fi
# 应用转发和主页按最新规则重新生成
(cd /usr/local/lib/mkt-hub && python3 -c "import core,ops; st=core.State('/var/lib/mkt-hub/state.json'); ops.write_nginx(st.data['apps']); ops.write_homepage(st.data['apps'], 'mkt.bolegames.com')")
rm -rf $D
if (( NO_START )); then
  require_stopped
  echo "中枢已停。请在服务器上依次运行，每步成功再继续；重建失败就停在这里："
  echo "  /usr/local/lib/mkt-hub/share-regen-units --dry-run"
  echo "  看过预览，确认后再运行："
  echo "  /usr/local/lib/mkt-hub/share-regen-units && systemctl start mkt-hub"
  echo "Share 撤回工具：$BK/share-rollback.sh"
else
  echo "中枢已上线"
fi
REMOTE
