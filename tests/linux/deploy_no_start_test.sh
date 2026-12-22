#!/bin/bash
# 离线验证 deploy.sh 的真实参数解析、停服核实和启动分支。无需 root 或 SSH。
set -euo pipefail
src=$(dirname "$0")/../../deploy/deploy.sh
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

# 只执行这几段；禁用外部命令，绝不会执行部署或连接服务器。
python3 - "$src" "$work/branches" <<'PY'
from pathlib import Path
import sys

src = Path(sys.argv[1]).read_text()
local, remote = src.split("<<'REMOTE'\n")
assert "NO_START='$NO_START'" in local.splitlines()[-1]
stop = remote[remote.index("require_stopped()"):remote.index("install -d -m 755 /usr/local/lib/mkt-hub")]
start = remote[remote.index("systemctl reload nginx\n"):remote.index("# 应用转发和主页")]
end = remote[remote.index("if (( NO_START ));", remote.index("rm -rf $D\n")):remote.rindex("\nREMOTE")]
Path(sys.argv[2]).write_text(local[local.index("set -euo"):local.index("HERE=")] + stop + start + end)
PY
run() {
  TRACE="$work/trace" bash -c '
    file=$1; shift
    PATH=/no-commands
    BK=/test/backup D=/test/staged
    systemctl() {
      echo "$*" >> "$TRACE"
      if [[ $1 == show ]]; then
        echo LoadState=loaded
        echo MainPID=0
        echo "ActiveState=${MOCK_STATE:-inactive}"
      fi
    }
    install() { :; }
    mkdir() { :; }
    cp() { :; }
    sleep() { :; }
    source "$file"
  ' test "$work/branches" "$@" > "$work/output" 2>&1
}
for order in before after; do
  : > "$work/trace"
  if [[ $order == before ]]; then run --no-start test@example.invalid
  else run test@example.invalid --no-start; fi
  grep -Fxq 'stop mkt-hub' "$work/trace"
  grep -Fxq 'reload nginx' "$work/trace"
  if grep -Eq '(start|restart|enable).*mkt-hub' "$work/trace"; then exit 1; fi
  grep -Fq 'share-regen-units --dry-run' "$work/output"
done
: > "$work/trace"
if MOCK_STATE=active run --no-start test@example.invalid; then exit 1; fi
grep -Fq '无法核实中枢已停止' "$work/output"
if grep -q 'reload nginx' "$work/trace"; then exit 1; fi
if run --no-start; then exit 1; fi
: > "$work/trace"
run test@example.invalid
grep -Fxq 'enable --now mkt-hub' "$work/trace"
grep -Fxq 'restart mkt-hub' "$work/trace"
if grep -Fxq 'stop mkt-hub' "$work/trace"; then exit 1; fi
echo "通过  两种选项顺序、停服核实失败中断、保持停服、默认启动"
