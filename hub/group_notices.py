"""应用群通知的授权、个人群绑定和投递记录。应用身份和钉钉回调验签由入口负责。"""
import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


ERRORS = {
    "invalid": (400, "群通知参数不符合要求"),
    "disabled": (403, "此应用尚未开通群消息权限"),
    "invalid_challenge": (403, "绑定码无效、已过期或与当前钉钉身份不符"),
    "unbound": (404, "请先在当前应用添加这个群"),
    "no_default": (409, "请先为当前应用设置默认群"),
    "rate_limit": (429, "此应用已达到滚动十分钟三十条群消息上限"),
    "conflict": (409, "状态或请求内容已变更，请核对后再试"),
}


class GroupNoticeError(ValueError):
    def __init__(self, code):
        self.code = code
        self.http_status, message = ERRORS[code]
        super().__init__(message)


def _value(value, limit=512):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(char) < 32 for char in value)):
        raise GroupNoticeError("invalid")
    return value.strip()


def _person(source, owner):
    return _value(source), _value(owner).lower()


def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class GroupNotices:
    def __init__(self, db_path):
        self.path = Path(db_path)
        with self._db(write=False) as db:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS group_access(
                    source TEXT PRIMARY KEY, enabled INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS group_bindings(
                    source TEXT NOT NULL, owner TEXT NOT NULL, cid TEXT NOT NULL, name TEXT NOT NULL,
                    is_default INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(source,owner,cid));
                CREATE UNIQUE INDEX IF NOT EXISTS group_one_default
                    ON group_bindings(source,owner) WHERE is_default=1;
                CREATE TABLE IF NOT EXISTS group_challenges(
                    token_hash TEXT PRIMARY KEY, source TEXT NOT NULL, owner TEXT NOT NULL,
                    staff TEXT NOT NULL, expires REAL NOT NULL, UNIQUE(source,owner));
                CREATE TABLE IF NOT EXISTS group_dispatches(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, owner TEXT NOT NULL,
                    request_id TEXT NOT NULL, digest TEXT NOT NULL, cid TEXT NOT NULL,
                    started REAL NOT NULL, status TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
                CREATE UNIQUE INDEX IF NOT EXISTS group_live_requests
                    ON group_dispatches(source,owner,request_id) WHERE active=1;
                CREATE INDEX IF NOT EXISTS group_dispatches_by_app ON group_dispatches(source,started);
            """)
        self.path.chmod(0o600)

    @contextmanager
    def _db(self, write=True):
        db = sqlite3.connect(self.path, timeout=15)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        finally:
            db.close()

    @staticmethod
    def _enabled(db, source):
        row = db.execute("SELECT enabled FROM group_access WHERE source=?", (source,)).fetchone()
        return bool(row and row[0])

    def _require_enabled(self, db, source):
        if not self._enabled(db, source):
            raise GroupNoticeError("disabled")

    def enabled(self, source):
        with self._db(False) as db:
            return self._enabled(db, _value(source))

    def set_enabled(self, source, enabled, expected=None):
        source = _value(source)
        if not isinstance(enabled, bool) or (expected is not None and not isinstance(expected, bool)):
            raise GroupNoticeError("invalid")
        with self._db() as db:
            if expected is not None and expected != self._enabled(db, source):
                raise GroupNoticeError("conflict")
            db.execute("INSERT OR REPLACE INTO group_access VALUES(?,?)", (source, enabled))
            if not enabled:
                db.execute("DELETE FROM group_challenges WHERE source=?", (source,))
        return enabled

    def forget(self, source):
        """删除最后一个版本时清除应用数据，避免同名重建继承授权或群。"""
        source = _value(source)
        with self._db() as db:
            for table in ("group_access", "group_bindings", "group_challenges"):
                db.execute(f"DELETE FROM {table} WHERE source=?", (source,))
            db.execute("UPDATE group_dispatches SET active=0 WHERE source=? AND active=1", (source,))

    @staticmethod
    def _groups(db, source, owner):
        rows = db.execute("""SELECT cid,name,is_default FROM group_bindings
                             WHERE source=? AND owner=? ORDER BY name,cid""", (source, owner)).fetchall()
        return {"groups": [{"cid": cid, "name": name} for cid, name, _ in rows],
                "default_cid": next((cid for cid, _, default in rows if default), None)}

    def list_groups(self, source, owner):
        with self._db(False) as db:
            return self._groups(db, *_person(source, owner))

    @staticmethod
    def _bind(db, source, owner, cid, name):
        db.execute("""INSERT INTO group_bindings(source,owner,cid,name) VALUES(?,?,?,?)
                      ON CONFLICT(source,owner,cid) DO UPDATE SET name=excluded.name""",
                   (source, owner, _value(cid), _value(name)))

    def bind(self, source, owner, cid, name):
        """只接收上层已验证的真实群 ID 和名称，禁止向外开放为任意 ID 绑定接口。"""
        source, owner = _person(source, owner)
        with self._db() as db:
            self._require_enabled(db, source)
            self._bind(db, source, owner, cid, name)
            return self._groups(db, source, owner)

    def set_default(self, source, owner, cid):
        source, owner = _person(source, owner)
        cid = _value(cid)
        with self._db() as db:
            self._require_enabled(db, source)
            db.execute("UPDATE group_bindings SET is_default=0 WHERE source=? AND owner=? AND is_default=1",
                       (source, owner))
            found = db.execute("UPDATE group_bindings SET is_default=1 WHERE source=? AND owner=? AND cid=?",
                               (source, owner, cid)).rowcount
            if not found:
                raise GroupNoticeError("unbound")
            return self._groups(db, source, owner)

    def issue_challenge(self, source, owner, staff_id):
        source, owner = _person(source, owner)
        staff = _value(staff_id)
        ttl = 300
        token = secrets.token_urlsafe(18)
        with self._db() as db:
            self._require_enabled(db, source)
            now = time.time()
            db.execute("DELETE FROM group_challenges WHERE expires<=?", (now,))
            db.execute("""INSERT OR REPLACE INTO group_challenges(token_hash,source,owner,staff,expires)
                          VALUES(?,?,?,?,?)""", (_token_hash(token), source, owner, staff, now + ttl))
        return {"command": "绑定 " + token, "expires_in": ttl}

    def consume_challenge(self, code, staff_id, cid, name):
        """只用于企业、机器人及群类型已通过上层验证的真实回调。"""
        if not isinstance(code, str) or len(code) != 24:
            raise GroupNoticeError("invalid_challenge")
        digest = _token_hash(code)
        with self._db() as db:
            row = db.execute("""SELECT source,owner FROM group_challenges
                                WHERE token_hash=? AND staff=? AND expires>?""",
                             (digest, _value(staff_id), time.time())).fetchone()
            if not row or not self._enabled(db, row[0]):
                raise GroupNoticeError("invalid_challenge")
            self._bind(db, *row, cid, name)
            db.execute("DELETE FROM group_challenges WHERE token_hash=?", (digest,))
            return self._groups(db, *row)

    def send(self, source, owner, cid_or_None, request_id, title, text, path, deliver):
        """deliver 返回 accepted、failed 或 unknown；确认请求尚未发出时可返回 retryable。"""
        source, owner = _person(source, owner)
        request_id = _value(request_id, 200)
        cid = None if cid_or_None is None else _value(cid_or_None)
        if not all(isinstance(field, str) for field in (title, text, path)) or not title.strip():
            raise GroupNoticeError("invalid")
        # 指纹使用请求中的目标选项。更换默认群后，旧请求重试仍对应原来那一条。
        digest = _token_hash(json.dumps([cid, title, text, path], ensure_ascii=False, separators=(",", ":")))
        with self._db() as db:
            self._require_enabled(db, source)
            old = db.execute("""SELECT id,digest,status,cid FROM group_dispatches
                                WHERE active=1 AND source=? AND owner=? AND request_id=?""",
                             (source, owner, request_id)).fetchone()
            if old:
                old_id, old_digest, old_status, original_cid = old
                if old_digest != digest:
                    raise GroupNoticeError("conflict")
                if old_status != "retryable":
                    return {"request_id": request_id, "status": old_status, "replayed": True}
                # 上次明确未发出。保留每一次尝试的审计和额度，按最初解析出的目标群重新验绑定。
                cid = original_cid
                db.execute("UPDATE group_dispatches SET active=0 WHERE id=?", (old_id,))
            if cid is None:
                group = db.execute("""SELECT cid FROM group_bindings
                                      WHERE source=? AND owner=? AND is_default=1""", (source, owner)).fetchone()
                if group is None:
                    raise GroupNoticeError("no_default")
                cid = group[0]
            elif not db.execute("SELECT 1 FROM group_bindings WHERE source=? AND owner=? AND cid=?",
                                (source, owner, cid)).fetchone():
                raise GroupNoticeError("unbound")
            now = time.time()
            count = db.execute("SELECT count(*) FROM group_dispatches WHERE source=? AND started>?",
                               (source, now - 600)).fetchone()[0]
            if count >= 30:
                raise GroupNoticeError("rate_limit")
            # 此提交标记投递已经开始，进程在外部调用或写回执时中断，也不会盲目重发。
            row_id = db.execute("""INSERT INTO group_dispatches(source,owner,request_id,digest,cid,started,status)
                                   VALUES(?,?,?,?,?,?,'unknown')""",
                                (source, owner, request_id, digest, cid, now)).lastrowid
        try:
            status = deliver(cid, title, text, path)
        except Exception:
            status = "unknown"
        if status not in ("accepted", "failed", "retryable"):
            status = "unknown"
        else:
            with self._db() as db:
                db.execute("UPDATE group_dispatches SET status=? WHERE id=?", (status, row_id))
        if status == "retryable":
            return {"request_id": request_id, "status": "failed", "replayed": False, "retryable": True}
        return {"request_id": request_id, "status": status, "replayed": False}
