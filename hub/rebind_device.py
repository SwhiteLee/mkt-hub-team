"""One approved recovery device across both versions. No browser session issuer."""
import base64
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import sqlite3
import subprocess
import threading
import time
import urllib.parse
from collections import deque
from contextlib import closing
from pathlib import Path

import core

DEVICE = "/hub/device/rebind"
ADMIN = "/admin/api/rebind-devices"
APP = "ad-account-pool"
SCOPE = dict(v=1, app=APP, hub_stage="live", pool_env="lab",
             scope="pool.rebind.recovery", account_ids=[19])
ELIGIBLE = "eligible_guangdada"
MAINTENANCE = "pool.rebind.maintenance"
MAINTENANCE_ACTIONS = ("enable_maintenance", "disable_maintenance")
SCOPES = {1: SCOPE, 2: dict(v=2, app=APP, hub_stage="live", pool_env="lab",
                           scope="pool.rebind.recovery", account_scope=ELIGIBLE)}
TABLES = {1: "grants", 2: "grants_v2"}
MAX_BYTES = 128 * 1024
TEST_DEVICE = "16c81c94fb8891d337d17bc65d072f17c41f084fbcf06c4bab2a941a34c37303"
TEST_KEY_HASH = "080998be39ef7f7c93775fad9531497d04a81ba77127f23c93edbe47f9342461"
NODE = Path(r"C:\Program Files\nodejs\node.exe" if os.name == "nt" else "/usr/bin/node")
VERIFY = Path(__file__).with_name("rebind_verify.mjs")
SIGNATURE_SLOTS = threading.BoundedSemaphore(3)
REGISTRATIONS = deque()
RATE_LOCK = threading.Lock()
# Revocation serializes with dispatch, not with the remote transaction. An
# accepted write can finish after an HTTP timeout. Never retry an unknown result.
DISPATCH = threading.Lock()


class Denied(Exception):
    def __init__(self, status=403, error="forbidden"):
        super().__init__(error)
        self.status, self.error = status, error


def require(ok, status=400, reason="invalid"):
    if not ok:
        raise Denied(status, reason)


def encode(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def decode(value, size=None):
    require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", value))
    data = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    require(encode(data) == value and (size is None or len(data) == size))
    return data


def sha(data):
    return hashlib.sha256(data).hexdigest()


def packed(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def parse(raw):
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    require(type(obj) is dict)
    packed(obj)  # reject lone surrogates and non-finite numbers, including nested input
    return obj


def hex_id(value, size=32):
    return isinstance(value, str) and len(value) == size and re.fullmatch("[0-9a-f]+", value)


def verify(public, payload, signature, version=1):
    decode(signature, 64)
    if not SIGNATURE_SLOTS.acquire(blocking=False):
        raise Denied(429, "busy")
    try:
        result = subprocess.run([str(NODE), str(VERIFY)], executable=str(NODE), timeout=4,
                                input=packed([public, payload, signature, version]),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                env={k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ})
        if result.returncode not in (0, 2):
            raise Denied(503, "unavailable")
        return result.returncode == 0
    finally:
        SIGNATURE_SLOTS.release()


def dedicated_admin_site(server):
    # Existing split deployments already use the separate management site.
    if server.state.data["admin_split"]:
        return True
    admin = urllib.parse.urlsplit(server.admin_origin)
    main = urllib.parse.urlsplit(server.main_origin)
    return (admin.scheme == main.scheme == "https" and admin.netloc == server.admin_host
            and bool(admin.hostname and main.hostname)
            and admin.hostname.rstrip(".") != main.hostname.rstrip("."))


def device_channel(server):
    return dedicated_admin_site(server) and (
        server.state.data["admin_split"] or os.environ.get("MKT_POOL_REBIND_ADMIN_ONLY") == "1")


def config(server):
    key = os.environ.get("MKT_POOL_REBIND_BRIDGE_KEY_HEX", "")
    if (not device_channel(server) or os.environ.get("MKT_POOL_REBIND_ENABLED") != "1"
            or not hex_id(key, 64)
            or not NODE.is_file() or not VERIFY.is_file() or key == "0" * 64):
        return None
    key = bytes.fromhex(key)
    if not server.dry and sha(key) == TEST_KEY_HASH:
        return None
    return key


def management_available(server):
    # An existing grant must remain revocable with both device switches off.
    return bool(config(server) or (dedicated_admin_site(server)
                                   and (server.state_dir / "rebind-device.sqlite3").is_file()))


def target(handler, owner):
    srv = handler.server
    with core.STATE_LOCK:
        app = srv.state.app(APP)
        if not (owner == core.OWNER_ADMIN and srv.state.is_admin(owner) and srv.still_allowed(owner)
                and device_channel(srv) and app and app.get("id") == app.get("slug") == APP
                and app.get("stage") == "live" and app.get("status") == "listed"
                and app.get("type") == "python" and not app.get("personal")
                and app.get("owner_email") == owner and handler.access(app, owner) == "edit"
                and type(app.get("port")) is int and 1024 <= app["port"] <= 65535
                and (srv.dry or app["port"] in core.PORTS)):
            raise Denied()
        return app["port"]


def database(server):
    path = server.state_dir / "rebind-device.sqlite3"
    db = sqlite3.connect(path, timeout=3)
    db.row_factory = sqlite3.Row
    try:
        os.chmod(path, 0o600)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS grants(
                id TEXT PRIMARY KEY, device TEXT UNIQUE, pub TEXT, status TEXT,
                owner TEXT, created INTEGER, expires INTEGER, ticket_hash TEXT, ticket_exp INTEGER);
            -- Keep v1's schema intact. A rolled-back v1 process cannot load v2
            -- approvals or treat them as pending requests for account 19.
            CREATE TABLE IF NOT EXISTS grants_v2(
                id TEXT PRIMARY KEY, device TEXT UNIQUE, pub TEXT, status TEXT,
                owner TEXT, created INTEGER, expires INTEGER, ticket_hash TEXT, ticket_exp INTEGER,
                protocol INTEGER NOT NULL CHECK(protocol=2),
                account_scope TEXT NOT NULL CHECK(account_scope='eligible_guangdada'));
            -- Ignore pre-release maintenance_grants: no per-approval identifier.
            CREATE TABLE IF NOT EXISTS maintenance_rounds(
                grant_id TEXT PRIMARY KEY, device TEXT NOT NULL, owner TEXT NOT NULL,
                round_id TEXT NOT NULL UNIQUE CHECK(round_id<>grant_id));
            CREATE TEMP VIEW device_grants AS
                SELECT *, 1 AS protocol, 'account_19' AS account_scope FROM grants
                UNION ALL SELECT * FROM grants_v2;
            CREATE TABLE IF NOT EXISTS nonces(
                device TEXT, nonce TEXT, expires INTEGER, PRIMARY KEY(device,nonce));
            CREATE INDEX IF NOT EXISTS nonce_expiry ON nonces(expires);
            CREATE TABLE IF NOT EXISTS audit(
                at INTEGER, device TEXT, grant_id TEXT, op TEXT, outcome TEXT, actor TEXT);
        """)
        return db
    except BaseException:
        db.close()
        raise


def audit(db, row, op, outcome, actor):
    db.execute("INSERT INTO audit VALUES (?,?,?,?,?,?)",
               (int(time.time()), row["device"], row["id"], op, str(outcome), actor))


def consume(db, req, now):
    db.execute("DELETE FROM nonces WHERE expires<=?", (now,))
    try:
        db.execute("INSERT INTO nonces VALUES (?,?,?)", (req["device"], req["nonce"], now + 180))
    except sqlite3.IntegrityError:
        raise Denied(409, "replay") from None


def account_id(value):
    return type(value) is int and 0 < value < 2**53


def validate_input(op, data, version):
    require(type(data) is dict)
    if op == "register":
        require(set(data) == {"public_key"})
    elif op in ("read", "renew"):
        require(not data)
    elif op == "claim":
        require(set(data) <= {"account_id", "request_id", "retry", "registered_ids"}
                and account_id(data.get("account_id")) and hex_id(data.get("request_id"))
                and type(data.get("retry", False)) is bool)
        target_id = data["account_id"]
        ids = data.get("registered_ids", [target_id])
        require(type(ids) is list and 1 <= len(ids) <= 500 and all(map(account_id, ids))
                and target_id in ids and len(set(ids)) == len(ids))
        if version == 1:
            require(ids == [19])
    else:
        require(hex_id(data.get("job_id")))
        extra = set(data) - {"job_id"}
        if op == "cancel":
            require(not extra)
        elif op == "heartbeat":
            require(extra <= {"verification"} and type(data.get("verification", False)) is bool)
        elif op == "fail":
            require(extra == {"reason"} and data["reason"] in ("login_rejected", "identity_mismatch", "save_rejected"))
        elif op == "save":
            require(extra == {"identity", "bundle"} and isinstance(data["identity"], str)
                    and type(data["bundle"]) is dict and set(data["bundle"]) == {"cookies"}
                    and type(data["bundle"]["cookies"]) is list and len(data["bundle"]["cookies"]) == 1)
        else:
            raise Denied()


def fresh_time(req):
    now = time.time()
    require(type(req["ts"]) is int and abs(req["ts"] - now) <= 60, 401, "expired")
    return int(now)


def signed_message(db, outer, dry):
    require(set(outer) == {"payload", "signature"})
    data = decode(outer["payload"])
    req = parse(data)
    version = req.get("v")
    require(type(version) is int and version in SCOPES)
    scope = SCOPES[version]
    maintenance = version == 2 and req.get("scope") == MAINTENANCE
    if maintenance:
        scope = dict(scope, scope=MAINTENANCE)
    require(set(req) == set(scope) | {"device", "grant", "ts", "nonce", "operation", "input", "ticket"})
    require(all(packed(req[k]) == packed(v) for k, v in scope.items()))
    fresh_time(req)
    decode(req["nonce"], 16)
    device, op = req["device"], req["operation"]
    require(hex_id(device, 64) and (dry or device != TEST_DEVICE))
    validate_input(op, req["input"], version)
    if maintenance:
        require(op in ("read", "claim", "heartbeat", "save", "fail", "cancel"))
        if op == "claim":
            require("registered_ids" in req["input"] and not req["input"].get("retry"))
    if op == "register":
        require(req["grant"] == req["ticket"] == "")
        public = req["input"]["public_key"]
        der = decode(public, 44)
        require(der.startswith(bytes.fromhex("302a300506032b6570032100")) and sha(der) == device)
        with RATE_LOCK:
            now = time.monotonic()
            while REGISTRATIONS and REGISTRATIONS[0] <= now - 60:
                REGISTRATIONS.popleft()
            require(len(REGISTRATIONS) < 30, 429, "busy")
            REGISTRATIONS.append(now)
    else:
        require(hex_id(req["grant"]))
        if op == "renew":
            require(req["ticket"] == "")
        else:
            decode(req["ticket"], 32)
        row = get_grant(db, req)
        if not row:
            raise Denied()
        public = row["pub"]
    if not verify(public, outer["payload"], outer["signature"], version):
        raise Denied()
    return req, sha(data)


def get_grant(db, req):
    if req["scope"] == MAINTENANCE:
        # The signed grant is a maintenance round, never a main grant. Find
        # the signing key by device, then check the live round under DISPATCH.
        return db.execute("SELECT * FROM grants_v2 WHERE device=? AND account_scope=?",
                          (req["device"], req["account_scope"])).fetchone()
    return db.execute("""SELECT * FROM device_grants WHERE id=? AND device=?
                         AND protocol=? AND account_scope=?""",
                      (req["grant"], req["device"], req["v"], req.get("account_scope", "account_19"))).fetchone()


def register(db, req, now):
    device = req["device"]
    for table in TABLES.values():
        db.execute(f"DELETE FROM {table} WHERE status='pending' AND expires<=?", (now,))
    row = db.execute("SELECT * FROM device_grants WHERE device=?", (device,)).fetchone()
    if row and row["protocol"] != req["v"]:
        raise Denied()
    if row and row["status"] == "revoked":
        raise Denied(403, "revoked")
    if not row:
        require(db.execute("SELECT count(*) FROM device_grants WHERE status='pending'").fetchone()[0] < 24, 429, "busy")
        values = (secrets.token_hex(16), device, req["input"]["public_key"], now, now + 600)
        if req["v"] == 2:
            db.execute("INSERT INTO grants_v2 VALUES (?,?,?,'pending','',?,?,NULL,0,2,?)", (*values, ELIGIBLE))
        else:
            db.execute("INSERT INTO grants VALUES (?,?,?,'pending','',?,?,NULL,0)", values)
        row = db.execute("SELECT * FROM device_grants WHERE id=?", (values[0],)).fetchone()
        audit(db, row, "register", "pending", "")
    return dict(ok=True, grant=row["id"], device=device, expires_at=row["expires"], admin_path="/admin/")


def bridge_envelope(obj, key):
    payload = encode(packed(obj))
    prefix = {1: "MKT-BRIDGE-V1.", 2: "MKT-BRIDGE-V2."}[obj["v"]]
    mac = hmac.digest(key, (prefix + payload).encode("ascii"), "sha256").hex()
    return dict(payload=payload, mac=mac)


def forward(port, obj, key):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        conn.request("POST", "/api/internal/rebind_worker", packed(bridge_envelope(obj, key)),
                     {"Content-Type": "application/json", "Connection": "close"})
        response = conn.getresponse()
        raw = response.read(MAX_BYTES + 1)
        require(len(raw) <= MAX_BYTES and response.status in (200, 400, 401, 403, 404, 409, 429, 503)
                and response.headers.get_content_type() == "application/json", 503, "unavailable")
        obj = parse(raw)
        return obj, response.status
    except (ValueError, Denied, RecursionError, http.client.HTTPException, OSError):
        raise Denied(503, "unavailable") from None
    finally:
        conn.close()


def maintenance_grant(db, row):
    if row["protocol"] != 2 or row["status"] != "approved":
        return None
    current = db.execute("SELECT round_id FROM maintenance_rounds WHERE grant_id=? AND device=? AND owner=?",
                         (row["id"], row["device"], row["owner"])).fetchone()
    return current["round_id"] if current else None


def device_request(h, db, outer, key):
    req, digest = signed_message(db, outer, h.server.dry)
    op, device = req["operation"], req["device"]
    maintenance = req["scope"] == MAINTENANCE
    audit_op = "maintenance." + op if maintenance else op
    with DISPATCH:
        with db:
            db.execute("BEGIN IMMEDIATE")
            now = fresh_time(req)
            consume(db, req, now)
        if op == "register":
            target(h, core.OWNER_ADMIN)
            with db:
                db.execute("BEGIN IMMEDIATE")
                return register(db, req, fresh_time(req)), 200
        row = get_grant(db, req)
        if not row:
            raise Denied()
        owner = row["owner"]
        try:
            if row["status"] != "approved":
                reason = "pending" if row["status"] == "pending" and now < row["expires"] else "revoked"
                raise Denied(403, reason)
            port = target(h, owner)
            with db:
                # Both the permission check and the SQLite writer may have waited.
                db.execute("BEGIN IMMEDIATE")
                now = fresh_time(req)
                if op == "renew":
                    ticket = secrets.token_urlsafe(32)
                    db.execute(f"UPDATE {TABLES[row['protocol']]} SET ticket_hash=?,ticket_exp=? WHERE id=?",
                               (sha(ticket.encode()), now + 300, row["id"]))
                    audit(db, row, op, "ok", owner)
                    reply = dict(ok=True, ticket=ticket, expires_at=now + 300)
                    current = maintenance_grant(db, row)
                    if current:
                        reply.update(maintenance_enabled=True, maintenance_grant=current)
                    return reply, 200
                if maintenance:
                    require(maintenance_grant(db, row) == req["grant"], 403, "maintenance_disabled")
                if now >= row["ticket_exp"] or not hmac.compare_digest(row["ticket_hash"] or "", sha(req["ticket"].encode())):
                    raise Denied(401, "expired")
                audit(db, row, audit_op, "dispatch", owner)
            now = fresh_time(req)
            require(now < row["ticket_exp"], 401, "expired")
            envelope = dict(SCOPES[row["protocol"]], scope=req["scope"], device=device,
                            grant=req["grant"], owner=owner, ts=now,
                            nonce=secrets.token_urlsafe(16), operation=op, input=req["input"], request_sha256=digest)
            result, status = forward(port, envelope, key)
            with db:
                audit(db, row, audit_op, status, owner)
            return result, status
        except Denied as err:
            with db:
                audit(db, row, audit_op, err.error, owner)
            raise


def manage(h, db, data):
    action = data.get("action")
    require(action in ("list", "approve", "revoke", *MAINTENANCE_ACTIONS))
    with DISPATCH, core.STATE_LOCK, h.server.sessions.lock, db:
        user = h.me()
        if not user or user["email"] != core.OWNER_ADMIN or not h.server.state.is_admin(user["email"]):
            raise Denied()
        if h.headers.get_all("X-CSRF") != [user["csrf"]]:
            raise Denied()
        owner = user["email"]
        now = int(time.time())
        if action == "list":
            require(set(data) == {"action"})
            rows = db.execute("""SELECT id,device,status,created,expires,protocol,account_scope,owner FROM device_grants
                WHERE status='approved' OR (status='pending' AND expires>?) ORDER BY created DESC""", (now,))
            devices = []
            for row in rows:
                item = dict(row)
                item["grant"] = item.pop("id")
                del item["owner"]
                if row["protocol"] == 2 and row["status"] == "approved":
                    item["maintenance_enabled"] = bool(maintenance_grant(db, row))
                devices.append(item)
            return dict(ok=True, enabled=bool(config(h.server)), devices=devices), 200
        require(hex_id(data.get("grant")) and hex_id(data.get("device"), 64))
        row = db.execute("SELECT * FROM device_grants WHERE id=? AND device=?", (data["grant"], data["device"])).fetchone()
        require(row and row["status"] != "revoked", 409, "invalid")
        fields = {"action", "grant", "device"}
        if row["protocol"] == 2:
            fields.update(("protocol", "account_scope"))
            require(type(data.get("protocol")) is int and data["protocol"] == 2
                    and data.get("account_scope") == row["account_scope"] == ELIGIBLE)
        require(set(data) == fields)
        table = TABLES[row["protocol"]]
        if action == "approve":
            require(config(h.server) is not None, 503, "unavailable")
            target(h, owner)
            require(row["status"] == "pending" and row["expires"] > now
                    and not db.execute("SELECT 1 FROM device_grants WHERE status='approved'").fetchone(), 409, "invalid")
            db.execute(f"UPDATE {table} SET status='approved',owner=?,expires=0 WHERE id=?", (owner, row["id"]))
        elif action in MAINTENANCE_ACTIONS:
            require(row["protocol"] == 2 and row["status"] == "approved" and row["owner"] == owner,
                    409, "invalid")
            if action == "enable_maintenance":
                require(config(h.server) is not None, 503, "unavailable")
                target(h, owner)
                require(not maintenance_grant(db, row), 409, "invalid")
                db.execute("INSERT INTO maintenance_rounds(grant_id,device,owner,round_id) VALUES(?,?,?,?)",
                           (row["id"], row["device"], owner, secrets.token_hex(16)))
            else:
                db.execute("DELETE FROM maintenance_rounds WHERE grant_id=? AND device=?", (row["id"], row["device"]))
        else:
            if row["protocol"] == 2:
                db.execute("DELETE FROM maintenance_rounds WHERE grant_id=? AND device=?", (row["id"], row["device"]))
            db.execute(f"UPDATE {table} SET status='revoked',ticket_hash=NULL,ticket_exp=0 WHERE id=?", (row["id"],))
        audit(db, row, action, "ok", owner)
        return dict(ok=True), 200


def handle(h, route):
    try:
        key = config(h.server)
        require(key is not None or (route == ADMIN and management_available(h.server)), 503, "unavailable")
        require(h.path == route and h.command == "POST" and not h.headers.get("Transfer-Encoding"))
        if route == ADMIN:
            require(h.is_admin_host() and dedicated_admin_site(h.server), 403, "forbidden")
        else:
            require(h.matches_host(urllib.parse.urlsplit(h.server.main_origin).netloc)
                    and not any(name in h.headers for name in ("Origin", "Authorization", "Cookie"))
                    and not any(name.lower().startswith("x-hub-") for name in h.headers), 403, "forbidden")
        lengths = h.headers.get_all("Content-Length", [])
        require(len(lengths) == 1 and re.fullmatch(r"[1-9][0-9]{0,5}", lengths[0])
                and int(lengths[0]) <= (1024 if route == ADMIN else MAX_BYTES)
                and h.headers.get_content_type() == "application/json")
        data = parse(h.body(MAX_BYTES))
        with closing(database(h.server)) as db:
            result, status = manage(h, db, data) if route == ADMIN else device_request(h, db, data, key)
    except Denied as err:
        result, status = dict(ok=False, error=err.error), err.status
    except (ValueError, RecursionError, TypeError):
        result, status = dict(ok=False, error="invalid"), 400
    except (OSError, sqlite3.Error, subprocess.SubprocessError):
        result, status = dict(ok=False, error="unavailable"), 503
    return h.json(result, status)
