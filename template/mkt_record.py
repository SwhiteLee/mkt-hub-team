"""把“谁做了什么”记到中枢的「操作记录」里（只有管理员能看）。复制到你的项目里直接用，不用改。

    from mkt_record import record
    record(user, "生成", "单品报告：Gossip Harbor", points={"广大大": 10, "ST": 5})
    record(user, "下载", "周报 2026-W45.pdf", size=1_234_567)

- user：请求头 X-Hub-User 里的公司邮箱（中枢转进来的，用户改不了）。
- action：做了什么，用短动词：打开 / 生成 / 下载 / 导出 / 解析 / 调用 …
- what：一句话说清是什么东西。
- points：用了外部服务的多少积分或次数，比如 {"广大大": 10, "ST": 5}；没有就不写。
- 其他关键字（size、count、ok …）会原样记下来，给管理员看细节。

服务器上中枢会自动认出是哪个应用发来的（按应用自己的系统账号），应用不用、也不能自己报名字。
在本机测试（没有中枢）时什么也不做，不会报错，也不会拖慢程序。
"""
import json
import os
import threading
import urllib.request

URL = os.environ.get("MKT_EVENT_URL", "http://127.0.0.1:8100/hub/api/event")
_ON_SERVER = bool(os.environ.get("APP_DATA_DIR", "").startswith("/data/apps/"))


def record(user, action, what, points=None, **detail):
    if not _ON_SERVER and not os.environ.get("MKT_EVENT_URL"):
        return
    body = {"user": str(user or "")[:120], "action": str(action)[:20], "what": str(what)[:300],
            "points": {str(k)[:20]: v for k, v in (points or {}).items() if isinstance(v, (int, float))},
            "detail": {str(k)[:30]: v for k, v in detail.items() if isinstance(v, (str, int, float, bool))}}
    threading.Thread(target=_send, args=(body,), daemon=True).start()


def _send(body):
    try:
        req = urllib.request.Request(URL, data=json.dumps(body, ensure_ascii=False).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=5).close()
    except Exception:
        pass   # 记不上不影响使用
