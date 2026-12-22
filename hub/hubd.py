"""中枢服务（只听 127.0.0.1，由 nginx 转进来）。

- /login/sso      公司 Bole Auth 登录回来的地方。中枢自己发起的登录由中枢核实；其余原样转给竞品洞察。
- /hub/auth       nginx 问“这个人登录了没有”（各应用都要先登录）。
- /hub/login      去公司登录。
- /admin/         管理页（只有管理员）。
- /hub/api/publish、/hub/api/status   同事的 AI 用发布钥匙调用。

运行：python3 hubd.py               （读 /etc/mkt-hub/hub.env）
      python3 hubd.py --add-admin 邮箱
"""
import argparse
import copy
import hashlib
import http.cookies
import json
import os
import posixpath
import queue
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
from contextlib import contextmanager
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
import appearance
import showcase
import project_access
import rebind_device
import webui
import bole  # noqa: E402
import activity  # noqa: E402
import dingtalk  # noqa: E402
import group_stream
import dirlists
import notice_audit
import group_endpoints
from group_endpoints import notice_group
from group_notices import GroupNoticeError, GroupNotices

HERE = Path(__file__).resolve().parent
STATE_DIR = Path(os.environ.get("MKT_STATE_DIR", "/var/lib/mkt-hub"))
DOMAIN = os.environ.get("MKT_DOMAIN", "mkt.bolegames.com")
MAIN_ORIGIN = "https://mkt.bolegames.com"
ADMIN_ORIGIN = "https://mkt-admin.bolegames.com"
PUBLISH_API = {"/hub/api/publish", "/hub/api/publish-personal", "/hub/api/status"}
MINE_WRITES = {"mykey", "relaykey", "submit", "self"}
LEGACY_MINE_API = {"/hub/api/" + op for op in MINE_WRITES}
WORKBENCH_HOME = "/hub/workbench/"
WORKBENCH_SOFTWARE = WORKBENCH_HOME + "software/"
WORKBENCH_GUIDE = WORKBENCH_HOME + "guide"
WORKBENCH_HEALTH = WORKBENCH_HOME + "health"
WORKBENCH_PAGES = {WORKBENCH_HOME: "/", WORKBENCH_SOFTWARE: "/software/", WORKBENCH_GUIDE: "/hub/guide"}
SESSION_DAYS = 30
DOWN_NOTICE_SECONDS = 600        # 应用打不开多久后发钉钉通知
LOCK = core.STATE_LOCK          # 业务变更、后台缓存与整份状态文件按同一顺序提交
UI_FILES = {"project-editor.js", "projects.css", "theme.js", "account.js", "appearance.js", "appearance-page.js", "home.js", "home.css",
            "navigation.js", "p3-layout.css", "admin-page.js", "me-page.js", "log-page.js", "guide-page.js", "software-page.js", "notices-page.js",
            "management.css", "pages.css", "components.js", "components.css", "public-pages.js", "console.js", "slot-machine.js", "jackpot-model.js", "react.js", "react-dom.js",
            "dayjs.js", "antd.js", "icons.js", "reset.css", "slot-poster.webp"} | {f"cover-{name}.webp" for name in ("insight", "reports", "type", "toolbox", "simplay", "pack")}


def ops():
    import ops as o  # 只在服务器上用到（会调 systemctl、nginx）
    return o


# ------------------------------------------------------------------ 登录状态（只存令牌的哈希）
class Sessions:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.admin_tickets = {}   # 只存在内存，绝不随会话写盘
        self.data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def _save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def create(self, email, name, scope="main", **extra):
        token = secrets.token_urlsafe(32)
        with self.lock:
            t = time.time()
            self.data = {k: v for k, v in self.data.items() if v["exp"] > t}
            self.data[hashlib.sha256(token.encode()).hexdigest()] = {
                "email": email, "name": name, "scope": scope, "csrf": secrets.token_urlsafe(18), "exp": t + SESSION_DAYS * 86400, **extra}
            self._save()
        return token

    def get(self, token, scope="main"):
        if not token:
            return None
        return self.lookup(hashlib.sha256(token.encode()).hexdigest(), scope)

    def lookup(self, digest, scope):
        s = self.data.get(digest)
        return s if s and s.get("scope", "main") == scope and s["exp"] > time.time() else None

    def issue_admin_ticket(self, token, email):
        with self.lock:
            now = time.monotonic()
            self.admin_tickets = {k: v for k, v in self.admin_tickets.items() if v[0] > now}
            ticket = secrets.token_urlsafe(32)
            self.admin_tickets[ticket] = (now + 60, email, hashlib.sha256(token.encode()).hexdigest())
            return ticket

    def redeem_admin_ticket(self, ticket, still_allowed):
        # 和踢人、退出共用会话锁，取票以后主站会话失效也不能换证。
        with self.lock:
            record = self.admin_tickets.pop(ticket, None)
            if record and record[0] > time.monotonic():
                _, email, source = record
                me = self.lookup(source, "main")
                if me and me["email"] == email and still_allowed(email):
                    return self.create(email, me.get("name"), scope="admin", avatar_url=me.get("avatar_url", ""))
            return None

    def drop(self, token, scope="main"):
        with self.lock:
            if self.get(token, scope):
                self.data.pop(hashlib.sha256(token.encode()).hexdigest())
                self._save()

    def drop_email(self, email):
        """这个人所有设备上的登录都作废。"""
        with self.lock:
            email = email.lower()
            self.admin_tickets = {k: v for k, v in self.admin_tickets.items() if v[1].lower() != email}
            n = len(self.data)
            self.data = {k: v for k, v in self.data.items() if v["email"].lower() != email}
            if len(self.data) != n:
                self._save()

    def online(self):
        """现在有有效登录的邮箱。"""
        t = time.time()
        return {v["email"] for v in list(self.data.values()) if v["exp"] > t}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, addr, state_dir, bole_auth, dry=False):
        self.main_origin = os.environ.get("HUB_MAIN_ORIGIN", MAIN_ORIGIN).rstrip("/")
        if not re.fullmatch(r"https?://[a-z0-9.-]+(?::[0-9]+)?", self.main_origin):
            raise ValueError("HUB_MAIN_ORIGIN 应为小写 HTTP(S) 主网址，可带端口")
        self.admin_origin = os.environ.get("HUB_ADMIN_ORIGIN", ADMIN_ORIGIN).rstrip("/").lower()
        self.admin_host = urllib.parse.urlsplit(self.admin_origin).netloc
        if urllib.parse.urlsplit(self.main_origin).hostname == urllib.parse.urlsplit(self.admin_origin).hostname:
            raise ValueError("主网址和管理网址需要使用不同的主机名，才能隔开登录凭证")
        super().__init__(addr, Handler)
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state = core.State(self.state_dir / "state.json")
        self.catalog = dirlists.Catalog(self.state_dir, self.state.data["dirlists"])
        self.media = showcase.Media(self.state_dir)
        merged_projects = project_access.migrate(self.state.data)
        self.sessions = Sessions(self.state_dir / "sessions.json")
        self.appearance = appearance.Appearance(self.state_dir)
        self.bole = bole_auth
        self.ding = None         # 钉钉应用登录（dingtalk.DingTalk），没配钥匙时为 None
        self.ding_mode = "off"   # off：不用钉钉；test：只有管理员能用钉钉登录、只给管理员发通知（试用）；on：都用钉钉
        self.group_notices = GroupNotices(self.state_dir / "group-notices.sqlite3")
        self.group_stream = None
        self.notice_audit = notice_audit.Audit(self.state_dir / "notices.sqlite3")
        self.notice_audit.merge_sources({notice_source(a): notice_group(a) for a in self.state.data["apps"].values()})
        self._allowed_cache = {}  # 邮箱 → (还能不能用, 什么时候查的)，1 分钟内不重复查
        self.dry = dry          # 本机测试：不调 systemctl / nginx
        self.health = {}         # 应用 id → {"ok", "since", "fails"}
        self.activity = activity.Activity(self.state_dir / "activity.db")
        self.pc = {}             # 应用 id → 中转信息（relay_info 的结果）
        self.guard_health = {"bad": 0, "good": 0, "told": False}   # 应用门禁告警（连续坏/好次数、是否已告诉管理员）
        # Share 素材库：管理员批准/撤回/停用后，重启应用让它生效放在后台一个个做，不卡住管理页
        self.share_q = queue.Queue()
        self.mount_q = queue.Queue()
        self.share_queued = set()
        # 挂载/卸载一次只做一个。都在后台线程里做，不和 LOCK 嵌套：先拿 share_mount_lock 做完放掉，再短暂拿 LOCK 记结果
        self.share_mount_lock = threading.Lock()
        if dry and merged_projects:
            self.share_sync(merged_projects)
        if not dry:
            for jobs in (self.share_q, self.mount_q):
                threading.Thread(target=self.share_worker, args=(jobs,), daemon=True).start()
            self.share_reconcile()

    def directory_refresh(self):
        """已拿 LOCK。用同一批人员和部门数据更新，网络请求在锁外完成。"""
        d, data = self.ding, self.state.data
        status = data.setdefault("directory_refresh", {})
        previous = self.catalog.items.copy()
        warning = d.directory_error if d else "中枢未连接钉钉"
        if not warning and d.snapshot:
            warning = self.catalog.refresh(data, d)
            for app in data["apps"].values():
                plan = self.catalog.plan(data, app)
                changed = {s for s, (_, item) in plan.items() if item is not previous.get(s)}
                if not changed or app.get("share_busy") or self.dry:
                    continue
                if set(app.get("directory_applied", [])) != plan.keys() or app.get("directory_error"):
                    self.share_sync([app["id"]])
                    continue
                try:
                    with ops().app_lock(app["id"]):
                        dirlists.sync_files(app, plan, changed)
                except (OSError, core.Refuse):
                    app["directory_error"] = "通讯录文件更新失败"
                    warning = "；".join(filter(None, (warning, app["id"] + " 的名单更新失败")))
        if d and getattr(d, "employment_error", ""):
            warning = "；".join(filter(None, (warning, d.employment_error)))
        if warning and warning != status.get("warning"):
            self.activity.add("中枢", "通讯录名单告警", "通讯录", detail={"原因": warning})
        status["warning"] = warning
        self.state.save()

    def watch_directory(self):
        d = self.ding
        while True:
            try:
                if d:
                    try:
                        if getattr(d, "employment_folder", None) is None:
                            d.directory()
                        else:
                            d.directory(max_age=2 * 3600)
                    except Exception:
                        pass  # _load_directory 已记录原因并通知本线程
                    if not d.directory_changed.wait(60):
                        continue
                    d.directory_changed.clear()
                with LOCK:
                    self.directory_refresh()
                if not d:
                    return
            except Exception:
                traceback.print_exc()
                with LOCK:
                    self.state.data.setdefault("directory_refresh", {})["warning"] = "名单更新失败，请检查中枢日志"
                    self.state.save()
            if not d or d.directory_error:
                time.sleep(60)

    # ---- Share 素材库
    def share_instances(self, key):
        """同一个应用身份（作者邮箱|slug）的所有实例（内测、正式）。"""
        return [a["id"] for a in self.state.data["apps"].values() if core.share_key(a) == key]

    def share_sync(self, aids):
        """批准、撤回、库启停后：这些实例要按新的批准重新生效。调用方已拿 LOCK。
        本机测试（dry）直接记成已生效；服务器上排进后台队列。"""
        st = self.state
        todo = []
        for aid in dict.fromkeys(aids):
            a = st.app(aid)
            if not a or a.get("type") not in core.SHARE_KINDS:
                continue
            a["share_rev"] = core.new_rev()
            if self.dry:
                a.update(directory_applied=core.effective_directory(st.data, a), directory_error="")
                a.update(share_applied=core.effective_shares(st.data, a), share_busy=False, share_error={}, share_msg="")
            else:
                a["directory_error"] = ""
                a.update(share_busy=True, share_error={}, share_msg="")
                if aid not in self.share_queued:
                    todo.append(aid)
        st.save()
        for aid in todo:
            self.share_queued.add(aid)
            self.share_q.put(aid)

    def share_reconcile(self):
        """中枢重启后：上次没做完的（排着队、做到一半、或批准和实际不一致的）重新排进队列。
        配置和进程都已经对了的应用，后台核一下就直接返回，不会重启。"""
        with LOCK:
            todo = [a["id"] for a in self.state.data["apps"].values()
                    if a.get("type") in core.SHARE_KINDS]
            for sid, lib in (self.state.data.get("share_libs") or {}).items():
                if not lib.get("enabled"):
                    lib["cleanup"] = True
                if lib.get("mounting"):           # 挂到一半中枢重启了：当成没挂上，让管理员重新点启用
                    msg = "挂载中途中枢重启了，请重新点“启用”"
                    lib.update(mounting=None, enabled=False, cleanup=True, mount_error=msg,
                               mount={"ok": False, "msg": msg, "at": core.now()})
            if todo:
                self.share_sync(todo)
            else:
                self.state.save()
        self.mount_q.put("__gc__")

    def share_worker(self, jobs):
        while True:
            job = jobs.get()
            try:
                self.share_run_job(job)
            except Exception:              # 记失败本身也出错：只打日志，后台线程不能死
                traceback.print_exc()

    def share_run_job(self, job):
        try:
            if job == "__gc__":
                self.share_gc()
            elif isinstance(job, tuple) and job[0] == "__mount__":
                self.share_mount_job(job[1], job[2])
            else:
                self.share_apply_one(job)
        except Exception as e:
            traceback.print_exc()
            if isinstance(job, tuple):
                self.share_mount_done(job[1], job[2], False, f"后台处理出错：{type(e).__name__}")

    def share_fail(self, aid, rev, msg):
        """后台出错了：不能一直显示“正在生效”，如实显示失败（批准和实际不一致的库都标出来）。"""
        with LOCK:
            a = self.state.app(aid)
            if not a or a.get("share_rev") != rev:
                return
            eff, applied = core.effective_shares(self.state.data, a), a.get("share_applied") or []
            if core.effective_directory(self.state.data, a) or a.get("directory_applied"):
                a["directory_error"] = msg
            possible = sorted(set(applied) | set(a.get("share_uncertain") or []))
            a.update(share_applied=possible, share_busy=False, share_idle=False, share_msg=msg,
                     share_error={s: msg for s in set(eff) | set(possible)})
            self.state.save()

    def share_mount_job(self, sid, token):
        """后台挂载：不拿着 LOCK 等 NAS（NAS 慢的时候管理页、发布都不会卡住）。"""
        with LOCK:
            lib = (self.state.data.get("share_libs") or {}).get(sid)
            if not lib or lib.get("mounting") != token:
                return
            snap = {"id": sid, "server": lib["server"], "export": lib["export"]}
            source = dict(snap, it_confirmed_by=lib.get("it_confirmed_by"))
        with self.share_mount_lock:
            if not share_source_allowed(source):
                ok, msg = False, "这个地址已不在允许挂载的名单里"
            else:
                ok, msg = ops().share_mount(snap)
        self.share_mount_done(sid, token, ok, msg)

    def share_mount_done(self, sid, token, ok, msg):
        with LOCK:
            st = self.state
            lib = (st.data.get("share_libs") or {}).get(sid)
            if not lib or lib.get("mounting") != token:     # 中途被停用或删除了：结果作废
                return
            lib.update(mounting=None, enabled=ok, cleanup=not ok, mount_error="" if ok else msg[:300],
                       mount={"ok": ok, "msg": msg[:300], "at": core.now()})
            if ok:
                project_access.catalog_changed(st.data, "shares")
                self.share_sync([a["id"] for a in st.data["apps"].values()
                                 if sid in (a.get("shares") or []) or sid in (a.get("share_applied") or [])])
            else:
                st.save()
                self.mount_q.put("__gc__")

    def share_check_mounts(self):
        """定期看看已启用的库还读不读得了（NAS 断了管理页要能看出来）。探测在锁外做，最多十几秒。"""
        with LOCK:
            libs = self.state.data.get("share_libs") or {}
            probes = [(sid, dict(lib)) for sid, lib in libs.items() if lib.get("enabled")]
            if any(lib.get("cleanup") and not lib.get("mounting") for lib in libs.values()):
                self.mount_q.put("__gc__")
        for sid, snap in probes:
            ok, msg = ops().share_probe(sid, snap)
            with LOCK:
                lib = (self.state.data.get("share_libs") or {}).get(sid)
                if lib and lib.get("enabled") and lib.get("mount") is snap.get("mount"):
                    old = lib.get("mount") or {}
                    if old.get("ok") != ok or old.get("msg") != msg[:300]:
                        lib["mount"] = {"ok": ok, "msg": msg[:300], "at": core.now()}
                        self.state.save()

    def share_check_apps(self):
        """应用可在中枢之外停止或启动。用进程实际可见的库更新“下次启动生效”。"""
        with LOCK:
            todo = [(dict(a), a.get("share_rev")) for a in self.state.data["apps"].values()
                    if (a.get("share_applied") or a.get("directory_applied"))
                    and not a.get("share_busy") and not a.get("share_msg")]
        for snap, rev in todo:
            aid, configured = snap["id"], snap.get("share_applied", [])
            try:
                seen = ops().running_shares(aid)
                if seen is not None and snap.get("directory_applied"):
                    if not ops().directory_matches(snap, ops()._svc(aid, "MainPID"), snap["directory_applied"]):
                        seen = False
            except (OSError, core.Refuse, subprocess.SubprocessError):
                # 状态查不清时走正常的复核任务，由它记录最终结果。
                seen = False
            with LOCK:
                a = self.state.app(aid)
                if not a or a.get("share_rev") != rev or a.get("share_busy"):
                    continue
                if seen is not None and (seen != configured or a.get("status") in ("rejected", "unlisted")):
                    self.share_sync([aid])
                elif bool(a.get("share_idle")) != (seen is None):
                    a["share_idle"] = seen is None
                    self.state.save()

    def share_apply_one(self, aid):
        """后台：按当前批准重写应用的服务配置并重启核实。不在 app_lock 里拿 LOCK（防死锁）。"""
        with LOCK:
            self.share_queued.discard(aid)
            a = self.state.app(aid)
            if not a or not a.get("share_busy"):
                return
            rev, snap, eff = a.get("share_rev"), dict(a), core.effective_shares(self.state.data, a)
            plan = self.catalog.plan(self.state.data, a)
            possible = sorted(set(a.get("share_uncertain") or []) | set(a.get("share_applied") or []) | set(eff))
            a["share_uncertain"] = snap["share_applied"] = possible
            self.state.save()  # 改系统之前持久化；新决定或重启也不会忘掉可能已放进进程的库
        still = lambda: (self.state.app(aid) or {}).get("share_rev") == rev   # 只读，不拿 LOCK
        try:
            res = ops().apply_shares(snap, eff, still=still, **({"directory": plan} if plan else {}))
        except Exception as e:
            self.share_fail(aid, rev, f"后台处理出错：{type(e).__name__}")
            return
        if res is None:                       # 中途又有新的改动（发布或别的批准），交给更新的那次
            return
        ok, msg, applied = res
        with LOCK:
            a = self.state.app(aid)
            if not a or a.get("share_rev") != rev:
                return
            if ok:
                current = self.catalog.plan(self.state.data, a)
                changed = {s for s in plan if current[s][1] is not plan[s][1] or current[s][0] != plan[s][0]}
                try:
                    if changed:
                        with ops().app_lock(aid):
                            dirlists.sync_files(a, current, changed)
                    a.update(directory_applied=sorted(plan), directory_error="")
                except (OSError, core.Refuse):
                    ok, msg = False, "服务已核实，通讯录文件更新失败"
            if not ok and (plan or a.get("directory_applied")):
                a["directory_error"] = msg[:300]
            # 失败时：该加没加上的、该撤没撤掉的都要标出来（对称差）
            errors = set(eff) ^ set(applied)
            if not ok and (not errors or msg == ops().STOP_UNCONFIRMED):
                errors.update(applied)
            a.pop("share_uncertain", None)
            a.update(share_applied=applied, share_busy=False, share_msg="" if ok else msg[:600],
                     share_idle=bool(ok and msg == ops().IDLE_MSG),
                     share_error={} if ok else {s: msg[:300] for s in errors})
            self.state.save()
            name = a["name"] + ("（内测）" if a["stage"] == "lab" else "")
        try:
            if plan or snap.get("directory_applied"):
                self.activity.add("中枢", "名单权限已核实" if ok else "名单权限核实失败", name,
                                  detail={"目标名单": sorted(plan), "结果": msg[:300]})
            if eff or possible or not (plan or snap.get("directory_applied")):
                self.activity.add("中枢", "素材库生效" if ok else "素材库生效失败", name,
                                  detail={"已核实或仍可能可用的库": applied or "无", "结果": msg[:300]})
        except Exception:
            traceback.print_exc()
        self.mount_q.put("__gc__")

    def share_gc(self):
        """停用的库：等所有应用都撤掉后再卸载（还有应用在用就先不卸，免得把应用一起停掉）。"""
        with LOCK:
            used = set()
            for app in self.state.data["apps"].values():
                used.update(app.get("share_applied") or [])
                used.update(app.get("share_uncertain") or [])
                if app.get("share_busy"):
                    used.update(app.get("shares") or [])
            todo = [(sid, lib.get("mount")) for sid, lib in (self.state.data.get("share_libs") or {}).items()
                    if lib.get("cleanup") and not lib.get("enabled") and not lib.get("mounting") and sid not in used]
        for sid, previous in todo:
            with self.share_mount_lock:
                ok, msg = ops().share_unmount(sid)
            with LOCK:
                lib = (self.state.data.get("share_libs") or {}).get(sid)
                if lib and not lib.get("enabled") and not lib.get("mounting") and lib.get("mount") is previous:
                    lib["cleanup"] = not ok
                    result = (lib.get("mount_error") or msg) if ok else msg
                    lib["mount"] = {"ok": False, "msg": result[:300], "at": core.now()}
                    self.state.save()

    def describe_path(self, path):
        """转发层记下的网址 → (来源, 应用 id, 类型, 相对路径)。不归中枢管的返回 None。"""
        if path.startswith("/software/simplay-dl/"):
            rel = path[len("/software/simplay-dl/"):]
            if rel.startswith("queue/") or not rel:
                return None
            return ("软件下载", "simplay", "download", "SimPlay 安装包")
        if path.startswith("/reports/"):
            return ("竞品素材报告", "reports", "report", path[len("/reports/"):])
        best = None
        for a in self.state.data["apps"].values():
            p = core.url_path(a)
            if path.startswith(p) and (not best or len(p) > len(core.url_path(best))):
                best = a
        if not best:
            return None
        kind = "download" if best.get("type") == "download" else "app"
        source = ("软件下载" if kind == "download" else best["name"]) + ("（内测）" if best["stage"] == "lab" else "")
        rel = path[len(core.url_path(best)):]
        if kind == "download":
            rel = f"{best['name']} · {rel}" if rel else ""
        return (source, best["id"], kind, rel)

    def check_once(self):
        """检查每个要跑程序的应用现在能不能打开（连续 2 次打不开才算打不开，避免误报）。"""
        import urllib.request
        import urllib.error
        for a in list(self.state.data["apps"].values()):
            if a.get("type") == "download" or not a.get("port") or a.get("status") in ("rejected", "unlisted"):
                continue
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{a['port']}/", timeout=10) as r:
                    ok = r.status < 500
            except urllib.error.HTTPError as e:
                ok = e.code < 500
            except OSError:
                ok = False
            if ok and (a.get("type") == "relay" or shown_relay(relay_info(a))):
                self.track_change(a)
            h = self.health.setdefault(a["id"], {"ok": True, "since": core.now(), "fails": 0})
            h["fails"] = 0 if ok else h["fails"] + 1
            now_ok = ok or h["fails"] < 2
            if now_ok != h["ok"]:
                h.update(ok=now_ok, since=core.now(), at=time.time())
            self.pc[a["id"]] = relay_info(a)
            self.tell_health(a, h)
        if not self.dry:
            self.check_guard(ops().guard_status())
            try:
                self.share_check_mounts()
                self.share_check_apps()
            except Exception:
                traceback.print_exc()

    def check_guard(self, g):
        """应用门禁应该生效却没生效：连续 2 次（约 2 分钟）就钉钉告诉管理员；连续 2 次正常再说一声好了。
        被撤掉（管理员点的或后路脚本撤的）单独说“已撤掉”，不冒充“恢复了”。去重只记在内存，中枢重启后同一故障会再提醒一次。"""
        gh = self.guard_health
        alarm = bool(g.get("alarm"))
        gh["bad"] = gh["bad"] + 1 if alarm else 0
        gh["good"] = 0 if alarm else gh.get("good", 0) + 1
        if gh["bad"] >= 2 and not gh["told"]:
            err = g.get("reason") or (g.get("last") or {}).get("error") or "没有找到门禁规则"
            r = self.notify(self.state.data["admins"], "应用门禁没生效",
                            f"同事应用照常在跑，但现在它们之间可能能互相连。原因：{err[:200]}\n\n到管理页“服务器”里点“恢复门禁”重试；不想要门禁就点“撤掉门禁”。",
                            "/admin/")
            gh["told"] = True
            gh["sent"] = (r or {}).get("status")
            print("应用门禁告警：", err[:200], "通知：", gh["sent"], flush=True)
        elif gh["told"] and gh["good"] >= 2:
            if g.get("level") == "off":
                by = (g.get("off") or {}).get("by") or "管理员"
                self.notify(self.state.data["admins"], "应用门禁已撤掉", f"门禁已被撤掉（{by}），告警解除。应用照常在跑，但它们之间能互相连。", "/admin/")
            else:
                self.notify(self.state.data["admins"], "应用门禁恢复了", "门禁规则已重新生效。", "/admin/")
            gh["told"] = False

    def tell_health(self, a, h):
        """打不开超过 10 分钟告诉作者（在主页上的也告诉管理员）；好了再说一声。"""
        to = [a.get("owner_email")] + (self.state.data["admins"] if a.get("stage") == "live" else [])
        url = f"/{a['slug']}/" if a.get("stage") == "live" else "/hub/me"
        if not h["ok"] and not h.get("told") and time.time() - h.get("at", time.time()) >= DOWN_NOTICE_SECONDS:
            why = ("它实际运行在发布者自己的电脑上，多半是那台电脑关机、断网或程序没打开。"
                   if a.get("type") == "relay" or shown_relay(relay_info(a)) else "服务器上的程序出问题了。")
            self.notify(to, f"「{a['name']}」打不开了", f"已经超过 10 分钟打不开。{why}", url)
            h["told"] = True
        elif h["ok"] and h.get("told"):
            self.notify(to, f"「{a['name']}」恢复了", "现在可以正常打开了。", url)
            h["told"] = False

    def fixed_apps(self):
        """主页固定入口当成“应用”参与权限：{id: fixed-<key>, url 前缀, perm}。权限存在 state.json 的 fixed_perm 里。"""
        fp = self.state.data.get("fixed_perm") or {}
        result = []
        for k, (name, path) in FIXED.items():
            aid = "fixed-" + k
            group, desc = showcase.FIXED.get(aid, ("", ""))
            display = self.state.data.get("fixed_display", {}).get(aid, {})
            result.append(dict({"name": name, "group": group, "desc": desc, **display}, id=aid, slug=path.strip("/"),
                               stage="live", status="listed", type="fixed", fixed=True, owner_email=None,
                               owner_name="固定入口", url_path=path, perm=fp.get(k)))
        return result

    def login_list(self):
        ll = self.state.data.setdefault("login", {"depts": [], "users": []})
        ll.setdefault("blocked", [])
        return ll

    def may_login(self, email, depts):
        """谁能用钉钉登录：管理员、开发者、名单里的人、名单里部门（含下级部门）的人；被踢出的除外（管理员不能被踢）。"""
        st, ll = self.state, self.login_list()
        if st.is_admin(email):
            return True
        if email in ll["blocked"]:
            return False
        if st.person(email) or email in ll["users"]:
            return True
        return bool(self.ding and ll["depts"] and self.ding.under(depts, ll["depts"]))

    def dept_level(self, email, by_dept):
        """权限表里按部门设的级别：看这个人所在部门往上找，离他最近的那个部门说了算；
        同样近的几个部门设得不一样，取宽松的。没设返回 None。"""
        d = self.ding
        if not by_dept or not d or not d.loaded():
            return None
        p = d.directory().get(email)
        if not p:
            return None
        ds, best = d.depts(), None
        rank = {"none": 0, "view": 1, "edit": 2}
        for dep in p["depts"]:
            cur, dist = dep, 0
            while cur is not None and dist < 15:
                lv = by_dept.get(str(cur))
                if lv in rank:
                    if best is None or dist < best[0] or (dist == best[0] and rank[lv] > rank[best[1]]):
                        best = (dist, lv)
                    break
                cur, dist = (ds.get(cur) or {}).get("parent"), dist + 1
        return best[1] if best else None

    def still_allowed(self, email):
        """已经登录的人这次访问还能不能用。钉钉登录正式开启、通讯录读好以后：
        不在公司通讯录里（离职）或不在名单里就不行。通讯录读不到时只看踢出名单，不误伤。"""
        if email == core.OWNER_ADMIN:
            return True
        if email in self.login_list()["blocked"] and not self.state.is_admin(email):
            return False
        d = self.ding
        if not d or self.ding_mode != "on" or not d.loaded():
            return True
        now = time.time()
        hit = self._allowed_cache.get(email)
        if hit and now - hit[1] < 60:
            return hit[0]
        p = d.directory().get(email)
        ok = bool(p and p.get("active", True) and self.may_login(email, p["depts"]))
        self._allowed_cache[email] = (ok, now)
        return ok

    def sync_ding_scope(self):
        """让钉钉应用的可见范围跟“谁能登录”一致：名单里的部门 + 名单里的人 + 管理员 + 开发者。
        返回给管理员看的一句话（成功时为空）。"""
        d = self.ding
        if not d or self.ding_mode == "off" or not getattr(d, "agent_id", ""):
            return ""
        ll, st = self.login_list(), self.state
        emails = set(ll["users"]) | set(st.admins()) | set(st.data["people"])
        try:
            uids = sorted({u for u in (d.userid(e) for e in emails) if u})
            ok, why = d.set_scope(ll["depts"], uids)
        except ValueError as e:
            ok, why = False, str(e)
        if ok:
            return ""
        if 1 in ll["depts"] and "66117" in why:
            why = "钉钉不允许把应用设成全公司可见。请改成勾选具体的部门"
        return f"，但钉钉那边的可见范围没同步成功：{why}。没同步的人可能登录不了、收不到通知"

    def register_notice(self, source, email, title, rejection=None, *, scope=None):
        snapshot = getattr(self.ding, "snapshot", None)
        directory = snapshot[0] if isinstance(snapshot, tuple) else {}
        person = directory.get(email) or self.state.person(email) or {}
        return self.notice_audit.reserve(source, email, title, rejection, scope=scope,
                                         name=str(person.get("name") or "")[:80],
                                         work_id=str(person.get("job_number") or "")[:64])

    def notify(self, emails, title, text, path, wait=False, source=notice_audit.SYSTEM, scope=None):
        """先逐人登记，再将已获准的通知交给钉钉。签发来源仅由服务端确定。"""
        ledger = self.notice_audit
        queued, receipt = [], {"status": "disabled", "message": "没有收件人"}

        def outcome(code):
            status = {"test_only": "disabled", "identity_error": "failed", "auth_error": "failed"}.get(code, code)
            return {"status": status, "message": notice_audit.REASONS[code]}

        for email in sorted({e.strip().lower() for e in emails if e}):
            unavailable = None
            if not self.ding or self.ding_mode == "off" or not self.ding.agent_id:
                unavailable = "disabled"
            elif self.ding_mode == "test" and not self.state.is_admin(email):
                unavailable = "test_only"
            row, code = self.register_notice(source, email, title, unavailable, scope=scope)
            receipt = outcome(code)
            if code == "pending":
                queued.append((row, email))

        if not queued:
            return receipt

        def send():
            origin = self.admin_origin if self.state.data["admin_split"] and path in (
                "/admin/", "/hub/me", "/log/") else self.main_origin
            url = origin + path
            last = "unmapped"
            for start in range(0, len(queued), 100):
                mapped = []
                for row, email in queued[start:start + 100]:
                    try:
                        uid = self.ding.userid(email)
                    except Exception:
                        last = "identity_error"
                        ledger.finish([row], last)
                        continue
                    if not uid:
                        last = "unmapped"
                        ledger.finish([row], last)
                        continue
                    last = ledger.begin_send(row)
                    if last == "pending":
                        mapped.append((row, uid))
                if mapped:
                    rows, users = zip(*mapped)
                    try:
                        accepted = self.ding.send_card(users, title, text, url)
                        last = "accepted" if accepted else "failed"
                    except dingtalk.NotificationNotSent:
                        last = "auth_error"
                    except Exception:
                        last = "unknown"
                    ledger.finish(rows, last)
            return outcome(last)

        if wait or self.dry:
            return send()
        threading.Thread(target=send, daemon=True).start()
        return outcome("pending")

    def notice_sources(self, grouped=False):
        sources = {"service:workbench": "竞品洞察"}
        for app in self.state.data["apps"].copy().values():
            if app.get("port"):
                if grouped:
                    key = notice_group(app)
                    if key not in sources or app["stage"] == "live":
                        sources[key] = app["name"]
                else:
                    sources[notice_source(app)] = app["name"] + ("（内测）" if app["stage"] == "lab" else "（正式）")
        return sources

    def track_change(self, a):
        """中转应用的程序在发布者电脑上，它改了管理员看不到：记下首页内容什么时候变了。"""
        import urllib.request
        port, previous = a["port"], a.get("content_hash")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10) as r:
                body = r.read(2_000_000)
        except OSError:
            return
        digest = hashlib.sha256(re.sub(rb"\d{9,}", b"", body)).hexdigest()   # 去掉页面里的时间戳一类长数字
        if previous == digest:
            return
        with LOCK:
            # 探测期间可能已经换版、下架，或另一次探测先写回了新结果。
            if (self.state.app(a["id"]) is not a or a.get("port") != port
                    or a.get("status") in ("rejected", "unlisted") or a.get("content_hash") != previous):
                return
            if previous:
                a["changed_at"] = core.now()
            a["content_hash"] = digest
            self.state.save()

    def watch(self, every=60):
        def loop():
            while True:
                try:
                    self.notice_audit.clean()
                    self.check_once()
                except Exception:
                    traceback.print_exc()
                time.sleep(every)
        threading.Thread(target=loop, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    server_version = "mkt-hub"

    def log_message(self, fmt, *args):  # 不记查询参数（里面可能有登录令牌）
        sys.stderr.write("%s %s\n" % (self.command, self.path.split("?")[0]))

    # ---- 工具
    def cookie(self, name):
        c = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return c[name].value if name in c else None

    def matches_host(self, host):
        return [h.lower() for h in self.headers.get_all("Host", [])] == [host]

    def is_admin_host(self):
        return self.matches_host(self.server.admin_host)

    def me(self):
        admin = self.is_admin_host()
        token = self.cookie("hub_asid" if admin else "hub_sid")
        s = self.server.sessions.get(token, "admin" if admin else "main")
        if s and not self.server.still_allowed(s["email"]):   # 被踢出、离职、移出名单：马上失效
            self.server.sessions.drop_email(s["email"])
            return None
        return s

    def account_profile(self, me):
        if not me:
            return {"role": "anonymous"}
        srv = self.server
        management_origin = srv.admin_origin if self.is_admin_host() or srv.state.data["admin_split"] else srv.main_origin
        role = srv.state.role(me["email"])
        workbench_origin = srv.admin_origin if role in ("admin", "developer") and management_origin == srv.admin_origin else ""
        return {"role": role, "email": me["email"], "name": me.get("name"),
                "avatar_url": me.get("avatar_url", ""), "owner": me["email"] == core.OWNER_ADMIN,
                "super_admin": srv.state.is_super_admin(me["email"]),
                "management_origin": management_origin, "workbench_origin": workbench_origin,
                "fixed_display": {a["url_path"]: dict(name=a["name"], desc=a["desc"], category=a["group"],
                                                       image=showcase.fields(a)["icon"], in_nav=bool(a.get("in_nav")))
                                  for a in srv.fixed_apps() if a["id"] in srv.state.data.get("fixed_display", {})
                                  and self.may_use(a, me["email"])},
                "navigation": self.navigation_apps(me["email"], srv.state.data["apps"].copy())}

    def navigation_apps(self, email, apps):
        """导航只列出当前用户能打开的正式应用，链接始终由中枢生成。"""
        return [{"name": app["name"], "url": self.server.main_origin + core.url_path(app)}
                for app in [*apps.values(), *self.server.fixed_apps()] if app.get("in_nav") is True
                and app["stage"] == "live" and app.get("status") == "listed"
                and app.get("type") != "download" and not app.get("personal") and self.may_use(app, email)]

    def catalog_hidden(self, email):
        srv = self.server
        return [core.url_path(a) for a in list(srv.state.data["apps"].values()) + srv.fixed_apps()
                if a["stage"] == "live" and a.get("type") != "download" and not self.may_use(a, email)]

    def app_health(self, email=None):
        out = {}
        for a in self.server.state.data["apps"].values():
            if (a["stage"] == "live" and a.get("status") == "listed" and a.get("type") != "download"
                    and (email is None or self.may_use(a, email))):
                h = self.server.health.get(a["id"], {"ok": True, "since": None})
                r = shown_relay(self.server.pc.get(a["id"]))
                out[core.url_path(a)] = {"ok": h["ok"], "since": h["since"], "pc": bool(r),
                                         "relay": r["who"] if r else None, "owner": a.get("owner_name")}
        return self.json(out)

    def portal_template(self):
        return ops().PORTAL_TEMPLATE.read_text(encoding="utf-8")

    def workbench_home(self, profile):
        origin = self.server.main_origin
        domain = urllib.parse.urlsplit(origin).netloc
        source = self.portal_template()
        main = re.search(r"<main\b.*?</main>", source, re.S)[0]
        allowed = {key: app for key, app in self.server.state.data["apps"].copy().items()
                   if self.may_use(app, profile["email"])}
        main = main.replace("<!--HUB-APPS-->", core.homepage_cards(allowed, domain))
        main = main.replace(f'href="https://{domain}/', f'href="{origin}/')
        main = main.replace('class="landing-action" href="/software/"',
                            f'class="landing-action" href="{WORKBENCH_SOFTWARE}"')
        title = "博乐市场中枢"
        if self.wants_ui_view():
            return self.send(200, webui.view("portal", title, main, profile, body_class="hub-portal"),
                             webui.VIEW_TYPE + "; charset=utf-8")
        return self.send(200, webui.document(title, main, page="portal", origin=origin, account=profile,
                                             nonce=secrets.token_urlsafe(20)), "text/html; charset=utf-8")

    def ip(self):
        return self.headers.get("X-Real-IP") or self.client_address[0]

    def log(self, action, what="", user="", **kw):
        try:
            self.server.activity.add("中枢", action, what, user=user, ip=self.ip(), **kw)
        except Exception:
            traceback.print_exc()

    def end_headers(self):
        if getattr(self, "headers", None) and self.is_admin_host():
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def send(self, code, body=b"", ctype="text/plain; charset=utf-8", headers=()):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def wants_ui_view(self):
        return self.headers.get("Accept") == webui.VIEW_TYPE

    def send_management_page(self, filename, csrf=None):
        html = (HERE / filename).read_text(encoding="utf-8")
        page = filename.removesuffix(".html")
        me = self.me()
        account = self.account_profile(me)
        if me and self.is_admin_host() and account["workbench_origin"]:
            account["hidden"] = self.catalog_hidden(me["email"])
        origin = self.server.main_origin
        console = page in {"admin", "log", "notices"}
        active = "s-wait" if page == "admin" else page
        fragment = self.wants_ui_view()
        need_sidebar = console and (not fragment or self.headers.get("X-Hub-Shell") != "console")
        can_audit = bool(me and self.server.state.can_audit(me["email"]))
        nav = webui.console_nav(active, can_audit) if need_sidebar and account["role"] == "admin" else ""
        nonce = secrets.token_urlsafe(20)
        replacements = {
            "MAIN_ORIGIN": origin,
            "HUB_HEADER": webui.masthead(origin, console=console,
                                        account=account if console or self.is_admin_host() else None),
            "HUB_CONSOLE": '<div class="console-shell">' + nav if console else "",
            "HUB_AUDIT_LINKS": webui.AUDIT_LINKS if can_audit else "",
            "HUB_ASSETS": "" if fragment else webui.secure_assets(nonce, page),
        }
        if csrf is not None:
            replacements["CSRF"] = csrf
        html = re.sub(r"\{\{([A-Z_]+)\}\}", lambda match: replacements.get(match[1], match[0]), html)
        if fragment:
            return self.send(200, webui.template_view(html, page, account, nav), webui.VIEW_TYPE + "; charset=utf-8")
        self.send(200, html, "text/html; charset=utf-8")

    def send_result(self, code, title, message, *, action="回到首页", target=None, headers=()):
        origin = self.server.main_origin
        if target is None:
            target = origin + "/"
        return self.send(code, webui.result(title, message, action, target, origin=origin),
                         "text/html; charset=utf-8", headers=headers)

    def json(self, obj, code=200):
        if self.path.partition("?")[0] in PUBLISH_API and not self.is_admin_host():
            obj = {**obj, "notice": "请更新 publish.py 到新地址"}
        self.send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def redirect(self, to, headers=(), code=303):
        self.send(code, "", headers=[("Location", to), *headers])

    def body(self, limit):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise core.Refuse("上传的内容太大了。")
        return self.rfile.read(n)

    def require_appearance_admin(self, original):
        if self.server.state.data["admin_split"] and not self.is_admin_host():
            raise core.RoleDenied("请从独立管理网址重新打开外观设置。")
        if self.me() is not original or not self.server.state.is_admin(original["email"]):
            raise core.RoleDenied("登录或管理员权限已变更，外观未保存。请重新登录。")

    @contextmanager
    def appearance_commit(self, original):
        # 和撤权采用相同顺序。只保护最终替换，不在读取请求或处理素材时阻塞撤权。
        with LOCK, self.server.sessions.lock:
            self.require_appearance_admin(original)
            yield

    def save_appearance(self):
        me = self.need_admin()
        if not me:
            return
        if not secrets.compare_digest(self.headers.get("X-CSRF", ""), me["csrf"]):
            return self.json({"ok": False, "message": "请刷新页面后重试"}, 403)
        try:
            lengths = self.headers.get_all("Content-Length") or []
            if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,9}", lengths[0]):
                raise ValueError("invalid content length")
            request = json.loads(self.body(appearance.MAX_BODY))
        except (UnicodeError, ValueError):
            return self.json({"ok": False, "message": "外观设置的格式不正确。"}, 400)
        try:
            self.require_appearance_admin(me)
            result = self.server.appearance.save(request, commit_guard=self.appearance_commit(me))
        except core.RoleDenied as error:
            return self.json({"ok": False, "message": str(error)}, 403)
        except appearance.Conflict as error:
            return self.json({"ok": False, "message": str(error)}, 409)
        self.log("保存外观设置", "中枢共享外观", user=me["email"])
        return self.json({"ok": True, **result})

    def ui_resource(self, path):
        if path.startswith(appearance.MEDIA_PREFIX):
            media = self.server.appearance.file(path.removeprefix(appearance.MEDIA_PREFIX))
            if not media:
                return self.send(404)
            data, mime = media
            headers = [("X-Content-Type-Options", "nosniff"), ("Accept-Ranges", "bytes")]
            requested = self.headers.get("Range")
            if not requested:
                return self.send(200, data, mime, headers)
            length = len(data)
            match = re.fullmatch(r"bytes=(\d{0,12})-(\d{0,12})", requested)
            if match and any(match.groups()):
                first, last = match.groups()
                start = int(first) if first else max(0, length - int(last))
                end = min(length - 1, int(last)) if first and last else length - 1
                if start <= end:
                    return self.send(206, data[start:end + 1], mime, headers + [("Content-Range", f"bytes {start}-{end}/{length}")])
            return self.send(416, headers=headers + [("Content-Range", f"bytes */{length}")])
        name = path.removeprefix("/hub/ui/")
        if name not in UI_FILES:
            return self.send(404)
        asset = HERE / "ui" / name
        if not asset.is_file():
            return self.send(404)
        mime = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".webp": "image/webp"}
        return self.send(200, asset.read_bytes(), mime[asset.suffix], [("X-Content-Type-Options", "nosniff")])

    # ---- 路由
    def management_closed(self):
        if self.server.state.data["admin_split"] and not self.is_admin_host():
            self.json({"error": "管理页已搬到 " + self.server.admin_origin}, 403)
            return True
        return False

    def host_allows(self, p):
        srv = self.server
        admin = self.is_admin_host()
        api = p.startswith("/admin/api/") or p in {"/hub/api/mine", "/log/api", "/log/export.csv"} or (
            p == "/hub/appearance" and self.command == "POST")
        ui_read = self.command in {"GET", "HEAD"} and (
            p in {"/hub/appearance", "/hub/ui-account"} or p.startswith(("/hub/ui/", appearance.MEDIA_PREFIX, showcase.PREFIX)))
        workbench = self.command in {"GET", "HEAD"} and p in WORKBENCH_PAGES
        workbench_health = self.command in {"GET", "HEAD"} and p == WORKBENCH_HEALTH
        page = not api and (p in {"/hub/me", "/hub/me/", "/admin", "/log"} or p.startswith(("/admin/", "/log/")))
        if admin:
            if not (api or page or ui_read or workbench or workbench_health
                    or p in PUBLISH_API or p in {"/", "/hub/admin-login", "/hub/logout"}):
                self.send(404, "没有这个页面")
                return False
        else:
            if (api or p in LEGACY_MINE_API) and self.management_closed():
                return False
            if page and srv.state.data["admin_split"]:
                self.redirect(srv.admin_origin + safe_next(self.path), code=302)
                return False
        if self.command != "GET" and not (workbench or workbench_health) and p not in PUBLISH_API and (
                admin or api or p in LEGACY_MINE_API):
            origins = self.headers.get_all("Origin")
            expected = srv.admin_origin if admin else srv.main_origin
            same_origin = origins == [expected] if origins is not None else self.headers.get_all("Sec-Fetch-Site") == ["same-origin"]
            if not same_origin:
                self.json({"ok": False, "message": "请从中枢自己的页面操作"}, 403)
                return False
        if admin and self.command in ("GET", "HEAD") and (page or workbench or p == "/") and not self.me():
            query = urllib.parse.urlencode({"next": safe_next(self.path, "/hub/me")})
            self.redirect(srv.main_origin + "/hub/admin-ticket?" + query, code=302)
            return False
        return True

    def admin_ticket(self, q):
        if not self.matches_host(urllib.parse.urlsplit(self.server.main_origin).netloc):
            return self.send(404, "没有这个页面")
        if self.command != "GET":
            return self.send(405, headers=[("Allow", "GET")])
        nxt = safe_next(q.get("next"), "/hub/me")
        srv = self.server
        me = self.me()
        if not me:
            back = "/hub/admin-ticket?" + urllib.parse.urlencode({"next": nxt})
            return self.redirect("/hub/login?" + urllib.parse.urlencode({"next": back}), code=302)
        if (self.headers.get_all("Sec-Fetch-Mode") != ["navigate"]
                or self.headers.get_all("Sec-Fetch-Dest") != ["document"]):
            return self.send(403, "请在浏览器中打开管理页")
        ticket = srv.sessions.issue_admin_ticket(self.cookie("hub_sid"), me["email"])
        query = urllib.parse.urlencode({"t": ticket, "next": nxt})
        return self.redirect(srv.admin_origin + "/hub/admin-login?" + query,
                             [("Referrer-Policy", "no-referrer")], code=302)

    def admin_login(self, q):
        if self.command != "GET":
            return self.send(405, headers=[("Allow", "GET")])
        srv = self.server
        sid = srv.sessions.redeem_admin_ticket(q.get("t"), srv.still_allowed)
        if sid:
            cookie = f"hub_asid={sid}; Path=/; Max-Age={SESSION_DAYS*86400}; HttpOnly; Secure; SameSite=Lax"
            return self.redirect(safe_next(q.get("next"), "/hub/me"), [("Set-Cookie", cookie)], code=302)
        return self.send_result(410, "登录链接已失效", "登录链接已失效，请重新打开管理页。",
                                action="重新打开管理页", target="/admin/")

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
        p = u.path
        try:
            if not self.host_allows(p):
                return
            if p.startswith(showcase.PREFIX):
                return self.project_media(p)
            if p.startswith(("/hub/ui/", appearance.MEDIA_PREFIX)):
                return self.ui_resource(p)
            if p == "/hub/appearance":
                return self.json(self.server.appearance.read())
            if p == "/hub/ui-account":
                return self.json(self.account_profile(self.me()))
            if p == "/hub/admin-ticket":
                return self.admin_ticket(q)
            if self.is_admin_host():
                if p == "/hub/admin-login":
                    return self.admin_login(q)
                if p == "/":
                    me = self.me()
                    return self.redirect("/admin/" if me and self.server.state.is_admin(me["email"]) else "/hub/me", code=302)
                if p in WORKBENCH_PAGES or p == WORKBENCH_HEALTH:
                    me = self.me()
                    profile = self.account_profile(me)
                    if p == WORKBENCH_HEALTH:
                        return self.app_health(me["email"]) if profile.get("workbench_origin") else self.send(403)
                    if not profile.get("workbench_origin"):
                        destination = self.server.main_origin + WORKBENCH_PAGES[p]
                        return self.redirect(destination + ("?" + u.query if u.query else ""), code=302)
                    if p == WORKBENCH_HOME:
                        profile["hidden"] = self.catalog_hidden(me["email"])
                        return self.workbench_home(profile)
                    if p == WORKBENCH_GUIDE:
                        return self.send_management_page("guide.html")
                    return self.software_for(me, q.get("app"), profile=profile)
            if p == "/hub/auth":
                me = self.me()
                if not me:
                    return self.send(401)
                path = gateway_path(self.headers.get("X-Original-URI", ""))
                app = self.app_for(path)
                if not app and path.startswith("/lab/"):
                    return self.send(403)
                if app and not self.may_use(app, me["email"]):
                    return self.send(403)
                st = self.server.state
                return self.send(204, headers=[("X-Hub-User", me["email"]),
                                               ("X-Hub-Name", urllib.parse.quote(me.get("name") or "")),
                                               ("X-Hub-Role", st.role(me["email"])),
                                               ("X-Hub-Access", self.access(app, me["email"]) if app else "edit"),
                                               ("X-Hub-Owner", "1" if app and app.get("owner_email") == me["email"] else "0")])
            if p == "/hub/whoami":
                me = self.me()
                if not me:
                    return self.json({"role": "anonymous"})
                st = self.server.state
                return self.json({**self.account_profile(me),
                                  **({} if self.server.state.data["admin_split"] else self.directory_summary(me["email"])),
                                  "super": bool((st.person(me["email"]) or {}).get("super")),
                                  "hidden": self.catalog_hidden(me["email"])})
            if p in ("/hub/me", "/hub/me/"):
                if not self.me():
                    return self.redirect("/hub/login?next=/hub/me")
                return self.send_management_page("me.html")
            if p == "/hub/api/mine":
                if q.get("op") == "group-notices":
                    return group_endpoints.mine(self, q)
                me = self.me()
                if not me:
                    return self.json({"ok": False, "message": "请先登录"}, 401)
                st = self.server.state
                person = st.person(me["email"]) or {}
                states = self.server.notice_audit.permissions()[0]
                with LOCK:
                    owned = [a for a in st.data["apps"].values() if a.get("owner_email") == me["email"]]
                    backends = project_access.backend_keys(owned)
                    resources = project_access.options(st.data) if owned else {}
                    access = {a["id"]: dict(project_access.resource_status(st.data, a, backends),
                                             access_revisions=project_access.revisions(st.data, a)) for a in owned}
                mine = [{"id": a["id"], "relay_to": a.get("relay_to"), "name": a["name"], "desc": a.get("desc"), "type": a.get("type"), "stage": a["stage"], "status": a["status"],
                         "personal": bool(a.get("personal")), "version": a.get("version"),
                         "url": core.url_path(a), "reason": a.get("reason"), "published_at": a.get("published_at"), "first_published_at": a.get("first_published_at"),
                         "updated_at": a.get("updated_at"), "slug": a.get("slug"), "owner_slug": a.get("owner_slug"),
                         **access[a["id"]], "share_msg": a.get("share_msg") or "",
                         **showcase.fields(a),
                         "notice": project_access.notices(self.server, a, states)}
                        for a in owned]
                return self.json({"ok": True, "role": st.role(me["email"]), "name": person.get("name") or me.get("name"),
                                  "resources": resources,
                                  "email": me["email"], "avatar_url": me.get("avatar_url", ""),
                                  "can_publish": bool(person.get("can_publish")), "apps": mine,
                                  **self.directory_summary(me["email"]),
                                  "main_origin": self.server.main_origin, "admin_origin": self.server.admin_origin,
                                  "has_key": bool(person.get("key_hash")), "csrf": me["csrf"],
                                  "super": bool(person.get("super")) or st.is_admin(me["email"])})
            if p == "/hub/health":
                return self.app_health()
            if p == "/hub/down":
                return self.down_page()
            if p in ("/log", "/log/"):
                me = self.me()
                if not me:
                    return self.redirect("/hub/login?next=/log/")
                if not self.server.state.can_audit(me["email"]):
                    return self.send_result(403, "无法查看操作记录", "仅站负责人和超级管理员可查看操作记录。",
                                            action="返回管理员控制台", target="/admin/")
                return self.send_management_page("log.html")
            if p in ("/log/api", "/log/export.csv"):
                me = self.me()
                if not me or not self.server.state.can_audit(me["email"]):
                    return self.json({"ok": False, "message": "仅站负责人和超级管理员可查看或导出操作记录"}, 401 if not me else 403)
                f = {k: q.get(k, "") for k in ("start", "end", "user", "source", "action", "q")}
                if p == "/log/export.csv":
                    self.log("导出", "操作记录（CSV）", user=me["email"], detail={k: v for k, v in f.items() if v})
                    body = self.server.activity.csv(**f).encode("utf-8")
                    return self.send(200, body, "text/csv; charset=utf-8",
                                     headers=[("Content-Disposition", "attachment; filename*=UTF-8''%E6%93%8D%E4%BD%9C%E8%AE%B0%E5%BD%95.csv")])
                data = self.server.activity.query(limit=min(int(q.get("limit") or 300), 2000), offset=int(q.get("offset") or 0), **f)
                names = {e: p_.get("name") for e, p_ in self.server.state.data["people"].items()}
                data["names"] = names
                return self.json(data)
            preview = re.fullmatch(r"/lab/([a-z0-9-]+)/([a-z0-9-]+)/(?:index\.html)?", p)
            if preview:
                app = self.server.state.app(core.app_id("lab", *preview.groups()))
                if app and app.get("type") == "download":
                    return self.lab_download_page(app, p)
            if p in ("/software", "/software/"):
                me = self.me()
                if not me:   # 下载软件要先登录，操作记录里才知道是谁下载的
                    return self.redirect("/hub/login?" + urllib.parse.urlencode({"next": safe_next(self.path, "/software/")}))
                return self.software_for(me, q.get("app"))
            if p == "/hub/guide":
                return self.send_management_page("guide.html")
            if p == "/hub/template.zip":
                return self.send(200, template_zip(), "application/zip",
                                 headers=[("Content-Disposition", "attachment; filename=mkt-app-template.zip")])
            if p == "/hub/agents.md":
                return self.send(200, (template_dir() / "AGENTS.md").read_bytes(), "text/markdown; charset=utf-8")
            if p == "/hub/publish.py":
                return self.send(200, (template_dir() / "publish.py").read_bytes(), "text/x-python; charset=utf-8")
            if p == "/hub/login/start":
                return self.sign_in(q)
            if p in ("/hub/login", "/hub/login/dingtalk", "/hub/login/bole"):
                nxt = safe_next(q.get("next", "/"))
                ding = self.server.ding
                use_ding = ding and (p == "/hub/login/dingtalk" or (p == "/hub/login" and self.server.ding_mode == "on"))
                if not use_ding:
                    return self.redirect(self.server.bole.login_url(),
                                         [("Set-Cookie", f"hub_next={urllib.parse.quote(nxt)}; Path=/; Max-Age=600; HttpOnly; Secure; SameSite=Lax")])
                if "dingtalk" in (self.headers.get("User-Agent") or "").lower() and not q.get("scan"):
                    return self.send(200, dingtalk.inapp_page(nxt, ding.corp_id), "text/html; charset=utf-8")
                state = secrets.token_urlsafe(18)
                return self.redirect(ding.login_url(state), [("Set-Cookie", "hub_dt=" + urllib.parse.quote(f"{state}|{nxt}")
                                                              + "; Path=/hub/; Max-Age=600; HttpOnly; Secure; SameSite=Lax")])
            if p in ("/hub/dingtalk/callback", "/hub/dingtalk/inapp"):
                return self.ding_login(p, q)
            if p == "/login/sso":
                return self.sso(q)
            if p == "/hub/logout":
                if self.command != "GET":
                    return self.send(405, headers=[("Allow", "GET")])
                if self.is_admin_host():
                    self.server.sessions.drop(self.cookie("hub_asid"), "admin")
                    target = "/hub/logout" if q.get("all") == "1" else "/"
                    return self.redirect(self.server.main_origin + target, [("Set-Cookie",
                        "hub_asid=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax")])
                self.server.sessions.drop(self.cookie("hub_sid"))
                return self.redirect("/", [("Set-Cookie", "hub_sid=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax")])
            if p in ("/admin", "/admin/"):
                me = self.me()
                if not me:
                    return self.redirect("/hub/login?next=/admin/")
                if not self.server.state.is_admin(me["email"]):
                    return self.send_result(403, "无法打开管理台", f"{me['email']} 不是管理员。需要的话请找管理员开通。")
                return self.send_management_page("admin.html", me["csrf"])
            if p == "/admin/appearance":
                me = self.me()
                if not me:
                    return self.redirect("/hub/login?next=/admin/appearance")
                if not self.server.state.is_admin(me["email"]):
                    return self.send_result(403, "无法打开外观设置", "请用管理员账号登录。")
                return self.send_management_page("appearance.html", me["csrf"])
            if p in ("/admin/notices", "/admin/api/notices"):
                return self.notice_admin(page=p == "/admin/notices")
            if p == "/admin/api/state":
                me = self.need_admin()
                return me and self.json(self.admin_state(me["email"]))
            if p == "/admin/api/tree":
                me = self.need_admin()
                return me and self.json(self.directory_tree())
            if p == "/admin/api/directory":
                me = self.need_admin()
                return me and self.json(self.directory_search(q.get("q", "")))
            if p == "/hub/api/status":
                return self.publisher_status()
            return self.send(404, "没有这个页面")
        except Exception:
            traceback.print_exc()
            return self.send(500, "中枢出错了，请稍后再试或告诉管理员。")

    def project_media(self, path):
        me = self.me()
        if not me:
            return self.send(401)
        aid, _, name = path[len(showcase.PREFIX):].partition("/")
        if not showcase.MEDIA_NAME.fullmatch(name):
            return self.send(404)
        with LOCK:
            app = (next((p for p in self.server.fixed_apps() if p["id"] == aid), None)
                   if aid in showcase.FIXED else self.server.state.app(aid))
            if not app or name not in showcase.assets(app):
                return self.send(404)
            if app["type"] == "download" and app["stage"] == "live" and not self.may_open_software(me["email"]):
                return self.send(403)
            if (not self.may_use(app, me["email"]) or
                    (app["status"] in {"unlisted", "removed", "rejected"} and
                     me["email"] != app.get("owner_email") and not self.server.state.is_admin(me["email"]))):
                return self.send(403)
            try:
                blob = (self.server.media.root / name).read_bytes()
            except FileNotFoundError:
                return self.send(404)
        mime = "image/png" if name.endswith(".png") else "image/webp"
        return self.send(200, blob, mime, [("X-Content-Type-Options", "nosniff")])

    def project_edit(self, req, me, admin, uploads):
        st = self.server.state
        aid = str(req.get("id", ""))
        fixed = aid in showcase.FIXED
        if fixed:
            target = next(a for a in self.server.fixed_apps() if a["id"] == aid)
        else:
            target = st.app(aid)
        if not target or (fixed and not admin):
            raise core.Refuse("找不到项目。")
        if admin and (target["stage"] != "live" or target["status"] not in ("listed", "unlisted")):
            raise core.Refuse("请选择已上架的项目。")
        if not admin and (target.get("owner_email") != me["email"] or "in_nav" in req):
            raise core.RoleDenied("只能编辑自己的项目信息，导航由管理员设置。")
        peers = [target] if fixed else showcase.related(st.data["apps"], target) or [target]
        media = self.server.media
        updates = media.edit(req, target, peers, uploads, admin)
        old_files = set().union(*(showcase.assets(x) for x in peers))
        candidates = set().union(*(showcase.assets(x) for x in updates.values()))
        field = "fixed_display" if fixed else "apps"
        before = st.data.get(field, {})
        if fixed:
            updates = {aid: {k: v for k, v in updates[aid].items() if k in
                             ("name", "group", "desc", "icon_asset", "in_nav", "media_revision")}}
        changed = {**before, **updates}
        try:
            for blob in uploads.values():
                media.put(blob)
            st.save(**{field: changed})
            if not fixed and not self.server.dry:
                ops().write_homepage(changed, DOMAIN)
        except Exception:
            if st.data.get(field) is changed:
                st.save(**{field: before})
                if not fixed and not self.server.dry:
                    ops().write_homepage(before, DOMAIN)
            media.clean(st.data, candidates)
            raise
        if not fixed:
            # 后台任务可能持有已发布实例的引用，信息变更不替换运行实例。
            for record in peers:
                record.update(updates[record["id"]])
                st.data["apps"][record["id"]] = record
        media.clean(st.data, old_files)
        return {"ok": True, "message": "项目信息已保存"}

    def mine_project(self, op):
        me = self.me()
        if not me or not secrets.compare_digest(self.headers.get("X-CSRF", ""), me["csrf"]):
            return self.json({"ok": False, "message": "登录已过期，请刷新后再试。"}, 403)
        st = self.server.state
        try:
            req = json.loads(self.body(showcase.REQUEST_LIMIT if op == "metadata" else 256_000))
            if not isinstance(req, dict):
                raise core.Refuse("请求内容无效。")
            uploads = self.server.media.prepare(req) if op == "metadata" else {}
            with LOCK:
                if self.management_closed():
                    return
                app = st.app(str(req.get("id", "")))
                if (self.me() is not me or not app or app.get("owner_email") != me["email"]
                        or not (st.is_admin(me["email"]) or (st.person(me["email"]) or {}).get("can_publish"))):
                    raise core.RoleDenied("只能管理自己发布的项目，请检查发布权限。")
                if op == "metadata":
                    result = self.project_edit(req, me, False, uploads)
                else:
                    selected = project_access.request(self.server, app, req)
                    waiting = bool(selected["shares"] or selected["directory"]) and (
                        core.share_key(app) not in project_access.backend_keys(st.data["apps"].values()))
                    result = {"ok": True, "message": "申请已提交。素材库和通讯录需补上后台版本后才能审批。" if waiting else "申请已提交，请等待管理员审批。"}
        except core.RoleDenied as error:
            return self.json({"ok": False, "message": str(error)}, 403)
        except (ValueError, core.Refuse) as error:
            return self.json({"ok": False, "message": str(error)}, 400)
        self.log("编辑项目信息" if op == "metadata" else "申请功能权限", app["name"], user=me["email"])
        if op == "request-access":
            if selected["shares"] or selected["directory"]:
                section = "share" if selected["shares"] else "dir"
                self.server.notify(st.data["admins"], f"「{app['name']}」申请使用资料",
                                   "待作者补上后台版本后再审批。" if waiting else "请到控制台查看申请。", f"/admin/#{section}-reqs-section")
            if selected["notice"]:
                self.server.notify([e for e in st.admins() if st.can_audit(e)], f"「{app['name']}」申请钉钉通知",
                                   "请到钉钉通知的「应用申请」查看。", "/admin/notices#requests")
        return self.json(result)

    def do_POST(self):
        u = urllib.parse.urlsplit(self.path)
        p = u.path
        try:
            if not self.host_allows(p):
                return
            if p in (rebind_device.DEVICE, rebind_device.ADMIN):
                return rebind_device.handle(self, p)
            if p == "/hub/appearance":
                return self.save_appearance()
            if p in ("/hub/api/publish", "/hub/api/publish-personal"):
                return self.publish(personal_endpoint=p == "/hub/api/publish-personal")
            if p == "/hub/api/mine":
                query = dict(urllib.parse.parse_qsl(u.query))
                op = query.get("op")
                if op in ("metadata", "request-access"):
                    return self.mine_project(op)
                if op == "group-notices":
                    return group_endpoints.mine(self, query, write=True)
                if op == "personal":
                    return self.set_personal()
                if op not in MINE_WRITES:
                    return self.json({"ok": False, "message": "不认识的操作"}, 400)
                p = "/hub/api/" + op
            if p == "/hub/api/mykey":
                return self.my_key()
            if p == "/hub/api/submit":
                return self.submit()
            if p == "/hub/api/relaykey":
                return self.relay_key()
            if p == "/hub/api/self":
                return self.self_action()
            if p == "/hub/api/event":
                return self.app_event()
            if p == "/hub/api/notify":
                return self.app_notify()
            if p == "/hub/api/group-notify":
                return group_endpoints.runtime(self)
            if p == "/admin/api/notices":
                return self.notice_admin(write=True)
            if p == "/admin/api/action":
                me = self.need_admin()
                if not me:
                    return
                if not secrets.compare_digest(self.headers.get("X-CSRF", ""), me["csrf"]):
                    return self.json({"ok": False, "message": "页面过期了，请刷新再试"}, 403)
                req = json.loads(self.body(showcase.REQUEST_LIMIT) or b"{}")
                if not isinstance(req, dict):
                    return self.json({"ok": False, "message": "操作参数无效"}, 400)
                before = dict(self.server.state.app(str(req.get("id", ""))) or {})
                act_ = str(req.get("act", ""))
                uploads = self.server.media.prepare(req) if act_ == "set_metadata" else {}
                target = before.get("name") or req.get("email") or ("应用门禁" if act_.startswith("guard_") else "")
                if act_.startswith("share_lib_"):
                    target = f"素材库 {str(req.get('share') or '')[:32]}"
                if act_.startswith("dirlist_"):
                    target = f"通讯录名单 {str(req.get('list') or '')[:32]}"
                with LOCK:
                    # 读取请求体或排队期间，另一位管理员可能已关闭旧入口。
                    if self.management_closed():
                        return
                    if self.me() is not me or not self.server.state.is_admin(me["email"]):
                        return self.json({"ok": False, "message": "登录已失效，请重新登录"}, 403)
                    try:
                        out = self.project_edit(req, me, True, uploads) if act_ == "set_metadata" else self.admin_action(req, me)
                    except core.Refuse as e:
                        if act_ != "set_metadata":
                            raise
                        out = {"ok": False, "message": str(e)}
                    except core.RoleDenied as e:
                        return self.json({"ok": False, "message": str(e)}, 403)
                    except ValueError as e:   # 填写有误，直接告诉管理员哪里不对
                        out = {"ok": False, "message": str(e)}
                if out.get("ok"):
                    self.server._allowed_cache.clear()      # 名单、管理员、开发者变了：下一次访问重新判断
                    out["notification"] = self.tell_owner(req, before, me)
                    verb = ADMIN_ACTS.get(req.get("act"), req.get("act") or "操作")
                    if req.get("act") == "toggle":
                        verb = "开发布权限" if req.get("on") else "关发布权限"
                    if act_ == "set_super_admin":
                        verb = "授予超级管理员" if req["on"] else "撤销超级管理员"
                        target = req["email"].strip().lower()
                    if act_ == "set_perm" and req["id"] in FIXED_IDS and req.get("target_type", "fixed") == "fixed":
                        target = next(f["name"] for f in self.server.fixed_apps() if f["id"] == req["id"]) + "（固定入口）"
                    extra = {"原因": req.get("reason")} if req.get("reason") else ({"名单": req.get("emails")} if "emails" in req else None)
                    if req.get("act") == "set_login":
                        target, extra = "谁能登录", {"部门": [x["name"] for x in out["login"]["depts"]], "人": req.get("users")}
                    if act_ == "admin_split":
                        target, extra = "独立管理网址", {"已启用": req["on"]}
                    if act_.startswith("share_"):
                        extra = {k: v for k, v in {"素材库": req.get("share"), "原因": req.get("reason"),
                                                   "NAS": req.get("server"), "路径": req.get("export")}.items() if v}
                    if act_.startswith(("dirlist_", "directory_")):
                        extra = {k: req[k] for k in ("list", "name", "depts", "reason") if k in req}
                    if act_ in ("share_open", "directory_open"):
                        extra = {"项目": req["project"], "资料编号": req["resources"]}
                    self.log(verb, target, user=me["email"], detail=extra)
                elif req.get("act") in ("guard_off", "guard_on") and req.get("confirm") is True:
                    # 门禁操作失败也留审计：开关可能已经改了，但规则没确认
                    self.log(ADMIN_ACTS[req["act"]] + "（没成功）", "应用门禁", user=me["email"],
                             detail={"结果": (out.get("message") or "")[:300]})
                elif act_ in ADMIN_ACTS and act_.startswith(("share_", "dirlist_", "directory_")):
                    # 素材库操作失败也留审计（比如登记了但挂不上）
                    self.log(ADMIN_ACTS[act_] + "（没成功）", target, user=me["email"],
                             detail={"编号": req.get("share") or req.get("list"), "结果": (out.get("message") or "")[:300]})
                return self.json(out)
            return self.send(404, "没有这个接口")
        except core.Refuse as e:
            return self.json({"ok": False, "message": str(e)}, 400)
        except Exception:
            traceback.print_exc()
            return self.json({"ok": False, "message": "中枢出错了，请稍后再试或告诉管理员。"}, 500)

    # ---- 登录
    def sso(self, q):
        token = q.get("token", "")
        nxt = urllib.parse.unquote(self.cookie("hub_next") or "")
        if not nxt:
            # 不是中枢发起的登录（比如竞品洞察自己的），原样交给竞品洞察
            return self.send(307, "", headers=[("Location", "/insight/login/sso?" + urllib.parse.urlencode({"token": token}))])
        clear = ("Set-Cookie", "hub_next=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax")
        try:
            person = self.server.bole.who(token)
        except (ValueError, LookupError) as e:
            msg = str(e) if isinstance(e, ValueError) else "公司登录系统没有给出你的邮箱，请告诉管理员"
            return self.send_result(401, "登录没有成功", msg, action="重新登录", target="/hub/login/start", headers=[clear])
        sid = self.server.sessions.create(person["email"], person["name"], avatar_url=dingtalk.avatar_url(person.get("avatar_url")))
        self.log("登录", "扫码登录中枢", user=person["email"])
        return self.redirect(safe_next(nxt), [clear, ("Set-Cookie", f"hub_sid={sid}; Path=/; Max-Age={SESSION_DAYS*86400}; HttpOnly; Secure; SameSite=Lax")])

    def ding_login(self, p, q):
        ding = self.server.ding
        if not ding or self.server.ding_mode == "off":
            return self.send_result(404, "钉钉登录还没开通", "请使用公司账号登录。",
                                    action="使用 Bole Auth 登录", target="/hub/login/bole")
        clear = ("Set-Cookie", "hub_dt=; Path=/hub/; Max-Age=0; HttpOnly; Secure; SameSite=Lax")
        try:
            if p == "/hub/dingtalk/callback":
                state, _, nxt = urllib.parse.unquote(self.cookie("hub_dt") or "").partition("|")
                if not state or not secrets.compare_digest(state, q.get("state", "")):
                    raise ValueError("登录页面过期了，请重新打开主页再登录")
                person, how = ding.who_by_scan(q.get("authCode") or q.get("code", "")), "钉钉扫码登录"
            else:
                nxt = q.get("next", "/")
                person, how = ding.who_in_app(q.get("code", "")), "钉钉内免扫码登录"
        except ValueError as e:
            return self.send_result(401, "登录没有成功", str(e), action="重新登录", target="/hub/login/start", headers=[clear])
        nxt = safe_next(nxt)
        if self.server.ding_mode == "test" and not self.server.state.is_admin(person["email"]):
            return self.send_result(403, "钉钉登录还在试用", "现在只有管理员能使用钉钉登录。",
                                    action="使用 Bole Auth 登录", target="/hub/login/bole", headers=[clear])
        if not self.server.may_login(person["email"], person["depts"]):
            self.log("登录被拒", "不在登录名单里", user=person["email"])
            return self.send_result(403, "中枢访问未开通",
                                    f"{person['name'] or person['email']}，你还没有开通中枢访问权限。需要的话请找管理员开通。",
                                    headers=[clear])
        sid = self.server.sessions.create(person["email"], person["name"], ding_uid=person["userid"],
                                          depts=person["depts"], avatar_url=person.get("avatar_url", ""))
        self.log("登录", how, user=person["email"])
        return self.redirect(nxt, [clear, ("Set-Cookie", f"hub_sid={sid}; Path=/; Max-Age={SESSION_DAYS*86400}; HttpOnly; Secure; SameSite=Lax")])

    def sign_in(self, query):
        nxt = safe_next(query.get("next", "/"))
        if urllib.parse.urlsplit(nxt).path == "/hub/login/start":
            nxt = "/"
        if self.me():
            return self.redirect(nxt)
        encoded = urllib.parse.urlencode({"next": nxt})
        primary = "/hub/login?" + encoded
        use_ding = self.server.ding and self.server.ding_mode == "on"
        provider = "使用钉钉登录" if use_ding else "使用 Bole Auth 登录"
        alternative = (f'<a class="hub-login-alternate" href="/hub/login/bole?{escape(encoded)}">备用登录（Bole Auth）</a>'
                       if use_ding else "")
        body = ('<main class="hub-page-inner"><nav class="hub-breadcrumb" aria-label="当前位置"><a href="/">公共首页</a>'
                '<span aria-hidden="true">/</span><span aria-current="page">登录</span></nav>'
                '<section class="hub-result"><h1>登录博乐市场中枢</h1><p>使用公司账号登录。</p>'
                f'<a class="hub-primary" href="{escape(primary)}">{provider}</a>{alternative}</section></main>')
        return self.send(200, webui.document("登录", body), "text/html; charset=utf-8")

    def lab_download_page(self, app, path):
        if app["stage"] != "lab" or app.get("status") in {"removed", "rejected", "unlisted"}:
            return self.send(404)
        if path not in {core.url_path(app), core.url_path(app) + "index.html"}:
            return self.send(404)
        me = self.me()
        if not me:
            return self.redirect("/hub/login?" + urllib.parse.urlencode({"next": path}))
        if not self.may_use(app, me["email"]):
            return self.send_result(403, "无法打开软件内测", "你没有这个项目的访问权限。")
        release = Path(os.environ.get("MKT_APPS_ROOT", "/data/apps")) / app["id"] / "release"
        index = release / "index.html"
        if release.parent.is_symlink() or release.is_symlink() or index.is_symlink() or not index.is_file():
            return self.send(404)
        return self.send(200, core.download_page(app, release), "text/html; charset=utf-8")

    def may_open_software(self, email):
        """正式软件下载页和图片都按固定入口的当前权限判断。"""
        entry = next((a for a in self.server.fixed_apps() if a["id"] == "fixed-software"), None)
        return entry is not None and self.may_use(entry, email)

    def software_for(self, me, slug, *, profile=None):
        if not self.may_open_software(me["email"]):
            return self.send_result(403, "无法打开软件下载", "你没有软件下载的权限。需要的话请找管理员开通。")
        return self.software_page(slug, me, profile=profile)

    def software_page(self, slug, me, *, profile=None):
        import software
        origin = self.server.main_origin if profile else ""
        directory = WORKBENCH_SOFTWARE if profile else "/software/"
        apps_root = Path(os.environ.get("MKT_APPS_ROOT", "/data/apps"))
        cards = []
        title = "软件下载"
        cfg = {}
        if slug in (None, "simplay"):
            try:
                for x in json.loads(sites_json().read_text(encoding="utf-8"))["sites"]:
                    if x.get("software"):
                        cfg = x["software"]
            except (OSError, ValueError, KeyError):
                pass
        if cfg:
            name = cfg.get("name", "SimPlay")
            queue = origin + "/software/?app=simplay&download=1" if profile and slug == "simplay" else ""
            if slug == "simplay":
                title = name
                sp = simplay_data()
                card = software.simplay_card(*sp, cfg, detail=True, queue_page=queue) if sp else ""
            else:
                card = ""
            fallback = queue or urllib.parse.urljoin(origin + "/", cfg.get("url") or "")
            attrs = ' target="_blank" rel="noopener"' if queue else ""
            cards.append(card or software.card({"name": name, "desc": cfg.get("desc", ""), "slug": "simplay", "group": "视频工具",
                                                "buttons": [("打开 SimPlay 下载页", fallback, "", "", attrs)] if queue or cfg.get("url") else [],
                                                "how": cfg.get("how", "")}, detail=slug is not None, directory=directory))
        state = self.server.state
        pending_files = []
        for a in sorted(state.data["apps"].values(), key=lambda a: a["name"]):
            if slug is not None and a.get("slug") != slug:
                continue
            if a.get("type") == "download" and a["stage"] == "live" and a.get("status") == "listed":
                rel = apps_root / a["id"] / "release"
                if rel.exists():
                    cached = a.get("files")
                    html, files = software.hub_card(a, rel, cached, base=origin + core.url_path(a),
                                                   detail=slug is not None, directory=directory)
                    if files != cached:
                        pending_files.append((a, cached, files))
                    cards.append(html)
                    if slug is not None:
                        title = a["name"]
                        break
        if pending_files:
            # 大文件校验在锁外完成。只合并仍为当前版本且缓存未被刷新过的结果。
            with LOCK:
                changed = False
                for app, cached, files in pending_files:
                    if (state.app(app["id"]) is app and app.get("status") == "listed"
                            and app.get("files") is cached):
                        app["files"] = files
                        changed = True
                if changed:
                    state.save()
        if slug is not None and not cards:
            return self.send_result(404, "软件暂不可下载", "这个软件可能已下架，或链接有误。",
                                    action="返回软件下载", target=directory)
        fragment = self.wants_ui_view()
        if profile:
            profile["hidden"] = self.catalog_hidden(me["email"])
        html = software.page(title, "选择软件，查看适用系统、安装包和说明。", cards, detail=slug is not None,
                             fragment=fragment, profile=profile or (self.account_profile(me) if fragment else None),
                             nonce=secrets.token_urlsafe(20), origin=origin, directory=directory)
        return self.send(200, html, (webui.VIEW_TYPE if fragment else "text/html") + "; charset=utf-8")

    def down_page(self):
        a = self.app_for(gateway_path(self.headers.get("X-Original-URI", "")))
        if a and a.get("personal"):
            me = self.me()
            if not me or not self.may_use(a, me["email"]):
                return self.send(403)
        name = a["name"] if a else "这个应用"
        owner = (a or {}).get("owner_name") or "发布者"
        r = shown_relay(relay_info(a)) if a else None
        where = f"发布者{owner}的电脑" if r and r["who"] == "publisher" else "另一台电脑"
        why = (f"这不是服务器的问题。这个页面只是通过公司服务器中转，真正的程序和素材都在{where}上。"
               f"那台电脑关机、断网或者没打开程序时，这里就打不开。这类应用的素材不在服务器上，也不在每日备份里。"
               if r else "程序暂时没有响应，管理员已经能在管理页看到。")
        tip = f"着急的话可以联系{owner}。" if r else "过几分钟再试；一直打不开可以告诉管理员。"
        return self.send_result(503, name + "暂时打不开", why + tip)

    def app_for(self, path):
        """规范化后的路径属于哪个应用（最长的前缀），包括固定入口。"""
        best = None
        # 历史应用可能用了 /software/。路径一样长时，固定入口按自己的权限校验。
        for a in self.server.fixed_apps() + list(self.server.state.data["apps"].values()):
            p = core.url_path(a)
            if (path == p.rstrip("/") or path.startswith(p)) and (not best or len(p) > len(core.url_path(best))):
                best = a
        return best

    def access(self, app, email):
        """这个人对这个应用：edit 能操作 / view 只读 / none 不能用。管理员和作者永远能操作。"""
        st = self.server.state
        if st.is_admin(email) or email == app.get("owner_email"):
            return "edit"
        if app.get("personal"):
            return "none"
        perm = app.get("perm")
        if perm:
            lv = ((perm.get("users") or {}).get(email) or self.server.dept_level(email, perm.get("depts"))
                  or perm.get("default") or "edit")
            return lv if lv in ("edit", "view", "none") else "edit"
        allow = [x.lower() for x in app.get("allow") or []]      # 旧的“谁能用”名单
        return "edit" if not allow or email in allow else "none"

    def may_use(self, app, email):
        return self.access(app, email) != "none"

    def app_event(self):
        """应用上报“谁做了什么”。只收服务器本机直接连进来的（不经过 nginx），按连进来的系统账号认应用。"""
        if self.headers.get("X-Real-IP") or self.client_address[0] != "127.0.0.1":
            return self.json({"ok": False, "message": "只收服务器上的应用直接上报"}, 403)
        who = activity.peer_user(self.client_address[1], self.server.server_address[1])
        app = None
        if who and who.startswith("mktapp"):
            port = int(who[6:]) if who[6:].isdigit() else -1
            app = next((a for a in self.server.state.data["apps"].values() if a.get("port") == port), None)
        source = (app["name"] + ("（内测）" if app["stage"] == "lab" else "")) if app else activity.SYSTEM_USERS.get(who or "")
        if not source:
            return self.json({"ok": False, "message": "认不出是哪个应用"}, 403)
        try:
            e = json.loads(self.body(20_000) or b"{}")
        except ValueError:
            return self.json({"ok": False, "message": "格式不对"}, 400)
        user = str(e.get("user") or "").strip().lower()
        if user and not core.EMAIL.match(user):
            user = ""
        self.server.activity.add(source, str(e.get("action") or "操作"), str(e.get("what") or ""), user=user,
                                 app_id=(app or {}).get("id", who or ""), points=e.get("points") if isinstance(e.get("points"), dict) else None,
                                 detail=e.get("detail") if isinstance(e.get("detail"), dict) else None, origin="app")
        return self.json({"ok": True})

    def notice_admin(self, page=False, write=False):
        if page:
            me = self.me()
            if not me:
                return self.redirect("/hub/login?next=/admin/notices")
            if not self.server.state.can_audit(me["email"]):
                return self.send_result(403, "无法打开钉钉通知", "仅站负责人和超级管理员可管理钉钉通知。",
                                        action="返回管理员控制台", target="/admin/")
            return self.send_management_page("notices.html", me["csrf"])
        me = self.need_admin()
        if not me:
            return
        if not self.server.state.can_audit(me["email"]):
            return self.json({"ok": False, "message": "仅站负责人和超级管理员可管理钉钉通知"}, 403)
        ledger = self.server.notice_audit
        if write:
            if not secrets.compare_digest(self.headers.get("X-CSRF", ""), me["csrf"]):
                return self.json({"ok": False, "message": "请刷新页面后重试"}, 403)
            try:
                req = json.loads(self.body(4096))
                with LOCK:
                    if self.management_closed():
                        return
                    if self.me() is not me or not self.server.state.can_audit(me["email"]):
                        return self.json({"ok": False, "message": "管理权限已变更，请重新登录"}, 403)
                    sources = self.server.notice_sources(grouped=True)
                    if isinstance(req, dict) and ("request_revision" in req or req.get("action") == "deny_request"):
                        source = req.get("source")
                        channel = req.get("channel") if req.get("action") == "deny_request" else (
                            "group" if req.get("action") == "group_permission" else "personal")
                        if not isinstance(source, str) or not source.startswith("project:") or channel not in ("personal", "group"):
                            raise ValueError()
                        pending = self.server.state.data.get("project_requests", {}).get(source[8:], {}).get("notice", {}).get(channel, {})
                        if pending.get("state") != "pending":
                            raise ValueError()
                        if "request_revision" in req and pending.get("revision", pending.get("at")) != req["request_revision"]:
                            raise ValueError()
                        if req.get("action") == "deny_request":
                            project_access.decide_notice(self.server.state, source, channel, True)
                            self.log("拒绝钉钉通知申请", source, user=me["email"])
                            return self.json({"ok": True})
                    if isinstance(req, dict) and req.get("action") == "group_permission":
                        source = req.get("source")
                        group_sources = group_endpoints.sources(self.server.state)
                        if (not isinstance(source, str) or source not in group_sources
                                or not isinstance(req.get("expected"), bool)):
                            raise GroupNoticeError("invalid")
                        enabled = self.server.group_notices.set_enabled(source, req.get("enabled"), req["expected"])
                        project_access.decide_notice(self.server.state, source, "group")
                        self.log("开通群消息" if enabled else "关闭群消息", group_sources[source], user=me["email"])
                        return self.json({"ok": True, "group_enabled": enabled})
                    if not isinstance(req, dict) or not all(isinstance(req.get(k), str)
                            for k in ("source","expected","state")) or req["source"] not in sources:
                        raise ValueError("应用或权限参数无效")
                    ledger.change(req["source"],req["expected"],req["state"],me["email"])
                    project_access.decide_notice(self.server.state, req["source"], "personal")
            except GroupNoticeError as err:
                return self.json({"ok": False, "message": str(err)}, err.http_status)
            except (ValueError, core.Refuse):
                return self.json({"ok": False, "message": "应用或权限状态已变化，请刷新后再试"}, 400)
            return self.json({"ok": True})
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
        sources = self.server.notice_sources(grouped=q.get("view") == "access")
        if q.get("view") == "access":
            states, changes = ledger.permissions()
            group_sources = group_endpoints.sources(self.server.state)
            apps = []
            for key, name in (sources | group_sources).items():
                row = {"source": key, "name": name, "state": states.get(key, "off")}
                requests = self.server.state.data.get("project_requests", {}).get(key[8:], {}).get("notice", {})
                if requests:
                    row["requests"] = requests
                if key in group_sources:
                    row["group_enabled"] = self.server.group_notices.enabled(key)
                if key not in sources:
                    row["personal_supported"] = False
                apps.append(row)
            return self.json({"apps": apps, "changes": changes})
        try:
            data = ledger.records(q)
        except ValueError:
            return self.json({"ok": False, "message": "筛选参数无效"}, 400)
        for key in data.pop("historical"):
            if key != notice_audit.SYSTEM:
                sources.setdefault(key, key + "（历史）")
        return self.json({**data, "sources": {notice_audit.SYSTEM:"中枢系统通知", **sources},
                          "results": list(notice_audit.GROUPS)})

    def app_notify(self):
        """服务器上的程序（中枢应用、竞品洞察工作台）请中枢给某个同事发一条钉钉通知，比如“你的报告做好了”。
        和上报一样只收本机直连、按系统账号认程序；链接只能指向这个程序自己的网址。"""
        if self.headers.get("X-Real-IP") or self.client_address[0] != "127.0.0.1":
            return self.json({"ok": False, "message": "只收服务器上的程序直接调用"}, 403)
        who = activity.peer_user(self.client_address[1], self.server.server_address[1])
        app, base = None, None
        if who and who.startswith("mktapp"):
            port = int(who[6:]) if who[6:].isdigit() else -1
            app = next((a for a in self.server.state.data["apps"].values() if a.get("port") == port), None)
            base = core.url_path(app) if app else None
        elif who in NOTIFY_USERS:
            base = NOTIFY_USERS[who]
        if not base:
            return self.json({"ok": False, "message": "认不出是哪个程序"}, 403)
        source = notice_source(app) if app else "service:" + who
        scope = notice_group(app) if app else source
        to, title = "", ""
        try:
            if int(self.headers.get("Content-Length") or 0) < 0:
                raise ValueError
            e = json.loads(self.body(20_000) or b"{}")
            if not isinstance(e, dict):
                raise ValueError
            candidate = e.get("to")
            if isinstance(candidate, str):
                candidate = candidate.strip().lower()
                if len(candidate) <= 254 and core.EMAIL.fullmatch(candidate):
                    to = candidate
            title = e.get("title") or "通知"
            text = e.get("text") or ""
            path = e.get("path") or base
            open_in_browser = e.get("open_in_browser", False)
            if not isinstance(open_in_browser, bool):
                raise ValueError
            if not to or not all(isinstance(v,str) for v in (title,text,path)):
                raise ValueError
            path.encode("utf-8")  # 确认业务链接可以编码，再登记发送。
            target = urllib.parse.unquote(urllib.parse.urlsplit(path).path)
            if (not path.startswith(base) or not target.startswith(base) or "\\" in target
                    or any(part in (".","..") for part in target.split("/"))
                    or any(ord(c)<32 for c in path)):
                raise ValueError
        except (ValueError, core.Refuse, RecursionError):
            self.server.register_notice(source, to, title if isinstance(title,str) else "", "invalid", scope=scope)
            return self.json({"ok": False, "message": "请求格式、收件人或链接不对"}, 400)
        wait = e.get("wait") is True
        receipt = self.server.notify([to], title[:60], text[:1000], path, wait=wait,
                                     source=source, scope=scope)
        status = receipt["status"]
        if status in ("app_limit","person_limit","off","paused"):
            code = 429 if status.endswith("_limit") else 403
            return self.json({"ok": False, "message": receipt["message"], "notification": receipt}, code)
        return self.json({"ok": True, "notification": receipt} if wait else {"ok": True})

    def relay_key(self):
        me = self.me()
        if not me:
            return self.json({"ok": False, "message": "请先登录"}, 401)
        if not secrets.compare_digest(self.headers.get("X-CSRF", ""), me["csrf"]):
            return self.json({"ok": False, "message": "页面过期了，请刷新再试"}, 403)
        req = json.loads(self.body(10_000) or b"{}")
        if self.management_closed():
            return
        a = self.server.state.app(req.get("id", ""))
        if not a or a.get("owner_email") != me["email"] or a.get("type") != "relay":
            return self.json({"ok": False, "message": "找不到你的这个中转应用"}, 404)
        key = env_value(read_secret(a["id"]) or "", "MKT_RELAY_KEY")
        return self.json({"ok": True, "key": key, "relay_to": a.get("relay_to")}) if key else self.json({"ok": False, "message": "还没有钥匙，重新发布一次就有了"}, 404)

    def self_action(self):
        """超级开发者（和管理员）自己上架、下架、重新上架自己的应用。"""
        me = self.me()
        if not me:
            return self.json({"ok": False, "message": "请先登录"}, 401)
        if not secrets.compare_digest(self.headers.get("X-CSRF", ""), me["csrf"]):
            return self.json({"ok": False, "message": "页面过期了，请刷新再试"}, 403)
        req = json.loads(self.body(10_000) or b"{}")
        st = self.server.state
        if not ((st.person(me["email"]) or {}).get("super") or st.is_admin(me["email"])):
            return self.json({"ok": False, "message": "你不是超级开发者，上架要等管理员"}, 403)
        act = req.get("act")
        with LOCK:
            if self.management_closed():
                return
            a = st.app(req.get("id", ""))
            if not a or a.get("owner_email") != me["email"]:
                return self.json({"ok": False, "message": "找不到你的这个应用"}, 404)
            if act == "approve":
                out = self.approve(a, req.get("relist_confirm") is True)
            elif act in ("unlist", "relist"):
                out = self.admin_action({"act": act, "id": a["id"]}, me)
            else:
                out = {"ok": False, "message": "不认识的操作"}
        if out.get("ok"):
            out["notification"] = self.tell_owner(req, a, me)
            self.log({"approve": "自己上架", "unlist": "自己下架", "relist": "自己重新上架"}[act], a["name"], user=me["email"])
        return self.json(out, 200 if out.get("ok") else 400)

    def set_personal(self):
        me = self.me()
        if not me:
            return self.json({"ok": False, "message": "请先登录"}, 401)
        if not secrets.compare_digest(self.headers.get("X-CSRF", ""), me["csrf"]):
            return self.json({"ok": False, "message": "页面过期了，请刷新再试"}, 403)
        req = json.loads(self.body(10_000) or b"{}")
        if not isinstance(req, dict) or not isinstance(req.get("personal", True), bool):
            return self.json({"ok": False, "message": "personal 只能是 true 或 false"}, 400)
        personal = req.get("personal", True)
        st = self.server.state
        with LOCK:
            if self.management_closed():
                return
            app = st.app(req.get("id", ""))
            if not app or app["stage"] != "lab" or app.get("owner_email") != me["email"]:
                return self.json({"ok": False, "message": "找不到你的这个草稿"}, 404)
            if app["status"] != "draft":
                return self.json({"ok": False, "message": "只有未提交的草稿能切换使用方式"}, 400)
            if bool(app.get("personal")) != personal:
                st.save(apps={**st.data["apps"], app["id"]: dict(app, personal=personal)})
        action = "转为个人使用" if personal else "恢复普通内测"
        self.log(action, app["name"], user=me["email"])
        return self.json({"ok": True, "personal": personal, "message": "已" + action})

    def submit(self):
        """开发者确认后提交上架。"""
        me = self.me()
        if not me:
            return self.json({"ok": False, "message": "请先登录"}, 401)
        if not secrets.compare_digest(self.headers.get("X-CSRF", ""), me["csrf"]):
            return self.json({"ok": False, "message": "页面过期了，请刷新再试"}, 403)
        req = json.loads(self.body(10_000) or b"{}")
        st = self.server.state
        with LOCK:
            if self.management_closed():
                return
            a = st.app(req.get("id", ""))
            if not a or a.get("owner_email") != me["email"] or a["stage"] != "lab":
                return self.json({"ok": False, "message": "找不到你的这个应用"}, 404)
            if a.get("personal"):
                return self.json({"ok": False, "message": "个人使用的应用不能提交上架"}, 400)
            if a["status"] not in ("draft",):
                return self.json({"ok": False, "message": "这个应用现在不能提交（被退回的要先改好重新发布）"}, 400)
            a.update(status="pending", submitted_at=core.now())
            st.save()
        self.log("提交上架", a["name"], user=me["email"])
        self.server.notify(st.data["admins"], f"{me.get('name') or me['email']} 提交了「{a['name']}」等你上架",
                           a.get("desc") or "", "/admin/")
        return self.json({"ok": True, "message": "已提交，等管理员上架"})

    def my_key(self):
        """开发者在“我的发布”页自己拿发布钥匙（生成新的，旧的立刻作废）。"""
        me = self.me()
        if not me:
            return self.json({"ok": False, "message": "请先登录"}, 401)
        if not secrets.compare_digest(self.headers.get("X-CSRF", ""), me["csrf"]):
            return self.json({"ok": False, "message": "页面过期了，请刷新再试"}, 403)
        st = self.server.state
        with LOCK:
            if self.management_closed():
                return
            person = st.person(me["email"])
            if not person and st.is_admin(me["email"]):
                person = st.add_person(me["email"], me.get("name") or me["email"].split("@")[0], st.suggest_slug(me["email"]))
                person["can_publish"] = True
            if not person or not (person.get("can_publish") or st.is_admin(me["email"])):
                return self.json({"ok": False, "message": "你还不是开发者，请找管理员在管理页开通“可以发布”。"}, 403)
            key = st.new_key(me["email"])
            st.save()
        self.log("拿发布钥匙", "我的发布页", user=me["email"])
        return self.json({"ok": True, "key": key})

    def need_admin(self):
        me = self.me()
        if not me or not self.server.state.is_admin(me["email"]):
            self.json({"ok": False, "message": "请先用管理员账号登录"}, 401)
            return None
        return me

    # ---- 管理页
    def directory_summary(self, email):
        with LOCK:
            st = self.server.state
            return dict(dirlists=self.server.catalog.definitions(st.data),
                        directory_apps={a["id"]: core.directory_status(st.data, a) for a in st.data["apps"].values()
                                        if st.is_admin(email) or a.get("owner_email") == email})

    def admin_state(self, me_email=""):
        # 汇总期间会查磁盘和应用。先拍同一时刻的快照，避免中途删除实例后按旧编号取值。
        with LOCK:
            st = copy.deepcopy(self.server.state.data)
            definitions = self.server.catalog.definitions(st)
        apps = []
        for a in st["apps"].values():
            apps.append({k: a.get(k) for k in ("id", "name", "desc", "group", "stage", "status", "owner_name", "owner_email",
                                               "published_at", "first_published_at", "updated_at", "reason", "slug", "owner_slug", "type", "version", "submitted_at")}
                        | {**showcase.fields(a), "url": core.url_path(a), "personal": bool(a.get("personal")), "in_nav": a.get("in_nav") is True})
        people = [{"email": e, "name": p.get("name"), "slug": p["slug"], "can_publish": p.get("can_publish", False),
                   "has_key": bool(p.get("key_hash")), "super": bool(p.get("super")),
                   "apps": sum(1 for a in st["apps"].values() if a.get("owner_email") == e and a.get("status") != "removed")}
                  for e, p in st["people"].items()]
        usage = {} if self.server.dry else ops().usage()
        backends = project_access.backend_keys(apps)
        for x in apps:
            if x["stage"] == "lab":
                live = st["apps"].get(core.app_id("live", x["owner_slug"], x["slug"]))
                if live and live["stage"] == "live" and live.get("owner_email") == x["owner_email"]:
                    x["live_published_at"] = live.get("published_at")
                    x["live_version"] = live.get("version")
                    x["live_status"] = live.get("status")
            x["allow"] = st["apps"][x["id"]].get("allow") or []
            x["perm"] = perm_of(st["apps"][x["id"]])
            h = self.server.health.get(x["id"])
            x["health"] = {"ok": h["ok"], "since": h["since"]} if h else None
            x["relay"] = relay_info(st["apps"][x["id"]])
            x["changed_at"] = st["apps"][x["id"]].get("changed_at")
            full = st["apps"][x["id"]]
            x.update(project_access.resource_status(st, full, backends))
            x["access_revisions"] = project_access.revisions(st, full)
            key = core.share_key(full)
            requests = st.get("project_requests", {}).get(key, {})
            for kind_, field in (("shares", "share_grants"), ("directory", "directory_grants")):
                grants = st.get(field, {}).get(key, {})
                for item in x[kind_]:
                    if kind_ == "shares":
                        item["granted"] = item["id"] in grants
                    item["direct"] = bool(grants.get(item["id"], {}).get("direct"))
                    item["request_reason"] = requests.get(kind_, {}).get(item["id"], {}).get("reason", "")
            x["share_msg"] = full.get("share_msg") or ""
        libs = st.get("share_libs") or {}
        share_libs = [{"id": sid, "name": l.get("name"), "server": l.get("server"), "export": l.get("export"),
                       "enabled": bool(l.get("enabled")), "mount": l.get("mount"), "mounting": bool(l.get("mounting")),
                       "users": sorted(a["name"] + ("（内测）" if a["stage"] == "lab" else "") for a in st["apps"].values()
                                       if sid in (a.get("share_applied") or []))}
                      for sid, l in sorted(libs.items())]
        # 有批准、但内测和正式都不再申请也没在用的库：申请列表里看不到了，单独列出来让管理员能撤回
        share_orphans = []
        by_key = {}
        for a in st["apps"].values():
            by_key.setdefault(core.share_key(a), []).append(a)
        for key, grants in sorted((st.get("share_grants") or {}).items()):
            inst = by_key.get(key) or []
            # 应用改成纯网页后，仍须返回原批准记录，让管理员能在补后台前撤回。
            if not inst:
                continue
            for sid in sorted(grants):
                if not any(sid in (a.get("shares") or []) or sid in (a.get("share_applied") or []) for a in inst):
                    share_orphans.append({"id": inst[0]["id"], "name": inst[0]["name"], "share": sid,
                                          "share_name": (libs.get(sid) or {}).get("name") or sid})
        admins = [{"email": e, "permanent": e == core.OWNER_ADMIN, "me": e == me_email,
                   "super_admin": self.server.state.is_super_admin(e)} for e in self.server.state.admins()]
        known = {e: (p.get("name") or "") for e, p in st["people"].items()}
        for x in apps + [{"perm": perm_of(f)} for f in self.server.fixed_apps()]:
            for e in x["perm"]["users"]:
                known.setdefault(e, "")
        try:
            for (e,) in self.server.activity.db.execute("SELECT DISTINCT user FROM events WHERE user LIKE '%@%' AND origin IN ('hub','nginx','app')"):
                known.setdefault(e, "")
        except Exception:
            pass
        admin_set = set(self.server.state.admins())
        users = [{"email": e, "name": n, "admin": e in admin_set} for e, n in sorted(known.items())]
        d = self.server.ding if self.server.ding and self.server.ding.loaded() else None
        fixed_perm_apps = [{"id": f["id"], "name": f["name"], "owner_name": "主页固定入口", "owner_email": None, "stage": "live",
                            "type": "fixed", "status": "listed", "perm": perm_of(f)} for f in self.server.fixed_apps()]
        perm_depts = sorted({int(k) for x in apps + fixed_perm_apps for k in x["perm"]["depts"]})
        perm_depts = [{"id": i, "name": d.dept_path(i) if d else f"部门 {i}"} for i in perm_depts]
        return {"admin_split": st["admin_split"], "admin_origin": self.server.admin_origin, "main_origin": self.server.main_origin,
                "users": users, "can_log": self.server.state.can_audit(me_email), "can_manage_super_admins": me_email == core.OWNER_ADMIN,
                "can_manage_rebind": bool(me_email == core.OWNER_ADMIN and self.is_admin_host()
                                          and rebind_device.management_available(self.server)),
                "apps": apps, "people": people, "admins": admins, "usage": usage,
                "navigation": self.navigation_apps(me_email, st["apps"]),
                "fixed": [{**f, **showcase.fields(f), "url": f["url_path"], "path": f["url_path"]}
                          for f in self.server.fixed_apps() if f["id"] in showcase.FIXED],
                "login": self.login_state(), "perm_depts": perm_depts, "fixed_perm_apps": fixed_perm_apps,
                "guard": None if self.server.dry else ops().guard_status(),
                "share_libs": share_libs, "share_exports": share_exports(), "share_orphans": share_orphans,
                "dirlists": definitions, "directory_refresh": st.get("directory_refresh", {})}

    def login_state(self):
        """管理页“谁能登录”：名单（部门带完整名字和人数）、现在一共多少人能登录。"""
        srv, ll = self.server, self.server.login_list()
        out = {"mode": srv.ding_mode, "ready": bool(srv.ding), "depts": [], "users": [], "total": None}
        d = srv.ding
        directory = {}
        if d and not d.loaded():      # 刚重启、通讯录还在读：先不等它
            out["loading"] = True
            d = None
        if d:
            try:
                directory = d.directory()
            except ValueError:
                d = None
        for dept in ll["depts"]:
            out["depts"].append({"id": dept, "name": d.dept_path(dept) if d else str(dept),
                                 "count": sum(1 for p in directory.values() if p.get("active", True) and d.under(p["depts"], [dept])) if d else None})
        for e in ll["users"]:
            out["users"].append({"email": e, "name": (directory.get(e) or {}).get("name", "")})
        out["blocked"] = [{"email": e, "name": (directory.get(e) or {}).get("name", "")} for e in ll["blocked"]]
        out["online"] = sorted(srv.sessions.online())
        if d:
            out["total"] = sum(1 for e, p in directory.items() if p.get("active", True) and srv.may_login(e, p["depts"]))
        return out

    def directory_tree(self):
        """管理页下拉多选用：全部部门（树）和每个人所在的部门。"""
        d = self.server.ding
        if not d:
            return {"ok": False, "message": "还没接上钉钉，暂时选不了"}
        if not d.loaded():
            return {"ok": False, "message": "正在读取公司钉钉通讯录（刚重启时要半分钟左右），稍等再打开"}
        people = {e: p for e, p in d.directory().items() if p.get("active", True)}
        depts = [{"id": i, "name": x["name"], "parent": x["parent"]} for i, x in d.depts().items()]
        return {"ok": True, "depts": depts,
                "people": [{"email": e, "name": p["name"], "depts": p["depts"]} for e, p in sorted(people.items(), key=lambda kv: kv[1]["name"])]}

    def directory_search(self, q):
        """管理页搜部门和人（从公司钉钉通讯录里找）。"""
        d = self.server.ding
        if not d:
            return {"ok": False, "message": "还没接上钉钉，暂时搜不了"}
        if not d.loaded():
            return {"ok": False, "message": "正在读取公司钉钉通讯录（刚重启时要半分钟左右），稍等再搜"}
        q = (q or "").strip().lower()[:30]
        if not q:
            return {"ok": True, "depts": [], "people": []}
        people = d.directory()
        depts = [{"id": i, "name": d.dept_path(i), "count": sum(1 for p in people.values() if p.get("active", True) and d.under(p["depts"], [i]))}
                 for i, x in d.depts().items() if q in x["name"].lower()][:12]
        found = [{"email": e, "name": p["name"], "dept": d.dept_path(p["depts"][0]) if p["depts"] else ""}
                 for e, p in people.items() if p.get("active", True) and (q in (p["name"] or "").lower() or q in e)][:12]
        return {"ok": True, "depts": depts, "people": found}

    def admin_action(self, r, me):
        st = self.server.state
        act = r.get("act")
        if act == "set_super_admin":
            sessions = self.server.sessions
            with sessions.lock:
                st.set_super_admin(me["email"], r.get("email"), r.get("on"), expire_sessions=sessions.drop_email)
            return {"ok": True, "message": "已授予超级管理员权限，请对方重新登录" if r["on"] else "已恢复为普通管理员，原登录已失效"}
        if act in ("add_person", "set_super", "toggle", "new_key", "kick", "unblock"):
            if str(r.get("email") or "").strip().lower() == core.OWNER_ADMIN and me["email"] != core.OWNER_ADMIN:
                raise core.RoleDenied("不能更改站负责人账号")
        if act == "admin_split":
            if not isinstance(r.get("on"), bool):
                return {"ok": False, "message": "开关需要 true 或 false"}
            if r["on"] and not self.is_admin_host():
                raise core.Refuse("请先用独立管理网址打开管理页，再在那里开启，避免新网址打不开时把大家锁在外面")
            st.save(admin_split=r["on"])
            return {"ok": True, "admin_split": r["on"]}
        if act in ("guard_off", "guard_on"):
            if r.get("confirm") is not True:
                return {"ok": False, "message": "要先确认一次才能操作"}
            if self.server.dry:
                return {"ok": True, "message": "（本机测试，没动服务器）"}
            try:
                msg = ops().guard_set(act == "guard_on", me["email"])
            except core.Refuse as e:
                return {"ok": False, "message": str(e)}
            self.server.guard_health.update(bad=0)
            return {"ok": True, "message": msg, "guard": ops().guard_status()}
        if act == "set_login":
            depts = sorted({int(x) for x in r.get("depts") or [] if str(x).isdigit()})[:200]
            users = []
            for e in r.get("users") or []:
                e = str(e).strip().lower()
                if not core.EMAIL.match(e):
                    return {"ok": False, "message": f"{e} 不是正确的邮箱"}
                if e not in users:
                    users.append(e)
            st.data["login"] = {"depts": depts, "users": users, "blocked": self.server.login_list()["blocked"]}
            st.save()
            warn = self.server.sync_ding_scope()
            return {"ok": True, "message": "登录名单已保存" + (warn or "，钉钉那边也同步好了"), "warn": bool(warn),
                    "login": self.login_state()}
        if act in ("kick", "unblock"):
            email = str(r.get("email") or "").strip().lower()
            if not core.EMAIL.match(email):
                return {"ok": False, "message": "邮箱不对"}
            ll = self.server.login_list()
            if act == "kick":
                if st.is_admin(email):
                    return {"ok": False, "message": "管理员不能踢出。要先在“管理员”里取消他的管理员"}
                if email not in ll["blocked"]:
                    ll["blocked"].append(email)
                st.save()
                self.server.sessions.drop_email(email)
                return {"ok": True, "message": "已踢出：他现在就进不来了，就算在名单的部门里也不行。点“恢复”可以让他重新进",
                        "login": self.login_state()}
            if email in ll["blocked"]:
                ll["blocked"].remove(email)
            st.save()
            return {"ok": True, "message": "已恢复：他符合名单的话就能重新登录了", "login": self.login_state()}
        if act == "add_admin":
            st.add_admin(r.get("email"))
            st.save()
            return {"ok": True, "message": "已设为普通管理员" + self.server.sync_ding_scope()}
        if act == "remove_admin":
            st.remove_admin(r.get("email"))
            st.save()
            self.server.sessions.drop_email(r["email"].strip().lower())
            return {"ok": True, "message": "已取消管理员"}
        if act == "add_person":
            email = (r.get("email") or "").strip().lower()
            name = (r.get("name") or "").strip()[:20]
            if not name:
                return {"ok": False, "message": "请填名字"}
            if st.person(email):
                return {"ok": False, "message": "这个邮箱已经添加过了"}
            st.add_person(email, name, (r.get("slug") or "").strip().lower() or st.suggest_slug(email))
            st.save()
            return {"ok": True, "message": "已添加" + self.server.sync_ding_scope()}
        if act == "set_super":
            p_ = st.person(r.get("email"))
            if not p_:
                raise ValueError("没有这个开发者")
            p_["super"] = bool(r.get("on"))
            st.save()
            return {"ok": True, "message": "已设为超级开发者：可以自己上架、下架自己的应用" if p_["super"] else "已取消超级开发者"}
        if act == "toggle":
            key = st.set_publish(r.get("email"), r.get("on"))
            st.save()
            return {"ok": True, "key": key}
        if act == "new_key":
            key = st.new_key(r.get("email"))
            st.save()
            return {"ok": True, "key": key}
        if act == "set_perm":
            perm, err = parse_perm(r)
            if err:
                return {"ok": False, "message": err}
            aid = str(r.get("id", ""))
            key = FIXED_IDS.get(aid)
            # 旧控制台只发 id。历史应用与固定入口同名时不能猜测要改哪一个。
            if "target_type" not in r and key and st.app(aid):
                return {"ok": False, "message": "应用与固定入口编号相同，请刷新页面后重新选择。"}
            target_type = r.get("target_type", "fixed" if key else "app")
            if target_type == "fixed" and key:
                st.data.setdefault("fixed_perm", {})[key] = perm
                st.save()
                return {"ok": True, "message": "权限已保存"}
            if target_type != "app" or not st.app(aid):
                return {"ok": False, "message": "找不到这个入口，刷新页面再试"}
            a = st.app(aid)
            other = core.app_id("lab" if a["stage"] == "live" else "live", a["owner_slug"], a["slug"])
            for x in (a, st.app(other)):
                if x and x.get("owner_email") == a.get("owner_email") and x["slug"] == a["slug"]:
                    x["perm"] = dict(perm)
                    x.pop("allow", None)
            st.save()
            return {"ok": True, "message": "权限已保存"}
        if act in ("dirlist_add", "dirlist_edit", "dirlist_del"):
            return self.dirlist_action(act, r)
        if act in ("share_lib_add", "share_lib_enable", "share_lib_disable", "share_lib_del"):
            try:
                return self.share_lib_action(act, r, me)
            except core.Refuse as e:
                return {"ok": False, "message": str(e)}
        a = st.app(r.get("id", ""))
        if not a:
            return {"ok": False, "message": "找不到这个应用，刷新页面再试"}
        if act in ("share_open", "directory_open"):
            field = "shares" if act == "share_open" else "directory"
            return project_access.open_resources(self.server, a, me["email"], field, r)
        if act in ("share_grant", "share_deny", "share_revoke"):
            return self.share_decide(act, a, r, me)
        if act in ("directory_grant", "directory_deny", "directory_revoke"):
            return self.directory_decide(act, a, r, me)
        if act == "set_metadata":
            return self.project_edit(r, me, True, {})
        if act == "approve":
            return self.approve(a, r.get("relist_confirm") is True)
        if act == "reject":
            reason = (r.get("reason") or "").strip()[:300]
            if not reason:
                return {"ok": False, "message": "写一句哪里要改，他才知道怎么改"}
            if not self.server.dry:
                ops().stop(a)
            a.update(status="rejected", reason=reason, share_idle=True)
            self.server.share_sync([a["id"]])
            if not self.server.dry:
                ops().write_nginx(st.data["apps"])
            st.save()
            return {"ok": True, "message": f"已退回「{a['name']}」，他的 AI 下次发布时会看到你的话"}
        if act == "relay_confirm":
            val = bool(r.get("value"))
            for i in (a["id"], core.app_id("lab" if a["stage"] == "live" else "live", a["owner_slug"], a["slug"])):
                if st.app(i):
                    st.app(i)["relay_confirm"] = val
            st.save()
            self.server.pc[a["id"]] = relay_info(a)
            return {"ok": True, "message": "已标为中转应用" if val else "已标为不是中转应用（不再提示）"}
        if act == "delete":
            return self.delete_app(a, me["email"])
        if act == "set_allow":
            emails = []
            for e in r.get("emails") or []:
                e = str(e).strip().lower()
                if e and not core.EMAIL.match(e):
                    return {"ok": False, "message": f"{e} 不是正确的邮箱"}
                if e and e not in emails:
                    emails.append(e)
            a["allow"] = emails
            lab = st.app(core.app_id("lab", a["owner_slug"], a["slug"]))
            if lab:
                lab["allow"] = emails
            st.save()
            return {"ok": True, "message": "已保存：" + ("只有这些人（加上作者和管理员）能用" if emails else "所有能登录的人都能用")}
        if act in ("unlist", "relist"):
            if a["stage"] != "live":
                return {"ok": False, "message": "只有主页上的应用能下架"}
            if act == "relist" and a.get("status") != "unlisted":
                return {"ok": False, "message": "只有已下架的应用能重新上架"}
            if act == "relist" and a["id"] in RESERVED:
                return {"ok": False, "message": "这个网址已由中枢保留，请更换 slug 后重新发布。"}
            eff = core.effective_shares(st.data, a)
            if not self.server.dry:
                if act == "unlist":
                    ops().stop(a)
                elif a.get("type") != "download":
                    if a.get("type") in core.SHARE_KINDS:
                        ops().start_with_shares(a, eff, self.server.catalog.plan(st.data, a))
                    else:
                        ops().run("systemctl", "enable", "--now", f"mkt-app-{a['id']}")
            a["status"] = "unlisted" if act == "unlist" else "listed"
            if a.get("type") in core.SHARE_KINDS:
                if act == "relist":
                    a.update(directory_applied=core.effective_directory(st.data, a), directory_error="")
                    a.update(share_rev=core.new_rev(), share_applied=eff, share_busy=False,
                             share_error={}, share_msg="", share_idle=False)
                    a.pop("share_uncertain", None)
                else:
                    a["share_idle"] = True
                    self.server.share_sync([a["id"]])
            if not self.server.dry:
                ops().write_nginx(st.data["apps"])
                ops().write_homepage(st.data["apps"], DOMAIN)
            st.save()
            return {"ok": True, "message": f"「{a['name']}」已{'下架，主页上看不到了，数据还在' if act == 'unlist' else '重新上架'}"}
        return {"ok": False, "message": "不认识的操作"}

    def dirlist_action(self, act, r):
        srv = self.server
        data = srv.state.data
        libs, sid = data["dirlists"], r.get("list")
        if not isinstance(sid, str) or not core.DIRLIST_ID.fullmatch(sid):
            raise ValueError("名单编号限 2～32 位小写字母、数字和横线")
        if act == "dirlist_add" and sid in libs:
            raise ValueError("名单编号已存在")
        if act != "dirlist_add" and sid not in libs:
            raise ValueError("找不到这个名单")
        apps = [a for a in data["apps"].values() if sid in core.effective_directory(data, a)
                or sid in a.get("directory_applied", [])]
        if act == "dirlist_del":
            del libs[sid]
            project_access.catalog_changed(data, "directory")
            data.get("directory_refresh", {}).get("counts", {}).pop(sid, None)
            project_access.forget_resource(data, "directory", sid)
            srv.catalog.drop(sid)
            srv.share_sync([a["id"] for a in apps])
        else:
            name, depts = r.get("name"), r.get("depts")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
                raise ValueError("请填写 1～80 字的名单名称")
            if not isinstance(depts, list) or not depts or not all(type(i) is int and i > 0 for i in depts):
                raise ValueError("至少要填一个部门编号，每个编号都必须是正整数")
            depts = sorted(set(depts))
            change_scope = sid in libs and libs[sid]["depts"] != depts
            if change_scope and apps:
                ding = srv.ding
                if (not ding or not ding.snapshot or ding.directory_error
                        or sum(p.get("active", True) for p in ding.snapshot[0].values()) * 2
                        < data.get("directory_refresh", {}).get("count", 0)
                        or not dirlists.expand(ding, ding.snapshot, depts)):
                    raise ValueError("新范围还没有完整的在职名单，原范围已保留")
            if change_scope:
                srv.catalog.drop(sid)
                data.get("directory_refresh", {}).get("counts", {}).pop(sid, None)
            libs[sid] = dict(name=name.strip(), depts=depts)
            project_access.catalog_changed(data, "directory")
            srv.state.save()
            srv.directory_refresh()
            # 改名也要更新应用的 _meta，即使目前只能使用上次成功的快照。
            if not srv.dry:
                for app in apps:
                    plan = srv.catalog.plan(data, app)
                    if sid in plan and plan[sid][1] and not app.get("share_busy") and not app.get("directory_error"):
                        with ops().app_lock(app["id"]):
                            dirlists.sync_files(app, plan, {sid} if change_scope else set())
        return {"ok": True, "message": "已删除名单并收回授权" if act == "dirlist_del" else "已保存名单"}

    def directory_decide(self, act, app, r, me):
        srv, sid = self.server, r.get("list")
        data = srv.state.data
        project_access.check_revision(data, app, "directory", r.get("expected_revision"))
        if not isinstance(sid, str) or sid not in data["dirlists"]:
            raise ValueError("找不到这个名单")
        key = core.share_key(app)
        ids = srv.share_instances(key)
        grants = data.get("directory_grants", {}).get(key, {})
        if sid in grants and (act == "directory_grant" or
                              (act == "directory_deny" and grants[sid].get("direct"))):
            raise ValueError("名单已开通，请刷新页面后再操作。")
        if act != "directory_revoke" and not any(
                srv.state.app(i)["type"] in core.SHARE_KINDS and sid in srv.state.app(i).get("directory", []) for i in ids):
            raise ValueError("这个应用没有申请这个名单")
        record = {"by": me["email"], "at": core.now()}
        if act == "directory_grant":
            msg = "已批准"
        elif act == "directory_deny":
            reason = str(r.get("reason") or "").strip()[:300]
            if not reason:
                raise ValueError("请填写拒绝原因")
            record["reason"] = reason
            msg = "已拒绝"
        else:
            if sid not in grants and not any(srv.state.app(i).get("directory_error") for i in ids):
                raise ValueError("这个应用没有这个名单的授权")
            record = None
            msg = "已撤回"
        project_access.save_decision(srv, app, "directory", {sid: record})
        return {"ok": True, "message": msg + ("" if srv.dry else "，正在核实应用权限")}

    def share_mount_start(self, sid, lib):
        """开始挂载。本机测试直接记成挂上；服务器上排进后台，管理员稍后刷新看结果。返回给管理页的话。"""
        project_access.catalog_changed(self.server.state.data, "shares")
        if self.server.dry:
            lib.update(enabled=True, mounting=None, mount={"ok": True, "msg": "（本机测试，没有真的挂）", "at": core.now()})
            return None
        token = core.new_rev()
        lib.update(enabled=False, mounting=token, mount={"ok": False, "msg": "正在挂载", "at": core.now()})
        self.server.mount_q.put(("__mount__", sid, token))
        return token

    def share_lib_action(self, act, r, me):
        """管理员登记、启用、停用、删除 Share 素材库。"""
        srv, st = self.server, self.server.state
        libs = st.data.setdefault("share_libs", {})
        sid = str(r.get("share") or "").strip()
        if act == "share_lib_add":
            name = str(r.get("name") or "").strip()
            if not 1 <= len(name) <= 30 or any(ord(c) < 32 or 127 <= ord(c) <= 159 or c in "\u2028\u2029" for c in name):
                return {"ok": False, "message": "请给库起个名字（1～30 字，不能带换行）"}
            lib = {"id": sid, "server": str(r.get("server") or "").strip(), "export": str(r.get("export") or "").strip()}
            core.check_share_lib(lib)
            if sid in libs:
                return {"ok": False, "message": f"库编号 {sid} 已经有了，换一个"}
            approval = {}
            if not share_source_allowed(lib):
                if not self.is_admin_host():
                    return {"ok": False, "message": "请从独立管理网址登记 IT 新开通的地址"}
                if r.get("it_confirmed") is not True:
                    return {"ok": False, "message": "请先确认 IT 已给中枢开放这个路径的只读权限"}
                approval = {"it_confirmed_by": me["email"]}
                if not share_source_allowed(dict(lib, **approval)):
                    return {"ok": False, "message": "这台 NAS 还未开通手填登记，请找负责中枢维护的同事确认"}
            if any(x.get("server") == lib["server"] and x.get("export") == lib["export"] for x in libs.values()):
                return {"ok": False, "message": "这个路径已经登记成别的库了"}
            libs[sid] = {"name": name, "server": lib["server"], "export": lib["export"], "enabled": False,
                         "created_by": me["email"], "created_at": core.now(), **approval}
            bg = self.share_mount_start(sid, libs[sid])
            st.save()
            tip = f"同事在 app.json 里写 \"shares\": [\"{sid}\"] 申请"
            if bg:
                return {"ok": True, "message": f"已登记「{name}」（{sid}），正在挂载，稍后刷新看结果。{tip}"}
            return {"ok": True, "message": f"已登记并挂上「{name}」（{sid}）。{tip}"}
        lib = libs.get(sid)
        if not lib:
            return {"ok": False, "message": "没有这个素材库，刷新页面再试"}
        users = [a["id"] for a in st.data["apps"].values()
                 if sid in (a.get("shares") or []) or sid in (a.get("share_applied") or [])]
        if act == "share_lib_enable":
            if lib.get("enabled"):
                return {"ok": True, "message": "已经是启用的"}
            if lib.get("mounting"):
                return {"ok": False, "message": "正在挂载，稍后刷新看结果"}
            if not share_source_allowed(lib):
                return {"ok": False, "message": "这个地址已不在允许挂载的名单里，请找 IT 确认"}
            if self.share_mount_start(sid, lib):
                st.save()
                return {"ok": True, "message": f"正在挂载「{lib['name']}」，稍后刷新；挂上后已批准的应用会自动接上（会重启一下）"}
            srv.share_sync(users)
            return {"ok": True, "message": f"已启用「{lib['name']}」，已批准的应用正在接上（会重启一下）"}
        if act == "share_lib_disable":
            project_access.catalog_changed(st.data, "shares")
            lib.update(enabled=False, mounting=None, cleanup=not srv.dry, mount_error="",
                       mount={"ok": False, "msg": "等待卸载" if not srv.dry else "已停用", "at": core.now()})
            srv.share_sync(users)
            if not srv.dry:
                srv.mount_q.put("__gc__")
            return {"ok": True, "message": f"已停用「{lib['name']}」：正在从用它的应用里撤回（会重启一下），都撤完后自动卸载"}
        # share_lib_del：不在 LOCK 里卸载（卸载可能要等 NAS），卸载交给后台，卸完再删
        if lib.get("enabled") or lib.get("mounting"):
            return {"ok": False, "message": "先停用，等应用都撤完再删除"}
        if any(sid in (a.get("share_applied") or []) or sid in (a.get("share_uncertain") or [])
               or (a.get("share_busy") and sid in (a.get("shares") or []))
               for a in st.data["apps"].values()):
            return {"ok": False, "message": "还有应用没撤完，等一会儿再删"}
        if not srv.dry and (lib.get("cleanup", True) or ops().share_mounted(sid)):
            lib["cleanup"] = True
            st.save()
            srv.mount_q.put("__gc__")
            return {"ok": False, "message": "正在卸载，稍后刷新再点删除"}
        libs.pop(sid)
        project_access.catalog_changed(st.data, "shares")
        project_access.forget_resource(st.data, "share", sid)
        st.save()
        return {"ok": True, "message": f"已删除素材库「{lib['name']}」，相关的批准记录也清掉了"}

    def share_decide(self, act, a, r, me):
        """管理员批准、拒绝、撤回某个应用对某个库的申请。按“作者邮箱|slug”记，内测和正式两份一起生效。"""
        srv, st = self.server, self.server.state
        project_access.check_revision(st.data, a, "shares", r.get("expected_revision"))
        sid = str(r.get("share") or "").strip()
        lib = (st.data.get("share_libs") or {}).get(sid)
        if act != "share_revoke" and a.get("type") not in core.SHARE_KINDS:
            return {"ok": False, "message": "这种类型的应用用不了素材库"}
        key = core.share_key(a)
        if act == "share_grant":
            if not lib:
                return {"ok": False, "message": "没有这个素材库，先在“Share 素材库”里登记"}
            if not lib.get("enabled"):
                return {"ok": False, "message": "素材库已停用，请启用后再审批。"}
        grants = st.data.get("share_grants", {}).get(key, {})
        if act != "share_revoke":
            if sid in grants and (act == "share_grant" or grants[sid].get("direct")):
                raise ValueError("素材库已开通，请刷新页面后再操作。")
            if not any(sid in (st.app(i).get("shares") or []) for i in srv.share_instances(key)):
                return {"ok": False, "message": "这个应用尚未申请此库，请作者在「我的发布」申请权限"}
        if act == "share_grant":
            record = {"by": me["email"], "at": core.now()}
            msg = f"已批准「{a['name']}」只读使用「{lib['name']}」"
        elif act == "share_deny":
            reason = str(r.get("reason") or "").strip()[:300]
            if not reason:
                return {"ok": False, "message": "写一句为什么不批，他才知道怎么办"}
            record = {"by": me["email"], "at": core.now(), "reason": reason}
            msg = f"已拒绝「{a['name']}」使用 {sid}"
        else:
            retry = any(sid in (st.app(i).get("share_error") or {}) for i in srv.share_instances(key))
            if sid not in grants and not retry:
                return {"ok": False, "message": "这个应用现在没有这个库的批准"}
            record = None
            msg = f"已撤回「{a['name']}」使用 {sid} 的批准"
        project_access.save_decision(srv, a, "shares", {sid: record})
        if not srv.dry and act != "share_grant":
            srv.mount_q.put("__gc__")
        return {"ok": True, "message": msg + ("" if srv.dry else "，正在生效（应用会重启一下）")}

    def tell_owner(self, req, a, me):
        """管理员上架、退回、下架、删除了别人的应用：钉钉告诉作者。"""
        owner, act = a.get("owner_email"), req.get("act")
        if not owner:
            return
        name = a.get("name", "")
        msgs = {"approve": (f"「{name}」已上架", "同事现在能在主页上看到了。", f"/{a.get('slug', '')}/"),
                "reject": (f"「{name}」被退回了", f"管理员说：{req.get('reason', '')}\n\n让你的 AI 照着改好再发布。", "/hub/me"),
                "unlist": (f"「{name}」被下架了", "主页上暂时看不到了，数据还在。有问题找管理员。", "/hub/me"),
                "relist": (f"「{name}」已重新上架", "同事现在能在主页上看到了。", f"/{a.get('slug', '')}/"),
                "delete": (f"「{name}」被删除了", "文件在回收站放 30 天，需要找回请找管理员。", "/hub/me"),
                "share_open": (f"「{name}」已开通素材库权限", "请在“我的发布”查看开通范围。", "/hub/me"),
                "directory_open": (f"「{name}」已开通名单权限", "请在“我的发布”查看开通范围。", "/hub/me"),
                "share_grant": (f"「{name}」的素材库申请批准了", "请在“我的发布”查看生效结果。", "/hub/me"),
                "directory_grant": (f"「{name}」的名单申请批准了", "请在“我的发布”查看生效结果。", "/hub/me"),
                "directory_deny": (f"「{name}」的名单申请没批", str(req.get("reason") or ""), "/hub/me"),
                "directory_revoke": (f"「{name}」的名单授权已撤回", "请在“我的发布”查看结果。", "/hub/me"),
                "share_deny": (f"「{name}」的素材库申请没批", f"{req.get('share', '')}：{req.get('reason', '')}", "/hub/me"),
                "share_revoke": (f"「{name}」的素材库批准已撤回", "请在“我的发布”查看撤回结果。", "/hub/me")}
        if act in msgs:
            title, text, path = msgs[act]
            live = self.server.state.app(a.get('slug', ''))
            if act == 'approve' and live and live.get('updated_at'):
                title = f'「{name}」已更新' + ('并重新上架' if req.get('relist_confirm') is True else '')
            actor = me.get('name') or me['email']
            stamp = time.strftime('%Y-%m-%d %H:%M 北京时间', time.gmtime(core.now() + 8 * 3600))
            return self.server.notify([owner], title, f'{text}\n\n操作人：{actor} · {stamp}', path, wait=True)

    def delete_app(self, a, actor):
        """删除：只能删已下架的、被退回的、没提交的。文件先放回收站，30 天后自动清掉。"""
        st = self.server.state
        if a["status"] in ("listed", "pending"):
            return {"ok": False, "message": "在主页上的要先下架，等你上架的要先退回，才能删除"}
        ids = [a["id"]]
        twin = st.app(core.app_id("lab" if a["stage"] == "live" else "live", a["owner_slug"], a["slug"]))
        if (twin and twin["stage"] != a["stage"] and notice_group(twin) == notice_group(a)
                and twin["status"] not in ("listed", "pending")):
            ids.append(twin["id"])
        removed = False
        old_files = set().union(*(showcase.assets(st.app(i)) for i in ids))
        try:
            for i in ids:
                if not self.server.dry:
                    ops().remove_app(st.data["apps"][i])    # 先停掉、移走成功，再从登记里拿掉（失败就还留在登记里，能看见能重试）
                remaining = any(other["id"] != i and notice_group(other) == notice_group(a)
                                for other in st.data["apps"].values())
                if remaining:
                    self.server.notice_audit.cancel_source(notice_source(st.data["apps"][i]))
                else:
                    self.server.group_notices.forget(notice_group(a))
                    self.server.notice_audit.forget_access(notice_group(a), actor)
                st.data["apps"].pop(i)
                removed = True
        finally:
            key = core.share_key(a)
            remaining_ids = self.server.share_instances(key)
            if removed and remaining_ids:
                project_access.advance(st.data, key)
            if not remaining_ids:       # 这个应用身份一个实例都不剩：素材库的批准和拒绝一起清掉
                st.data.get("project_access_revisions", {}).pop(key, None)
                (st.data.get("share_grants") or {}).pop(key, None)
                (st.data.get("share_denied") or {}).pop(key, None)
                st.data.get("project_requests", {}).pop(key, None)
                for field in ("directory_grants", "directory_denied"):
                    st.data.get(field, {}).pop(key, None)
            st.save()
            if removed:
                self.server.media.clean(st.data, old_files)
            if removed and not self.server.dry:
                self.server.mount_q.put("__gc__")
                ops().write_nginx(st.data["apps"])
                ops().write_homepage(st.data["apps"], DOMAIN)
        return {"ok": True, "message": f"已删除「{a['name']}」。文件在回收站放 30 天，需要找回告诉 AI"}

    def approve(self, lab, relist_confirm=False):
        st = self.server.state
        if lab.get("personal"):
            return {"ok": False, "message": "个人使用的应用不能上架"}
        if lab["stage"] != "lab" or lab.get("status") not in ("pending", "draft"):
            return {"ok": False, "message": "这个应用不在待上架状态"}
        live_id = core.app_id("live", lab["owner_slug"], lab["slug"])
        taken = st.app(live_id)
        if taken and (taken["stage"] != "live" or taken.get("owner_email") != lab["owner_email"]):
            return {"ok": False, "message": f"网址 /{lab['slug']}/ 已经被「{taken['name']}」用了，请让他在 app.json 里换个 slug 再发布"}
        if live_id in RESERVED:
            return {"ok": False, "message": f"网址 /{lab['slug']}/ 是保留的，请让他换个 slug"}
        if taken and taken.get("status") == "unlisted" and not relist_confirm:
            return {"ok": False, "message": "这个工具已下架，请确认更新并重新上架"}
        live = dict(lab, id=live_id, stage="live", status="listed", allow=(taken or {}).get("allow") or lab.get("allow") or [],
                    port=None if lab["type"] == "download" else ((taken or {}).get("port") or st.free_port()),
                    approved_at=core.now(), first_published_at=(taken or {}).get('first_published_at') if taken else core.now(), updated_at=core.now() if taken else None)
        if taken and 'perm' in taken:
            live['perm'] = taken['perm']
        # 是否上导航只能由管理员设置，不能从发布包或内测项目继承。
        live["in_nav"] = live["type"] != "download" and (taken or {}).get("in_nav") is True
        for field in ['name', 'group']:
            if (taken or {}).get('display_' + field):
                live[field] = taken['display_' + field]
                live['display_' + field] = live[field]
        # 内测创建后，作者可能又在正式版更新了截图。没有主动编辑过内测图集时沿用最新正式资料。
        if taken and live["type"] == "download" and not lab.get("screens_edited") and lab.get("screens_inherited"):
            live.update(screens=taken.get("screens", []), screens_cleared=taken.get("screens_cleared", False))
        # 正式版本替换时，两版历史合并的申请仍要保留。批准和撤销只取自授权记录。
        for field in project_access.KINDS:
            live["declared_" + field] = project_access.promoted_declarations(lab, taken, field)
        live["media_revision"] = core.new_rev()
        live["share_rev"] = core.new_rev()
        eff = core.effective_shares(st.data, live)
        st.data["apps"][live_id] = live
        try:
            if not self.server.dry:
                o = ops()
                o.deploy(live, o.APPS_ROOT / lab["id"] / "release", env_text=drop_hub_vars(read_secret(lab["id"])),
                         shares=eff, directory=self.server.catalog.plan(st.data, live))
                if taken and taken.get("type") != "download" and live["type"] == "download":
                    o.stop(taken, remove_files=True)
                o.write_nginx(st.data["apps"])
                o.write_homepage(st.data["apps"], DOMAIN)
        except Exception:
            if taken:
                st.data["apps"][live_id] = taken
                self.server.share_sync([live_id])
            else:
                st.data["apps"].pop(live_id, None)
            raise
        live.update(share_applied=eff, share_busy=False, share_error={}, share_msg="", share_idle=False)
        live.update(directory_applied=core.effective_directory(st.data, live), directory_error="")
        live.pop("share_uncertain", None)
        lab["status"] = "approved"
        project_access.advance(st.data, core.share_key(lab))
        st.save()
        self.server.media.clean(st.data, showcase.assets(taken or {}))
        return {"ok": True, "message": f"「{live['name']}」已{'更新并重新上架' if taken and taken.get('status') == 'unlisted' else '更新' if taken else '上架'}，正式网址和数据保留"}

    # ---- 发布（同事的 AI 调用）
    def publisher(self):
        auth = self.headers.get("Authorization", "")
        key = auth[7:].strip() if auth.startswith("Bearer ") else ""
        email, p = self.server.state.who_has_key(key)
        if not p:
            self.json({"ok": False, "message": "发布钥匙不对。请检查 .env 里的 MKT_PUBLISH_KEY，或找管理员要新的。"}, 401)
            return None, None
        if not p.get("can_publish"):
            self.json({"ok": False, "message": "管理员暂时关掉了你的发布权限，请找管理员。"}, 403)
            return None, None
        return email, p

    def publisher_status(self):
        email, p = self.publisher()
        if not p:
            return
        st = self.server.state
        guide_url = self.server.main_origin + "/hub/agents.md"
        mine = []
        with LOCK:
            can_self_publish = bool(p.get("super") or st.is_admin(email))
            origin = self.server.admin_origin if st.data["admin_split"] else self.server.main_origin
            with self.server.notice_audit.transaction(False) as db:
                for app in st.data["apps"].values():
                    if app.get("owner_email") != email:
                        continue
                    row = db.execute("SELECT state FROM access WHERE source=?", (notice_group(app),)).fetchone()
                    notice = row[0] if row else "off"
                    live = st.app(app["slug"])
                    own_live = live if live and live["stage"] == "live" and live.get("owner_email") == email else None
                    step = publisher_next_step(app, can_self_publish, own_live)
                    shares = core.share_status(st.data, app)
                    directory = core.directory_status(st.data, app)
                    diagnosis = publisher_diagnosis(app, notice, step, shares, directory)
                    mine.append({"name": app["name"], "slug": app["slug"], "stage": app["stage"],
                                 "personal": bool(app.get("personal")), "next_step": step,
                                 "type": app["type"], "status": app["status"], "reason": app.get("reason"),
                                 "url": self.server.main_origin + core.url_path(app), "shares": shares,
                                 "directory": directory, "notice_state": notice, "diagnosis": diagnosis})
        return self.json({"ok": True, "apps": mine, "supports_personal": True, "can_self_publish": can_self_publish,
                          "manage_url": origin + "/hub/me", "guide_url": guide_url})

    def publish(self, personal_endpoint=False):
        email, p = self.publisher()
        if not p:
            return
        st = self.server.state
        is_admin = st.is_admin(email)
        stage_header = self.headers.get("X-Publish-Stage", "").lower()
        n = int(self.headers.get("Content-Length") or 0)
        if n > core.MAX_UPLOAD:
            raise core.Refuse("发布包超过 1GB，太大了。")
        with LOCK, tempfile.TemporaryDirectory(prefix="mkt-publish-", dir=upload_tmp()) as tmp:
            upload = Path(tmp) / "upload.zip"
            with open(upload, "wb") as f:     # 边收边写硬盘，不占内存
                left = n
                while left > 0:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        raise core.Refuse("上传中断了，请重新发布。")
                    f.write(chunk)
                    left -= len(chunk)
            staged = Path(tmp) / "app"
            m, nfiles = core.safe_extract(upload, staged)
            upload.unlink()
            lab = st.app(core.app_id("lab", p["slug"], m["slug"]))
            same_lab = lab and lab["stage"] == "lab" and lab.get("owner_email") == email and lab["slug"] == m["slug"]
            personal = personal_endpoint or stage_header == "personal" or m["personal"] or bool(same_lab and lab.get("personal"))
            want_lab = personal or stage_header == "lab" or m["lab"]
            env_text = None
            envf = staged / ".env"
            if envf.exists():
                env_text = clean_env(envf.read_text(encoding="utf-8-sig", errors="ignore"))
                envf.unlink()
            for junk in staged.glob(".env*"):
                junk.unlink()
            hits = core.scan_secrets(staged)
            if hits:
                lines = "\n".join(f"  {f} 第 {n} 行：像是{label}" for f, n, label in hits[:10])
                raise core.Refuse("代码里有密码或密钥，没有发布。请把它们移到 .env 文件（发布时会单独保管），代码里用环境变量读取：\n" + lines)
            core.check_runnable(staged, m["type"])
            if m["type"] == "download" and env_text and env_text.strip():
                env_text = None   # 下载类型不运行程序，用不到密钥
            stage = "live" if is_admin and not want_lab else "lab"
            aid = core.app_id(stage, p["slug"], m["slug"])
            if stage == "live" and aid in RESERVED:
                raise core.Refuse(f"网址 /{m['slug']}/ 是保留的，请在 app.json 里换个 slug。")
            old = st.app(aid)
            if old and (old["stage"] != stage or old.get("owner_email") != email or old["slug"] != m["slug"]):
                raise core.Refuse(f"网址 /{m['slug']}/ 已经被别人的应用用了，请在 app.json 里换个 slug。")
            if m["type"] == "relay":
                env_text = relay_env(aid, m["relay_to"], env_text)
            m["personal"] = personal
            app = dict(old or {}, **m, id=aid, stage=stage, owner_email=email, owner_name=p.get("name") or email,
                       owner_slug=p["slug"], published_at=core.now(), first_published_at=(old or {}).get('first_published_at') if old else core.now(), updated_at=core.now() if old else None,
                       published_from=(self.headers.get("X-Real-IP") or self.client_address[0]),
                       port=None if m["type"] == "download" else ((old or {}).get("port") or st.free_port()),
                       status="listed" if stage == "live" else "draft", reason=None)
            for field in ['name', 'group']:
                if (old or {}).get('display_' + field):
                    app[field] = old['display_' + field]
            peers = showcase.related(st.data["apps"], app)
            # 由现有提取程序读取软件自身的标志，不运行安装包。
            if app["type"] == "download" and not app.get("icon_asset") and not self.server.dry:
                ops().extract_exe_icon(staged)
            old_files = set().union(*(showcase.assets(x) for x in peers))
            try:
                self.server.media.publish(app, peers, staged)
            except Exception:
                self.server.media.clean(st.data, showcase.assets(app))
                raise
            siblings = [dict(b) for b in peers if b["id"] != aid]
            for b in siblings:
                for field in showcase.COMMON:
                    if field in ("name", "group") and not app.get("display_" + field):
                        continue  # 发布内测包不能连带改掉未上架的正式资料
                    if field in app:
                        b[field] = app[field]
            update_home = stage == "live" or any(
                b["stage"] == "live" and any(b.get(k) != st.app(b["id"]).get(k) for k in showcase.COMMON)
                for b in siblings)
            changed = project_access.merge(st.data, [app, *siblings], app)
            app.pop("request_fields", None)
            app["share_rev"] = core.new_rev()    # 之前排队的素材库生效作废，以这次发布为准
            eff = core.effective_shares(st.data, app)
            # 先持久化私有门禁，再动文件。即使换包后重载失败或进程中断，也不能让同事读到个人版本。
            fallback = old
            if personal and not (old or {}).get("personal"):
                fallback = (dict(old, personal=True) if old else
                            dict(app, status="rejected", reason="个人版本尚未完成部署，请重新发布。",
                                 shares=[], directory=[], share_idle=True))
                if fallback["status"] == "pending":
                    fallback["status"] = "draft"
                st.save(apps={**st.data["apps"], aid: fallback})
            st.data["apps"][aid] = app
            try:
                if not self.server.dry:
                    o = ops()
                    o.deploy(app, staged, env_text, shares=eff, directory=self.server.catalog.plan(st.data, app))
                    if old and old.get("type") != "download" and app["type"] == "download":
                        o.stop(old, remove_files=True)     # 换成“下载”类型：原来的程序停掉，不留着继续跑
                    o.write_nginx(st.data["apps"])
                    if update_home:
                        o.write_homepage({**st.data["apps"], **{b["id"]: b for b in siblings}}, DOMAIN)
            except Exception:
                # 没装成功：登记恢复原样（旧版本还在跑就保留旧版本的记录）
                if fallback:
                    st.data["apps"][aid] = fallback
                    if old:
                        self.server.share_sync([aid])          # 按现在的批准再核一遍旧版本的素材库
                else:
                    st.data["apps"].pop(aid, None)
                self.server.media.clean(st.data, showcase.assets(app))
                raise
            app.update(share_applied=eff, share_busy=False, share_error={}, share_msg="", share_idle=False)
            app.update(directory_applied=core.effective_directory(st.data, app), directory_error="")
            app.pop("share_uncertain", None)
            project_access.advance(st.data, core.share_key(app))
            for b in siblings:
                st.app(b["id"]).update(b)
            new_req = self.share_new_requests(app, old)
            directory = core.directory_status(st.data, app)
            new_lists = [x["id"] for x in directory if x["state"] == "pending"
                         and x["id"] not in (old or {}).get("directory", [])]
            others = [i for i in changed if i != aid]
            if others:
                self.server.share_sync(others)
            else:
                st.save()
            self.server.media.clean(st.data, old_files)
        url = self.server.main_origin + core.url_path(app)
        if stage == "live":
            msg = f"发布成功，已经在主页上了：{url}"
        else:
            origin = self.server.admin_origin if self.server.state.data["admin_split"] else self.server.main_origin
            live = st.app(app["slug"])
            own_live = live if live and live["stage"] == "live" and live.get("owner_email") == email else None
            step = publisher_next_step(app, bool(p.get("super") or is_admin), own_live)
            mode = "个人使用" if personal else "内测"
            msg = f"发布成功（{mode}）：{url}\n{step} {origin}/hub/me"
            msg += f"\n当前中枢接入说明：{self.server.main_origin}/hub/agents.md"
        sh = core.share_status(st.data, app)
        if directory:
            msg += "\n通讯录名单：" + "；".join(f"{x['id']} {x['text']}" for x in directory)
        if sh:
            msg += "\nShare 素材库：" + "；".join(f"{x['id']} {x['text']}" for x in sh)
        if new_req:
            self.server.notify(st.data["admins"], f"「{app['name']}」申请使用素材库", "申请：" + "、".join(new_req)
                               + "\n\n到管理页“Share 素材库”里批准或拒绝。", "/admin/#share-reqs-section")
        if new_lists:
            self.server.notify(st.data["admins"], f"「{app['name']}」申请通讯录名单",
                               "请到管理页审批：" + "、".join(new_lists), "/admin/#dir-reqs-section")
        mode = "个人使用" if personal else ("内测" if stage == "lab" else "正式")
        self.log("发布", f"{app['name']}（{mode}）", user=email,
                 detail={"文件数": nfiles, "类型": app.get("type"), **({"申请素材库": new_req} if new_req else {}),
                         **({"申请名单": new_lists} if new_lists else {})})
        return self.json({"ok": True, "message": msg, "url": url, "personal": personal,
                          "files": nfiles, "shares": sh, "directory": directory})

    def share_new_requests(self, app, old):
        """这次发布新申请、还没批准也没拒绝的库（只对存在的库通知管理员）。"""
        st = self.server.state.data
        g, d, libs = core.share_grants(st, app), core.share_denied(st, app), st.get("share_libs") or {}
        before = set((old or {}).get("shares") or [])
        return [s for s in app.get("shares") or [] if s in libs and s not in g and s not in d and s not in before]


def parse_perm(r):
    """管理页发来的权限 → ({"default", "users", "depts"}, 出错原因)。"""
    default = r.get("default") if r.get("default") in ("edit", "view", "none") else "edit"
    users = {}
    for e, lv in (r.get("users") or {}).items():
        e = str(e).strip().lower()
        if not core.EMAIL.match(e):
            return None, f"{e} 不是正确的邮箱"
        if lv in ("edit", "view", "none"):     # 和默认一样也留着：个人设置要能盖过部门设置
            users[e] = lv
    depts = {str(int(k)): lv for k, lv in (r.get("depts") or {}).items() if str(k).isdigit() and lv in ("edit", "view", "none")}
    return {"default": default, "users": users, "depts": depts}, ""


def safe_next(nxt, default="/"):
    """登录后回到哪里：只能是本站的路径。"""
    if not nxt or not nxt.startswith("/") or nxt.startswith("//") or "\\" in nxt or re.search(r"[\x00-\x1f\x7f]", nxt):
        return default
    return urllib.parse.quote(nxt, safe="/%?:@&=+$,;#-._~!'()*[]")


def upload_tmp():
    """上传的大文件先放资料盘（/data），不挤系统盘；本机测试用系统临时目录。"""
    d = Path("/data/apps/.uploads")
    try:
        d.mkdir(mode=0o700, exist_ok=True)
        return str(d)
    except OSError:
        return None


def template_dir():
    """服务器上模板在程序旁边；在源码仓库里在上一层。"""
    return HERE / "template" if (HERE / "template").is_dir() else HERE.parent / "template"


def template_zip():
    """把 template/ 打成 zip 给同事下载（模板里没有任何密钥）。"""
    import io
    import zipfile
    buf = io.BytesIO()
    root = template_dir()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(root.rglob("*")):
            if f.is_file():
                z.write(f, "mkt-app/" + f.relative_to(root).as_posix())
    return buf.getvalue()


ADMIN_ACTS = {"set_login": "改登录名单", "kick": "踢出", "unblock": "恢复登录","approve": "上架", "reject": "退回", "unlist": "下架", "relist": "重新上架", "delete": "删除",
              "set_allow": "改谁能用", "add_admin": "加管理员", "remove_admin": "取消管理员", "add_person": "加开发者",
              "set_metadata": "编辑项目信息", "set_perm": "改权限", "new_key": "换发布钥匙", "relay_confirm": "确认中转", "set_super": "设置超级开发者",
              "guard_off": "撤掉应用门禁", "guard_on": "恢复应用门禁",
              "share_lib_add": "登记素材库", "share_lib_enable": "启用素材库", "share_lib_disable": "停用素材库",
              "share_lib_del": "删除素材库", "share_grant": "批准用素材库", "share_deny": "拒绝用素材库", "share_revoke": "撤回素材库批准"}
ADMIN_ACTS.update(share_open="开通素材库权限", directory_open="开通名单权限", admin_split="切换独立管理网址", dirlist_add="新增通讯录名单", dirlist_edit="修改通讯录名单", dirlist_del="删除通讯录名单",
                  directory_grant="批准使用名单", directory_deny="拒绝使用名单", directory_revoke="撤回名单授权")


def share_exports():
    """兼容服务器上已有的 IT 核准只读导出名单。"""
    p = Path(os.environ.get("MKT_SHARE_EXPORTS", "/etc/mkt-hub/share-exports.json"))
    try:
        items = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for x in items if isinstance(items, list) else []:
        if not isinstance(x, dict):
            continue
        try:
            core.check_share_lib({"id": "it", "server": x.get("server"), "export": x.get("export")})
        except core.Refuse:
            continue
        out.append({"server": x["server"], "export": x["export"], "note": str(x.get("note") or "")[:60]})
    return out


def share_source_allowed(lib):
    """旧名单仍按地址和路径匹配。独立管理页确认的库限用站点配置里的 NAS。"""
    if lib.get("it_confirmed_by"):
        try:
            hosts = json.loads(sites_json().read_text(encoding="utf-8")).get("share_nas_hosts")
        except (OSError, ValueError, AttributeError):
            hosts = None
        if isinstance(hosts, list) and lib["server"] in hosts:
            return True
    return any(x["server"] == lib["server"] and x["export"] == lib["export"] for x in share_exports())


def gateway_path(uri):
    # nginx 提供原始请求地址。先去查询参数，再按其匹配 location 的方式解码、合并斜线和相对段。
    raw = urllib.parse.unquote(uri.partition("?")[0])
    return posixpath.normpath("/" + raw.lstrip("/"))


def publisher_next_step(app, can_self_publish, live):
    if app.get("personal"):
        if app["status"] == "rejected":
            return "个人使用，请按退回原因处理并重新发布。"
        return "个人使用，不展示在公司首页。作者可从「我的发布」打开。"
    if app["stage"] != "lab" or app["status"] not in ("draft", "pending"):
        return ""
    if can_self_publish:
        action = "上架到主页"
        if live:
            action = "更新并重新上架" if live["status"] == "unlisted" else "更新"
        return f"作者可在「我的发布」点「{action}」。"
    if app["status"] == "pending":
        return "已提交，等待管理员上架。"
    action = "提交更新" if live else "提交上架"
    return f"作者确认后在「我的发布」点「{action}」，中枢才会发上架审批提醒。"


def publisher_diagnosis(app, notice, step, shares, directory):
    kinds = {"static": "静态网页", "python": "Python 后台", "node": "Node 后台",
             "relay": "电脑中转", "download": "软件下载"}
    lines = [f"类型：{kinds.get(app['type'], app['type'])}。{step}"]
    icon = "默认图标，待补" if app.get("icon_auto") else ("已有" if app.get("icon_asset") else "缺少")
    lines.append(f"项目图标：{icon}。")
    if app["type"] == "download":
        gallery = "已手动清空，勿补图" if app.get("screens_cleared") else f"{len(app.get('screens', []))} 张"
        lines.append(f"软件截图：{gallery}。")
    states = {"off": "未开通", "on": "已开通", "paused": "已暂停"}
    lines.append(f"钉钉工作通知：{states[notice]}（内测与正式共用）。")
    if app["type"] not in ("python", "node"):
        lines.append("要发通知，作者需由部署在中枢的 Python 或 Node 后台调用工作通知接口。")
    if notice != "on":
        action = "恢复" if notice == "paused" else "开通"
        lines.append(f"需要发通知时，请超级管理员或站负责人在「钉钉通知 → 应用权限」{action}该应用的开关。")
    for label, resources in (("Share 素材库", shares), ("通讯录", directory)):
        if resources:
            items = "；".join(f"{item['id']}：{item['text']}" for item in resources)
            lines.append(f"{label}：{items}")
    if not shares and not directory:
        lines.append("Share 和通讯录：无申请记录。")
    return "\n".join(lines)


def notice_source(app):
    return "app:" + app["owner_slug"] + ":" + app["id"]


# 固定服务的系统账号及其通知允许指向的网址前缀。
NOTIFY_USERS = {"workbench": "/insight/"}
# 主页上的固定入口：也进权限表（不能用的人主页上看不到卡片、网址打不开）
FIXED = {"insight": ("竞品洞察工作台", "/insight/"), "reports": ("竞品素材报告", "/reports/"), "software": ("软件下载", "/software/")}
# 固定入口的网址和权限编号都不能作为正式项目的 slug。可编辑的入口只是其中一部分。
FIXED_IDS = {"fixed-" + key: key for key in FIXED}
RESERVED = ({"admin", "hub", "lab", "log", "login", "previews", "static", "api", "download", "downloads"}
            | {path.strip("/") for _, path in FIXED.values()} | set(FIXED_IDS))


def clean_env(text):
    """只留 KEY=VALUE 这样的行，防止写坏 systemd 的环境文件。"""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]{0,63})\s*=\s*(.*)$", line)
        if m and m.group(1) not in ("PORT", "APP_TYPE", "HOME", "APP_BASE_PATH", "MKT_PUBLISH_KEY", "MKT_RELAY_TO", "MKT_RELAY_KEY",
                                    "HUB_TEST_USER") and not m.group(1).startswith("HUB_SHARE_"):
            out.append(f"{m.group(1)}={m.group(2)}")
    return "\n".join(out) + "\n"


def drop_hub_vars(text):
    """上架时沿用内测的密钥文件：去掉中枢自己设的变量（素材库路径、测试用户），其余原样保留（中转钥匙等）。"""
    return core.drop_hub_vars(text)


def read_secret(aid):
    p = Path("/etc/mkt-hub/secrets") / f"{aid}.env"
    return p.read_text(encoding="utf-8") if p.exists() else None


_SIMPLAY = {"t": 0, "data": None}


def simplay_data():
    """读 SimPlay 公开的下载页和版本列表（只读，缓存 1 分钟）。"""
    import ssl
    import urllib.request
    if time.time() - _SIMPLAY["t"] < 60:
        return _SIMPLAY["data"]
    base = os.environ.get("SIMPLAY_DOWNLOADS", "https://192.168.0.76:8446/downloads")
    ctx = ssl._create_unverified_context()   # SimPlay 用内网自建证书
    try:
        with urllib.request.urlopen(base, timeout=5, context=ctx) as r:
            page = r.read(2_000_000).decode("utf-8", "ignore")
        with urllib.request.urlopen(base + "/releases.json", timeout=5, context=ctx) as r:
            rel = json.loads(r.read(2_000_000))
        data = (page, rel)
    except (OSError, ValueError):
        data = None
    _SIMPLAY.update(t=time.time(), data=data)
    return data


def env_value(text, key):
    for line in (text or "").splitlines():
        k, _, v = line.partition("=")
        if k.strip() == key:
            return v.strip()
    return ""


def relay_env(aid, relay_to, env_text):
    """中转应用的密钥文件：开发者 .env 里的内容 + 中转目标 + 签名钥匙（第一次生成，以后不变）。"""
    old = read_secret(aid) or ""
    key = env_value(old, "MKT_RELAY_KEY") or secrets.token_urlsafe(32)
    lines = [l for l in (env_text or "").splitlines() if l.strip() and not l.startswith(("MKT_RELAY_TO=", "MKT_RELAY_KEY="))]
    return "\n".join(lines + [f"MKT_RELAY_TO={relay_to}", f"MKT_RELAY_KEY={key}"]) + "\n"


def relay_info(app):
    """这个应用是不是“中转”：网页经服务器转到某台同事电脑上的程序。
    返回 {"host", "who": publisher/other, "state": declared/confirmed/unconfirmed} 或 None。"""
    declared = app.get("relay") or (app.get("type") == "relay")
    host = declared if isinstance(declared, str) else (core.urlhost(app["relay_to"]) if app.get("relay_to") else None)
    host = host or pc_dependency(app)
    if not host and not declared:
        return None
    if declared:
        state = "declared"
    elif app.get("relay_confirm") is True:
        state = "confirmed"
    elif app.get("relay_confirm") is False:
        return None
    else:
        state = "unconfirmed"
    who = "publisher" if host and host == app.get("published_from") else "other"
    return {"host": host, "who": who, "state": state}


def shown_relay(r):
    """主页和说明页只显示声明过或管理员确认过的。"""
    return r if r and r["state"] in ("declared", "confirmed") else None


def pc_dependency(app):
    """看应用的密钥文件和代码里有没有连同事电脑的地址。"""
    texts = []
    sec = Path("/etc/mkt-hub/secrets") / f"{app['id']}.env"
    try:
        texts.append(sec.read_text(encoding="utf-8"))
    except OSError:
        pass
    rel = Path(os.environ.get("MKT_APPS_ROOT", "/data/apps")) / app["id"] / "release"
    for f in list(rel.glob("*.py"))[:20] + list(rel.glob("*.js"))[:20] + list(rel.glob("*.json"))[:5]:
        try:
            if f.stat().st_size < 1_000_000:
                texts.append(f.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            pass
    return core.pc_host(texts)


def perm_of(app):
    """统一成 {"default": edit/view/none, "users": {邮箱: 级别}}（旧的 allow 名单也换算过来）。"""
    if app.get("perm"):
        return {"default": app["perm"].get("default", "edit"), "users": dict(app["perm"].get("users") or {}),
                "depts": dict(app["perm"].get("depts") or {})}
    allow = [x.lower() for x in app.get("allow") or []]
    return ({"default": "none", "users": {e: "edit" for e in allow}, "depts": {}} if allow
            else {"default": "edit", "users": {}, "depts": {}})


def sites_json():
    p = Path("/usr/local/lib/mkt-hub/sites.json")
    return p if p.exists() else HERE.parent / "portal" / "sites.json"


def fixed_sites():
    """主页上原有的入口（竞品洞察等，来自 sites.json），管理页只展示，不在这里改。"""
    p = sites_json()
    try:
        return [{"name": s["name"], "path": s.get("path"), "hidden": s.get("hidden", False), "software": bool(s.get("software"))}
                for s in json.loads(p.read_text(encoding="utf-8"))["sites"]]
    except (OSError, ValueError, KeyError):
        return []


def configure_employment(server, enabled):
    folder = server.state_dir / dingtalk.employment_source.FOLDER
    try:
        dingtalk.employment_source.withdraw(folder)
    except OSError:
        print("钉钉在职证明撤回失败，请检查中枢状态目录", file=sys.stderr)
    if server.ding:
        server.ding.employment_folder = folder if enabled else None


def serve_with_group_stream(server, dry):
    if not dry and server.ding and server.ding_mode == "on":
        server.group_stream = group_stream.GroupBindingStream(server.ding, server.group_notices)
    try:
        if server.group_stream:
            server.group_stream.start()
        server.serve_forever()
    finally:
        if server.group_stream:
            server.group_stream.stop()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("MKT_HUB_PORT", "8100")))
    ap.add_argument("--state", default=str(STATE_DIR))
    ap.add_argument("--dry", action="store_true", help="本机测试：不动 systemd 和 nginx")
    ap.add_argument("--add-admin")
    ap.add_argument("--add-person", nargs=3, metavar=("邮箱", "名字", "简称"))
    a = ap.parse_args()
    if a.add_admin or a.add_person:
        st = core.State(Path(a.state) / "state.json")
        if a.add_admin:
            em = a.add_admin.lower()
            if em not in st.data["admins"]:
                st.data["admins"].append(em)
        if a.add_person:
            st.add_person(*a.add_person)
        st.save()
        print("已保存")
        return
    main_origin = os.environ.get("HUB_MAIN_ORIGIN", MAIN_ORIGIN).rstrip("/")
    ba = bole.BoleAuth(os.environ.get("BOLE_PROJECT", "0" * 32), main_origin + "/login/sso")
    srv = Server(("127.0.0.1", a.port), a.state, ba, dry=a.dry)
    srv.ding = dingtalk.DingTalk.from_file(os.environ.get("DINGTALK_ENV", "/etc/mkt-hub/dingtalk.env"),
                                           srv.main_origin + "/hub/dingtalk/callback")
    configure_employment(srv, os.environ.get("HUB_EMPLOYMENT_SYNC") == "1")
    srv.ding_mode = os.environ.get("DINGTALK_LOGIN", "test") if srv.ding else "off"
    print(f"钉钉登录：{srv.ding_mode}", flush=True)
    threading.Thread(target=srv.watch_directory, daemon=True).start()
    if not a.dry:
        srv.watch()
        activity.run_ingest(srv.activity, srv.describe_path)
    if not a.dry:
        try:
            ops().clean_trash()
        except Exception:
            traceback.print_exc()
    print(f"中枢在 127.0.0.1:{a.port}", flush=True)
    serve_with_group_stream(srv, a.dry)


if __name__ == "__main__":
    main()
