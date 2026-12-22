"""复用中枢一次通讯录遍历。中枢私有状态只记录在本次任职期间沿用的随机编号。"""
from collections import Counter
import hashlib
import json
import time
import urllib.parse
import uuid

import dirlists


SOURCE_ID = "dingtalk-directory"
FOLDER = "dingtalk-employment"
OVERSEAS_ROOTS = {43508191, 1053186360}


def withdraw(folder):
    (folder / "attestation.json").unlink(missing_ok=True)


def supplement_profiles(rows, by_email, lookup, cache):
    """仅对列表缺字段的任职补查详情；单个员工的查询不阻塞在职来源。"""
    pending = {}
    for row in rows:
        profile = row["profile"]
        if profile["name"] and profile["title"]:
            continue
        email = row["email"]
        key = (row["person_key"], by_email[email], email, profile["name"], profile["title"])
        pending[key] = profile
    for key in cache.keys() - pending.keys():
        del cache[key]
    start = time.monotonic()
    calls = 0
    for key in sorted(pending, key=lambda k: cache.get(k, (-1, None))[0]):
        last, saved = cache.get(key, (-1, None))
        dest = pending[key]
        if saved and start - last < 6 * 3600:
            dest.update(saved)
            continue
        if calls >= 24 or time.monotonic() - start >= 20:
            # 到期进入轮候复查。在轮到本人前保留同一任职已核对的资料。
            # 轮到时先清旧值，查询失败、岗位撤下或身份变化均不沿用。
            if saved:
                dest.update(saved)
            continue
        _, uid, email, name, title = key
        calls += 1
        cache[key] = (start, None)
        try:
            detail = lookup("/topapi/v2/user/get", {"userid": uid})
        except (ValueError, OSError):
            continue
        if not isinstance(detail, dict) or detail.get("userid") != uid:
            continue
        address = detail.get("org_email") or detail.get("email")
        full_name, full_title = detail.get("name"), detail.get("title")
        if not isinstance(address, str) or address.strip().lower() != email or not isinstance(full_name, str):
            continue
        full_name = full_name.strip()
        if (not 0 < len(full_name) <= 160 or full_name.casefold() in (email, email.partition("@")[0])
                or (name and full_name != name)):
            continue
        full_title = full_title.strip() if isinstance(full_title, str) else ""
        if len(full_title) > 160 or (title and full_title and title != full_title):
            continue
        dest.update(name=full_name, title=title or full_title)
        if dest["title"]:
            cache[key] = (start, dict(name=dest["name"], title=dest["title"]))


def company_scope(ding):
    try:
        st, reply = ding._call("GET", "https://oapi.dingtalk.com/auth/scopes?access_token="
                               + urllib.parse.quote(ding.app_token()))
        scope = reply["auth_org_scopes"]
        depts = scope["authed_dept"]
        return (st == 200 and type(reply["errcode"]) is int and reply["errcode"] == 0
                and not reply.get("condition_field") and not scope.get("condition_field")
                and not any(value for name, value in scope.items()
                            if name not in {"authed_dept", "authed_user", "condition_field"})
                and isinstance(depts, list)
                and any(type(d) is int and d == 1 for d in depts))
    except (KeyError, TypeError, ValueError, AttributeError, OSError):
        return False


def department_role(dept, tree, ambiguous):
    path = []
    seen = set()
    while dept != 1:
        if dept in seen or dept not in tree:
            raise ValueError("部门层级有环或缺少上级")
        seen.add(dept)
        if dept in OVERSEAS_ROOTS:
            if path[-1:] == ["UA投放"]:
                return True, "ua"
            if len(path) >= 2 and path[-1] == "广告创意组" and path[-2] in ("广告策划一组", "广告策划二组"):
                return True, "ad_planning"
            return True, "other"
        if dept in ambiguous:
            return False, "other"
        path.append(tree[dept]["name"])
        dept = tree[dept]["parent"]
    return False, "other"


class DirectoryBatch:
    def __init__(self):
        self.complete = True
        self.by_email = {}
        self.by_user = {}
        self.memberships = {}
        self.display_fields = {}

    def member(self, dept, row, email, email_pattern):
        userid = row.get("userid")
        if not isinstance(userid, str) or not userid or userid != userid.strip() or (email and not email_pattern.fullmatch(email)):
            self.complete = False
            return
        if self.by_user.setdefault(userid, email) != email or (email and self.by_email.setdefault(email, userid) != userid):
            self.complete = False
            return
        memberships = self.memberships.setdefault(userid, set())
        if dept in memberships:
            self.complete = False
        memberships.add(dept)
        fields = self.display_fields.setdefault(userid, {"name": set(), "title": set()})
        for field, observed in fields.items():
            value = row.get(field)
            if isinstance(value, str) and 0 < len(value.strip()) <= 160:
                observed.add(value.strip())

    def publish(self, folder, corp_id, tree, observed_at, *, lookup=None, cache=None):
        unmatched = {uid for uid, email in self.by_user.items() if not email}
        if not self.complete or not self.by_email or len(self.by_email) < len(unmatched):
            self.complete = False
            withdraw(folder)
            return
        scope_id = "ding-" + hashlib.sha256(corp_id.encode()).hexdigest()[:32]
        registry = folder / "identities.json"
        if folder.exists():
            previous = json.loads(registry.read_bytes())
            if previous["scope_id"] != scope_id or previous["observed_at"] >= observed_at:
                raise ValueError("任职编号库的公司范围或时间不符")
            registry_id = str(uuid.UUID(previous["registry_id"]))
            keys = previous["keys"]
            if not isinstance(keys, dict) or not keys or len(set(keys.values())) != len(keys):
                raise ValueError("任职编号库不完整")
            old_unmatched = set(previous.get("unmatched", []))
            manual_review = set(previous.get("manual_review", []))
            if old_unmatched.intersection(keys) or not manual_review.issubset(keys):
                raise ValueError("特殊人员与在职编号库不符")
            manual_review = (manual_review | old_unmatched).intersection(self.by_email.values())
            if (unmatched.intersection(keys)
                    or (unmatched - old_unmatched and keys.keys() - self.by_user.keys())):
                self.complete = False
                withdraw(folder)
                return
            if 2 * len(self.by_user) < len(keys) + len(old_unmatched):
                raise ValueError("通讯录人数不足上一次完整批次的一半")
            for key in keys.values():
                parsed = uuid.UUID(key)
                if parsed.version != 4 or str(parsed) != key:
                    raise ValueError("无效任职编号")
        else:
            registry_id = str(uuid.uuid4())
            keys, manual_review = {}, set()
        names = {dept: (data["parent"], data["name"]) for dept, data in tree.items()}
        counts = Counter(names.values())
        ambiguous = {dept for dept, name in names.items() if counts[name] > 1}
        roles_by_dept = {dept: department_role(dept, tree, ambiguous) for dept in tree}
        current, rows = {}, []
        for userid, email in sorted(self.by_user.items()):
            if not email:
                continue
            key = keys.get(userid) or str(uuid.uuid4())
            current[userid] = key
            roles = {roles_by_dept[dept] for dept in self.memberships[userid]}
            # 消费者可能在补齐邮箱之后才建首批基线，特殊人员的岗位资格仍走人工。
            overseas, job_group = next(iter(roles)) if len(roles) == 1 and userid not in manual_review else (False, "other")
            profile = {field: next(iter(values)) if len(values) == 1 else ""
                       for field, values in self.display_fields[userid].items()}
            if profile["name"].casefold() in (email, email.partition("@")[0]):
                profile["name"] = ""
            departments = {tree[dept]["name"].strip() for dept in self.memberships[userid]
                           if dept != 1 and isinstance(tree[dept].get("name"), str) and tree[dept]["name"].strip()}
            profile["department"] = "、".join(sorted(departments))[:160]
            rows.append(dict(email=email, person_key=key, overseas=overseas, job_group=job_group, profile=profile))
        if lookup is not None:
            supplement_profiles(rows, self.by_email, lookup, cache)
        # 先写能恢复的任职编号。两份输出交替替换的短暂窗口由消费者校验摘要。
        folder.mkdir(mode=0o700, exist_ok=True)
        dirlists.atomic_json(registry, dict(scope_id=scope_id, observed_at=observed_at,
                                          registry_id=registry_id, keys=current, unmatched=sorted(unmatched),
                                          manual_review=sorted(manual_review)))
        dirlists.atomic_json(folder / "rows.json", rows)
        digest = hashlib.sha256((folder / "rows.json").read_bytes()).hexdigest()
        dirlists.atomic_json(folder / "attestation.json",
                             dict(source_id=SOURCE_ID, scope="company-employment", scope_id=scope_id, registry_id=registry_id,
                                  complete=True, observed_at=observed_at, count=len(rows), company_count=len(self.by_user),
                                  unmatched_count=len(unmatched), sha256=digest))
