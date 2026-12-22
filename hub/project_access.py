"""同一作者、同一 slug 的内测和正式版共用功能申请和有效授权。"""
import copy
import hashlib
import core
from group_endpoints import notice_group

KINDS = ("shares", "directory")


def revisions(data, app):
    """同项目两版共用版本。资料目录变化、同类申请或授权变化都会使旧表单失效。"""
    key = core.share_key(app)
    versions = data.get("project_access_revisions", {}).get(key, {})
    catalog = data.get("access_catalog_revisions", {})
    return {field: hashlib.sha256(
        f"{key}|{field}|{versions.get(field, '')}|{catalog.get(field, '')}".encode()
    ).hexdigest() for field in KINDS}


def check_revision(data, app, field, expected):
    if expected != revisions(data, app)[field]:
        raise ValueError("申请、授权或资料范围已变化，请刷新页面后再操作。")


def advance(data, key, fields=KINDS):
    # 版本独立于批准记录，撤回后也保留。不能用秒级时间或当前状态判断旧表单。
    changes = {field: core.new_rev() for field in fields}
    if not changes:
        return
    # 按项目保存一份，个人版更新时无需改写正式版。保留原字典供保存失败时回滚。
    versions = data.get("project_access_revisions", {})
    data["project_access_revisions"] = {**versions, key: {**versions.get(key, {}), **changes}}


def catalog_changed(data, field):
    data.setdefault("access_catalog_revisions", {})[field] = core.new_rev()


def promoted_declarations(lab, previous, field):
    """只继承两版发布包的声明。作者在线申请和管理员直接开通分别由各自的记录维护。"""
    source = "declared_" + field
    return list(dict.fromkeys(sid for app in (lab, previous) if app for sid in app.get(source, [])))


def merge(data, peers, incoming=None):
    """合并两版声明并保留各自来源。已有项目授权对两版生效，不新增授权或恢复撤权。"""
    peers = [p for p in peers if p.get("type") in core.SHARE_KINDS]
    if not peers:
        return []
    key = core.share_key(peers[0])
    manual = data.get("project_requests", {}).get(key, {})
    changed = []
    declared = incoming.pop("request_fields", []) if incoming else []
    for field in KINDS:
        source = "declared_" + field
        union = dict.fromkeys(manual.get(field, {}))
        # 管理员手动开通只在有效期内加入运行范围，不能伪装成作者申请。
        prefix = "share" if field == "shares" else "directory"
        grants = data.get(prefix + "_grants", {}).get(key, {})
        direct = dict.fromkeys(sid for sid, entry in grants.items() if entry.get("direct"))
        union.update(direct)
        for p in peers:
            if p is incoming and field in declared:
                p[source] = list(p.get(field) or [])
            elif source not in p:
                p[source] = [sid for sid in p.get(field) or [] if sid not in direct]
            union.update(dict.fromkeys(p[source]))
        for p in peers:
            if p.get(field) != list(union):
                p[field] = list(union)
                changed.append(p["id"])
    return list(dict.fromkeys(changed))


def open_resources(server, app, actor, field, req):
    """管理员一次确认一个项目的一组只读资料。调用方已校验管理员和 CSRF，并持有 LOCK。"""
    data = server.state.data
    key = core.share_key(app)
    if (field not in KINDS or not app.get("owner_email") or not app.get("slug") or app.get("status") == "removed"
            or app.get("type") not in core.SHARE_KINDS or req.get("project") != key):
        raise ValueError("项目已变化或没有可用后台，请刷新后再试。")
    check_revision(data, app, field, req.get("expected_revision"))
    selected = req.get("resources")
    if not isinstance(selected, list) or not selected or not all(isinstance(i, str) and i for i in selected):
        raise ValueError("请选择要开通的资料。")
    ids = server.share_instances(key)
    peers = [data["apps"][i] for i in ids]
    share = field == "shares"
    catalog = data.get("share_libs" if share else "dirlists", {})
    prefix = "share" if share else "directory"
    approved = prefix + "_grants"
    chosen = list(dict.fromkeys(selected))
    requested = {sid for p in peers if p.get("type") in core.SHARE_KINDS for sid in p.get(field, [])}
    for sid in chosen:
        if sid not in catalog or (share and not catalog[sid].get("enabled")):
            raise ValueError("所选资料已停用或不存在，请刷新后重新选择。")
        if sid in data.get(approved, {}).get(key, {}):
            raise ValueError("授权状态已变化，请刷新后重新选择。")
    save_decision(server, app, field, {sid: dict(by=actor, at=core.now(), direct=sid not in requested)
                                       for sid in chosen})
    return {"ok": True, "message": f"已开通 {len(chosen)} 项只读权限" + ("" if server.dry else "，正在生效")}


def save_decision(server, app, field, changes):
    """持锁且校验版本后，将批准、拒绝或撤回（None）和新版本一起保存。"""
    data, key = server.state.data, core.share_key(app)
    ids = server.share_instances(key)
    peers = [data["apps"][i] for i in ids]
    prefix = "share" if field == "shares" else "directory"
    approved, rejected = prefix + "_grants", prefix + "_denied"
    snapshot = {name: data.get(name) for name in (approved, rejected, "project_access_revisions")}
    original = copy.deepcopy(peers)
    try:
        grants = dict(data.get(approved, {}).get(key, {}))
        denied = dict(data.get(rejected, {}).get(key, {}))
        for sid, record in changes.items():
            if record is None:
                grants.pop(sid, None)
            elif "reason" in record:
                denied[sid] = record
                grants.pop(sid, None)
            else:
                grants[sid] = record
                denied.pop(sid, None)
        for name, entries in ((approved, grants), (rejected, denied)):
            data[name] = dict(data.get(name, {}))
            if entries:
                data[name][key] = entries
            else:
                data[name].pop(key, None)
        merge(data, peers)
        advance(data, key, [field])
        server.share_sync(ids)
    except Exception:
        for name, previous in snapshot.items():
            if previous is None:
                data.pop(name, None)
            else:
                data[name] = previous
        for current, previous in zip(peers, original):
            current.clear()
            current.update(previous)
        raise


def forget_resource(data, prefix, sid):
    """资料删除后同步移除直接开通的运行范围，避免原编号重新登记时出现虚假申请。"""
    affected = set()
    for field in (prefix + "_grants", prefix + "_denied"):
        records = data.get(field, {})
        for key in list(records):
            if records[key].pop(sid, {}).get("direct"):
                affected.add(key)
            if not records[key]:
                del records[key]
    if affected:
        groups = {key: [] for key in affected}
        for app in data["apps"].values():
            key = core.share_key(app)
            if key in groups:
                groups[key].append(app)
        for peers in groups.values():
            merge(data, peers)


def migrate(data):
    groups = {}
    for app in data["apps"].values():
        if app.get("owner_email") and app.get("slug"):
            groups.setdefault(core.share_key(app), []).append(app)
    changed = []
    for key, peers in groups.items():
        # 旧上架逻辑把运行范围复制给正式版声明。仅在有直接开通记录时纠正，保留内测包的真实声明。
        corrected = set()
        for app in peers:
            if (app.get("stage") != "live" or not app.get("approved_at")
                    or key in data.get("project_access_revisions", {})):
                continue
            for field, prefix in (("shares", "share"), ("directory", "directory")):
                grants = data.get(prefix + "_grants", {}).get(key, {})
                source = "declared_" + field
                if any(grants.get(sid, {}).get("direct") for sid in app.get(source, [])):
                    app[source] = [sid for sid in app[source] if not grants.get(sid, {}).get("direct")]
                    corrected.add(field)
        if corrected:
            advance(data, key, corrected)
            changed.extend(p["id"] for p in peers)
        changed.extend(merge(data, peers))
    return list(dict.fromkeys(changed))


def options(data):
    return {"shares": [{"id": i, "name": lib["name"], "enabled": bool(lib.get("enabled"))}
                       for i, lib in sorted(data.get("share_libs", {}).items())],
            "directory": [{"id": i, "name": lib["name"]} for i, lib in sorted(data["dirlists"].items())]}


def backend_keys(apps):
    return {core.share_key(p) for p in apps if p.get("type") in core.SHARE_KINDS}


def resource_status(data, app, backends):
    """预申请只存在项目申请表。不能把它写进纯网页或中转应用的运行配置。"""
    if app.get("type") in core.SHARE_KINDS:
        return dict(shares=core.share_status(data, app), directory=core.directory_status(data, app))
    result = dict(shares=[], directory=[])
    key = core.share_key(app)
    if app.get("type") == "download" or key in backends:
        return result
    requests = data.get("project_requests", {}).get(key, {})
    for kind, prefix, libs in (("shares", "share", "share_libs"), ("directory", "directory", "dirlists")):
        granted = data.get(prefix + "_grants", {}).get(key, {})
        denied = data.get(prefix + "_denied", {}).get(key, {})
        for sid in sorted(set(requests.get(kind, {})) | set(granted)):
            lib = data.get(libs, {}).get(sid)
            if not lib:
                state, text = "missing", "已移除"
            elif kind == "shares" and not lib.get("enabled"):
                state, text = "disabled", "库已停用"
            elif sid in denied:
                state, text = "rejected", "已拒绝：" + denied[sid].get("reason", "")
            elif sid in granted:
                state, text = "approved", "已有授权，待补后台"
            else:
                state, text = "waiting_backend", "待补后台"
            result[kind].append(dict(id=sid, name=lib["name"] if lib else sid, state=state, text=text))
    return result


def notices(server, app, states):
    if app["type"] == "download":
        return {}
    key = notice_group(app)
    requested = server.state.data.get("project_requests", {}).get(core.share_key(app), {}).get("notice", {})
    current = {"group": "on" if server.group_notices.enabled(key) else "off"}
    if key in server.notice_sources(grouped=True):
        current["personal"] = states.get(key, "off")
    return {k: v if v != "off" or k not in requested else requested[k]["state"] for k, v in current.items()}


def decide_notice(state, source, channel, denied=False):
    if not source.startswith("project:"):
        return
    rows = state.data.get("project_requests", {}).get(source[8:], {}).get("notice", {})
    if channel not in rows:
        return
    if denied:
        rows[channel]["state"] = "rejected"
    else:
        rows.pop(channel)
    state.save()


def request(server, app, req):
    data = server.state.data
    if app.get("type") == "download":
        raise core.Refuse("软件不能申请应用权限。")
    key = core.share_key(app)
    ids = server.share_instances(key)
    peers = [data["apps"][i] for i in ids]
    selected = {}
    for field in (*KINDS, "notice"):
        items = req.get(field, [])
        if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
            raise core.Refuse("请选择需要申请的项目。")
        selected[field] = list(dict.fromkeys(items))
    reason = req.get("reason", "")
    if not isinstance(reason, str) or len(reason) > 300 or not any(selected.values()):
        raise core.Refuse("请选择权限，申请理由限 300 字。")
    states = notices(server, app, server.notice_audit.permissions()[0])
    if any(states.get(k) not in ("off", "rejected") for k in selected["notice"]):
        raise core.Refuse("通知权限已变化，请刷新后再试。")
    manual = data.get("project_requests", {}).get(key, {})
    ready = key in backend_keys(peers)
    renew = False
    for field, prefix, libs in (("shares", "share", "share_libs"), ("directory", "directory", "dirlists")):
        if selected[field]:
            versions = req.get("access_revisions")
            check_revision(data, app, field, versions.get(field) if isinstance(versions, dict) else None)
        for sid in selected[field]:
            lib = data.get(libs, {}).get(sid)
            if not lib or (field == "shares" and not lib.get("enabled")):
                raise core.Refuse("所选资料已停用或不存在。")
            # 旧包曾取消声明但管理员保留了批准。作者重新选择时，按现有授权重新核对生效。
            if sid in data.get(prefix+"_grants", {}).get(key, {}):
                if not ready:
                    raise core.Refuse("项目已有此项授权，补上后台版本后再查看。")
                renew = True
            if ((sid in manual.get(field, {}) or any(sid in p.get(field, []) for p in peers))
                    and sid not in data.get(prefix+"_denied", {}).get(key, {})):
                raise core.Refuse("申请状态已变化，请刷新后再试。")
    # 只写申请记录。审批、撤权沿用现有权限检查和生效队列。
    fields = ("project_requests", "share_denied", "directory_denied", "project_access_revisions")
    old = {k: copy.deepcopy(data.get(k, {})) for k in fields}
    updated = copy.deepcopy(peers)
    try:
        requests = data.setdefault("project_requests", {}).setdefault(key, {})
        for field, items in selected.items():
            for sid in items:
                requests.setdefault(field, {})[sid] = dict(at=core.now(), reason=reason.strip(), state="pending")
                if field == "notice":
                    requests[field][sid]["revision"] = core.new_rev()
                if field in KINDS:
                    name = "share_denied" if field == "shares" else "directory_denied"
                    data.get(name, {}).get(key, {}).pop(sid, None)
        merge(data, updated)
        advance(data, key, [field for field in KINDS if selected[field]])
        server.state.save(apps={**data["apps"], **{p["id"]: p for p in updated}})
    except Exception:
        data.update(old)
        raise
    for old_app, new_app in zip(peers, updated):
        old_app.update(new_app)
        data["apps"][old_app["id"]] = old_app
    if renew:
        server.share_sync(ids)
    return selected
