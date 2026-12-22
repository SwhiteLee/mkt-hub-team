"""通讯录名单的可信快照与应用只读文件。调用方按应用串行更新同一目录。"""
from datetime import datetime, timezone
import json
import os
import re
from pathlib import Path
import shutil
import tempfile

import core


def stamp(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def expand(ding, snapshot, departments):
    people, tree, _ = snapshot
    rows = []
    # 钉钉缓存已将同一邮箱的部门合并，邮箱键已转小写。
    for email, p in people.items():
        if not p.get("active", True):
            continue
        paths = {ding.dept_path(d, tree) for d in p["depts"] if ding.under([d], departments, tree)}
        if paths:
            rows.append(dict(name=p["name"], email=email, dept=";".join(sorted(paths)), title=p.get("title", "")))
    return sorted(rows, key=lambda r: (r["dept"], r["name"], r["email"]))


def atomic_json(path, value, group=None):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".directory-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, separators=(",", ":"))
        if group is not None:
            shutil.chown(tmp, "root", group)
            os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


class Catalog:
    """上次成功的快照只给中枢读。进程重启或钉钉断线后仍保留人数基线。"""

    def __init__(self, state_dir, definitions):
        self.root = state_dir / "directory-cache"
        self.items = {}
        for sid, lib in definitions.items():
            path = self.root / (sid + ".json")
            if path.exists():
                cached = json.loads(path.read_text(encoding="utf-8"))
                if cached["depts"] == lib["depts"]:
                    self.items[sid] = cached

    def drop(self, sid):
        self.items.pop(sid, None)
        (self.root / (sid + ".json")).unlink(missing_ok=True)

    def refresh(self, data, ding):
        snap = ding.snapshot
        status = data.setdefault("directory_refresh", {})
        count = sum(p.get("active", True) for p in snap[0].values())
        if not count or 2 * count < status.get("count", 0):
            return "通讯录人数为零或不足上次一半，已保留上次名单"
        warnings = []
        counts = {}
        self.root.mkdir(mode=0o700, exist_ok=True)
        for sid, lib in data["dirlists"].items():
            rows = expand(ding, snap, lib["depts"])
            counts[sid] = len(rows)
            old = self.items.get(sid)
            if not rows or old and 2 * len(rows) < len(old["rows"]):
                warnings.append(sid)
                continue
            item = dict(depts=lib["depts"], rows=rows, updated_at=stamp(snap[2]))
            atomic_json(self.root / (sid + ".json"), item)
            self.items[sid] = item
        status.update(count=count, counts=counts, updated_at=stamp(snap[2]))
        return ("以下名单人数为零或不足上次一半，保留上次结果：" + "、".join(warnings)) if warnings else ""

    def plan(self, data, app):
        return {sid: (data["dirlists"][sid]["name"], self.items.get(sid))
                for sid in core.effective_directory(data, app)}

    def definitions(self, data):
        counts = data.get("directory_refresh", {}).get("counts", {})
        return [dict(lib, id=sid, count=counts.get(sid, len(self.items[sid]["rows"]) if sid in self.items else None))
                for sid, lib in sorted(data["dirlists"].items())]


def app_folder(app):
    aid = app["id"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,95}", aid):
        raise core.Refuse("应用编号不正确")
    return Path(core.DIRECTORY_ROOT) / aid


def installed(app):
    return {path.stem for path in app_folder(app).glob("*.json") if path.stem != "_meta"}


def sync_files(app, plan, changed=None):
    """只删已撤销的文件；原目录保留，运行中进程的绑定一直指向同一个目录。"""
    folder = app_folder(app)
    if not folder.exists() and not plan:
        return
    if not all(core.DIRLIST_ID.fullmatch(s) for s in plan):
        raise core.Refuse("名单编号不正确")
    if plan:
        folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.mkdir(mode=0o700, exist_ok=True)
        group = core.app_user(app)
        shutil.chown(folder, "root", group)
        os.chmod(folder, 0o750)
    # 上次进程可能在 chmod 与 replace 之间退出。撤权时也清掉未完成的副本。
    for tmp in folder.glob(".directory-*"):
        tmp.unlink()
    existing = installed(app)
    removed = existing - plan.keys()
    meta = folder / "_meta.json"
    if removed or not plan:
        meta.unlink(missing_ok=True)
    for sid in removed:
        (folder / (sid + ".json")).unlink()
    if not plan:
        return
    if any(item is None for _, item in plan.values()):
        raise core.Refuse("名单还没有完整的通讯录数据")
    lists = {}
    for sid, (name, item) in plan.items():
        if changed is None or sid in changed or sid not in existing:
            atomic_json(folder / (sid + ".json"), item["rows"], group)
        lists[sid] = dict(name=name, count=len(item["rows"]))
    atomic_json(meta, dict(updated_at=max(item["updated_at"] for _, item in plan.values()), lists=lists), group)
