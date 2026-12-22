"""在服务器上真正动手的部分：建账号、装依赖、写服务、启动、检查、改 nginx、更新主页。

每一步失败都给出大白话原因；新版本没跑起来时，旧版本保持不动。
"""
import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

import core
import dirlists

APPS_ROOT = Path(os.environ.get("MKT_APPS_ROOT", "/data/apps"))
UNIT_DIR = Path("/etc/systemd/system")
SECRETS = Path("/etc/mkt-hub/secrets")
NGINX_APPS = Path("/etc/nginx/mkt-apps.conf")
PORTAL = Path("/opt/mkt-portal/index.html")
PORTAL_TEMPLATE = Path("/usr/local/lib/mkt-hub/index.base.html")   # build_portal 生成、含 <!--HUB-APPS--> 占位


def run(*cmd, check=True, timeout=600, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])} 失败：{(r.stderr or r.stdout).strip()[-600:]}")
    return r


def ensure_user(user):
    if run("id", "-u", user, check=False).returncode != 0:
        run("useradd", "--system", "--no-create-home", "--home-dir", "/nonexistent", "--shell", "/usr/sbin/nologin", user)
    guard_reload()


GUARD = Path("/usr/local/lib/mkt-hub/guard.py")
GUARD_OFF = Path(os.environ.get("MKT_GUARD_OFF", "/etc/mkt-hub/guard.off"))
GUARD_STATUS = Path(os.environ.get("MKT_GUARD_STATUS", "/var/lib/mkt-hub/guard-status.json"))


def guard_reload(required=True):
    """应用账号有增减后，重新加载应用门禁（S0）。
    用户 11-27 定 1a：门禁出问题不拦发布、不拦删除、不拦应用，只在管理页标红并发钉钉提醒（结果记在 GUARD_STATUS）。
    管理员撤掉门禁后（有 GUARD_OFF），guard.py 自己会跳过，不会把规则装回去。"""
    if not GUARD.exists():
        return
    try:
        run("/usr/bin/python3", str(GUARD), check=False, timeout=60)
    except Exception as e:      # 超时等：不能让发布/删除半路中断，记下来让管理页告警
        _guard_note_error(f"门禁刷新没完成：{type(e).__name__}")


def _guard_note_error(msg):
    try:
        GUARD_STATUS.write_text(json.dumps({"state": "error", "error": msg, "time": int(time.time())},
                                           ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _guard_table():
    """门禁表在不在：'yes' / 'no' / 'unknown'（查询本身出错，没法确认）。"""
    try:
        r = run("nft", "list", "table", "inet", "mkt_guard", check=False, timeout=20)
    except Exception:
        return "unknown"
    if r.returncode == 0:
        return "yes"
    if "No such file" in r.stderr or "does not exist" in r.stderr:
        return "no"
    return "unknown"


def guard_status():
    """管理页用：门禁现在什么情况（不会抛错，查不清就如实说查不清）。
    level：ok=生效中 / off=管理员撤掉了 / alarm=该生效没生效或状态对不上；reason 是给人看的原因。"""
    off = None
    try:
        if GUARD_OFF.exists():
            try:
                off = json.loads(GUARD_OFF.read_text(encoding="utf-8") or "{}")
            except ValueError:
                off = {}
    except OSError:
        off = {}
    try:
        last = json.loads(GUARD_STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = {}
    installed = GUARD.exists()
    table = _guard_table() if installed else "no"
    err = (last.get("error") or "")[-300:]
    if not installed:
        level, reason = "ok", ""
    elif table == "unknown":
        level, reason = "alarm", "查不到门禁规则的状态（nft 查询出错）"
    elif off is not None:
        level, reason = ("off", "") if table == "no" else ("alarm", "已经撤掉，但门禁规则还在")
    elif table == "no":
        level, reason = "alarm", err or "没有找到门禁规则"
    elif last.get("state") == "error":
        level, reason = "alarm", "旧规则还在，但最近一次更新失败，新发布的应用可能没受保护：" + err
    else:
        level, reason = "ok", ""
    return {"installed": installed, "off": off, "table": table == "yes", "table_state": table, "last": last,
            "level": level, "reason": reason, "alarm": level == "alarm"}


def _stopped_apps():
    """“开机自启但现在没在跑”的应用名单（只列出来，不擅自拉起：可能是有人故意停下维护）。"""
    try:
        r = run("systemctl", "list-unit-files", "mkt-app-*.service", "--state=enabled", "--no-legend", "--plain",
                check=False, timeout=30)
    except Exception:
        return []
    out = []
    for line in r.stdout.splitlines():
        unit = line.split()[0] if line.split() else ""
        if unit.startswith("mkt-app-") and run("systemctl", "is-active", "--quiet", unit, check=False).returncode != 0:
            out.append(unit)
    return out


def guard_set(on, who=""):
    """管理页一键撤掉 / 恢复门禁。只改规则：不停、不重启、也不擅自拉起任何应用。"""
    if not GUARD.exists():
        raise core.Refuse("服务器上没装应用门禁，不用撤也没法恢复。")
    if not on:
        GUARD_OFF.parent.mkdir(parents=True, exist_ok=True)
        GUARD_OFF.write_text(json.dumps({"by": who, "at": int(time.time())}, ensure_ascii=False), encoding="utf-8")
        try:
            r = run("/usr/bin/python3", str(GUARD), "--remove", check=False, timeout=60)
            why = (r.stderr or r.stdout or "")[-300:]
        except Exception as e:
            why = f"{type(e).__name__}"
        t = _guard_table()
        if t != "no":
            raise core.Refuse(("开关已关，但门禁规则还在：" if t == "yes" else "开关已关，但没法确认规则删掉了没有：") + why)
        stopped = _stopped_apps()
        return "已撤掉应用门禁：同事应用照常在跑，以后发布和重启服务器也不会自动装回去。" + (
            f"另外有 {len(stopped)} 个应用现在没在跑（{', '.join(u[8:-8] for u in stopped[:10])}），"
            "如需要请在下面应用列表里单独启动。" if stopped else "")
    GUARD_OFF.unlink(missing_ok=True)
    t0 = int(time.time())
    errs = []
    try:
        if run("systemctl", "enable", "--quiet", "mkt-guard", check=False).returncode != 0:
            errs.append("没能设成开机自动生效")
        act = "reload" if run("systemctl", "is-active", "--quiet", "mkt-guard", check=False).returncode == 0 else "start"
        r = run("systemctl", act, "mkt-guard", check=False, timeout=120)
        if r.returncode != 0:
            errs.append((r.stderr or "门禁服务启动失败").strip()[-200:])
    except Exception as e:
        errs.append(f"门禁服务没响应（{type(e).__name__}）")
    st = guard_status()
    fresh = (st["last"].get("time") or 0) >= t0 and st["last"].get("state") == "on"
    if errs or st["level"] != "ok" or not fresh:
        raise core.Refuse("门禁没恢复成功（应用不受影响，照常在跑）：" +
                          "；".join(errs + [st["reason"] or ("" if fresh else "没收到这次加载成功的结果")]).strip("；")[-300:])
    return f"已恢复应用门禁：{st['last'].get('accounts', '?')} 个应用受保护，应用没有重启。"


def install_deps(app, release, deps):
    """在沙盒里用应用自己的账号装依赖（装依赖时会跑第三方代码，所以也要隔离）。"""
    user = core.app_user(app)
    deps.mkdir(parents=True, exist_ok=True)
    shutil.chown(deps, user, user)
    sandbox = ["systemd-run", "--wait", "--pipe", "--collect", "--quiet", f"--uid={user}", f"--gid={user}",
               "-p", "ProtectSystem=strict", "-p", "ProtectHome=yes", "-p", "PrivateTmp=yes", "-p", "NoNewPrivileges=yes",
               "-p", f"ReadWritePaths={deps}", "-p", "MemoryMax=2G", "-p", "RuntimeMaxSec=900",
               "-p", "InaccessiblePaths=" + " ".join(f"-{p}" for p in core.SENSITIVE if p != "/data"),
               f"--working-directory={release}", f"--setenv=HOME={deps}"]
    if app["type"] == "python" and (release / "requirements.txt").exists():
        r = run(*sandbox, "/bin/sh", "-c",
                f'python3 -m venv "{deps}/venv" && "{deps}/venv/bin/pip" install --disable-pip-version-check -q -r requirements.txt',
                check=False, timeout=960)
        if r.returncode != 0:
            raise core.Refuse("装 requirements.txt 里的依赖失败。最后几行报错：\n" + (r.stderr or r.stdout)[-800:])
    if app["type"] == "node" and (release / "package.json").exists():
        lock = "ci" if (release / "package-lock.json").exists() else "install"
        r = run(*sandbox, "/bin/sh", "-c",
                f'cp package.json {"package-lock.json " if lock == "ci" else ""}"{deps}/" && cd "{deps}" && npm {lock} --omit=dev --no-audit --no-fund -q',
                check=False, timeout=960)
        if r.returncode != 0:
            raise core.Refuse("npm 装依赖失败。最后几行报错：\n" + (r.stderr or r.stdout)[-800:])


def health(port, tries=20):
    for _ in range(tries):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as r:
                if r.status < 500:
                    return True
        except urllib.error.HTTPError as e:
            if e.code < 500:
                return True
        except OSError:
            pass
        time.sleep(1)
    return False


def app_ready(app, tries=20):
    """发布和重启只检查中转自身。发布者电脑的在线状态由日常巡检检查。"""
    if app.get("type") != "relay":
        return health(app["port"], tries=tries)
    for attempt in range(tries):
        conn = http.client.HTTPConnection("127.0.0.1", app["port"], timeout=3)
        try:
            conn.request("OPTIONS", "*")
            with conn.getresponse() as response:
                if response.status == 204 and response.getheader("X-Mkt-Relay-Ready") == "1":
                    return True
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        if attempt + 1 < tries:
            time.sleep(1)
    return False


def logs(aid, n=25):
    return run("journalctl", "-u", f"mkt-app-{aid}", "-n", str(n), "--no-pager", "-o", "cat", check=False).stdout[-1500:]


def prepare_tmp(base, user):
    """应用的临时文件夹（在资料盘上，挂成应用里的 /tmp）。每次发布清空。"""
    tmp = Path(base) / "tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir()
    shutil.chown(tmp, user, user)
    os.chmod(tmp, 0o700)


def deploy(app, staged, env_text=None, shares=(), directory=None):
    """把已检查过的 staged 目录装成应用 app 并启动。成功返回 True；失败抛 Refuse，旧版本不受影响。
    shares：已批准且启用的 Share 库（由中枢按当前批准算好）。新版本起不来时，服务配置也一起退回，
    不会让旧代码带着新权限跑。"""
    directory = directory or {}
    unit_text = "" if app["type"] == "download" else core.systemd_unit(app, APPS_ROOT.as_posix(), shares=shares, directory=directory)
    aid = app["id"]
    base = APPS_ROOT / aid
    if app["type"] == "download":
        return deploy_download(app, staged, base)
    with app_lock(aid):
        result = _deploy(app, staged, env_text, unit_text, base, directory)
        _restart_marker(aid).unlink(missing_ok=True)
        return result


def _deploy(app, staged, env_text, unit_text, base, directory=None):
    aid = app["id"]
    user = core.app_user(app)
    ensure_user(user)
    new = base / f"release.new"
    old = base / "release"
    if new.exists():
        shutil.rmtree(new)
    base.mkdir(parents=True, exist_ok=True)
    os.chmod(base, 0o755)
    shutil.copytree(staged, new)
    run("chown", "-R", "root:root", str(new))
    run("chmod", "-R", "a+rX,go-w", str(new))
    data = base / "data"
    data.mkdir(exist_ok=True)
    shutil.chown(data, user, user)
    os.chmod(data, 0o700)
    prepare_tmp(base, user)
    install_deps(app, new, base / "deps")
    if app["type"] == "node" and (base / "deps" / "node_modules").exists():
        link = new / "node_modules"
        if link.exists() or link.is_symlink():
            raise core.Refuse("发布包里不要带 node_modules 文件夹，服务器会自己装。")
        link.symlink_to(base / "deps" / "node_modules")
    if env_text is None:
        clean_saved_env(aid)
    else:
        SECRETS.mkdir(parents=True, exist_ok=True)
        os.chmod(SECRETS.parent, 0o700)
        p = SECRETS / f"{aid}.env"
        p.write_text(env_text, encoding="utf-8")
        os.chmod(p, 0o600)
    # 先停止旧代码再交付新增名单。回退时只保留新旧两版都有的授权。
    directory = directory or {}
    previous = dirlists.installed(app)
    retained = {s: directory[s] for s in previous & directory.keys()}
    svc = f"mkt-app-{aid}"
    if previous or directory:
        if any(item is None for _, item in directory.values()):
            raise core.Refuse("名单还没有完整的通讯录数据")
        if _still_running(svc):
            _stop_checked(svc)
    try:
        dirlists.sync_files(app, directory)
        return _activate_release(app, base, new, old, unit_text, retained, directory)
    except Exception:
        if directory.keys() - previous:
            dirlists.sync_files(app, retained)
        raise


def _activate_release(app, base, new, old, unit_text, retained, directory):
    aid = app["id"]
    backup = base / "release.prev"
    if backup.exists():
        shutil.rmtree(backup)
    if old.exists():
        old.rename(backup)
    new.rename(old)
    unit = UNIT_DIR / f"mkt-app-{aid}.service"
    old_unit = unit.read_text(encoding="utf-8") if unit.exists() else None
    unit.write_text(unit_text, encoding="utf-8")
    run("systemctl", "daemon-reload")
    run("systemctl", "enable", "--quiet", f"mkt-app-{aid}")
    svc = f"mkt-app-{aid}"
    wanted = unit_shares(unit_text)
    check_shares = wanted or unit_shares(old_unit) or app.get("share_applied") or app.get("share_uncertain")
    check_directory = bool(directory or ":/hub-directory" in (old_unit or ""))
    if check_shares or check_directory:
        _stop_checked(svc)
        run("systemctl", "start", svc, check=False)
        healthy, _ = _verify(app, "0", wanted, directory if check_directory else None)
    else:
        run("systemctl", "restart", svc, check=False)
        healthy = app_ready(app)
    if not healthy:
        detail = "详情请管理员查看应用日志。" if check_shares or check_directory else "程序最后的输出：\n" + logs(aid)
        if directory:
            dirlists.sync_files(app, retained)
        if backup.exists() and old_unit:          # 退回旧版本（代码和服务配置一起退）
            shutil.rmtree(old)
            backup.rename(old)
            unit.write_text(old_unit, encoding="utf-8")
            run("systemctl", "daemon-reload", check=False)
            run("systemctl", "restart", f"mkt-app-{aid}", check=False)
            raise core.Refuse("新版本启动后打不开，已经退回上一个能用的版本。" + detail)
        run("systemctl", "disable", "--now", f"mkt-app-{aid}", check=False)
        message = "应用启动后打不开。请检查素材库配置和应用端口。" if check_shares else (
            "应用启动后打不开（端口没响应）。要监听环境变量 PORT 的端口、地址 127.0.0.1。")
        raise core.Refuse(message + detail)
    return True


def extract_exe_icon(folder):
    """包里没放图标时，从 exe 里取出它自带的图标（最大的那张）存成 icon.png。取不到就算了。"""
    import software
    folder = Path(folder)
    if software.find_icon(folder):
        return
    exes = sorted(folder.glob("*.exe"), key=lambda f: -f.stat().st_size)
    if not exes or not shutil.which("wrestool"):
        return
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        run("wrestool", "-x", "-t", "14", str(exes[0]), "-o", t, check=False, timeout=60)
        icos = sorted(Path(t).glob("*.ico"), key=lambda f: -f.stat().st_size)
        if not icos:
            return
        out = Path(t) / "png"
        out.mkdir()
        run("icotool", "-x", "-o", str(out), str(icos[0]), check=False, timeout=60)
        import re as _re

        def area(f):
            m = _re.search(r"_(\d+)x(\d+)x\d+\.png$", f.name)
            return int(m.group(1)) * int(m.group(2)) if m else 0
        pngs = sorted(out.glob("*.png"), key=area)
        if pngs:
            shutil.copyfile(pngs[-1], folder / "icon.png")
            os.chmod(folder / "icon.png", 0o644)


def deploy_download(app, staged, base):
    """“下载”类型：不用跑程序，nginx 直接把文件发出去。生成一个下载页。"""
    new, old, backup = base / "release.new", base / "release", base / "release.prev"
    if new.exists():
        shutil.rmtree(new)
    base.mkdir(parents=True, exist_ok=True)
    os.chmod(base, 0o755)
    shutil.copytree(staged, new)
    extract_exe_icon(new)
    import software
    app["files"], _ = software.file_infos(new)
    (new / "index.html").write_text(core.download_page(app, new, standalone=True), encoding="utf-8")
    run("chown", "-R", "root:root", str(new))
    run("chmod", "-R", "a+rX,go-w", str(new))
    if backup.exists():
        shutil.rmtree(backup)
    if old.exists():
        old.rename(backup)
    new.rename(old)
    if backup.exists():          # 软件包很大，旧版本不留，省硬盘
        shutil.rmtree(backup)
    return True


def remove_app(app):
    """停掉、删服务和账号，文件挪进回收站 /data/apps/.trash（30 天后清掉）。"""
    aid = app["id"]
    stop(app, remove_files=True)
    folder = dirlists.app_folder(app)
    if folder.exists():
        dirlists.sync_files(app, {})
        folder.rmdir()
    trash = APPS_ROOT / ".trash"
    trash.mkdir(mode=0o700, exist_ok=True)
    src = APPS_ROOT / aid
    if src.exists():
        src.rename(trash / f"{aid}-{time.strftime('%Y%m%d-%H%M%S')}")
    (SECRETS / f"{aid}.env").unlink(missing_ok=True)
    if app.get("port"):
        run("userdel", core.app_user(app), check=False)
        guard_reload(required=False)


def clean_trash(days=30):
    trash = APPS_ROOT / ".trash"
    if not trash.exists():
        return
    cutoff = time.time() - days * 86400
    for d in trash.iterdir():
        if d.stat().st_mtime < cutoff:
            shutil.rmtree(d, ignore_errors=True)


def stop(app, remove_files=False):
    """停掉应用并核实真的停了（整组进程都退出）；停不下来就强杀，还不行抛 Refuse，调用方不能当成已停。"""
    aid = app["id"]
    if app.get("type") == "download":
        return
    svc = f"mkt-app-{aid}"
    with app_lock(aid):
        unit = UNIT_DIR / f"{svc}.service"
        if unit.exists() or _still_running(svc):
            _stop_checked(svc, disable=True)
        _restart_marker(aid).unlink(missing_ok=True)
        if remove_files:
            dirlists.sync_files(app, {})
            unit.unlink(missing_ok=True)
            run("systemctl", "daemon-reload")  # 即使上次已经删了文件，也须重试通知 systemd


def _stop_checked(svc, disable=False):
    """调用方已拿应用锁。先让 systemd 取消自动重启，再核实整个进程组。"""
    args = ("disable", "--now") if disable else ("stop",)
    try:
        result = run("systemctl", *args, svc, check=False, timeout=120)
    except subprocess.TimeoutExpired:
        result = None
    if _still_running(svc):
        run("systemctl", "kill", "-s", "KILL", svc, check=False, timeout=30)
        run("systemctl", "stop", svc, check=False, timeout=30)
        if _still_running(svc):
            raise core.Refuse(f"应用 {svc} 停不下来，请管理员检查服务")
    if disable and (result is None or result.returncode):
        run("systemctl", "disable", svc, timeout=30)


def _restart_marker(aid):
    # 中枢可能在 stop 成功与 start 完成之间退出。此标记只用于恢复这次重启。
    return UNIT_DIR / f".mkt-app-{aid}.share-restart"


def _still_running(svc):
    r = run("systemctl", "show", "--all", "-p", "ActiveState", "-p", "LoadState", "-p", "ControlGroup", svc,
            check=False, timeout=30)
    props = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
    missing = props.get("LoadState") == "not-found" and props.get("ActiveState") == "inactive"
    if (r.returncode and not missing) or not props.get("ActiveState") or ("ControlGroup" not in props and not missing):
        raise core.Refuse(f"无法核实 {svc} 的运行状态，请管理员检查服务")
    if props["ActiveState"] not in ("inactive", "failed"):
        return True
    root = Path("/sys/fs/cgroup")
    group = props.get("ControlGroup") or f"/system.slice/{svc}.service"
    events = root / group.lstrip("/") / "cgroup.events"
    try:
        return "populated 0" not in events.read_text().splitlines()
    except FileNotFoundError:
        if not events.parent.exists() and (not props.get("ControlGroup") or (root / "cgroup.controllers").is_file()):
            return False  # systemd 已移除空组
        raise core.Refuse(f"无法核实 {svc} 的剩余进程，请管理员检查服务")


def write_nginx(apps):
    """写应用转发段落，nginx -t 通过才生效；不通过就恢复原来的。"""
    new = core.nginx_locations(apps)
    old = NGINX_APPS.read_text(encoding="utf-8") if NGINX_APPS.exists() else None
    NGINX_APPS.write_text(new, encoding="utf-8")
    if run("nginx", "-t", check=False).returncode != 0:
        if old is None:
            NGINX_APPS.unlink()
        else:
            NGINX_APPS.write_text(old, encoding="utf-8")
        raise RuntimeError("网址转发配置检查没通过，已恢复原样")
    run("systemctl", "reload", "nginx")


def write_homepage(apps, domain):
    if not PORTAL_TEMPLATE.exists():
        return
    html = PORTAL_TEMPLATE.read_text(encoding="utf-8").replace("<!--HUB-APPS-->", core.homepage_cards(apps, domain))
    tmp = PORTAL.with_suffix(".tmp")
    tmp.write_text(html, encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, PORTAL)


def usage():
    def disk(p):
        try:
            s = os.statvfs(p)
            return {"used": (s.f_blocks - s.f_bfree) * s.f_frsize, "total": s.f_blocks * s.f_frsize}
        except OSError:
            return None
    mem = {}
    try:
        for line in open("/proc/meminfo"):
            k, v = line.split(":")
            mem[k] = int(v.split()[0]) * 1024
    except OSError:
        pass
    backup = {}
    try:
        backup = json.loads(Path("/data/backup/system/status.json").read_text())
    except (OSError, ValueError):
        pass
    return {"mem": {"used": mem.get("MemTotal", 0) - mem.get("MemAvailable", 0), "total": mem.get("MemTotal", 0)},
            "root": disk("/"), "data": disk("/data"),
            "backup": {"ok": backup.get("ok"), "time": backup.get("time"), "count": backup.get("snapshots")}}


# ------------------------------------------------------------------ Share 素材库（只读 NFS）
SHARE_ROOT = Path(core.SHARE_ROOT)


def share_mount(lib, timeout=60):
    """写库的挂载单元并挂上。返回 (成功?, 大白话原因)。不抛错：调用方记下结果给管理页看。"""
    sid = core.check_share_lib(lib)[0]
    SHARE_ROOT.mkdir(parents=True, exist_ok=True)
    os.chown(SHARE_ROOT, 0, 0)
    os.chmod(SHARE_ROOT, 0o700)
    name = core.share_mount_name(sid)
    try:
        (UNIT_DIR / name).write_text(core.share_mount_unit(lib), encoding="utf-8")
        run("systemctl", "daemon-reload", timeout=60)
        r = run("systemctl", "enable", "--now", name, check=False, timeout=timeout)
        if r.returncode:
            ok, msg = False, "挂不上，请检查 IT 核准的路径和 NAS 连通性"
        else:
            ok, msg = share_probe(sid, lib)
    except Exception as e:
        ok, msg = False, f"挂载没完成（{type(e).__name__}）"
    if not ok:
        undone, why = share_unmount(sid)
        if not undone:
            msg += "；" + why
    return ok, msg


def share_unmount(sid, timeout=60):
    """停用/删除库：卸载并删掉挂载单元（先撤完应用再调）。返回 (成功?, 原因)。"""
    name = core.share_mount_name(sid)
    try:
        unit = UNIT_DIR / name
        if unit.exists():
            run("systemctl", "disable", "--now", name, timeout=timeout)
        elif share_mounted(sid):
            run("systemctl", "stop", name, timeout=timeout)
        if share_mounted(sid):
            return False, "仍有挂载，请检查是否还有程序在用"
        if unit.exists():
            unit.unlink()
        run("systemctl", "daemon-reload", timeout=60)
    except Exception as e:
        return False, f"卸载没完成（{type(e).__name__}）"
    try:
        (SHARE_ROOT / sid).rmdir()
    except OSError:
        pass
    return True, "已卸载"


def share_mounted(sid):
    # 读取内核挂载表，路径只含合法库编号。读不到就让调用方报告失败。
    target = str(SHARE_ROOT / sid)
    return any(line.split()[4] == target for line in Path("/proc/self/mountinfo").read_text().splitlines())


def share_probe(sid, lib=None):
    """库能不能读：有没有挂上、NAS 现在还应不应答（限时，NAS 卡住也不会卡住中枢）。"""
    try:
        if not share_mounted(sid):
            return False, "没有挂上"
        if lib:
            mount = run("findmnt", "-n", "-M", str(SHARE_ROOT / sid), "-o", "FSTYPE,SOURCE,OPTIONS",
                        check=False, timeout=20)
            fields = mount.stdout.split()
            if (mount.returncode or len(fields) != 3 or fields[0] not in ("nfs", "nfs4")
                    or fields[1] != f"{lib['server']}:{lib['export']}" or "ro" not in fields[2].split(",")):
                return False, "挂载来源或只读设置与登记不符"
        # 用 stat -f：每次真的去问 NAS（ls 会用缓存，断线了还报“可读”）；KILL 保证卡住的检查一定结束
        r = run("timeout", "-s", "KILL", "15", "stat", "-f", "--", str(SHARE_ROOT / sid), check=False, timeout=30)
    except Exception as e:
        return False, f"检查没完成（{type(e).__name__}）"
    if r.returncode != 0:
        return False, "挂上了但读不了：" + (r.stderr or ("超时" if r.returncode in (124, 137, -9) else "")).strip()[-200:]
    return True, "可读"


import threading
_APP_LOCKS = {}
_APP_LOCKS_GUARD = threading.Lock()


def app_lock(aid):
    """同一个应用的服务配置一次只改一处（发布和素材库生效不会互相覆盖）。"""
    with _APP_LOCKS_GUARD:
        return _APP_LOCKS.setdefault(aid, threading.Lock())


def unit_shares(text):
    """从服务配置里读出现在放进去的库（用来判断是加还是撤）。"""
    out = []
    for line in (text or "").splitlines():
        if line.startswith(f"BindReadOnlyPaths={core.SHARE_ROOT}/"):
            out.append(line.split("=", 1)[1].split(":", 1)[0].rsplit("/", 1)[1])
    return sorted(out)


def clean_saved_env(aid, restart_marker=None):
    """兼容未重新上传环境文件的老版本；只替换含中枢保留变量的文件。"""
    import tempfile
    path = SECRETS / f"{aid}.env"
    if not path.exists():
        return False
    old = path.read_text(encoding="utf-8")
    clean = core.drop_hub_vars(old)
    if clean == old:
        return False
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=SECRETS, delete=False) as tmp:
        try:
            tmp.write(clean)
            tmp.close()
            if restart_marker is not None:
                restart_marker.touch(mode=0o600)
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return True


def _svc(aid, prop):
    return run("systemctl", "show", "-p", prop, "--value", f"mkt-app-{aid}", check=False, timeout=30).stdout.strip()


def _proc_shares(pid):
    """进程里实际看得到的 /share/<库>（读 /proc/<pid>/mountinfo）。"""
    try:
        lines = Path(f"/proc/{pid}/mountinfo").read_text().splitlines()
    except OSError:
        return None
    return sorted({ln.split()[4][len("/share/"):] for ln in lines
                   if len(ln.split()) > 4 and ln.split()[4].startswith("/share/") and ln.split()[4].count("/") == 2})


def running_shares(aid):
    """None 表示服务组已停止。无法确认时抛错，不能把查询失败当成已停。"""
    if not _still_running(f"mkt-app-{aid}"):
        return None
    seen = _proc_shares(_svc(aid, "MainPID"))
    if seen is None:
        raise core.Refuse("无法核实应用进程的素材库")
    return seen


def start_with_shares(app, shares, directory=None):
    """重新上架时，按当前批准启动并检查进程。"""
    svc = f"mkt-app-{app['id']}"
    unit = UNIT_DIR / f"{svc}.service"
    with app_lock(app["id"]):
        if _still_running(svc):
            _stop_checked(svc)
        clean_saved_env(app["id"])
        dirlists.sync_files(app, directory or {})
        unit.write_text(core.systemd_unit(app, APPS_ROOT.as_posix(), shares=shares, directory=directory), encoding="utf-8")
        run("systemctl", "daemon-reload")
        try:
            run("systemctl", "enable", "--now", svc)
            ok, why = _verify(app, "0", shares, directory or {})
            if not ok:
                raise core.Refuse(f"重新上架未生效：{why}")
        except Exception:
            _stop_checked(svc, disable=True)
            raise


def apply_shares(app, shares, still=None, directory=None):
    """按当前批准重写服务配置，在跑的应用重启让它生效，并到进程里核实。
    返回 (成功?, 大白话结果, 已核实或失败时仍可能可用的库)。
    still：拿到这个应用的锁后再问一次“这次改动还算数吗”，不算数（期间有了更新的发布/批准）就什么都不做，返回 None。
    失败时：去掉这次新加的库再试；还不行就停掉应用——宁可停，也不让它带着已撤回的库继续跑。"""
    aid = app["id"]
    shares = sorted(set(shares))
    unit = UNIT_DIR / f"mkt-app-{aid}.service"
    if app.get("type") not in core.SHARE_KINDS:
        return True, "这种类型的应用用不了素材库", []
    with app_lock(aid):
        if still is not None and not still():
            return None
        svc = f"mkt-app-{aid}"
        marker = _restart_marker(aid)
        active = _still_running(svc)
        if not unit.exists() and not active:
            dirlists.sync_files(app, {})
            return not (shares or directory), "应用服务未安装，请重新发布", []
        old_text = unit.read_text(encoding="utf-8") if unit.exists() else ""
        before = unit_shares(old_text)
        directory = directory or {}
        existing = dirlists.installed(app)
        retained = {s: directory[s] for s in existing & directory.keys()}
        dir_changed = existing != directory.keys()
        check_dir = bool(directory or existing or ":/hub-directory" in old_text)
        if existing - directory.keys():
            dirlists.sync_files(app, retained)
        if any(item is None for _, item in directory.values()):
            return False, "名单还没有完整的通讯录数据，等待刷新", before
        new_text = core.systemd_unit(app, APPS_ROOT.as_posix(), shares=shares, directory=directory)
        old_pid = _svc(aid, "MainPID")
        clean_saved_env(aid, marker if active else None)
        if app.get("status") in ("rejected", "unlisted"):
            if active:
                _stop_checked(svc, disable=True)
            active = False
            marker.unlink(missing_ok=True)
        if (new_text == old_text and active and not marker.exists() and _proc_shares(old_pid) == shares
                and not dir_changed and (not check_dir or directory_matches(app, old_pid, directory))):
            if directory:
                dirlists.sync_files(app, directory)
            return True, "已生效", shares
        if active:
            marker.touch(mode=0o600)
        unit.write_text(new_text, encoding="utf-8")
        run("systemctl", "daemon-reload")

        def cancelled():
            # 可能在等 systemd 时已收到更新的决定。留空配置交给新任务；
            # marker 保留“之前正在运行”，新任务仍能安全地把应用拉起。
            if still is None or still():
                return False
            dirlists.sync_files(app, retained)
            unit.write_text(core.systemd_unit(app, APPS_ROOT.as_posix(), shares=[]), encoding="utf-8")
            run("systemctl", "daemon-reload")
            if _still_running(svc):
                _stop_checked(svc)
            return True

        if cancelled():
            return None
        if not marker.exists():
            dirlists.sync_files(app, directory)
            return True, IDLE_MSG, shares
        # 先确认旧服务组已经空了，才启动带新权限的进程。主进程换号不能证明旧子进程已退出。
        try:
            _stop_checked(svc)
        except core.Refuse:
            seen = _proc_shares(old_pid) or []
            return False, STOP_UNCONFIRMED, sorted(
                set(before) | set(app.get("share_applied") or []) | set(seen) | set(shares))
        if cancelled():
            return None
        try:
            dirlists.sync_files(app, directory)
            run("systemctl", "start", svc, check=False, timeout=120)
            ok, why = _verify(app, old_pid, shares, directory if check_dir else None)
        except (OSError, RuntimeError, core.Refuse, subprocess.SubprocessError) as exc:
            ok, why = False, f"写入权限或启动服务失败（{type(exc).__name__}）"
        if cancelled():
            return None
        if ok:
            marker.unlink(missing_ok=True)
            return True, "已生效（应用已重启）", shares
        keep = sorted(set(before) & set(shares))       # 去掉新加的库，只留原来就有、现在仍批准的
        if keep != shares or directory.keys() != retained.keys():
            dirlists.sync_files(app, retained)
            unit.write_text(core.systemd_unit(app, APPS_ROOT.as_posix(), shares=keep, directory=retained), encoding="utf-8")
            run("systemctl", "daemon-reload")
            _stop_checked(svc)
            if cancelled():
                return None
            run("systemctl", "start", svc, check=False, timeout=120)
            ok2, _ = _verify(app, old_pid, keep, retained if check_dir else None)
            if cancelled():
                return None
            if ok2:
                marker.unlink(missing_ok=True)
                return False, f"应用未能使用新增权限（{why}），已恢复原有权限，详情看应用日志", keep
        # 错误信息里不带应用日志原文（可能有密钥或素材内容），要查就看服务器上的日志
        try:
            _stop_checked(svc)
        except core.Refuse:
            pid = _svc(aid, "MainPID")
            seen = _proc_shares(pid) if pid and pid != "0" else None
            return False, STOP_UNCONFIRMED, \
                sorted(set(before) | set(shares) | set(seen or []) | set(app.get("share_applied") or []))
        marker.unlink(missing_ok=True)
        return False, f"应用没能按新的素材库权限启动（{why}），为安全已停下，请看日志或重新发布", []


IDLE_MSG = "已改好；应用现在没在跑，下次启动时生效"
STOP_UNCONFIRMED = "旧进程停不下来或无法确认已退出，请管理员检查服务"


def directory_matches(app, pid, directory):
    """从实际进程核对绑定与宿主目录指向同一个目录。进程消失视为核实失败。"""
    proc = Path("/proc") / str(pid)
    try:
        mounts = (proc / "mountinfo").read_text(encoding="utf-8").splitlines()
        entry = next((line.split() for line in mounts if line.split()[4] == "/hub-directory"), None)
        if entry is None or not directory:
            return (entry is not None) == bool(directory)
        folder = proc / "root/hub-directory"
        return ("ro" in entry[5].split(",") and folder.samefile(dirlists.app_folder(app)) and (folder / "_meta.json").is_file()
                and {p.stem for p in folder.glob("*.json") if p.stem != "_meta"} == set(directory))
    except (OSError, IndexError):
        return False


def _verify(app, old_pid, shares, directory=None):
    """重启后：服务在跑、是新进程、端口能响应、进程里看到的库正好是批准的那些。"""
    aid = app["id"]
    if not app_ready(app, tries=15):
        return False, "端口没响应"
    pid = _svc(aid, "MainPID")
    if not pid or pid == "0" or pid == old_pid:
        return False, "旧进程没退出"
    seen = _proc_shares(pid)
    if seen is None:
        return False, "查不到进程"
    if seen != sorted(shares):
        return False, "进程里的素材库与批准不一致"
    if directory is not None and not directory_matches(app, pid, directory):
        return False, "进程里的通讯录名单绑定与批准不一致"
    return True, ""
