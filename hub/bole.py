# 从竞品洞察 ad-insight/adinsight/bole_auth.py 复制（2026-11-10）。
"""Signing in through the company's Bole Auth (Bole SSO, DingTalk scan). Following its own guide
(《Bole Auth使用流程》): after signing in there, the browser comes back to our registered callback with ?token=;
we ask Bole Auth who that is with GET {BASE}/api/{project}/sso and the header Cookie: sso_token=<token>.
The token is used once, here on the server, and never stored, logged or sent back to the page."""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://auth.spinxbi.com"
TOKEN = re.compile(r"[A-Za-z0-9_\-.=]{20,4096}")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})+")


class BoleAuth:
    def __init__(self, project, callback, base=BASE, fetch=None):
        if not re.fullmatch(r"[0-9a-f]{32}", project or ""):
            raise ValueError("Bole Auth 项目 ID 应是 32 位十六进制")
        self.project, self.callback, self.base = project, callback, base.rstrip("/")
        self.fetch = fetch or self._fetch

    def login_url(self):
        """Bole SSO's own page; after signing in it offers to open our project with the token."""
        return f"{self.base}/nav/projects?" + urllib.parse.urlencode(dict(redirect=self.callback, appId=self.project))

    def _fetch(self, token):
        request = urllib.request.Request(f"{self.base}/api/{self.project}/sso",
                                         headers={"Cookie": f"sso_token={token}", "User-Agent": "mkt-hub", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return answer.status, answer.read(200_000)
        except urllib.error.HTTPError as err:
            return err.code, b""

    def who(self, token):
        """Returns dict(email, name, keys). Raises ValueError with a message for the person signing in."""
        if not TOKEN.fullmatch(token or ""):
            raise ValueError("登录信息不完整，请重新登录")
        try:
            status, body = self.fetch(token)
        except OSError:
            raise ValueError("连不上公司登录系统，请稍后再试") from None
        if status in (401, 403):
            raise ValueError("公司登录系统没有认可这次登录，可能已过期或你还没有这个工具的权限，请重新登录或找管理员开通")
        if status != 200:
            raise ValueError("公司登录系统暂时出错，请稍后再试")
        try:
            info = json.loads(body)
        except ValueError:
            raise ValueError("公司登录系统返回的内容看不懂，请联系管理员") from None
        email, name = find(info, "email"), find(info, "name") or find(info, "nickname")
        if not email or not EMAIL.fullmatch(email):
            raise LookupError(sorted(shape(info)))      # the caller logs which fields came back (names only)
        result = dict(email=email.lower(), name=str(name or "")[:40])
        avatar = find(info, "avatar_url") or find(info, "avatarUrl") or find(info, "avatar")
        if avatar:
            result["avatar_url"] = avatar
        return result


def find(value, key):
    """The first string under this key anywhere in the answer (it may sit under data or user)."""
    if isinstance(value, dict):
        if isinstance(value.get(key), str) and value[key].strip():
            return value[key].strip()
        for v in value.values():
            found = find(v, key)
            if found:
                return found
    elif isinstance(value, list):
        for v in value[:20]:
            found = find(v, key)
            if found:
                return found
    return ""


def shape(value, path=""):
    """Field names only, never values: what to look at when the answer has no email."""
    if isinstance(value, dict):
        out = set()
        for k, v in list(value.items())[:60]:
            out |= {f"{path}{k}"} | shape(v, f"{path}{k}.")
        return out
    return set()
