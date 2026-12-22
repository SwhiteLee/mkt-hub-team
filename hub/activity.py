"""（2026-11-10 由 Dou+ 对话起草、中枢规划对话审查接入。）
操作记录：谁、什么时候、在哪个应用、做了什么（只有管理员能在 /log/ 看）。

三个来源，都汇进同一个 SQLite（/var/lib/mkt-hub/activity.db）：
1. 中枢自己做的事：登录、发布、提交上架、上架、退回、下架、删除、改权限……（hubd 里直接调 add）
2. 网址转发层（nginx）记下的：打开了哪个应用、下载了哪个软件、看了/下载了哪份报告。
   nginx 只把受管的那几段写进 /var/log/mkt-hub/activity.log（一行一个 JSON），中枢每 15 秒读一次新增的部分。
3. 应用自己上报的：生成了什么、用了多少广大大/ST 积分……应用调 POST /hub/api/event（模板里的 mkt_record.py）。
   中枢按发来请求的系统账号认应用（每个应用一个独立账号），应用冒充不了别的应用。
另外只读导入竞品洞察自己的用量账（usage_ledger.jsonl：每人用了多少广大大积分、ST 次数、AI 次数），不改它。
"""
import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import threading
import time
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

NGINX_LOG = Path(os.environ.get("MKT_ACTIVITY_LOG", "/var/log/mkt-hub/activity.log"))
LEDGERS = {   # 只读导入的外部用量账：来源名 → 文件
    "竞品洞察": Path(os.environ.get("MKT_INSIGHT_LEDGER", "/var/lib/competitor-workbench/data/usage_ledger.jsonl")),
}
SYSTEM_USERS = {"workbench": "竞品洞察"}   # 不是中枢应用、但允许上报记录的系统账号

FILE_EXT = re.compile(r"\.(zip|7z|rar|exe|msi|dmg|pkg|apk|ipa|pdf|xlsx?|csv|docx?|pptx?|mp4|mov|mp3|wav|png|jpe?g|gif|psd|aep|zxp|jsx|tar|gz)$", re.I)
ASSET_EXT = re.compile(r"\.(css|js|mjs|map|ico|svg|woff2?|ttf|webp|png|jpe?g|gif)$", re.I)
DEDUP_SECONDS = {"打开": 1800, "查看": 1800, "下载": 600}   # 同一个人短时间内重复打开/续传，只记一次

SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL,            -- 本地时间 2026-11-10T09:30:00
  user TEXT NOT NULL DEFAULT '',   -- 公司邮箱；没登录的为空
  ip TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL,        -- 中枢 / 软件下载 / 竞品素材报告 / 应用名
  app_id TEXT NOT NULL DEFAULT '',
  action TEXT NOT NULL,        -- 打开 / 下载 / 生成 / 发布 / 上架 ……
  what TEXT NOT NULL DEFAULT '',
  points TEXT NOT NULL DEFAULT '{}',   -- {"广大大": 10, "ST": 5}
  detail TEXT NOT NULL DEFAULT '{}',
  origin TEXT NOT NULL DEFAULT 'hub',  -- hub / nginx / app / ledger
  dedup TEXT UNIQUE            -- 导入时防止重复
);
CREATE INDEX IF NOT EXISTS ev_at ON events(at);
CREATE INDEX IF NOT EXISTS ev_user ON events(user);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def now():
    return datetime.now().isoformat(timespec="seconds")


class Activity:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    # ------------------------------------------------------------ 写
    def add(self, source, action, what="", user="", ip="", app_id="", points=None, detail=None,
            origin="hub", at=None, dedup=None):
        pts = {str(k)[:20]: v for k, v in (points or {}).items() if isinstance(v, (int, float)) and not isinstance(v, bool) and v}
        row = (at or now(), (user or "").lower()[:120], ip[:45], source[:40], app_id[:80], action[:20], str(what)[:300],
               json.dumps(pts, ensure_ascii=False), json.dumps(detail or {}, ensure_ascii=False)[:2000], origin, dedup)
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO events(at,user,ip,source,app_id,action,what,points,detail,origin,dedup)"
                                  " VALUES(?,?,?,?,?,?,?,?,?,?,?)", row)
            self.db.commit()
            return cur.rowcount

    def _meta(self, k, v=None):
        if v is None:
            r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
            return json.loads(r[0]) if r else None
        self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (k, json.dumps(v)))

    def recent_same(self, user, ip, source, action, what, seconds):
        since = (datetime.now() - timedelta(seconds=seconds)).isoformat(timespec="seconds")
        return self.db.execute("SELECT 1 FROM events WHERE at>=? AND user=? AND ip=? AND source=? AND action=? AND what=? LIMIT 1",
                               (since, user, ip, source, action, what)).fetchone() is not None

    # ------------------------------------------------------------ 读
    def query(self, start="", end="", user="", source="", action="", q="", limit=500, offset=0):
        where, args = ["1=1"], []
        if start:
            where.append("at>=?"); args.append(start)
        if end:
            where.append("at<?"); args.append(end)
        for col, val in (("user", user), ("source", source), ("action", action)):
            if val:
                where.append(f"{col}=?"); args.append(val)
        if q:
            where.append("(what LIKE ? OR user LIKE ? OR source LIKE ?)"); args += [f"%{q}%"] * 3
        sql = " AND ".join(where)
        with self.lock:
            total = self.db.execute(f"SELECT COUNT(*) FROM events WHERE {sql}", args).fetchone()[0]
            rows = self.db.execute(f"SELECT * FROM events WHERE {sql} ORDER BY at DESC, id DESC LIMIT ? OFFSET ?",
                                   args + [limit, offset]).fetchall()
            allrows = self.db.execute(f"SELECT user,source,action,points FROM events WHERE {sql}", args).fetchall()
            facets = {c: [r[0] for r in self.db.execute(f"SELECT DISTINCT {c} FROM events WHERE {c}!='' ORDER BY {c}")]
                      for c in ("user", "source", "action")}
        people = {}
        for r in allrows:
            p = people.setdefault(r["user"] or "（没登录）", {"user": r["user"] or "（没登录）", "count": 0, "download": 0,
                                                             "make": 0, "points": {}, "sources": set()})
            p["count"] += 1
            p["download"] += r["action"] == "下载"
            p["make"] += r["action"] in ("生成", "解析", "导出", "调用")
            p["sources"].add(r["source"])
            for k, v in json.loads(r["points"] or "{}").items():
                p["points"][k] = p["points"].get(k, 0) + v
        summary = sorted(({**p, "sources": len(p["sources"])} for p in people.values()), key=lambda p: -p["count"])
        out = [{k: r[k] for k in ("id", "at", "user", "ip", "source", "app_id", "action", "what", "origin")}
               | {"points": json.loads(r["points"]), "detail": json.loads(r["detail"])} for r in rows]
        return {"total": total, "rows": out, "people": summary, "facets": facets}

    def csv(self, **filters):
        data = self.query(limit=100000, **filters)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["时间", "谁", "电脑地址", "在哪", "做了什么", "内容", "积分/次数", "细节"])
        for r in data["rows"]:
            w.writerow([r["at"].replace("T", " "), r["user"], r["ip"], r["source"], r["action"], r["what"],
                        "；".join(f"{k} {v}" for k, v in r["points"].items()),
                        "；".join(f"{k}={v}" for k, v in r["detail"].items())])
        return "﻿" + buf.getvalue()   # 带 BOM，Excel 直接打开不乱码

    # ------------------------------------------------------------ 导入：nginx 转发层
    def ingest_nginx(self, describe, path=NGINX_LOG):
        """describe(path) → (source, app_id, kind) 或 None。kind：app / download / report。"""
        try:
            st = path.stat()
        except OSError:
            return 0
        with self.lock:
            pos = self._meta("nginx_pos") or {}
        offset = pos.get("offset", 0) if pos.get("inode") == st.st_ino and pos.get("offset", 0) <= st.st_size else 0
        n = 0
        with path.open("rb") as f:
            f.seek(offset)
            for raw in f:
                if not raw.endswith(b"\n"):
                    break             # 半行，下次再读
                offset += len(raw)
                try:
                    e = json.loads(raw)
                except ValueError:
                    continue
                n += self._nginx_event(e, describe)
        with self.lock:
            self._meta("nginx_pos", {"inode": st.st_ino, "offset": offset})
            self.db.commit()
        return n

    def _nginx_event(self, e, describe):
        if e.get("m") not in ("GET", "HEAD") or int(e.get("s") or 0) >= 400 or int(e.get("s") or 0) in (301, 302, 304):
            return 0
        p = urllib.parse.unquote(e.get("p") or "")
        d = describe(p)
        if not d:
            return 0
        source, app_id, kind, rel = d
        dest = e.get("d") or ""
        name = rel.rstrip("/").rsplit("/", 1)[-1]
        rng = e.get("r") or ""
        if dest in ("image", "script", "style", "font", "audio", "video", "track", "manifest") or e.get("m") == "HEAD":
            return 0                 # 页面自己加载的图片、样式、脚本，不是人点的
        if rng and rng.startswith("bytes=") and not rng.startswith("bytes=0-"):
            return 0                 # 断点续传的后半截，不重复记
        if kind == "download":
            if not name or name.lower() == "index.html":
                return 0
            action, what = "下载", name
        elif FILE_EXT.search(name) and not ASSET_EXT.search(name) or name.lower().endswith((".pdf", ".xlsx", ".zip", ".csv")):
            action, what = "下载", rel
        elif dest in ("document", "iframe"):
            action, what = ("查看" if kind == "report" else "打开"), (rel or "首页")
        else:
            return 0
        user, ip = (e.get("u") or "").lower(), e.get("ip") or ""
        if self.recent_same(user, ip, source, action, what, DEDUP_SECONDS.get(action, 600)):
            return 0
        at = (e.get("t") or "")[:19] or now()
        detail = {"size": int(e.get("b") or 0)} if action == "下载" else {}
        return self.add(source, action, what, user=user, ip=ip, app_id=app_id, detail=detail, origin="nginx", at=at)

    # ------------------------------------------------------------ 导入：外部用量账（只读）
    def ingest_ledgers(self, ledgers=None):
        n = 0
        for source, path in (ledgers or LEDGERS).items():
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for line in lines:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                pts = {"广大大": r.get("points", 0), "ST": r.get("st", 0), "AI": r.get("ai", 0), "广大大页": r.get("gdd", 0)}
                action = "读取" if r.get("kind") in ("广大大读取", "插件读 ST") else "生成"
                n += self.add(source, action, f"{r.get('kind', '')}：{r.get('label', '')}".rstrip("："),
                              user=str(r.get("user", "")), points=pts, detail={"账号": r.get("user", "")},
                              origin="ledger", at=str(r.get("at", ""))[:19] or now(),
                              dedup=f"{source}:" + hashlib.sha1(line.encode("utf-8", "ignore")).hexdigest())
        return n


# ------------------------------------------------------------------ 认出是哪个应用发来的（按系统账号）
def peer_user(client_port, server_port):
    """连到中枢的本机连接是哪个系统账号开的（读 /proc/net/tcp，应用改不了）。拿不到返回 None。"""
    import pwd
    import socket
    import struct
    # 内核按本机字节序展示每个 32 位字。服务只在 IPv4 回环地址监听。
    for table, family, address in (("/proc/net/tcp", socket.AF_INET, "127.0.0.1"),
                                   ("/proc/net/tcp6", socket.AF_INET6, "::ffff:127.0.0.1")):
        packed = socket.inet_pton(family, address)
        loopback = "".join(f"{word:08X}" for word, in struct.iter_unpack("=I", packed))
        want_local = f"{loopback}:{client_port:04X}"
        want_remote = f"{loopback}:{server_port:04X}"
        try:
            with open(table) as f:
                next(f)
                for line in f:
                    parts = line.split()
                    local, remote, uid = parts[1], parts[2], parts[7]
                    if local == want_local and remote == want_remote and parts[3] == "01":
                        try:
                            return pwd.getpwuid(int(uid)).pw_name
                        except KeyError:
                            return None
        except OSError:
            continue
    return None


def run_ingest(activity, describe, every=15):
    def loop():
        while True:
            try:
                activity.ingest_nginx(describe)
                activity.ingest_ledgers()
            except Exception:
                import traceback
                traceback.print_exc()
            time.sleep(every)
    threading.Thread(target=loop, daemon=True).start()
