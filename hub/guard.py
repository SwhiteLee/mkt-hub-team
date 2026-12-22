#!/usr/bin/env python3
"""S0 应用门禁：同事应用（mktapp<端口> 账号）不能主动连本机别的服务。

规则（nftables，只管自己那张表 inet mkt_guard，不动整机其他规则）：
- 只看 mktapp 账号自己发起的连接；nginx 转进来的请求，应用回的包属于“回复”，照常放过。
- 放行：本机 DNS（127.0.0.53/54 的 53 端口）、中枢上报 127.0.0.1:8100、本机 nginx 80/443、连自己的端口。
- 拒绝：其余所有发往本机地址（127.x、::1、本机网卡地址）的 TCP/UDP。外网、内网其他电脑不受影响。

管理员在管理页“撤掉门禁”会留下开关文件 OFF_FLAG：有它就只删表、不装规则（开机、发布、reload 都遵守）。
门禁出错不会拦应用启动（应用对它是 Wants），管理页标红并发钉钉提醒。

用法（root）：
  python3 guard.py            按当前 mktapp 账号重新生成并加载（先检查语法，再一次性替换）
  python3 guard.py --print    只打印规则，不加载
  python3 guard.py --remove   撤掉门禁（删除 inet mkt_guard 表）
"""
import ipaddress
import json
import os
import re
import subprocess
import sys
import tempfile
import time

try:
    import pwd
except ImportError:          # Windows 本机测试没有 pwd
    pwd = None
try:
    import fcntl
except ImportError:
    fcntl = None

TABLE = "mkt_guard"
HUB_PORT = int(os.environ.get("MKT_HUB_PORT", "8100"))
DNS = ("127.0.0.53", "127.0.0.54")
WEB_PORTS = (80, 443)
USER_RE = re.compile(r"mktapp(\d{4})")
# 管理员撤掉门禁后留下的开关文件
OFF_FLAG = os.environ.get("MKT_GUARD_OFF", "/etc/mkt-hub/guard.off")
# 每次加载/撤掉的结果，管理页读它显示状态
STATUS = os.environ.get("MKT_GUARD_STATUS", "/var/lib/mkt-hub/guard-status.json")
LOCK_FILE = os.environ.get("MKT_GUARD_LOCK", "/run/mkt-guard.lock")
LOCK_WAIT = 30
# 上面三个环境变量只给测试用；正式机一律用默认路径（撤回脚本里写死的也是默认路径）


def app_accounts(entries=None):
    """[(uid, 端口)]：从系统账号里找 mktapp<端口>。"""
    out = []
    for p in (entries if entries is not None else pwd.getpwall()):
        m = USER_RE.fullmatch(p.pw_name)
        if m and int(p.pw_uid) > 0:
            out.append((int(p.pw_uid), int(m.group(1))))
    return sorted(set(out))


def local_addrs(ip_json=None):
    """本机网卡上的地址（不含回环，回环单独整段处理）。"""
    if ip_json is None:
        r = subprocess.run(["ip", "-j", "addr", "show"], capture_output=True, text=True, check=True, timeout=15)
        ip_json = r.stdout
    v4, v6 = set(), set()
    for link in json.loads(ip_json or "[]"):
        for a in link.get("addr_info", []):
            try:
                ip = ipaddress.ip_address(a.get("local", "").split("%")[0])
            except ValueError:
                continue
            if ip.is_loopback:
                continue
            (v4 if ip.version == 4 else v6).add(str(ip))
    return sorted(v4), sorted(v6)


def _elems(items):
    return ", ".join(items)


def rules(accounts, v4, v6, hub_port=HUB_PORT):
    """生成整张表的 nft 文本。先建再删再建，保证一次性替换、不留旧规则。"""
    lines = [
        f"table inet {TABLE}",
        f"delete table inet {TABLE}",
        f"table inet {TABLE} {{",
        "    set app_uids {",
        "        type uid",
    ]
    if accounts:
        lines.append(f"        elements = {{ {_elems(str(u) for u, _ in accounts)} }}")
    lines += [
        "    }",
        "    set self_ports {",
        "        type uid . inet_service",
    ]
    if accounts:
        lines.append(f"        elements = {{ {_elems(f'{u} . {p}' for u, p in accounts)} }}")
    lines += ["    }", "    set local4 {", "        type ipv4_addr", "        flags interval",
              "        elements = { 127.0.0.0/8" + "".join(f", {a}" for a in v4) + " }", "    }",
              "    set local6 {", "        type ipv6_addr", "        flags interval",
              "        elements = { ::1" + "".join(f", {a}" for a in v6) + " }", "    }",
              "    chain output {",
              "        type filter hook output priority filter; policy accept;",
              "        ct direction reply return",
              "        meta skuid @app_uids jump app_out",
              "    }",
              "    chain app_out {",
              f"        ip daddr {{ {_elems(DNS)} }} meta l4proto {{ tcp, udp }} th dport 53 return",
              f"        ip daddr 127.0.0.1 tcp dport {int(hub_port)} return",
              # 走正规网址（nginx 80/443）放行：nginx 会用登录态覆盖 X-Hub-* 身份头，伪造无效
              f"        ip daddr @local4 tcp dport {{ {_elems(str(p) for p in WEB_PORTS)} }} return",
              f"        ip6 daddr @local6 tcp dport {{ {_elems(str(p) for p in WEB_PORTS)} }} return",
              "        ip daddr 127.0.0.1 meta skuid . tcp dport @self_ports return",
              "        ip daddr @local4 meta l4proto tcp counter reject with tcp reset",
              "        ip daddr @local4 meta l4proto udp counter reject",
              "        ip6 daddr @local6 meta l4proto tcp counter reject with tcp reset",
              "        ip6 daddr @local6 meta l4proto udp counter reject",
              "    }",
              "}",
              ""]
    return "\n".join(lines)


def nft(*args, stdin_file=None):
    return subprocess.run(["nft", *args] + (["-f", stdin_file] if stdin_file else []),
                          capture_output=True, text=True, timeout=30)


def write_status(**kw):
    kw["time"] = int(time.time())
    try:
        tmp = STATUS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(kw, f, ensure_ascii=False)
        os.replace(tmp, STATUS)
    except OSError:
        pass


def locked(fn):
    """所有加载/撤掉共用一把锁，避免两个进程用新旧两份账号表互相覆盖。"""
    def wrap(*a, **kw):
        if fcntl is None:
            return fn(*a, **kw)
        with open(LOCK_FILE, "w") as lf:
            deadline = time.time() + LOCK_WAIT
            while True:          # 最多等 LOCK_WAIT 秒，不无限卡住（排在后面的应用、中枢都在等它）
                try:
                    fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.time() > deadline:
                        write_status(state="error", error="等门禁锁超时（另一个门禁操作卡住了）")
                        raise SystemExit("等门禁锁超时（另一个门禁操作卡住了）")
                    time.sleep(0.5)
            return fn(*a, **kw)
    return wrap


def _remove():
    """删表。返回 True=删了，False=本来就没有；别的错误直接报错。"""
    r = subprocess.run(["nft", "delete", "table", "inet", TABLE], capture_output=True, text=True, timeout=30)
    if r.returncode == 0:
        return True
    if "No such file" in r.stderr or "does not exist" in r.stderr:
        return False
    raise SystemExit("撤掉门禁失败：" + r.stderr.strip())


def _apply():
    accounts = app_accounts()
    v4, v6 = local_addrs()
    if not v4:
        raise SystemExit("没读到本机网卡地址（网络可能还没准备好），没有加载")
    text = rules(accounts, v4, v6)
    with tempfile.NamedTemporaryFile("w", suffix=".nft", delete=False) as f:
        f.write(text)
        path = f.name
    try:
        r = nft("-c", stdin_file=path)
        if r.returncode != 0:
            raise SystemExit("门禁规则检查没通过，没有加载：\n" + r.stderr)
        r = nft(stdin_file=path)
        if r.returncode != 0:
            raise SystemExit("门禁规则加载失败：\n" + r.stderr)
    finally:
        os.unlink(path)
    return len(accounts)


@locked
def apply():
    if os.path.exists(OFF_FLAG):
        _remove()
        write_status(state="off")
        print("管理员已撤掉应用门禁，不加载规则")
        return
    try:
        n = _apply()
    except SystemExit as e:
        write_status(state="error", error=str(e.code)[-500:])
        raise
    except Exception as e:      # 命令缺失、输出格式变了等
        write_status(state="error", error=f"{type(e).__name__}: {e}"[-500:])
        raise SystemExit(f"门禁加载出错：{e}")
    write_status(state="on", accounts=n)
    print(f"应用门禁已生效：{n} 个应用账号")


@locked
def remove():
    try:
        gone = _remove()
    except SystemExit as e:
        write_status(state="error", error=str(e.code)[-500:])
        raise
    print("应用门禁已撤掉" if gone else "本来就没有应用门禁")
    write_status(state="off" if os.path.exists(OFF_FLAG) else "stopped")


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "--print":
        print(rules(app_accounts(), *local_addrs()))
    elif arg == "--remove":
        remove()
    else:
        apply()
