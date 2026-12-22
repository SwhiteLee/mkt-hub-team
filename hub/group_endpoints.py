"""HTTP adapters for developer-owned DingTalk groups. The store owns authorization and deduplication."""
import json
import re
import secrets
import urllib.parse

import activity
import core
import dingtalk
from group_notices import GroupNoticeError


def notice_group(app):
    return "project:" + core.share_key(app)


def sources(state):
    result = {}
    for app in state.data["apps"].copy().values():
        if app.get("type") == "download":
            continue
        source = notice_group(app)
        if source not in result or app["stage"] == "live":
            result[source] = app["name"]
    return result


def _error(handler, status, message):
    return handler.json({"ok": False, "message": message}, status)


def _body(handler, limit):
    if int(handler.headers.get("Content-Length") or 0) < 0:
        raise GroupNoticeError("invalid")
    data = json.loads(handler.body(limit))
    if not isinstance(data, dict):
        raise GroupNoticeError("invalid")
    return data


def _fields(data, allowed):
    if data.keys() - allowed:
        raise GroupNoticeError("invalid")


def _available(srv):
    return srv.ding is not None and srv.ding_mode == "on"


def _publisher(srv, app, owner):
    current = srv.state.app(app["id"])
    return (current is app and current.get("owner_email") == owner
            and bool((srv.state.person(owner) or {}).get("can_publish")))


def _send(handler, app, cid, request_id, title, text, path):
    srv = handler.server
    owner, source = app["owner_email"], notice_group(app)
    if not _publisher(srv, app, owner):
        return _error(handler, 403, "应用开发者已没有发布权限")
    denied = None

    def deliver(group, title, text, path):
        nonlocal denied
        if not _available(srv):
            denied = (503, "钉钉群消息服务尚未启用")
            return "retryable"
        try:
            staff = srv.ding.userid(owner)
            allowed = srv.still_allowed(owner)
        except (OSError, ValueError):
            denied = (503, "暂时无法核验开发者的在职身份")
            return "retryable"
        if not isinstance(staff, str) or not staff.strip() or not allowed:
            denied = (403, "无法核验开发者的在职身份或访问权限")
            return "retryable"
        # 身份查询可能等待网络。结束后紧贴投递复核撤权和发布资格。
        if not _publisher(srv, app, owner) or not srv.group_notices.enabled(source):
            denied = (403, "应用群消息或开发者发布权限已关闭")
            return "retryable"
        try:
            accepted = srv.ding.send_group_card(group, title, text, srv.main_origin + path)
        except dingtalk.NotificationNotSent:
            denied = (503, "钉钉请求尚未发出，请稍后使用同一请求号重试")
            return "retryable"
        if accepted is True:
            return "accepted"
        return "failed" if accepted is False else "unknown"

    receipt = srv.group_notices.send(source, owner, cid, request_id, title, text, path, deliver)
    if denied:
        code, message = denied
        return handler.json({"ok": False, "message": message, **receipt}, code)
    message = {"accepted": "钉钉已受理，请到目标群查看", "failed": "群消息未能发送，请检查机器人状态",
               "unknown": "未取得明确回执，请核对目标群"}[receipt["status"]]
    return handler.json({"ok": receipt["status"] == "accepted", "message": message, **receipt})


def _native_picker(app):
    return app.get("id") == "ai-weekly" and app.get("stage") == "live"


def _group_list(handler, app, owner):
    store = handler.server.group_notices
    source = notice_group(app)
    data = store.list_groups(source, owner)
    return handler.json({"ok": True, "enabled": store.enabled(source), "native_picker": _native_picker(app), "default_id": data["default_cid"],
                         "groups": [{"id": row["cid"], "name": row["name"]} for row in data["groups"]]})


def mine(handler, query, write=False):
    me = handler.me()
    if not me:
        return _error(handler, 401, "请先登录")
    owner = me["email"]
    srv = handler.server
    app = srv.state.app(query.get("app"))
    if not app or app.get("owner_email") != owner:
        return _error(handler, 403, "只能管理自己发布的应用")
    if app.get("type") == "download":
        return _error(handler, 403, "下载包不支持群通知")
    if not _publisher(srv, app, owner):
        return _error(handler, 403, "当前账号已没有发布权限")
    if not write:
        return _group_list(handler, app, owner)
    if not secrets.compare_digest(handler.headers.get("X-CSRF", ""), me["csrf"]):
        return _error(handler, 403, "请刷新页面后重试")
    try:
        data = _body(handler, 4096)
        if handler.management_closed():
            return
        if data.get("app", app["id"]) != app["id"]:
            raise GroupNoticeError("invalid")
        source = notice_group(app)
        store = srv.group_notices
        if not store.enabled(source):
            raise GroupNoticeError("disabled")
        action = data.get("action")
        if action in ("picker_config", "bind_selected"):
            if not _native_picker(app):
                return _error(handler, 403, "此应用尚未开放原生选群试点")
            if not _available(srv):
                return _error(handler, 503, "钉钉群消息服务尚未启用")
            if action == "picker_config":
                _fields(data, {"action", "app", "url"})
                url = data.get("url")
                origin = srv.admin_origin if handler.is_admin_host() else srv.main_origin
                if not isinstance(url, str) or len(url) > 2048:
                    raise GroupNoticeError("invalid")
                page = urllib.parse.urlsplit(url)
                if (f"{page.scheme}://{page.netloc}" != origin or page.path not in ("/hub/me", "/hub/me/")
                        or page.fragment or any(ord(char) < 32 or char == chr(92) for char in url)):
                    raise GroupNoticeError("invalid")
                try:
                    config = srv.ding.picker_config(url)
                except (OSError, ValueError):
                    return _error(handler, 503, "钉钉网页选群凭证不可用，请联系中枢管理员")
                return handler.json({"ok": True, "config": config})
            _fields(data, {"action", "app", "chat_id", "group_id"})
            chat, cid = data.get("chat_id"), data.get("group_id")
            if (not isinstance(chat, str) or not re.fullmatch(r"[A-Za-z0-9_+=/-]{1,512}", chat)
                    or not isinstance(cid, str) or not re.fullmatch(r"cid[A-Za-z0-9_+=/-]{1,509}", cid)):
                raise GroupNoticeError("invalid")
            try:
                staff = me.get("ding_uid") or srv.ding.userid(owner)
                if not isinstance(staff, str) or not staff.strip():
                    return _error(handler, 403, "请使用本人企业钉钉账号登录")
                name = srv.ding.verified_group_name(chat, cid, staff)
            except ValueError as err:
                return _error(handler, 409, str(err) + "，接收群尚未添加。")
            if handler.management_closed():
                return
            if not _publisher(srv, app, owner) or not srv.still_allowed(owner):
                return _error(handler, 403, "当前账号已没有应用管理权限")
            store.bind(source, owner, cid, name)
            return handler.json({"ok": True, "name": name})
        if action == "bind":
            _fields(data, {"action", "app"})
            if not _available(srv) or not srv.group_stream or not srv.group_stream.available():
                return _error(handler, 503, "群机器人尚未连接中枢，请联系管理员")
            staff = me.get("ding_uid")
            if not staff:
                try:
                    staff = srv.ding.userid(owner)
                except (OSError, ValueError):
                    return _error(handler, 503, "暂时无法核验钉钉员工身份")
            if not isinstance(staff, str) or not staff.strip():
                return _error(handler, 403, "无法核验你的钉钉员工身份，请用企业钉钉登录")
            if handler.management_closed():
                return
            if not _publisher(srv, app, owner):
                return _error(handler, 403, "当前账号已没有发布权限")
            return handler.json({"ok": True, **store.issue_challenge(source, owner, staff)})
        if action == "default":
            _fields(data, {"action", "app", "group_id"})
            store.set_default(source, owner, data.get("group_id"))
            return handler.json({"ok": True})
        if action == "test":
            _fields(data, {"action", "app", "group_id", "request_id"})
            cid = data.get("group_id")
            if not isinstance(cid, str) or not cid:
                raise GroupNoticeError("invalid")
            return _send(handler, app, cid, data.get("request_id"), "群通知测试",
                         "开发者已为本应用发送测试消息。", core.url_path(app))
        raise GroupNoticeError("invalid")
    except GroupNoticeError as err:
        return _error(handler, err.http_status, str(err))
    except (ValueError, core.Refuse, RecursionError):
        return _error(handler, 400, "群通知请求格式不正确")


def _app_path(path, base):
    if not isinstance(path, str) or not path.startswith(base) or any(ord(c) < 32 for c in path):
        raise GroupNoticeError("invalid")
    target = urllib.parse.unquote(urllib.parse.urlsplit(path).path)
    if (not target.startswith(base) or "\\" in target or any(c in target for c in ("\r", "\n", "\0"))
            or any(part in (".", "..") for part in target.split("/"))):
        raise GroupNoticeError("invalid")
    path.encode("utf-8")
    return path


def runtime(handler):
    if (handler.client_address[0] != "127.0.0.1"
            or any(h in handler.headers for h in ("X-Real-IP", "X-Forwarded-For", "Forwarded"))):
        return _error(handler, 403, "只收服务器上的应用直接调用")
    srv = handler.server
    who = activity.peer_user(handler.client_address[1], srv.server_address[1])
    match = re.fullmatch(r"mktapp([0-9]{1,5})", who or "")
    apps = list(srv.state.data["apps"].values())
    app = next((app for app in apps if app.get("port") == int(match[1])), None) if match else None
    if not app or app.get("type") == "download" or not app.get("owner_email"):
        return _error(handler, 403, "无法核实已发布应用的身份")
    try:
        data = _body(handler, 20_000)
        _fields(data, {"request_id", "title", "text", "path", "group_id"})
        title, text = data.get("title", "通知"), data.get("text", "")
        if (not isinstance(title, str) or not title.strip() or len(title) > 60
                or not isinstance(text, str) or len(text) > 1000):
            raise GroupNoticeError("invalid")
        base = core.url_path(app)
        path = _app_path(data.get("path", base), base)
        return _send(handler, app, data.get("group_id"), data.get("request_id"), title, text, path)
    except GroupNoticeError as err:
        return _error(handler, err.http_status, str(err))
    except (ValueError, core.Refuse, RecursionError):
        return _error(handler, 400, "请求或应用链接不正确")
