"""撤回 Share 挂载、中枢程序和应用配置。在服务器本机用 root 运行。"""
import argparse
import errno
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time

# 直接复用重建脚本的核验方法，保留已发布的单文件工具和备份的独立可运行性。
_regen = runpy.run_path(str(Path(__file__).with_name("share-regen-units")))
ctl = _regen["ctl"]
replace_unit = _regen["replace_unit"]
verify_running = _regen["verify_running"]

INSTALLED = Path("/usr/local/lib/mkt-hub")
UNITS = Path("/etc/systemd/system")
SHARES = Path("/mnt/hub-share")
MOUNT_NAME = re.compile(r"mnt-hub\\x2dshare-([a-z](?:[a-z0-9]|\\x2d){1,31})\.(mount|automount)")
APP_NAME = re.compile(r"mkt-app-([a-z0-9][a-z0-9-]{1,95})\.service")


def mountpoints():
    # 不访问 NAS 或触发 automount，直接读内核挂载表。
    paths = []
    for line in Path("/proc/self/mountinfo").read_bytes().splitlines():
        field = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), line.split()[4])
        path = Path(os.fsdecode(field))
        if SHARES in path.parents:
            paths.append(path)
    return paths


def mount_plan():
    configs = {}
    links = []
    for path in UNITS.iterdir():
        match = MOUNT_NAME.fullmatch(path.name)
        if not match:
            continue
        sid = match[1].replace(r"\x2d", "-")
        target = SHARES / sid
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"{path} 不是中枢生成的普通配置文件")
        lines = path.read_text(encoding="utf-8").splitlines()
        if not (lines and "由中枢生成" in lines[0] and f"Where={target}" in lines):
            raise ValueError(f"无法确认 {path} 属于中枢，保留原文件")
        configs.setdefault(target, []).append(path)
    for kind in ("*.wants", "*.requires"):
        for link in UNITS.glob(kind + "/*"):
            if MOUNT_NAME.fullmatch(link.name):
                if (link.parent.is_symlink() or not link.is_symlink()
                        or link.resolve() != UNITS / link.name):
                    raise ValueError(f"开机项 {link} 指向了其他位置")
                links.append(link)
    return configs, links, mountpoints()


def remove_mounts(configs, links, mounted):
    for target in sorted(set(configs) | set(mounted), key=lambda p: (-len(p.parts), str(p))):
        files = configs.get(target, [])
        if files:
            # 同一个事务停止 automount 和 mount，避免卸载时又被自动挂上。
            print(f"停用挂载 {target}", flush=True)
            ctl("stop", *(p.name for p in files))
        for _ in range(mounted.count(target)):
            if target not in mountpoints():
                break
            subprocess.run(["umount", "--", str(target)], check=True, timeout=60)
    remaining = mountpoints()
    if remaining:
        raise RuntimeError(f"仍有挂载：{remaining}")
    for path in links:
        path.unlink()
    for files in configs.values():
        for path in files:
            path.unlink()
    if any(mount_plan()):
        raise RuntimeError("仍有挂载、挂载配置或开机项")
    for target in configs:
        try:
            target.rmdir()
        except OSError as exc:
            if exc.errno not in (errno.ENOENT, errno.ENOTEMPTY):
                raise


def service_state(unit):
    out = ctl("show", "--all", "-p", "LoadState", "-p", "ActiveState", "-p", "MainPID", unit)
    props = dict(line.split("=", 1) for line in out.splitlines())
    if props["LoadState"] != "loaded":
        raise RuntimeError(f"{unit} 的配置未载入：{props['LoadState']}")
    return props["ActiveState"], int(props["MainPID"])


def app_plan(state, deploy, backup):
    apps = json.loads(state.read_text(encoding="utf-8"))["apps"]
    if not backup.is_dir():
        raise ValueError(f"找不到应用配置备份目录 {backup}")
    saved = {p.name: p for p in backup.glob("mkt-app-*.service")}
    baseline = deploy / "app-units"
    if baseline.is_dir():
        originals = {p.name: p for p in baseline.glob("mkt-app-*.service")}
        for name, path in saved.items():
            if name not in originals or path.read_bytes() != originals[name].read_bytes():
                raise ValueError(f"{name} 的两份备份不一致，请核对部署批次")
        saved = {**originals, **saved}
    live = {p.name for p in UNITS.glob("mkt-app-*.service")}
    if live != saved.keys():
        raise ValueError("当前应用与备份清单不齐：" + "、".join(sorted(live ^ saved.keys())))
    result = {}
    for name, path in sorted(saved.items()):
        match = APP_NAME.fullmatch(name)
        if not match or path.is_symlink() or not path.is_file() or (UNITS / name).is_symlink():
            raise ValueError(f"应用配置文件不正确：{path}")
        if any(b"/mnt/hub-share/" in line for line in path.read_bytes().splitlines()
               if line.lstrip().startswith((b"RequiresMountsFor=", b"BindReadOnlyPaths=", b"BindPaths="))):
            raise ValueError(f"{path} 还会挂载 Share，请核对是否选了上线前的备份")
        app = apps.get(match[1], {})
        port = app.get("port")
        if app.get("id") != match[1] or type(port) is not int or not 0 < port < 65536:
            raise ValueError(f"状态文件找不到 {name} 的应用编号或端口")
        active, pid = service_state(name)
        if active not in ("active", "inactive", "failed") or (active == "active") != (pid > 0):
            raise RuntimeError(f"{name} 运行状态还不稳定（{active}, PID={pid}）")
        result[name] = (path, port, pid)
    return result


def restore_program(old, lib):
    # 整目录换回才能去掉本次新增的模块。复制失败时仍保留完整的现版。
    with tempfile.TemporaryDirectory(dir=lib.parent, prefix=".share-restore-") as tmp:
        staged = Path(tmp) / "old"
        displaced = Path(tmp) / "current"
        shutil.copytree(old, staged, symlinks=True)
        lib.rename(displaced)
        try:
            staged.rename(lib)
        except BaseException:
            displaced.rename(lib)
            raise


def rollback(args):
    if os.geteuid() != 0:
        raise ValueError("请用 root 运行")
    test_lib = os.environ.get("MKT_ROLLBACK_TEST_HUB")
    if test_lib and os.path.lexists(INSTALLED / "hubd.py"):
        raise ValueError("装有正式中枢，拒绝测试模式")
    lib = Path(test_lib).resolve() if test_lib else INSTALLED
    unit = "mkt-share-rollback-test.service" if test_lib else "mkt-hub.service"
    state = Path(os.environ["MKT_STATE_DIR"] if test_lib else "/var/lib/mkt-hub") / "state.json"
    if not (lib / "hubd.py").is_file():
        raise ValueError(f"{lib} 没有安装 hubd.py")
    deploy, backup = args.deploy.resolve(strict=True), args.units.resolve(strict=True)
    old = deploy / "lib"
    if old == lib or old.is_relative_to(lib) or lib.is_relative_to(old):
        raise ValueError("程序目录与备份目录重叠")
    for name in ("hubd.py", "core.py", "ops.py", "run-app", "bole.py", "software.py",
                 "activity.py", "relay.py", "dingtalk.py", "guard.py"):
        if not (old / name).is_file():
            raise ValueError(f"旧中枢备份缺少 {name}")
    if "def share_reconcile(" in (old / "hubd.py").read_text(encoding="utf-8"):
        raise ValueError("备份中的中枢会在启动时重建 Share 配置，请选上线前的备份")

    import fcntl
    lock = os.open(state.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # 与重建脚本共用同一把锁
        restore_services(unit, lib, state, deploy, backup, args.dry_run)
    finally:
        os.close(lock)


def restore_services(unit, lib, state, deploy, backup, dry_run):
    old = deploy / "lib"
    stage = "核对备份和运行状态"
    changed = False
    apps = {}
    try:
        service_state(unit)
        apps = app_plan(state, deploy, backup)
        mounts = mount_plan()
        if dry_run:
            print(f"预览：停 {unit}，卸载 {len(mounts[2])} 层挂载，清除 "
                  f"{sum(map(len, mounts[0].values()))} 份挂载配置和 {len(mounts[1])} 个开机项")
            print(f"从 {old} 恢复程序。恢复 {len(apps)} 份应用配置后重新载入服务")
        else:
            stage = f"停止 {unit}"
            changed = True
            ctl("stop", unit)
            if service_state(unit) != ("inactive", 0):
                raise RuntimeError("无法确认中枢已停")
            stage = "核对停中枢后的应用和挂载清单"
            # 排除预检和停中枢之间恰好有人发布、挂载或下架的情形。
            apps = app_plan(state, deploy, backup)
            mounts = mount_plan()

        # 卸载可能连带停应用；失败后重跑也必须保留第一次的运行名单。
        journal = deploy / ".share-rollback-running.json"
        stage = "核对撤回前的应用运行名单"
        if journal.exists():
            running = json.loads(journal.read_text())
            if set(running) != set(apps) or any(type(v) is not int or v < 0 for v in running.values()):
                raise ValueError(f"之前撤回的应用名单和本次不符，请检查 {journal}")
        else:
            running = {name: pid for name, (_, _, pid) in apps.items()}
            if not dry_run:
                replace_unit(journal, json.dumps(running).encode(), state)
        if dry_run:
            for name in apps:
                print(f"{name}：{'重启并检查 HTTP' if running[name] else '保持停止'}")
            print(f"最后启动 {unit}")
            return

        stage = "卸载素材库并清除挂载配置和开机项"
        remove_mounts(*mounts)
        stage = f"从 {old} 恢复旧中枢程序"
        restore_program(old, lib)
        for name, (path, _, _) in apps.items():
            stage = f"从 {path} 恢复 {name}"
            replace_unit(UNITS / name, path.read_bytes(), path)
        stage = "重新载入服务配置"
        ctl("daemon-reload")
        for name, (_, port, pid) in apps.items():
            stage = f"核实 {name}"
            if running[name]:
                ctl("restart", name)
                verify_running(name, port, pid or running[name])
                print(f"{name}：已重启，端口 {port} 有 HTTP 应答", flush=True)
            elif service_state(name) not in (("inactive", 0), ("failed", 0)):
                raise RuntimeError("原先停止的应用被拉起")
        stage = "核实应用重启后没有重新挂载"
        if any(mount_plan()):
            raise RuntimeError("应用重启后又出现 Share 挂载或配置")
        stage = f"启动旧中枢 {unit}"
        ctl("start", unit)
        active, pid = service_state(unit)
        time.sleep(1)
        if active != "active" or pid <= 0 or service_state(unit) != ("active", pid):
            raise RuntimeError("旧中枢启动后一秒内未能保持运行")
        journal.unlink()
        print("Share 已撤回，旧中枢已启动")
    except (Exception, KeyboardInterrupt) as exc:
        print(f"停在「{stage}」：{exc}", file=sys.stderr)
        if changed:
            try:
                configs, links, mounted = mount_plan()
                print("现有挂载：" + ("、".join(map(str, mounted)) or "无") +
                      f"；挂载配置 {sum(map(len, configs.values()))} 份，开机项 {len(links)} 个",
                      file=sys.stderr)
            except Exception as probe:
                print(f"挂载清单未能核实：{probe}", file=sys.stderr)
            for name in [unit, *apps]:
                try:
                    active, pid = service_state(name)
                    print(f"{name}：{active}, PID={pid}", file=sys.stderr)
                except Exception:
                    print(f"{name}：状态未能核实", file=sys.stderr)
            print(f"保留备份 {deploy} 和 {backup}。请核对报错后再继续。", file=sys.stderr)
        else:
            print("预检中止，服务和文件保持原状。", file=sys.stderr)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("deploy", type=Path, help="deploy.sh 生成的备份目录")
    parser.add_argument("units", type=Path, help="share-regen-units 输出的 unit-backup 目录")
    try:
        rollback(parser.parse_args())
    except (Exception, KeyboardInterrupt) as error:
        sys.exit(f"撤回未完成：{error}")
