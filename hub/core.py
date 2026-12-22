"""中枢的核心逻辑：应用登记、发布包检查、生成 systemd 和 nginx 配置、生成主页。

这里只做“算”和“读写自己的状态文件”，不直接调用 systemctl / nginx；那些在 ops.py 里，方便在本机测试。
所有给人看的提示都用大白话。
"""
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import zipfile
from html import escape
from pathlib import Path

# 永久管理员：用户 2026-11-10 要求，这个账号永远不能被删掉，也永远是管理员
OWNER_ADMIN = "yuhanzheng@bolegames.com"
PORTS = range(9100, 9300)
MAX_UPLOAD = 1024 * 1024 * 1024         # 发布包上限 1GB（只有“下载”类型能用到这么大）
MAX_WEB = 200 * 1024 * 1024             # 网页类应用的发布包上限 200MB
MAX_FILES = 20000
TYPES = ("static", "python", "node", "download", "relay")
META_FILES = {"app.json", "AGENTS.md", "CLAUDE.md", ".gitignore", "开始看这里.txt", "index.html", "发布规矩.md", "publish.py"}
ICON_NAMES = {f"{name}.{ext}" for name in ("icon", "logo") for ext in ("png", "webp", "jpg", "jpeg", "svg")}
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}[a-z0-9]$")
EMAIL = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})+$")

# 代码里不该出现的东西（密钥要放 .env）
SECRET_PATTERNS = [
    ("私钥", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("OpenAI/Anthropic 密钥", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}")),
    ("GitHub 令牌", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}")),
    ("云服务密钥", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("谷歌密钥", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("写死的密码", re.compile(r"(?i)\b(?:password|passwd|api[_-]?key|secret|token)\s*[=:]\s*[\"'][^\"'\s]{8,}[\"']")),
]
TEXT_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".json", ".html", ".htm", ".css", ".md", ".txt",
            ".yml", ".yaml", ".toml", ".ini", ".cfg", ".sh", ".vue", ".svelte"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".idea", ".vscode", "对话记录", ".claude"}


class Refuse(Exception):
    """发布被拒，message 直接给 AI 看，要写清楚原因和怎么改。"""


def now():
    return int(time.time())


# ------------------------------------------------------------------ 状态文件
# 修改业务数据和保存整份状态共用一把锁。调用方已持锁时，save 仍可安全进入。
STATE_LOCK = threading.RLock()


class RoleDenied(PermissionError):
    """拒绝越权的账号管理请求，消息可直接显示给操作者。"""


class State:
    """/var/lib/mkt-hub/state.json：同事、发布钥匙（只存哈希）、应用。"""

    def __init__(self, path):
        self.path = Path(path)
        self.data = {"admins": [], "super_admins": [], "people": {}, "apps": {}, "admin_split": False}
        if self.path.exists():
            self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
        # 只有明确授权且仍为管理员的账号有效。旧数据或失效名单不随今后新增管理员生效。
        grants = self.data["super_admins"]
        self.data["super_admins"] = [e for e in self.admins() if e != OWNER_ADMIN
                                     and isinstance(grants, list) and e in grants]
        if "dirlists" not in self.data:
            self.data["dirlists"] = {
                "bj-overseas": {"name": "北京海外市场", "depts": [43508191]},
                "cd-overseas": {"name": "成都海外市场", "depts": [1053186360]},
            }

    def save(self, **updates):
        # 临时文件替换只保证单次写入完整，生成快照到更新内存也必须按同一顺序执行。
        with STATE_LOCK:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".state-")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self.data | updates, f, ensure_ascii=False, indent=1)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.path)
                self.data.update(updates)
            finally:
                Path(tmp).unlink(missing_ok=True)

    # ---- 人
    def admins(self):
        out = [OWNER_ADMIN] + [a.lower() for a in self.data["admins"] if a.lower() != OWNER_ADMIN]
        return list(dict.fromkeys(out))

    def is_admin(self, email):
        return (email or "").lower() in self.admins()

    def is_super_admin(self, email):
        """独立的管理授权，不改变应用收到的 admin 身份或开发者的自行上架资格。"""
        email = (email or "").lower()
        return email != OWNER_ADMIN and email in self.data["super_admins"] and self.is_admin(email)

    def can_audit(self, email):
        """全员操作记录、导出和通知管理共用此授权。"""
        return (email or "").lower() == OWNER_ADMIN or self.is_super_admin(email)

    def set_super_admin(self, actor, email, on, *, expire_sessions):
        if actor != OWNER_ADMIN:
            raise RoleDenied("只有站负责人能变更超级管理员")
        if not isinstance(email, str) or type(on) is not bool:
            raise ValueError("请指定管理员和授权状态")
        email = email.strip().lower()
        if email == OWNER_ADMIN:
            raise ValueError("不能更改站负责人身份")
        if not self.is_admin(email):
            raise ValueError("请先添加为普通管理员")
        if self.is_super_admin(email) == on:
            raise ValueError("身份已变更，请刷新后再试")
        grants = [e for e in self.data["super_admins"] if e != email]
        if on:
            grants.append(email)
        # 先让旧登录失效再原子写入名单，避免旧会话在提权或重新授权时拿到新权限。
        expire_sessions(email)
        self.save(super_admins=grants)

    def add_admin(self, email):
        email = (email or "").strip().lower()
        if not EMAIL.match(email):
            raise ValueError("邮箱格式不对")
        if email in self.admins():
            raise ValueError("这个人已经是管理员了")
        self.data["admins"].append(email)

    def remove_admin(self, email):
        email = (email or "").strip().lower()
        if email == OWNER_ADMIN:
            raise ValueError("这个管理员账号是永久的，不能删除")
        if self.is_super_admin(email):
            raise RoleDenied("请先由站负责人撤销超级管理员权限")
        if email not in self.admins():
            raise ValueError("这个人不是管理员")
        self.data["admins"] = [a for a in self.data["admins"] if a.lower() != email]

    def role(self, email):
        """visitor（能登录）/ developer（开发者：可以发布）/ admin（管理员）"""
        if self.is_admin(email):
            return "admin"
        p = self.person(email)
        return "developer" if p and p.get("can_publish") else "visitor"

    def person(self, email):
        return self.data["people"].get((email or "").lower())

    def add_person(self, email, name, slug):
        email = email.lower()
        if not EMAIL.match(email):
            raise ValueError("邮箱格式不对")
        if not SLUG.match(slug):
            raise ValueError("简称只能用小写字母、数字和横线，2～32 个字符，比如 xiaowang")
        if any(p["slug"] == slug and e != email for e, p in self.data["people"].items()):
            raise ValueError("这个简称已经有人用了")
        p = self.data["people"].setdefault(email, {"slug": slug, "name": name, "can_publish": False, "key_hash": ""})
        p.update(slug=slug, name=name or p.get("name", ""))
        return p

    def suggest_slug(self, email):
        """用邮箱 @ 前面那段当简称（网址里用），重名就加数字。"""
        base = re.sub(r"[^a-z0-9]+", "-", (email or "").split("@")[0].lower()).strip("-")[:28] or "user"
        if len(base) < 2:
            base += "0"
        taken = {p["slug"] for e, p in self.data["people"].items() if e != (email or "").lower()}
        slug, n = base, 2
        while slug in taken:
            slug, n = f"{base}{n}", n + 1
        return slug

    def set_publish(self, email, on):
        """打开发布权限；第一次打开时生成钥匙，返回明文（只这一次能看到）。"""
        p = self.person(email)
        if not p:
            raise ValueError("没有这个同事")
        p["can_publish"] = bool(on)
        key = None
        if on and not p.get("key_hash"):
            key = "mkt_" + secrets.token_urlsafe(30)
            p["key_hash"] = hash_key(key)
        return key

    def new_key(self, email):
        p = self.person(email)
        if not p:
            raise ValueError("没有这个同事")
        key = "mkt_" + secrets.token_urlsafe(30)
        p["key_hash"] = hash_key(key)
        return key

    def who_has_key(self, key):
        if not key or not key.startswith("mkt_"):
            return None, None
        h = hash_key(key)
        for email, p in self.data["people"].items():
            if p.get("key_hash") and secrets.compare_digest(p["key_hash"], h):
                return email, p
        return None, None

    # ---- 应用
    def app(self, app_id):
        return self.data["apps"].get(app_id)

    def free_port(self):
        used = {a["port"] for a in self.data["apps"].values() if a.get("port")}
        for p in PORTS:
            if p not in used:
                return p
        raise Refuse("服务器上的应用太多了，没有空位。请告诉管理员。")


def hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()


# ------------------------------------------------------------------ 发布包
def read_manifest(raw):
    """app.json：name（名字）、desc（一句话简介）、type（static/python/node）、slug（网址里的名字）、group（分组，可选）。"""
    try:
        m = json.loads(raw)
    except ValueError:
        raise Refuse("app.json 不是正确的 JSON 格式，请检查逗号和引号。") from None
    if not isinstance(m, dict):
        raise Refuse("app.json 应该是一个对象，比如 {\"name\": \"…\"}。")
    for field in ("name", "desc", "group", "version"):
        if any(ord(c) < 32 or 127 <= ord(c) <= 159 or c in "\u2028\u2029" for c in str(m.get(field, ""))):
            raise Refuse(f"app.json 的 {field} 不能包含换行或控制字符。")
    if not isinstance(m.get("personal", False), bool):
        raise Refuse("app.json 的 personal 只能写 true 或 false。")
    out = {
        "personal": m.get("personal", False),
        "name": str(m.get("name", "")).strip()[:40],
        "desc": str(m.get("desc", "")).strip()[:120],
        "type": str(m.get("type", "static")).strip(),
        "slug": str(m.get("slug", "")).strip().lower(),
        "group": str(m.get("group", "")).strip()[:20],
        "memory": m.get("memory", "2G"),
        "version": str(m.get("version", "")).strip()[:20],
        "how": str(m.get("how", "")).strip()[:600],
        "relay": relay_field(m.get("relay")),
        "lab": m.get("lab") is True,
        "relay_to": relay_url(m.get("relay_to") or (m.get("relay") if isinstance(m.get("relay"), str) and "://" in m.get("relay") else "")),
    }
    if out["type"] == "relay":
        if not out["relay_to"]:
            raise Refuse("type 是 relay（中转），app.json 里要写 relay_to：你电脑上程序的地址，比如 \"http://10.19.0.189:8790\"（只写到端口，不要带路径）。")
        out["relay"] = urlhost(out["relay_to"])
    out["group"] = out["group"] or ("软件下载" if out["type"] == "download" else "团队工具")
    if not out["name"]:
        raise Refuse("app.json 里缺少 name（应用名字，给人看的）。")
    if not out["desc"]:
        raise Refuse("app.json 里缺少 desc（一句话说明这个应用是干什么的）。")
    if out["type"] not in TYPES:
        raise Refuse("app.json 的 type 只能是 static（纯网页）、python、node、relay（中转到你电脑上的程序）或 download（让同事下载的软件、安装包、插件）。")
    if not SLUG.match(out["slug"]):
        raise Refuse("app.json 的 slug 是网址里的名字，只能用小写字母、数字和横线，2～32 个字符，比如 weekly-board。")
    if not re.fullmatch(r"[1-8]G|[1-9][0-9]{2,3}M", str(out["memory"])):
        out["memory"] = "2G"
    out["request_fields"] = [k for k in ("shares", "directory") if k in m]
    out["notes"] = str(m.get("notes") or "").strip()[:1000]
    out["shares"] = manifest_shares(m.get("shares"), out["type"])
    out["directory"] = manifest_directory(m.get("directory"), out["type"])
    return out


SHARE_KINDS = ("python", "node")
DIRLIST_ID = re.compile(r"[a-z0-9-]{2,32}")
DIRECTORY_ROOT = "/var/lib/mkt-hub/directory"


def manifest_directory(value, kind):
    if value is None or value == []:
        return []
    if kind not in SHARE_KINDS:
        raise Refuse("只有 python 或 node 类型的应用能申请通讯录名单（directory）。")
    if not isinstance(value, list) or not all(isinstance(s, str) and DIRLIST_ID.fullmatch(s) for s in value):
        raise Refuse('directory 要写成名单编号列表，例如 ["bj-overseas"]。编号限 2～32 位小写字母、数字和横线。')
    return list(dict.fromkeys(value))


def effective_directory(data, app):
    if app.get("type") not in SHARE_KINDS:
        return []
    grants = data.get("directory_grants", {}).get(share_key(app), {})
    return sorted(set(app.get("directory", ())).intersection(grants, data.get("dirlists", {})))


def directory_status(data, app):
    key = share_key(app)
    grants = data.get("directory_grants", {}).get(key, {})
    denied = data.get("directory_denied", {}).get(key, {})
    requested = app.get("directory", [])
    applied = app.get("directory_applied", [])
    out = []
    for sid in sorted(set(requested) | set(applied) | set(grants)):
        lib = data.get("dirlists", {}).get(sid)
        if app.get("directory_error") and (sid in applied or (sid in grants and sid in requested)):
            state, text = "failed", app["directory_error"]
        elif sid in applied and (sid not in grants or sid not in requested):
            state, text = "revoking", "撤回中"
        elif not lib:
            state, text = "missing", "没有这个名单"
        elif sid in denied:
            state, text = "rejected", "已拒绝：" + denied[sid]["reason"]
        elif sid not in grants:
            state, text = "pending", "等管理员批准"
        elif sid in requested and app.get("share_busy"):
            state, text = "applying", "正在生效"
        elif sid in applied and not app.get("share_idle"):
            state, text = "active", "已生效"
        else:
            state, text = "approved", "已批准"
        out.append(dict(id=sid, name=lib["name"] if lib else sid, state=state, text=text,
                        requested=sid in requested, approved=sid in grants, applied=state == "active"))
    return out


def manifest_shares(v, kind):
    """app.json 的 shares：申请只读使用哪些公司 Share 素材库（写库编号，管理员批准后才生效）。"""
    if v in (None, [], ""):
        return []
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise Refuse("app.json 的 shares 要写成库编号的列表，比如 \"shares\": [\"market-art\"]。")
    if kind not in SHARE_KINDS:
        raise Refuse("只有 python 或 node 类型的应用能申请 Share 素材库（shares）。")
    out = {}
    for x in v:
        x = x.strip()
        if "/" in x or "\\" in x or ".." in x:
            raise Refuse("shares 现在只能申请整个素材库，不能写子文件夹或路径，只写库编号，比如 \"market-art\"。")
        if not SHARE_ID.fullmatch(x):
            raise Refuse(f"shares 里的「{x[:40]}」不是正确的库编号（小写字母、数字和横线，字母开头，2～32 个字符）。请问管理员要库编号。")
        out[x] = None
    return list(out)


# ---- Share 素材库的记账（state.json）
# share_libs:   {库编号: {name, server, export, enabled, mount: {ok, msg, at}, created_by, created_at}}
# share_grants: {"作者邮箱|slug": {库编号: {by, at}}}            管理员批准（绑定应用标识＋作者＋库；内测和正式两份共用）
# share_denied: {"作者邮箱|slug": {库编号: {by, at, reason}}}    管理员拒绝
# 每个应用实例：shares（项目合并后的申请）、share_applied（服务里实际放进去的）、share_error、share_busy
def share_key(app):
    return f"{(app.get('owner_email') or '').lower()}|{app.get('slug') or ''}"


def share_grants(data, app):
    return (data.get("share_grants") or {}).get(share_key(app)) or {}


def share_denied(data, app):
    return (data.get("share_denied") or {}).get(share_key(app)) or {}


def effective_shares(data, app):
    """该放进应用的库：项目申请了 ∩ 管理员批准了 ∩ 库存在且启用。旧记录缺字段一律当没有。"""
    if app.get("type") not in SHARE_KINDS:
        return []
    libs, g = data.get("share_libs") or {}, share_grants(data, app)
    return sorted(s for s in (app.get("shares") or []) if s in g and (libs.get(s) or {}).get("enabled"))


def share_status(data, app):
    """每个申请的库现在什么情况（给管理页、我的发布、发布状态查询看）。"""
    libs, g, d = data.get("share_libs") or {}, share_grants(data, app), share_denied(data, app)
    applied, err = app.get("share_applied") or [], app.get("share_error") or {}
    eff = set(effective_shares(data, app))
    out = []
    uncertain = app.get("share_uncertain") or []
    for s in dict.fromkeys(list(app.get("shares") or []) + list(applied) + list(uncertain)):
        lib = libs.get(s)
        if (s in applied or s in uncertain) and s not in eff:
            st = ("failed", "撤回失败：" + str(err[s])[:200]) if s in err else ("revoking", "撤回中")
        elif not lib:
            st = ("missing", "没有这个库")
        elif not lib.get("enabled"):
            st = ("disabled", "库已停用")
        elif s in d:
            st = ("rejected", "已拒绝" + (f"：{d[s].get('reason')}" if d[s].get("reason") else ""))
        elif s not in g:
            st = ("pending", "等管理员批准")
        elif s in err:
            st = ("failed", "失败：" + str(err[s])[:200])
        elif app.get("share_busy"):
            st = ("applying", "正在生效")
        elif s in applied and app.get("share_idle"):    # 只写进了配置，应用没在跑
            st = ("approved", "已批准，应用下次启动时生效")
        elif s in applied:
            st = ("active", "已生效")
        else:
            st = ("approved", "已批准，应用下次启动时生效")
        out.append({"id": s, "name": (lib or {}).get("name") or s, "state": st[0], "text": st[1]})
    return out


def relay_url(v):
    """中转目标：只能是公司内网里某台电脑的 http(s)://地址:端口。"""
    from urllib.parse import urlsplit
    v = str(v or "").strip().rstrip("/")
    if not v:
        return ""
    u = urlsplit(v)
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.path or u.query or not u.port:
        raise Refuse("relay_to 要写成 http://电脑地址:端口 的样子，比如 http://10.19.0.189:8790，不要带路径和账号。")
    if not PRIVATE_HOST.match(f"{u.scheme}://{u.hostname}") or u.hostname in SERVER_IPS:
        raise Refuse("relay_to 只能是公司内网里你自己电脑的地址（10.x、192.168.x、172.16～31.x），不能是外网或服务器自己。")
    return f"{u.scheme}://{u.hostname}:{u.port}"


def urlhost(v):
    from urllib.parse import urlsplit
    return urlsplit(v).hostname


def relay_field(v):
    """app.json 的 relay：true（程序在发布者电脑上，网页经服务器中转）或那台电脑的地址。"""
    if isinstance(v, dict):
        v = v.get("host") or True
    if v is True:
        return True
    if isinstance(v, str) and re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", v.strip()):
        return v.strip()
    return None


def safe_extract(src, dest):
    """解压发布包（bytes 或 zip 文件路径）到 dest，拒绝 ../ 之类跳出目录的路径、链接和超大包。返回 (manifest, 文件数)。"""
    size = len(src) if isinstance(src, (bytes, bytearray)) else os.path.getsize(src)
    if size > MAX_UPLOAD:
        raise Refuse("发布包超过 1GB，太大了。")
    try:
        z = zipfile.ZipFile(io.BytesIO(src) if isinstance(src, (bytes, bytearray)) else src)
    except zipfile.BadZipFile:
        raise Refuse("发布包不是正确的 zip 文件，请用发布脚本重新打包。") from None
    with z:     # 出错时也关掉 zip（不然 Windows 上临时目录删不掉，真正的提示被盖住）
        return _extract(z, dest, size)


def _extract(z, dest, size):
    infos = z.infolist()
    if len(infos) > MAX_FILES:
        raise Refuse(f"文件太多（{len(infos)} 个）。node_modules、虚拟环境这类文件夹不要打进包里。")
    total = sum(i.file_size for i in infos)
    if total > MAX_UPLOAD * 2:
        raise Refuse("解压后太大了（超过 2GB）。")
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    manifest = None
    for i in infos:
        name = i.filename.replace("\\", "/")
        if name.startswith("/") or re.match(r"^[A-Za-z]:", name) or any(part == ".." for part in name.split("/")):
            raise Refuse(f"发布包里有不安全的路径：{name}")
        if (i.external_attr >> 16) & 0o170000 == 0o120000:
            raise Refuse(f"发布包里不能有快捷方式/链接文件：{name}")
        target = (dest / name).resolve()
        if root not in target.parents and target != root:
            raise Refuse(f"发布包里有不安全的路径：{name}")
        if name.endswith("/"):
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with z.open(i) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)
        os.chmod(target, 0o644)
        if name == "app.json":
            manifest = read_manifest(target.read_text(encoding="utf-8-sig"))
    if manifest is None:
        raise Refuse("发布包里没有 app.json。请在项目根目录放一个 app.json（模板里有）。")
    if manifest["type"] != "download" and size > MAX_WEB:
        raise Refuse("网页类应用的发布包不能超过 200MB。视频、素材这类大文件不要打进包里，用链接；要让同事下载的软件请用 type: download。")
    return manifest, len(infos)


def scan_secrets(folder):
    """返回 [(文件, 第几行, 类型)]。.env 不检查（那是该放密钥的地方，会单独保存、不进代码目录）。"""
    hits = []
    for dirpath, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            p = Path(dirpath) / f
            if f.startswith(".env") or p.suffix.lower() not in TEXT_EXT or p.stat().st_size > 2_000_000:
                continue
            try:
                lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                continue
            for n, line in enumerate(lines, 1):
                for label, pat in SECRET_PATTERNS:
                    if pat.search(line):
                        hits.append((str(p.relative_to(folder)).replace("\\", "/"), n, label))
                        break
    return hits


def download_files(folder):
    """“下载”类型里真正给人下载的文件（不含 app.json、说明文件这些）。"""
    folder = Path(folder)
    out = []
    for f in sorted(folder.rglob("*")):
        rel = f.relative_to(folder).as_posix()
        if (f.is_file() and rel not in META_FILES and rel.lower() not in ICON_NAMES
                and not rel.startswith((".", "hub-assets/")) and "/." not in rel):
            out.append((rel, f.stat().st_size))
    return out


def check_runnable(folder, kind):
    folder = Path(folder)
    if kind == "relay":
        return   # 中转不用带程序，中枢自己转
    if kind == "download" and not download_files(folder):
        raise Refuse("type 是 download，但除了 app.json 没有要下载的文件。把安装包、压缩包或插件文件放进项目里再发布。")
    if kind == "static" and not (folder / "index.html").exists():
        raise Refuse("type 是 static（纯网页），但根目录没有 index.html。")
    if kind == "python" and not (folder / "app.py").exists():
        raise Refuse("type 是 python，但根目录没有 app.py。app.py 要监听环境变量 PORT 指定的端口（只听 127.0.0.1）。")
    if kind == "node":
        pkg = folder / "package.json"
        if not pkg.exists():
            raise Refuse("type 是 node，但根目录没有 package.json。")
        try:
            scripts = json.loads(pkg.read_text(encoding="utf-8-sig")).get("scripts", {})
        except ValueError:
            raise Refuse("package.json 格式不对。") from None
        if "start" not in scripts:
            raise Refuse("package.json 里要有 scripts.start（启动命令），程序要监听环境变量 PORT 指定的端口。")


# ------------------------------------------------------------------ 生成配置
def app_id(stage, owner_slug, slug):
    """内测：lab-<人>-<应用>；正式：<应用>。"""
    return f"lab-{owner_slug}-{slug}" if stage == "lab" else slug


def url_path(app):
    return f"/lab/{app['owner_slug']}/{app['slug']}/" if app["stage"] == "lab" else f"/{app['slug']}/"


SENSITIVE = ["/opt", "/root", "/home", "/srv", "/var/lib/private", "/var/lib/competitor-workbench", "/var/lib/simplay-release",
             "/var/lib/mkt-hub", "/etc/mkt-hub", "/etc/credstore", "/etc/nginx/ssl", "/etc/competitor-workbench",
             "/etc/simplay-verify", "/etc/simplay-release", "/etc/simplay-share", "/etc/simplay-intranet-candidate",
             "/data", "/mnt", "/media", "/run/media"]
# 公司 Share 素材库在服务器上的挂载位置（每个库一个子目录，归 root、0700）；应用里看到的是 /share/<库编号>
SHARE_ROOT = "/mnt/hub-share"
SHARE_ID = re.compile(r"[a-z][a-z0-9-]{1,31}")


def share_env(sid):
    return "HUB_SHARE_" + sid.upper().replace("-", "_")


def drop_hub_vars(text):
    if text is None:
        return None
    reserved = r"^\s*(?:export\s+)?(?:HUB_SHARE_[A-Za-z0-9_]*|HUB_TEST_USER)\s*="
    return "".join(line for line in text.splitlines(keepends=True) if not re.match(reserved, line))


def new_rev():
    """素材库生效任务的版本号：每次都不同（删掉同名应用再建也不会和旧任务撞上）。"""
    return f"{time.time_ns()}-{secrets.token_hex(4)}"


NAS_HOST = re.compile(r"(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}")
NAS_EXPORT = re.compile(r"(?:/[A-Za-z0-9._-]+){1,12}")
# 断线时读文件最多卡十几秒就报错（soft），不会让应用永远卡死；只读，所以不会写坏文件
SHARE_MOUNT_OPTIONS = "ro,nosuid,nodev,noexec,vers=3,soft,timeo=30,retrans=2,_netdev"


def check_share_lib(lib):
    """素材库定义：编号、NAS 地址、导出路径都要是规矩的，不让页面传挂载点、参数或配置原文。"""
    sid, host, export = lib.get("id"), lib.get("server"), lib.get("export")
    if not (isinstance(sid, str) and SHARE_ID.fullmatch(sid)):
        raise Refuse("素材库编号只能用小写字母、数字和横线，字母开头，2～32 个字符。")
    if not (isinstance(host, str) and NAS_HOST.fullmatch(host) and all(int(x) < 256 for x in host.split("."))):
        raise Refuse("NAS 地址要是公司内网 IP。")
    if not (isinstance(export, str) and NAS_EXPORT.fullmatch(export)) or any(p in (".", "..") for p in export.split("/")):
        raise Refuse("导出路径不正确。")
    return sid, host, export


def share_mount_name(sid):
    """/mnt/hub-share/<编号> 对应的 systemd 挂载单元名（横线要转义成 \\x2d）。"""
    return "mnt-hub\\x2dshare-" + sid.replace("-", "\\x2d") + ".mount"


def share_mount_unit(lib):
    sid, host, export = check_share_lib(lib)
    return f"""# 由中枢生成，不要手改。Share 素材库：{sid}（只读）
[Unit]
Description=中枢 Share 素材库 {sid}
After=network-online.target
Wants=network-online.target

[Mount]
What={host}:{export}
Where={SHARE_ROOT}/{sid}
Type=nfs
Options={SHARE_MOUNT_OPTIONS}
DirectoryMode=0700
TimeoutSec=30

[Install]
WantedBy=remote-fs.target
"""


def systemd_unit(app, apps_root="/data/apps", lib="/usr/local/lib/mkt-hub", shares=(), directory=False):
    """每个应用一个独立的服务：自己的系统账号、只读系统、看不到别的项目，只能写自己的 data 目录。
    shares：管理员已批准且库可用的 Share 库编号，只读放进应用的 /share/<编号>；其余挂载点一律看不到。"""
    aid = app["id"]
    shares = sorted(set(shares or ()))
    if not all(isinstance(s, str) and SHARE_ID.fullmatch(s) for s in shares):
        raise Refuse("素材库编号不正确，已停止发布，请告诉管理员。")
    if (not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,95}", str(aid))
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", str(app["owner_slug"]))
            or not SLUG.fullmatch(str(app["slug"])) or app["stage"] not in {"lab", "live"}
            or app["type"] not in TYPES or type(app["port"]) is not int or app["port"] not in PORTS
            or not re.fullmatch(r"[1-8]G|[1-9][0-9]{2,3}M", str(app.get("memory", "2G")))
            or not all(re.fullmatch(r"/[A-Za-z0-9_/-]+", p) for p in (apps_root, lib))):
        raise Refuse("应用的启动配置不正确，已停止发布，请告诉管理员。")
    base = f"{apps_root}/{aid}"
    inacc = " ".join(f"-{p}" for p in SENSITIVE if p != "/data")
    user = app_user(app)
    req = "".join(f"RequiresMountsFor={SHARE_ROOT}/{s}\n" for s in shares)
    share_lines = ""
    if shares:
        # 来源不加“-”：库没挂上就明确启动失败，不会悄悄给个空目录
        share_lines = ("# 只读放进管理员批准的 Share 素材库（norbind：库里再挂的东西不带进来）\n"
                       "TemporaryFileSystem=/share:ro\n"
                       + "".join(f"BindReadOnlyPaths={SHARE_ROOT}/{s}:/share/{s}:norbind\n" for s in shares)
                       + "Environment=" + " ".join(f"{share_env(s)}=/share/{s}" for s in shares) + "\n")
    if directory:
        share_lines += f"BindReadOnlyPaths={DIRECTORY_ROOT}/{aid}:/hub-directory\n"
    return f"""# 由中枢生成，不要手改。应用：{aid}
[Unit]
Description=中枢应用 {aid}
After=network-online.target
{req}
[Service]
Type=simple
User={user}
Group={user}
Environment=PORT={app['port']} APP_TYPE={app['type']} APP_BASE_PATH={url_path(app).rstrip('/')} APP_DATA_DIR={base}/data HOME={base}/data
EnvironmentFile=-/etc/mkt-hub/secrets/{aid}.env
ExecStart={lib}/run-app
WorkingDirectory={base}/release
InaccessiblePaths={inacc}
# /data 换成一个空的只读目录，只把自己的文件夹放进来，别的应用和备份都看不到
TemporaryFileSystem=/data:ro
BindReadOnlyPaths={base}/release -{base}/deps
BindPaths={base}/data {base}/tmp:/tmp
{share_lines}ProtectSystem=strict
ProtectHome=yes
# 临时文件也在资料盘上（{base}/tmp），不占系统盘
PrivateDevices=yes
NoNewPrivileges=yes
UMask=0077
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
MemoryMax={app.get('memory', '2G')}
CPUQuota=200%
TasksMax=256
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
"""


PRIVATE_HOST = re.compile(r"\b(?:https?|wss?)://(10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)(?::\d+)?", re.I)
SERVER_IPS = {"192.168.0.76"}


def pc_host(texts):
    """应用要连的同事电脑地址（局域网里、又不是服务器自己）。没有就返回 None。"""
    for t in texts:
        for m in PRIVATE_HOST.finditer(t or ""):
            if m.group(1) not in SERVER_IPS:
                return m.group(1)
    return None


def app_user(app):
    return f"mktapp{app['port']}"


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def download_page(app, folder, *, standalone=False):
    """内测阶段的单个软件页（管理员上架前预览），样子和软件下载总页一样。"""
    import software
    html, _ = software.hub_card(app, folder, app.get("files"), base="./", detail=True, show_cover=not standalone)
    return software.page(app["name"], "选择需要的文件下载。", [html], detail=True, standalone=standalone)


def urllib_quote(path):
    from urllib.parse import quote
    return quote(path)


# 操作记录：受管的网址另外写一份（格式 mkt_activity 定义在 mkt.conf 顶上），中枢每 15 秒读一次。
# 写了 access_log 就不再继承外层的，所以原来的 access.log 也要列上。
# 另写一份详细请求日志 requests.log（格式 mkt_detail 也在 mkt.conf 顶上，2026-11-27 加，查问题用）。
ACTIVITY_LOG = ("    access_log /var/log/nginx/access.log;\n    access_log /var/log/mkt-hub/requests.log mkt_detail;\n"
                "    access_log /var/log/mkt-hub/activity.log mkt_activity;")


# 同事发布的应用页面里没有“回到主页”，由转发层统一在页面左下角加一个小按钮（只改网页，不改文件下载）
HOME_BTN = ("""    proxy_set_header Accept-Encoding "";
    sub_filter '</body>' '%s</body>';
    sub_filter_once on;""" % '''<a href="/" style="position:fixed;left:12px;bottom:12px;z-index:2147483000;padding:6px 13px;border-radius:999px;background:#1f2430;color:#fff;font:700 13px/1.5 sans-serif;text-decoration:none;opacity:.88;box-shadow:0 2px 8px rgba(0,0,0,.25)">← 主页</a>''')


def nginx_locations(apps):
    """所有应用的转发段落，被 mkt.conf 的 443 段 include。都要先登录（auth_request 问中枢）。"""
    out = ["# 由中枢生成，不要手改。"]
    for a in sorted(apps.values(), key=lambda a: a["id"]):
        if a.get("status") in ("removed", "rejected", "unlisted"):
            continue
        p = url_path(a)
        if a.get("type") == "download":
            # 正式上架的软件统一在 /software/ 一页里，单独的页面跳过去；内测的保留自己的页面给管理员预览
            if a["stage"] == "live":
                out.append(f"location = {p} {{ return 302 /software/#{a['slug']}; }}")
            # 下载软件要先登录（用户 2026-11-10 决定），操作记录里才知道是谁下载的
            gate = ("    auth_request /hub/auth;\n    auth_request_set $hub_user $upstream_http_x_hub_user;\n"
                    "    error_page 401 = @hub_login;\n" + ACTIVITY_LOG + "\n")
            if a["stage"] == "lab":
                for preview in (p, p + "index.html"):
                    out.append(f"""location = {preview} {{
{gate}    proxy_pass $mkt_hub_target;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-Proto https;
}}""")
            out.append(f"""location = {p.rstrip('/')} {{ return 301 {p}; }}
location {p} {{
{gate}    alias /data/apps/{a['id']}/release/;
    index index.html;
}}""")
            continue
        if not a.get("port"):
            continue
        common = f"""    auth_request /hub/auth;
    auth_request_set $hub_user $upstream_http_x_hub_user;
    error_page 401 = @hub_login;
    error_page 502 503 504 = @hub_down;
    proxy_set_header X-Hub-User $hub_user;
    auth_request_set $hub_role $upstream_http_x_hub_role;
    auth_request_set $hub_name $upstream_http_x_hub_name;
    auth_request_set $hub_owner $upstream_http_x_hub_owner;
    proxy_set_header X-Hub-Role $hub_role;
    proxy_set_header X-Hub-Name $hub_name;
    proxy_set_header X-Hub-Owner $hub_owner;
    auth_request_set $hub_access $upstream_http_x_hub_access;
    proxy_set_header X-Hub-Access $hub_access;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-Prefix {p.rstrip('/')};
    proxy_set_header Cookie $mkt_app_cookie;
{HOME_BTN}
{ACTIVITY_LOG}"""
        out.append(f"""location = {p} {{
{common}
    proxy_intercept_errors on;
    proxy_pass http://127.0.0.1:{a['port']}/;
}}""")
        out.append(f"""location = {p.rstrip('/')} {{ return 301 {p}; }}
location {p} {{
    auth_request /hub/auth;
    auth_request_set $hub_user $upstream_http_x_hub_user;
    error_page 401 = @hub_login;
    error_page 502 504 = @hub_down;
{ACTIVITY_LOG}
    proxy_set_header X-Hub-User $hub_user;
    auth_request_set $hub_role $upstream_http_x_hub_role;
    auth_request_set $hub_name $upstream_http_x_hub_name;
    auth_request_set $hub_owner $upstream_http_x_hub_owner;
    proxy_set_header X-Hub-Role $hub_role;
    proxy_set_header X-Hub-Name $hub_name;
    proxy_set_header X-Hub-Owner $hub_owner;
    auth_request_set $hub_access $upstream_http_x_hub_access;
    proxy_set_header X-Hub-Access $hub_access;
    proxy_pass http://127.0.0.1:{a['port']}/;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-Prefix {p.rstrip('/')};
    proxy_set_header Cookie $mkt_app_cookie;   # 去掉中枢登录 Cookie（map 在 mkt.conf 顶上）
    proxy_read_timeout 300s;
    client_max_body_size 110m;
{HOME_BTN}
}}""")
    return "\n".join(out) + "\n"


def publication_line(app):
    """卡片上的时间：更新过只显示更新时间，没更新过显示发布时间；北京时间（用户 11-27 定）。"""
    def stamp(value):
        try:
            return time.strftime('%Y-%m-%d %H:%M 北京时间', time.gmtime(float(value) + 8 * 3600))
        except (ValueError, TypeError, OverflowError, OSError):
            return '时间未记录'
    first, updated = app.get('first_published_at'), app.get('updated_at')
    if updated:
        return '更新 ' + stamp(updated)
    if first:
        return '发布 ' + stamp(first)
    if app.get('published_at'):
        return '最近发布/更新 ' + stamp(app['published_at'])
    return '发布时间未记录'


def static_icon_attr(app):
    """已上传的图标通过中枢鉴权读取，旧应用仍支持静态文件。"""
    if "icon_asset" in app:
        import showcase
        file = app["icon_asset"]
        return f' data-icon="{escape(showcase.url(app, file))}"' if file else ""
    if app.get("type") != "static" or not app.get("id"):
        return ""
    folder = Path(os.environ.get("MKT_APPS_ROOT", "/data/apps")) / app["id"] / "release"
    for name in ("icon.png", "icon.webp", "logo.png", "logo.webp"):
        file = folder / name
        try:
            if file.is_file() and not file.is_symlink():
                return f' data-icon="{name}"'
        except OSError:
            return ""  # 图标读不到也要能显示入口
    return ""


def homepage_cards(apps, domain):
    """正式上架的应用卡片，按分组。"""
    groups = {}
    for a in apps.values():
        # 应用集和顶部导航只保留一个入口。关闭上导航后按原分组恢复卡片。
        if (a["stage"] == "live" and a.get("status") == "listed" and a.get("type") != "download"
                and a.get("in_nav") is not True):
            groups.setdefault(a.get("group") or "其他", []).append(a)
    html = []
    for g in sorted(groups):
        for a in sorted(groups[g], key=lambda a: a["name"]):
            name = a["name"]
            category = "团队工具" if g == "同事的工具" else g
            html.append(f'<a class="site" data-category="{escape(category)}" data-path="{escape(url_path(a))}" '
                        f'href="https://{escape(domain)}{escape(url_path(a))}" aria-label="打开应用：{escape(name)}">'
                        f'<span class="catalog-entry-main">'
                        f'<span class="catalog-icon" aria-hidden="true"{static_icon_attr(a)}>{escape(name[:1])}</span>'
                        f'<span class="catalog-entry-copy"><strong>{escape(name)}</strong>'
                        f'<span class="desc">{escape(a["desc"])}</span></span></span>'
                        f'<span class="go"><em class="by">{escape(a.get("owner_name") or "")} 发布<br>{escape(publication_line(a))}</em>'
                        f'<span class="hub-icon-action hub-card-action" aria-hidden="true">↗</span></span></a>')
    return "".join(html)
