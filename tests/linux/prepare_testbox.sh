#!/bin/bash
# 测试机（WSL Ubuntu 或 Ubuntu 虚拟机）一键准备 + 跑 S0 两套实测。只在测试机用，绝不在正式机跑。
# 用法（root）：bash tests/linux/prepare_testbox.sh /path/to/仓库根目录
set -uo pipefail
REPO="${1:?请给出仓库根目录}"
if [ "$(ps -p 1 -o comm=)" != systemd ]; then
  echo "systemd 没开。WSL 请在 /etc/wsl.conf 写入："
  echo "  [boot]"; echo "  systemd=true"
  echo "然后在 Windows 里运行 wsl --shutdown，再重新打开 Ubuntu。"; exit 1
fi
command -v nft >/dev/null && command -v curl >/dev/null || { apt-get update -qq && apt-get install -y -qq nftables python3 curl iproute2; }
nft list tables >/dev/null || { echo "这台机器的内核不支持 nftables，换虚拟机测"; exit 1; }
echo "系统：$(. /etc/os-release; echo "$PRETTY_NAME")  内核：$(uname -r)  systemd：$(systemctl --version | head -1)"
python3 "$REPO/hub/guard.py" --print > /tmp/s0_rules.nft && nft -c -f /tmp/s0_rules.nft && echo "规则语法检查：通过" || { echo "规则语法检查：失败（见上）"; exit 1; }
R=0
bash "$REPO/tests/linux/s0_guard_test.sh" "$REPO/hub" || R=1
bash "$REPO/tests/linux/s0_systemd_test.sh" "$REPO/hub" || R=1
echo; [ $R -eq 0 ] && echo "== S0 实测全部通过" || echo "== S0 实测有失败项"
exit $R
