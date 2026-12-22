"""用公司钉钉应用「市场部工具箱」登录中枢。

两种进来的方式，最后都落到同一个钉钉 userid，再用应用身份查通讯录拿到企业邮箱、姓名、部门：
1. 浏览器扫码：/hub/login → login.dingtalk.com 授权 → /hub/dingtalk/callback?code=&state=
   用 code 换“用户令牌”（同时核对是不是本公司），查到 unionid → userid。
2. 钉钉里打开（免扫码）：页面用钉钉 JSAPI 拿一次性 authCode → /hub/dingtalk/inapp?code=
   用应用令牌直接换 userid。
只认本公司、在职（active）、有企业邮箱的人。code、令牌只在服务器上用一次，不存、不记日志。
钥匙在 /etc/mkt-hub/dingtalk.env（只有 root 能读）。
"""
import hashlib
import secrets
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import employment_source

API = "https://api.dingtalk.com"
OAPI = "https://oapi.dingtalk.com"
CODE = re.compile(r"[A-Za-z0-9_\-]{4,256}")
EMAIL = re.compile(r"[a-z0-9._%+-]{1,64}@[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})+")


def avatar_url(value):
    if not isinstance(value, str) or len(value) > 4096 or re.search(r"[\s\\\x00-\x1f\x7f]", value):
        return ""
    try:
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
            return value
    except ValueError:
        pass
    return ""


def load_env(path):
    out = {}
    try:
        for line in open(path, encoding="utf-8"):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                out[k] = v
    except OSError:
        pass
    return out


class NotificationNotSent(Exception):
    """尚未向钉钉提交消息。"""


class DingTalk:
    def __init__(self, app_key, app_secret, corp_id, callback, fetch=None):
        if not (app_key and app_secret and corp_id):
            raise ValueError("钉钉应用的钥匙不全")
        self.app_key, self.secret, self.corp_id, self.callback = app_key, app_secret, corp_id, callback
        self.fetch = fetch or self._fetch
        self.robot_code = app_key
        self.agent_id = ""       # 发工作通知用（应用发布后才有）
        self._tok, self._exp = "", 0
        self._lock = threading.Lock()
        self._ticket_lock = threading.Lock()
        self._ticket, self._ticket_exp = '', 0
        self._dir, self._depts, self._dir_at = None, {}, 0
        self._dir_lock = threading.Lock()
        self.snapshot = None
        self.directory_error = ""
        self._attempt_at = 0
        self.directory_changed = threading.Event()
        self.employment_folder = None
        self.employment_error = ""
        self.employment_details = {}

    @classmethod
    def from_file(cls, path, callback, fetch=None):
        env = load_env(path)
        if not env.get("DINGTALK_APP_SECRET"):
            return None
        d = cls(env.get("DINGTALK_APP_KEY"), env["DINGTALK_APP_SECRET"], env.get("DINGTALK_CORP_ID"), callback, fetch)
        d.agent_id = env.get("DINGTALK_AGENT_ID", "")
        d.robot_code = env.get("DINGTALK_ROBOT_CODE") or d.app_key
        return d

    # ---- 网络
    def _fetch(self, method, url, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json", "User-Agent": "mkt-hub", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read(500_000) or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read(50_000) or b"{}")
            except ValueError:
                return e.code, {}

    def _call(self, method, url, body=None, headers=None):
        try:
            return self.fetch(method, url, body, headers)
        except (OSError, ValueError, http.client.HTTPException):
            raise ValueError("连不上钉钉，请稍后再试") from None

    def app_token(self):
        """应用自己的令牌（2 小时有效，提前 5 分钟换）。"""
        with self._lock:
            if self._tok and time.time() < self._exp:
                return self._tok
            st, r = self._call("POST", f"{API}/v1.0/oauth2/accessToken", {"appKey": self.app_key, "appSecret": self.secret})
            if st != 200 or not isinstance(r, dict) or not isinstance(r.get("accessToken"), str) or not r["accessToken"]:
                raise ValueError("中枢的钉钉钥匙不对或已失效，请告诉管理员")
            self._tok, self._exp = r["accessToken"], time.time() + int(r.get("expireIn", 7200)) - 300
            return self._tok

    def picker_config(self, url):
        if not self.agent_id:
            raise ValueError("钉钉网页应用尚未配置 AgentId")
        with self._ticket_lock:
            now = time.time()
            if now >= self._ticket_exp:
                headers = {"x-acs-dingtalk-access-token": self.app_token()}
                status, data = self._call("POST", f"{API}/v1.0/oauth2/jsapiTickets", headers=headers)
                if status != 200 or not isinstance(data, dict) or not isinstance(data.get("jsapiTicket"), str) or not data["jsapiTicket"]:
                    raise ValueError("中枢未能取得钉钉网页选群凭证")
                self._ticket = data["jsapiTicket"]
                self._ticket_exp = now + max(0, int(data.get("expireIn") or 0) - 300)
            nonce = secrets.token_hex(16)
            timestamp = int(now)
            material = f"jsapi_ticket={self._ticket}&noncestr={nonce}&timestamp={timestamp}&url={url}"
            return {"agentId": self.agent_id, "corpId": self.corp_id, "timeStamp": timestamp,
                    "nonceStr": nonce, "signature": hashlib.sha1(material.encode()).hexdigest(),
                    "type": 0, "jsApiList": ["biz.chat.chooseConversationByCorpId"]}

    def verified_group_name(self, chat, cid, staff):
        """以钉钉后台取得的成员、群号对应关系和机器人编码核验同一个群。"""
        token = self.app_token()
        query = urllib.parse.urlencode({"access_token": token, "chatid": chat})
        status, data = self._call("GET", f"{OAPI}/chat/get?{query}")
        if status != 200 or not isinstance(data, dict) or data.get("errcode") != 0:
            raise ValueError("钉钉未允许中枢查询这个群的成员")
        group = data.get("chat_info")
        if not isinstance(group, dict) or not isinstance(group.get("useridlist"), list) or staff not in group["useridlist"]:
            raise ValueError("钉钉未确认你是该群成员")
        name = group.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("钉钉没有返回可用的群名")
        headers = {"x-acs-dingtalk-access-token": token}
        endpoint = f"{API}/v1.0/im/chat/{urllib.parse.quote(chat, safe='')}/convertToOpenConversationId"
        status, data = self._call("POST", endpoint, headers=headers)
        if status != 200 or not isinstance(data, dict) or data.get("openConversationId") != cid:
            raise ValueError("钉钉未确认所选群的编号")
        status, data = self._call("POST", f"{API}/v1.0/robot/getBotListInGroup", {"openConversationId": cid}, headers)
        bots = data.get("chatbotInstanceVOList") if status == 200 and isinstance(data, dict) else None
        if not isinstance(bots, list):
            raise ValueError("钉钉未允许中枢核验群里的机器人")
        if not any(isinstance(bot, dict) and bot.get("robotCode") == self.robot_code for bot in bots):
            raise ValueError("钉钉未确认市场小邮差已在群里")
        return name.strip()

    def _oapi(self, path, body):
        st, r = self._call("POST", f"{OAPI}{path}?access_token={urllib.parse.quote(self.app_token())}", body)
        if st != 200 or not isinstance(r, dict) or r.get("errcode") not in (0, None):
            return None
        return r.get("result", r)     # 发通知这类接口成功时没有 result，只有 task_id

    # ---- 通讯录：邮箱 → 钉钉 userid（发通知要用）
    def directory(self, max_age=3 * 3600):
        """全公司 {企业邮箱: {userid, name, depts, active}}。全拉一遍要半分钟左右：
        第一次要等；以后超过 3 小时就在后台重新拉（离职的人最晚几小时内进不来），期间先用旧的。"""
        if self._dir is None:
            with self._dir_lock:
                if self._dir is None:
                    self._load_directory()
        elif time.time() - self._dir_at > max_age and time.time() - self._attempt_at > 60:
            if not self._dir_lock.acquire(blocking=False):
                return self._dir

            def bg():
                try:
                    self._load_directory()
                except Exception:
                    pass
                finally:
                    self._dir_lock.release()
            threading.Thread(target=bg, daemon=True).start()
        return self._dir

    def loaded(self):
        return self._dir is not None

    def _load_directory(self):
        self._attempt_at = time.time()
        try:
            folder = self.employment_folder
            batch = employment_source.DirectoryBatch() if folder is not None else None
            if batch is not None:
                batch.complete = employment_source.company_scope(self)
            self._fetch_directory(batch)
            self.directory_error = ""
            if batch is not None:
                try:
                    batch.complete = batch.complete and employment_source.company_scope(self)
                    batch.publish(folder, self.corp_id, self._depts, int(self._dir_at),
                                  lookup=self._oapi, cache=self.employment_details)
                    if not batch.complete:
                        self.employment_error = "钉钉在职全员批次未通过完整性检查"
                    elif len(batch.by_user) != len(batch.by_email):
                        self.employment_error = f"本批有 {len(batch.by_user) - len(batch.by_email)} 名首次缺邮箱人员待人工核对"
                    else:
                        self.employment_error = ""
                except (KeyError, ValueError, AttributeError, TypeError, OSError):
                    self.employment_error = "钉钉任职编号或私有批次写入失败"
                    try:
                        employment_source.withdraw(folder)
                    except OSError:
                        self.employment_error = "钉钉在职证明撤回失败，请检查中枢状态目录"
        except Exception:
            if self.employment_folder is not None:
                employment_source.withdraw(self.employment_folder)
            self.directory_error = "通讯录拉取不完整，已保留上次名单"
            raise
        finally:
            self.directory_changed.set()

    def _fetch_directory(self, batch=None):
        people, todo, seen = {}, [1], set()
        depts = {1: {"name": "全公司", "parent": None}}
        while todo and len(seen) < 2000:
            dept = todo.pop()
            if dept in seen:
                continue
            seen.add(dept)
            children = self._oapi("/topapi/v2/department/listsub", {"dept_id": dept})
            if not isinstance(children, list):
                raise ValueError("部门列表拉取失败")
            for d in children:
                if batch is not None and (type(d["dept_id"]) is not int or d["dept_id"] in depts):
                    batch.complete = False
                depts[d["dept_id"]] = {"name": d.get("name", ""), "parent": dept}
                todo.append(d["dept_id"])
            cursor = 0
            cursors = set()
            while cursor is not None:
                cursors.add(cursor)
                r = self._oapi("/topapi/v2/user/list", {"dept_id": dept, "cursor": cursor, "size": 100})
                if not isinstance(r, dict) or not isinstance(r.get("list"), list):
                    raise ValueError("部门成员拉取失败")
                if batch is not None and type(r.get("has_more")) is not bool:
                    batch.complete = False
                for u in r["list"]:
                    email = (u.get("org_email") or u.get("email") or "").strip().lower()
                    if batch is not None:
                        batch.member(dept, u, email, EMAIL)
                    if EMAIL.fullmatch(email) and u.get("userid"):
                        p = people.setdefault(email, {"userid": str(u["userid"]), "name": u.get("name", ""),
                                                      "title": (u.get("title") or "").strip()[:60],
                                                      "job_number": str(u.get("job_number") or "")[:64],
                                                      "depts": [], "active": u.get("active", True)})
                        if not u.get("active", True):
                            p["active"] = False
                        p["depts"] = sorted(set(p["depts"]) | set(u.get("dept_id_list") or []))
                cursor = r.get("next_cursor") if r.get("has_more") else None
                if r.get("has_more") and (cursor is None or cursor in cursors):
                    raise ValueError("部门成员分页不完整")
        if todo:
            raise ValueError("部门列表未拉完")
        self._dir, self._depts, self._dir_at = people, depts, time.time()
        self.snapshot = people, depts, self._dir_at

    def depts(self):
        """{部门 id: {name, parent}}，和 directory() 一起刷新。"""
        self.directory()
        return self._depts

    def dept_path(self, dept_id, tree=None):
        """部门的完整名字，比如“博乐 / 市场部 / 投放组”（不含“全公司”）。"""
        names, d, ds = [], dept_id, self.depts() if tree is None else tree
        while d in ds and d != 1 and len(names) < 10:
            names.append(ds[d]["name"])
            d = ds[d]["parent"]
        return " / ".join(reversed(names)) or "全公司"

    def under(self, person_depts, allowed, tree=None):
        """这个人所在的部门（或它的上级部门）在不在 allowed 里。"""
        allowed, ds = set(allowed), self.depts() if tree is None else tree
        for d in person_depts or []:
            for _ in range(15):
                if d in allowed:
                    return True
                if d not in ds or ds[d]["parent"] is None:
                    break
                d = ds[d]["parent"]
        return False

    def userid(self, email):
        p = self.directory().get((email or "").lower())
        return p["userid"] if p and p.get("active", True) else None

    def set_scope(self, dept_ids, userids, hidden=True):
        """改「市场部工具箱」在钉钉里的可见范围（谁能用、收得到通知）。hidden=工作台不显示图标。
        返回 (成功?, 出错原因)。"""
        if not self.agent_id:
            return False, "钉钉应用还没有 AgentId"
        st, r = self._call("POST", f"{OAPI}/microapp/set_visible_scopes?access_token={urllib.parse.quote(self.app_token())}",
                           {"agentId": int(self.agent_id), "isHidden": bool(hidden),
                            "deptVisibleScopes": [int(d) for d in dept_ids][:200], "userVisibleScopes": [str(u) for u in userids][:500]})
        if st == 200 and r.get("errcode") == 0:
            return True, ""
        return False, f"{r.get('errmsg') or '钉钉没有接受'}（错误码 {r.get('errcode', st)}）"

    @staticmethod
    def _card_content(title, text, url):
        # AppLink 默认在桌面浏览器打开，手机端在钉钉全屏打开业务页。
        action_url = "https://applink.dingtalk.com/page/link?" + urllib.parse.urlencode(
            {"url": url}, quote_via=urllib.parse.quote)
        copy_url = url.replace("`", "%60")
        message = f"#### {title}\n\n{text}"
        copy_line = f"\n\n业务链接（可复制）：`{copy_url}`"
        if len(copy_line) + len(title) + 8 <= 4000:
            message = message[:4000 - len(copy_line)] + copy_line
        else:
            message = message[:4000]
        return message, action_url

    def send_card(self, userids, title, text, url):
        """给这些人发一条钉钉工作通知（卡片，带“打开看看”按钮）。成功返回 True。"""
        if not userids or not self.agent_id:
            return False
        try:
            token = self.app_token()
            agent = int(self.agent_id)
        except Exception:
            # 仍处于本地准备/取令牌阶段，工作通知请求肯定尚未发出。
            raise NotificationNotSent("发送前未能取得应用授权") from None
        message, action_url = self._card_content(title, text, url)
        url_api = OAPI + "/topapi/message/corpconversation/asyncsend_v2?access_token=" + urllib.parse.quote(token)
        status, reply = self._call("POST", url_api, {
            "agent_id": agent, "userid_list": ",".join(userids[:100]),
            "msg": {"msgtype": "action_card", "action_card": {
                "title": title[:60], "markdown": message,
                "single_title": "打开看看", "single_url": action_url}}})
        if isinstance(reply, dict) and isinstance(reply.get("errcode"), int):
            if reply["errcode"] != 0:
                return False
            result = reply.get("result", reply)
            task = result.get("task_id") if isinstance(result, dict) else None
            if status == 200 and str(task).isascii() and str(task).isdecimal() and int(task) > 0:
                return True
        raise ValueError("钉钉未返回明确回执")

    def group_binding_event(self, payload):
        """只接收官方 Stream 已认证的机器人消息。绑定层还须核对员工并一次性消费验证码。"""
        if not isinstance(payload, dict):
            return None
        if (payload.get("conversationType") != "2" or payload.get("isInAtList") is not True
                or payload.get("msgtype") != "text" or payload.get("robotCode") != self.robot_code
                or payload.get("senderCorpId") != self.corp_id or payload.get("chatbotCorpId") != self.corp_id):
            return None
        text = payload.get("text")
        content = text.get("content") if isinstance(text, dict) else None
        match = re.fullmatch(r"绑定[ \t]+([A-Za-z0-9_-]{12,64})", content.strip()) if isinstance(content, str) else None
        if not match:
            return None
        userid = payload.get("senderStaffId")
        group = payload.get("conversationId")
        title = payload.get("conversationTitle")
        if not all(isinstance(value, str) and value.strip() and len(value) <= 512 and value.isprintable()
                   for value in (userid, group, title)):
            return None
        return {"code": match.group(1), "userid": userid, "open_conversation_id": group, "title": title}

    def send_group_card(self, open_conversation_id, title, text, url):
        """有钉钉受理回执返回 True，明确拒绝返回 False。超时及未知结果不重发。"""
        if not isinstance(open_conversation_id, str) or not open_conversation_id.strip():
            raise NotificationNotSent("缺少已验证的钉钉群")
        try:
            token = self.app_token()
        except (ValueError, TypeError, OSError):
            raise NotificationNotSent("发送前未能取得应用授权") from None
        message, action_url = self._card_content(title, text, url)
        params = {"title": title[:60], "text": message, "singleTitle": "打开看看", "singleURL": action_url}
        status, reply = self._call("POST", API + "/v1.0/robot/groupMessages/send", {
            "robotCode": self.robot_code, "openConversationId": open_conversation_id,
            "msgKey": "sampleActionCard", "msgParam": json.dumps(params, ensure_ascii=False),
        }, {"x-acs-dingtalk-access-token": token})
        if isinstance(reply, dict):
            receipt = reply.get("processQueryKey")
            code = reply.get("code")
            if status == 200 and not code and isinstance(receipt, str) and receipt.strip():
                return True
            if (400 <= status < 500 and status != 408 and isinstance(code, str)
                    and code.strip() and code != "unknown.send.result"):
                return False
        raise ValueError("钉钉未返回明确回执")

    # ---- 登录
    def login_url(self, state):
        return "https://login.dingtalk.com/oauth2/auth?" + urllib.parse.urlencode(dict(
            redirect_uri=self.callback, response_type="code", client_id=self.app_key,
            scope="openid corpid", state=state, prompt="consent", corpId=self.corp_id))

    def who_by_scan(self, code):
        """扫码回来的 code → 人。"""
        if not CODE.fullmatch(code or ""):
            raise ValueError("登录信息不完整，请重新登录")
        st, r = self._call("POST", f"{API}/v1.0/oauth2/userAccessToken",
                           {"clientId": self.app_key, "clientSecret": self.secret, "code": code, "grantType": "authorization_code"})
        if st != 200 or not r.get("accessToken"):
            raise ValueError("钉钉没有认可这次登录，可能已过期，请重新扫码")
        if r.get("corpId") and r["corpId"] != self.corp_id:
            raise ValueError("你扫码时选的不是博乐的组织，请重新扫码并选择公司组织")
        st, me = self._call("GET", f"{API}/v1.0/contact/users/me", headers={"x-acs-dingtalk-access-token": r["accessToken"]})
        union = (me or {}).get("unionId") if st == 200 else None
        if not union:
            raise ValueError("钉钉没有给出你的身份，请重新登录")
        res = self._oapi("/topapi/user/getbyunionid", {"unionid": union})
        if not res or not res.get("userid"):
            raise ValueError("你不在公司钉钉通讯录里，不能登录")
        profile = self.person(res["userid"])
        profile["avatar_url"] = profile["avatar_url"] or avatar_url(me.get("avatarUrl"))
        return profile

    def who_in_app(self, code):
        """钉钉里免扫码拿到的 authCode → 人。"""
        if not CODE.fullmatch(code or ""):
            raise ValueError("登录信息不完整，请重新打开")
        res = self._oapi("/topapi/v2/user/getuserinfo", {"code": code})
        if not res or not res.get("userid"):
            raise ValueError("钉钉没有认可这次登录，请关掉页面重新打开")
        return self.person(res["userid"])

    def person(self, userid):
        """通讯录里的这个人：企业邮箱、姓名、部门。不在职或没有企业邮箱的不让进。"""
        u = self._oapi("/topapi/v2/user/get", {"userid": userid})
        if not u:
            raise ValueError("查不到你在公司钉钉通讯录里的资料，请告诉管理员")
        if u.get("active") is False:
            raise ValueError("你的钉钉账号还没激活或已离职")
        email = (u.get("org_email") or u.get("email") or "").strip().lower()
        if not EMAIL.fullmatch(email):
            raise ValueError("你的钉钉资料里没有公司邮箱，请找行政在钉钉通讯录里补上企业邮箱")
        return dict(email=email, name=str(u.get("name") or "")[:40], userid=str(userid), avatar_url=avatar_url(u.get("avatar")),
                    depts=[int(d) for d in (u.get("dept_id_list") or []) if str(d).isdigit()][:20])


INAPP_SCRIPT = """
<script src="https://g.alicdn.com/dingding/dingtalk-jsapi/3.0.25/dingtalk.open.js"></script>
<script>
(function(){
  var m=document.getElementById('m');
  var next={{NEXT}};
  function scan(){ location.replace('/hub/login?scan=1&next='+encodeURIComponent(next)); }
  if(!window.dd||!dd.env||dd.env.platform==='notInDingTalk'){ return scan(); }
  dd.ready(function(){
    dd.runtime.permission.requestAuthCode({corpId:{{CORP}},
      onSuccess:function(r){ location.replace('/hub/dingtalk/inapp?code='+encodeURIComponent(r.code)+'&next='+encodeURIComponent(next)); },
      onFail:function(){ m.textContent='钉钉里自动登录没成功，改用扫码…'; setTimeout(scan,800); }});
  });
  dd.error(function(){ scan(); });
})();
</script>"""


def inapp_page(nxt, corp_id):
    safe = lambda v: json.dumps(v).replace("<", "\\u003c")   # noqa: E731  放进 <script> 里也不会被截断
    import webui
    script = INAPP_SCRIPT.replace("{{NEXT}}", safe(nxt)).replace("{{CORP}}", safe(corp_id))
    body = ('<main class="hub-page-inner"><section class="hub-result">'
            '<h1>登录博乐市场中枢</h1><p id="m" role="status">正在用钉钉登录…</p></section></main>')
    return webui.document("正在登录", body, script=script)
