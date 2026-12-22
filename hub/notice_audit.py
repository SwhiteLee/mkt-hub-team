"""逐条工作通知审计。写请求在同一个 SQLite 事务内判断权限并占用额度。"""
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SYSTEM = "system"
RETENTION = 90 * 86400
REASONS = {
    "pending": "等待发送结果", "accepted": "钉钉已接收，不代表已读",
    "failed": "钉钉明确拒绝了请求", "unknown": "没有明确回执，不自动重发",
    "disabled": "钉钉工作通知未启用", "test_only": "试用模式不通知此收件人",
    "unmapped": "无法核验收件人的钉钉身份", "invalid": "请求格式、收件人或链接不符合要求",
    "identity_error": "查询收件人身份失败，未发送", "auth_error": "发送前未能取得钉钉应用授权",
    "off": "应用尚未开通通知权限", "paused": "应用的通知权限已暂停",
    "app_limit": "此应用已达到滚动 10 分钟 30 条上限",
    "person_limit": "所有业务应用给此人的通知已达到滚动 10 分钟 5 条上限",
}
GROUPS = {"已拦截": ("off","paused","app_limit","person_limit","invalid","disabled","test_only"),
          "处理中": ("pending",), "钉钉已接收": ("accepted",),
          "失败": ("failed","unmapped","identity_error","auth_error"), "结果未知": ("unknown",)}
LABEL = {value: group for group, values in GROUPS.items() for value in values}


def safe_title(source, title):
    # 应用可自由填写标题。仅保留已知模板名，任意自由文本都不写盘。
    templates = {"报告做好了", "报告生成提醒", "报告生成完成", "本周素材更新", "排期变更提醒"}
    if title in templates:
        return title
    if source != SYSTEM:
        return "应用工作通知"
    if title in ("应用门禁没生效", "应用门禁已撤掉", "应用门禁恢复了"):
        return title
    if title.endswith(("打不开了", "恢复了")):
        return "应用运行提醒"
    return "中枢管理通知"


class Audit:
    def __init__(self, path):
        self.path = Path(path)
        with self.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS notices(
                    id INTEGER PRIMARY KEY, at REAL NOT NULL, source TEXT NOT NULL,
                    recipient TEXT NOT NULL, title TEXT NOT NULL, result TEXT NOT NULL,
                    reserved INTEGER NOT NULL, started INTEGER NOT NULL DEFAULT 0,
                    name TEXT NOT NULL, work_id TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS by_time ON notices(at);
                CREATE INDEX IF NOT EXISTS by_app ON notices(source,at) WHERE reserved=1;
                CREATE INDEX IF NOT EXISTS by_person ON notices(recipient,at) WHERE reserved=1;
                CREATE TABLE IF NOT EXISTS access(source TEXT PRIMARY KEY, state TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS changes(id INTEGER PRIMARY KEY, at REAL NOT NULL,
                    source TEXT NOT NULL, actor TEXT NOT NULL, state TEXT NOT NULL, action TEXT NOT NULL);
            """)
            if "scope" not in {r[1] for r in db.execute("PRAGMA table_info(notices)")}:
                db.execute("ALTER TABLE notices ADD COLUMN scope TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE notices SET scope=source WHERE scope=''")
            db.execute("CREATE INDEX IF NOT EXISTS by_scope ON notices(scope,at) WHERE reserved=1")
            db.execute("UPDATE notices SET result='unknown' WHERE result='pending'")
        self.clean()
        self.path.chmod(0o600)

    @contextmanager
    def transaction(self, write=True):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def clean(self):
        cutoff = time.time() - RETENTION
        with self.transaction() as db:
            db.execute("DELETE FROM notices WHERE at<=?", (cutoff,))
            db.execute("DELETE FROM changes WHERE at<=?", (cutoff,))

    def merge_sources(self, groups):
        """按实际存在的应用归并旧开关；显式暂停优先，历史发送来源保留。"""
        with self.transaction() as db:
            for source, group in groups.items():
                db.execute("UPDATE notices SET scope=? WHERE scope=? AND source=?", (group,source,source))
                old = db.execute("SELECT state FROM access WHERE source=?", (source,)).fetchone()
                if old is None:
                    continue
                current = db.execute("SELECT state FROM access WHERE source=?", (group,)).fetchone()
                state = "paused" if old[0] == "paused" or (current and current[0] == "paused") else old[0]
                db.execute("INSERT OR REPLACE INTO access VALUES(?,?)", (group,state))
                db.execute("DELETE FROM access WHERE source=?", (source,))
                db.execute("INSERT INTO changes(at,source,actor,state,action) VALUES(?,?,?,?,?)",
                           (time.time(),group,"中枢升级",state,"merge"))

    def cancel_source(self, source):
        with self.transaction() as db:
            db.execute("UPDATE notices SET result='paused',reserved=0 WHERE source=? AND result='pending' AND started=0",
                       (source,))

    def change(self, source, expected, state, actor):
        with self.transaction() as db:
            row = db.execute("SELECT state FROM access WHERE source=?", (source,)).fetchone()
            current = row[0] if row else "off"
            if source == SYSTEM or current != expected or (current,state) not in {
                    ("off","on"),("paused","on"),("on","paused")}:
                raise ValueError("权限状态已变化，请刷新后再试")
            db.execute("INSERT OR REPLACE INTO access VALUES(?,?)", (source,state))
            if state == "paused":
                db.execute("""UPDATE notices SET result='paused', reserved=0
                              WHERE scope=? AND result='pending' AND started=0""", (source,))
            db.execute("INSERT INTO changes(at,source,actor,state,action) VALUES(?,?,?,?,?)",
                       (time.time(),source,actor,state,"resume" if current == "paused" else "pause" if state == "paused" else "enable"))

    def forget_access(self, source, actor):
        """删除应用先撤销权限；同名重建需要重新开通。历史记录仍可查询。"""
        with self.transaction() as db:
            removed = db.execute("DELETE FROM access WHERE source=?", (source,)).rowcount
            if removed:
                db.execute("UPDATE notices SET result='paused',reserved=0 WHERE scope=? AND result='pending' AND started=0", (source,))
                db.execute("INSERT INTO changes(at,source,actor,state,action) VALUES(?,?,?,?,?)",
                           (time.time(),source,actor,"off","remove"))

    def reserve(self, source, recipient, title, rejection=None, *, name="", work_id="", scope=None):
        scope = scope or source
        with self.transaction() as db:
            now = time.time()
            result = rejection
            if result != "invalid" and source != SYSTEM:
                access = db.execute("SELECT state FROM access WHERE source=?", (scope,)).fetchone()
                if not access:
                    result = "off"
                elif access[0] != "on":
                    result = "paused"
                elif not result:
                    for field, key, limit, reason in (("recipient",recipient,5,"person_limit"),
                                                      ("scope",scope,30,"app_limit")):
                        count = db.execute(f"SELECT count(*) FROM notices WHERE {field}=? AND at>? AND reserved=1",
                                           (key,now-600)).fetchone()[0]
                        if count >= limit:
                            result = reason
                            break
            result = result or "pending"
            row = db.execute("""INSERT INTO notices(at,source,recipient,title,result,reserved,name,work_id,scope)
                                VALUES(?,?,?,?,?,?,?,?,?)""", (now, source, recipient, safe_title(source,title),
                                result, int(result == "pending" and source != SYSTEM), name, work_id,scope))
            return row.lastrowid, result

    def begin_send(self, row_id):
        with self.transaction() as db:
            row = db.execute("SELECT result FROM notices WHERE id=?", (row_id,)).fetchone()
            if row and row[0] == "pending":
                db.execute("UPDATE notices SET started=1 WHERE id=?", (row_id,))
            return row[0] if row else "unknown"

    def finish(self, ids, result):
        with self.transaction() as db:
            db.executemany("UPDATE notices SET result=? WHERE id=? AND result='pending'",
                           [(result, i) for i in ids])

    def permissions(self):
        with self.transaction(False) as db:
            states = dict(db.execute("SELECT source,state FROM access"))
            changes = [dict(r) for r in db.execute(
                "SELECT at,source,actor,state,action FROM changes WHERE at>? ORDER BY id DESC LIMIT 100",
                (time.time()-RETENTION,))]
        return states, changes

    def records(self, query):
        days = int(query.get("days") or 90)
        cursor = int(query.get("before") or 0)
        if days not in (1,7,90) or not 0 <= cursor < 2**63:
            raise ValueError("时间范围或分页参数无效")
        now = time.time()
        cutoff = now - days*86400
        if days == 1 and query.get("midnight"):
            cutoff = int(query["midnight"])
            if not now - 26*3600 <= cutoff <= now + 300:
                raise ValueError("本地日期无效")
        clauses, args = ["at>=?"], [cutoff]
        if cursor:
            clauses.append("id<?")
            args.append(cursor)
        if query.get("source"):
            clauses.append("source=?")
            args.append(query["source"])
        if query.get("recipient"):
            clauses.append("(instr(recipient,?)>0 OR instr(lower(name),?)>0 OR instr(lower(work_id),?)>0)")
            args.extend([query["recipient"].strip().lower()[:254]]*3)
        if query.get("result"):
            values = GROUPS.get(query["result"])
            if not values:
                raise ValueError("发送结果无效")
            clauses.append("result IN (" + ",".join("?" for _ in values) + ")")
            args.extend(values)
        with self.transaction(False) as db:
            rows = [dict(r) for r in db.execute("SELECT id,at,source,recipient,name,work_id,title,result FROM notices WHERE "
                    + " AND ".join(clauses) + " ORDER BY id DESC LIMIT 51", args)]
            historical = [r[0] for r in db.execute("SELECT DISTINCT source FROM notices WHERE at>?", (time.time()-RETENTION,))]
        more = len(rows)>50
        rows = rows[:50]
        for row in rows:
            value = row.pop("result")
            row.update(result=LABEL[value], reason=REASONS[value])
        return {"rows": rows, "historical": historical, "next": rows[-1]["id"] if more else None}
