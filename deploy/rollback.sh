#!/bin/bash
# 撤回中枢：网址转发恢复到上线前的备份，停掉中枢服务。已发布的同事应用一并停掉（数据留在 /data/apps）。
# 用法：bash deploy/rollback.sh 备份目录名（/root/backup-mkt-hub/ 下面的时间，比如 20261110-180000）
set -euo pipefail
STAMP="${1:?请给出备份时间，ssh sp ls /root/backup-mkt-hub 可以看到}"
SSH="/c/Program Files/Git/usr/bin/ssh.exe"; [ -x "$SSH" ] || SSH=ssh
"$SSH" sp "STAMP='$STAMP' bash -s" <<'REMOTE'
set -euo pipefail
BK=/root/backup-mkt-hub/$STAMP
[ -f "$BK/mkt.conf" ] || { echo "找不到备份 $BK"; exit 1; }
cp "$BK/mkt.conf" /etc/nginx/sites-available/mkt.conf
cp "$BK/index.html" /opt/mkt-portal/index.html
[ -f "$BK/mkt-apps.conf" ] && cp "$BK/mkt-apps.conf" /etc/nginx/mkt-apps.conf   # 两份配置配套恢复
# 检查不过就停在这里，不停任何服务（原来写成 nginx -t && reload，失败时 set -e 不生效，会继续停服务）
if ! nginx -t; then echo "!! nginx 配置检查没通过，没有停任何服务，请找人看"; exit 1; fi
systemctl reload nginx
systemctl disable --now mkt-hub || true
for u in $(systemctl list-units --all --no-legend 'mkt-app-*' | awk '{print $1}'); do systemctl disable --now "$u" || true; done
echo "已撤回：网址转发和主页恢复到 $STAMP 的样子，中枢和同事应用已停（数据还在 /data/apps 和 /var/lib/mkt-hub）"
REMOTE
