"""广大大正式应用专属只读输出。在中枢主机由 root 单独运行。"""
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hub"))
import core
import dirlists
import employment_source
from hubd import Handler

APP_ID = "ad-account-pool"
SCOPE = "company-employment"
MAX_AGE = 3 * 3600
INPUT_LIMIT = 16 * 1024 * 1024
OUTPUT_NAME = "_gdd_employment.json"
STATE_DIR = Path("/var/lib/mkt-hub")
APPROVAL = Path("/etc/mkt-hub/gdd-employment-grant.json")
SOURCE = STATE_DIR / employment_source.FOLDER
PRIVATE = STATE_DIR / "gdd-employment"
OUTPUT = PRIVATE / "export"


def require_trusted_input(path):
    # 固定根目录，逐级拒绝应用可写的目录、链接和非常规文件。
    for entry in (path, *path.parents):
        info = entry.lstat()
        expected = stat.S_ISREG if entry == path else stat.S_ISDIR
        if not expected(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("输入路径或所有者不正确")
    if path.stat().st_mode & 0o077:
        raise ValueError("授权和在职输入仅允许 root 读")


def read_input(path):
    require_trusted_input(path)
    with path.open("rb") as stream:
        data = stream.read(INPUT_LIMIT + 1)
    if len(data) > INPUT_LIMIT:
        raise ValueError("输入过大")
    return data


def check(condition):
    if not condition:
        raise ValueError("授权或完整性校验失败")


def read_object(raw):
    def unique(pairs):
        result = dict(pairs)
        check(len(result) == len(pairs))
        return result
    return json.loads(raw, object_pairs_hook=unique)


def make_payload(grant, proof, raw, state, now):
    app = state.data["apps"][APP_ID]
    check(grant["approved"] is True and grant["app_id"] == app["id"] == app["slug"] == APP_ID)
    check(app["stage"] == "live" and app["type"] == "python" and app["status"] == "listed")
    check(grant["owner_email"] == app["owner_email"] and core.EMAIL.fullmatch(app["owner_email"]))
    check(type(app["port"]) is int and type(grant["port"]) is int and 1 <= grant["port"] == app["port"] <= 65535)
    check(sum(1 for candidate in state.data["apps"].values() if candidate.get("port") == app["port"]) == 1)
    check(proof["scope"] == SCOPE and proof["complete"] is True and proof["source_id"] == employment_source.SOURCE_ID)
    registry = uuid.UUID(proof["registry_id"])
    check(registry.version == 4 and str(registry) == proof["registry_id"])
    for field in ("source_id", "scope_id"):
        check(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", grant[field]) and grant[field] == proof[field])
    observed = proof["observed_at"]
    check(type(observed) is int and 0 <= now - observed < MAX_AGE)
    check(hashlib.sha256(raw).hexdigest() == proof["sha256"])
    rows = read_object(raw)
    check(isinstance(rows, list) and type(proof["count"]) is int and len(rows) == proof["count"] > 0)
    unmatched = proof["unmatched_count"]
    check(type(unmatched) is int and 0 <= unmatched <= len(rows))
    check(type(proof["company_count"]) is int and proof["company_count"] == len(rows) + unmatched)
    # 离线进程不能核实实时部门继承权限。出现这种配置就整份暂停。
    policy = app.get("perm") or {}
    check(not policy.get("depts") and not app.get("directory") and not app.get("directory_applied"))
    levels = ("edit", "view", "none")
    check(policy.get("default", "edit") in levels)
    check(all(level in levels for level in (policy.get("users") or {}).values()))
    access_context = SimpleNamespace(server=SimpleNamespace(state=state, dept_level=lambda *_: None))
    emails, keys, people = set(), set(), []
    for row in rows:
        fields = {"email", "person_key", "overseas", "job_group"}
        check(isinstance(row, dict) and set(row) in (fields, fields | {"profile"}))
        if "profile" in row:
            profile = row["profile"]
            check(isinstance(profile, dict) and set(profile) == {"name", "title", "department"}
                  and all(isinstance(value, str) and len(value) <= 160 for value in profile.values()))
        email, key = row["email"], row["person_key"]
        check(isinstance(email, str) and email == email.lower() and core.EMAIL.fullmatch(email))
        check(isinstance(key, str))
        identity = uuid.UUID(key)
        check(str(identity) == key and identity.version == 4)
        check(email not in emails and key not in keys)
        check(type(row["overseas"]) is bool and row["job_group"] in ("ua", "ad_planning", "other"))
        emails.add(email)
        keys.add(key)
        people.append(dict(row, hub_editable=Handler.access(access_context, app, email) == "edit",
                           hub_manager=state.is_admin(email) or app["owner_email"] == email))
    return app, dict(schema=1, scope=SCOPE, scope_id=grant["scope_id"], complete=True,
                     observed_at=observed, people=sorted(people, key=lambda p: p["person_key"]))


def prepare_group(folder, group):
    import grp
    folder.mkdir(mode=0o700, exist_ok=True)
    info = folder.lstat()
    check(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022)
    if info.st_gid != grp.getgrnam(group).gr_gid:
        (folder / OUTPUT_NAME).unlink(missing_ok=True)
    shutil.chown(folder, "root", group)
    os.chmod(folder, 0o750)


def withdraw(folder):
    # 目录为本程序独占；同时撤掉崩溃前留在原子替换阶段的副本。
    (folder / OUTPUT_NAME).unlink(missing_ok=True)
    for path in folder.glob(".directory-*"):
        path.unlink()


def synchronize(approval, source, state_path, folder, now):
    try:
        grant = read_object(read_input(approval))
        proof = read_object(read_input(source / "attestation.json"))
        raw = read_input(source / "rows.json")
        require_trusted_input(state_path)
        state = core.State(state_path)
        app, payload = make_payload(grant, proof, raw, state, now)
        marker = folder.parent / ".gdd-employment-watermark.json"
        batch = {key: proof[key] for key in ("source_id", "scope_id", "registry_id", "observed_at", "sha256")}
        previous = read_object(read_input(marker)) if marker.exists() else None
        if previous:
            check(all(batch[key] == previous[key] for key in ("source_id", "scope_id", "registry_id")))
            check(batch["observed_at"] > previous["observed_at"] or batch == previous)
        if batch != previous:
            dirlists.atomic_json(marker, batch)
        group = core.app_user(app)
        prepare_group(folder, group)
        for pending in folder.glob(".directory-*"):
            pending.unlink()
        target = folder / OUTPUT_NAME
        if target.exists() and read_object(target.read_bytes()) == payload:
            return True
        dirlists.atomic_json(target, payload, group)
        return True
    except (ValueError, TypeError, KeyError, AttributeError, OSError, RuntimeError):
        withdraw(folder)
        return False


def main():
    import fcntl
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true", help="持续复核授权、证据和文件")
    parser.add_argument("--withdraw", action="store_true", help="停用时撤下专属输出")
    options = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("需要 root")
    with (PRIVATE / ".gdd-employment.lock").open("a") as lock:
        # 只允许一个写者；撤权后旧进程不能把已读取的旧批次覆盖回来。
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if options.withdraw:
            withdraw(OUTPUT)
            return 0
        while True:
            ok = synchronize(APPROVAL, SOURCE, STATE_DIR / "state.json", OUTPUT, int(time.time()))
            if not options.watch:
                return 0 if ok else 1
            time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
