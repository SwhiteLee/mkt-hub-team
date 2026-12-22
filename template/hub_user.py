"""中枢给的“谁在用”——Python 应用直接 import 这个文件用（只用 Python 自带的库）。

    from hub_user import current_user, user_dir, verify_relay

    u = current_user(headers)          # {"email", "name", "role", "owner"}；没登录返回 None
    folder = user_dir(u["email"])      # 这个人自己的数据文件夹（已经建好），每人一份
    if u["role"] == "admin" or u["owner"]: ...   # 管理员或作者才能看的功能

中转应用（程序在发布者电脑上）收到请求时，先验证确实是中枢转来的：
    if not verify_relay(method, path, headers, body, key): 拒绝
key 是“我的发布”页里这个应用的“中转签名钥匙”，放在电脑上的 .env 里（MKT_RELAY_KEY）。

公司 Share 素材（只读，要管理员批准）：share_dir("market")；按人限制：allowed(u, {"a@bolegames.com"})。
公司通讯录名单（只读，要管理员批准）：directory("bj-overseas") → [{"name","email","dept","title"}]。
"""
import hashlib
import hmac
import os
import re
import time
from urllib.parse import unquote

_EMAIL = re.compile(r"^[a-z0-9._%+-]{1,64}@[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})+$")
_seen = {}


def _get(headers, name):
    try:
        return headers.get(name) or ""
    except AttributeError:
        return dict(headers).get(name, "")


def current_user(headers):
    email = _get(headers, "X-Hub-User").strip().lower()
    if not _EMAIL.match(email):
        test = os.environ.get("HUB_TEST_USER")          # 本机测试时可以设一个假邮箱
        if not test:
            return None
        email = test.lower()
    return {"email": email, "name": unquote(_get(headers, "X-Hub-Name")) or email.split("@")[0],
            "role": _get(headers, "X-Hub-Role") or "visitor", "owner": _get(headers, "X-Hub-Owner") == "1",
            "can_edit": _get(headers, "X-Hub-Access") != "view"}   # False = 管理员把他设成了“只读”


def user_dir(email, base=None):
    """每个人一个文件夹：APP_DATA_DIR/users/<邮箱>/。"""
    base = base or os.environ.get("APP_DATA_DIR", "./data")
    safe = re.sub(r"[^a-z0-9@._-]", "_", email.lower())
    path = os.path.join(base, "users", safe)
    os.makedirs(path, exist_ok=True)
    return path


def shared_dir(base=None):
    """大家共用的文件夹（只放用户明确说要共用的东西）。"""
    path = os.path.join(base or os.environ.get("APP_DATA_DIR", "./data"), "shared")
    os.makedirs(path, exist_ok=True)
    return path


def share_dir(sid):
    """公司 Share 素材库（只读）。app.json 的 "shares" 里申请、管理员批准后才有；没批准返回 None。

        d = share_dir("market")            # 例如 /share/market
        if d is None: 告诉用户“素材库还没开通”
    NAS 断线时读文件可能要十来秒才报错，读的时候要 try/except，别让整个页面卡死。不要往里写。
    """
    path = os.environ.get("HUB_SHARE_" + re.sub(r"[^A-Z0-9]", "_", str(sid).upper()))
    return path if path and os.path.isdir(path) else None


_SAMPLE_PEOPLE = [
    {"name": "示例 张三", "email": "zhangsan@example.com", "dept": "海外市场 / 投放组", "title": "投放专员"},
    {"name": "示例 李四", "email": "lisi@example.com", "dept": "海外市场 / 设计组", "title": "设计师"},
    {"name": "示例 王五", "email": "wangwu@example.com", "dept": "成都分公司 / 海外市场", "title": "市场经理"},
]


def directory(name):
    """公司通讯录名单（只读，要管理员批准）。app.json 的 "directory" 里申请，比如 ["bj-overseas"]。

        people = directory("bj-overseas")   # [{"name","email","dept","title"}, ...]；没批准返回 None
        if people is None: 告诉用户“名单还没开通”
    名单每 3 小时自动更新，离职的人会自动去掉；每次用的时候现读，别自己长期缓存。
    本机测试（设了 HUB_TEST_USER）时没有这个名单，会返回 3 个示例假人，方便先把页面做出来。
    """
    if not re.fullmatch(r"[a-z0-9-]{2,32}", str(name)):
        return None
    path = os.path.join(os.environ.get("HUB_DIRECTORY_DIR", "/hub-directory"), name + ".json")
    try:
        import json
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return [dict(p) for p in _SAMPLE_PEOPLE] if os.environ.get("HUB_TEST_USER") else None


def allowed(user, emails):
    """按人限制（应用自己做）：只有名单里的人能用某个功能/某个素材库。

        ALLOW = {"a@bolegames.com", "b@bolegames.com"}
        if not allowed(current_user(headers), ALLOW): 返回 403
    注意：生产环境不要设 HUB_TEST_USER，否则没带登录信息的请求会被当成那个人。
    """
    return bool(user) and user["email"] in {e.strip().lower() for e in emails}


def verify_relay(method, path, headers, body, key, max_age=90):
    """中转应用用：确认请求是中枢转来的、没被改过、不是重放的旧请求。"""
    try:
        stamp = int(_get(headers, "X-Hub-Time"))
    except ValueError:
        return False
    nonce, sig = _get(headers, "X-Hub-Nonce"), _get(headers, "X-Hub-Signature")
    if abs(time.time() - stamp) > max_age or not nonce or nonce in _seen:
        return False
    user = _get(headers, "X-Hub-User").strip().lower()
    msg = "\n".join((method, path, user, str(stamp), nonce, hashlib.sha256(body or b"").hexdigest()))
    good = hmac.new(key.encode() if isinstance(key, str) else key, msg.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(good, sig):
        return False
    now = time.time()
    for k in [k for k, t in _seen.items() if now - t > max_age * 2]:
        _seen.pop(k, None)
    _seen[nonce] = now
    return True
