#!/bin/bash
# 只撤回 S0 应用门禁（在你自己电脑上运行，通过 ssh 到正式机执行 deploy/guard-off.sh）。
# 不停中枢、不停任何同事应用、不动整机其他防火墙规则和 SSH。平时直接在管理页点“撤掉门禁”就行，这是管理页打不开时的后路。
# 注意：deploy/rollback.sh 是整个中枢回退（会停中枢和全部应用），不要和这个搞混。
# 用法：bash deploy/guard-rollback.sh                  （只撤规则，没在跑的应用只列出来）
#       bash deploy/guard-rollback.sh --start-stopped  （顺便拉起开机自启但没在跑的应用）
set -euo pipefail
cd "$(dirname "$0")"
SSH="/c/Program Files/Git/usr/bin/ssh.exe"; [ -x "$SSH" ] || SSH=ssh
tr -d '\r' < guard-off.sh | "$SSH" sp "sudo GUARD_OFF_BY=guard-rollback.sh bash -s -- ${1:-}"
