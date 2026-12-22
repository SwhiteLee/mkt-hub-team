"""页面联调用：在本机起一个“本机测试模式”（dry）的中枢，带假登录和一个控制口，给 run.mjs 用真浏览器点页面。
不碰任何服务器，不调 systemctl/nginx，数据放临时目录，关掉就没了。
用法：python tests/e2e/serve.py 8765 8766    （中枢端口、控制口端口）
控制口：
  GET /login?email=x        → {"sid": "hub_sid=..."}   假装这个人扫码登录
  GET /publish?slug=&shares=a,b&name=&type=python&lab=0  → 发布结果（用小王的发布钥匙）
  GET /state                → 中枢的 state.json 内容
  GET /set?path=a.b.c&value=JSON  → 直接改状态（造“挂载中”这类难触发的情况）
"""
import json
import os
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "portal"))
import build_portal
import core  # noqa: E402
import hubd  # noqa: E402
import test_hub as th  # noqa: E402

PORT, CTL = int(sys.argv[1]), int(sys.argv[2])
tmp = tempfile.mkdtemp(prefix="hub-e2e-")
exports = Path(tmp) / "share-exports.json"
exports.write_text(json.dumps([{"server": "10.163.0.55", "export": "/volume3/Share-Market", "note": "市场部素材"},
                               {"server": "10.163.0.55", "export": "/volume3/Art", "note": "美术"}]), encoding="utf-8")
os.environ["MKT_SHARE_EXPORTS"] = str(exports)
os.environ["MKT_APPS_ROOT"] = str(Path(tmp) / "apps")

core.OWNER_ADMIN = "owner@example.test"
st = core.State(Path(tmp) / "state.json")
st.data["admins"] = ["boss@bolegames.com"]
st.add_person("wang@bolegames.com", "小王", "xiaowang")
st.add_person("li@bolegames.com", "小李", "xiaoli")
KEY = st.set_publish("wang@bolegames.com", True)
st.save()
# 主网址用 127.0.0.1、管理网址用 localhost（两个主机名，浏览器的登录凭证天然分开）
os.environ["HUB_MAIN_ORIGIN"] = f"http://127.0.0.1:{PORT}"
os.environ["HUB_ADMIN_ORIGIN"] = f"http://localhost:{PORT}"
srv = hubd.Server(("127.0.0.1", PORT), tmp, th.FakeBole(), dry=True)
BASE = f"http://127.0.0.1:{PORT}"
EXAMPLES = [
    ("竞品洞察", "查看竞品动态与投放趋势"), ("BOLE ASSETS", "查找团队共享的图片和视频"),
    ("字幕工坊", "制作和编辑视频字幕"), ("AdScout", "检索竞品广告素材"),
    ("字形工坊", "预览文字样式与排版效果"), ("账号池", "查看可用的团队账号"),
    ("资讯周报", "阅读本周行业简报"), ("SLOTS 素材库", "按主题查找游戏素材"),
    ("竞品素材报告", ""), ("Dou+ 工具箱", "整理常用的推广工具"),
    ("视频预览", "在线查看视频素材"), ("素材报告", "浏览团队素材报告"),
]
CATALOG = [
    {"name": name, "desc": desc, "group": "工具" if i < 12 else "报告",
     "mode": "link", "url": f"/hub/guide?tool={i + 1}" if i < 12 else f"/hub/guide?example={i - 11}", "owner": "测试发布者"}
    for i, (name, desc) in enumerate(EXAMPLES + [(f"界面样例 {j}", "测试长目录滚动和分类筛选。") for j in range(1, 13)])
]


def download_examples(enabled):
    with hubd.LOCK:
        for slug, name, version, desc, group in [
            ("meow", "Meow MP42GIF", "2.3.7", "将 MP4 视频转换为 GIF 动图", "视频工具"),
            ("mask", "人脸打码", "1.2", "为视频中的人脸打码", "视频工具"),
            ("lan", "局域网键鼠", "1.0", "在多台设备间共享键盘和鼠标", "效率工具"),
            ("quality", "视频压缩对比工具", "2.1.0", "并排查看压缩前后的视频", "视频工具"),
        ]:
            if enabled:
                folder = Path(tmp) / "apps" / slug / "release"
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "example.zip").write_bytes(b"example")
                srv.state.data["apps"][slug] = dict(id=slug, name=name, slug=slug, desc=desc, version=version,
                    group=group, type="download", stage="live", status="listed", owner_name="小王",
                    owner_email="wang@bolegames.com", owner_slug="xiaowang")
                if slug == "meow":
                    app = srv.state.data["apps"][slug]
                    app["screens"] = [
                        dict(file=srv.media.put(hubd.showcase.fallback(label, "download")), illustration=True)
                        for label in ("视频预览", "分析报告", "文件导出")]
            else:
                srv.state.data["apps"].pop(slug, None)
        srv.state.save()
    return {"ok": True}


def navigation_examples(enabled):
    with hubd.LOCK:
        for i, name in enumerate(("数据看板", "素材库", "推广效果分析与创意协作平台", "多语言文案助手")):
            slug = f"nav-{i}"
            if enabled:
                srv.state.data["apps"][slug] = dict(id=slug, name=name, slug=slug, desc="测试导航", type="static",
                    stage="live", status="listed", owner_name="测试发布者", in_nav=True)
            else:
                srv.state.data["apps"].pop(slug, None)
        srv.state.save()
    return {"ok": True}


class FixtureHub(hubd.Handler):
    def portal_template(self):
        domain = f"127.0.0.1:{PORT}"
        software = {"name": "软件下载", "mode": "link", "url": f"https://{domain}/software/", "desc": "固定入口"}
        return build_portal.homepage({"sites": [*CATALOG, software], "domain": domain})

    def do_GET(self):
        if urllib.parse.urlsplit(self.path).path == "/" and not self.is_admin_host():
            apps = core.homepage_cards(self.server.state.data["apps"], f"127.0.0.1:{PORT}")
            homepage = self.portal_template()
            return self.send(200, homepage.replace("<!--HUB-APPS-->", apps), "text/html; charset=utf-8")
        return super().do_GET()


hubd.simplay_data = lambda: (
    '<a data-q="/downloads/test.exe" data-label="下载 Windows 版"></a>'
    '<a data-q="/downloads/test.pkg" data-label="下载 Mac 版"></a>',
    {"releases": []},
)
srv.RequestHandlerClass = FixtureHub
threading.Thread(target=srv.serve_forever, daemon=True).start()


def req(path, data=None, headers=None):
    r = urllib.request.Request(BASE + path, data=data, headers=headers or {})
    opener = urllib.request.build_opener(th.NoRedirect)
    try:
        with opener.open(r) as resp:
            return resp.status, resp.headers, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode()


def login(email, avatar=""):
    class TestProfile(th.FakeBole):
        def who(self, token):
            return {**super().who(token), "avatar_url": avatar}

    old = srv.bole
    srv.bole = TestProfile(email)
    try:
        _, h, _ = req("/hub/login/bole?next=/")
        _, h, _ = req("/login/sso?token=good-token-123456789012345", headers={"Cookie": h["Set-Cookie"].split(";")[0]})
    finally:
        srv.bole = old
    return [v.split(";")[0] for v in h.get_all("Set-Cookie") or [] if v.startswith("hub_sid=")][0]


def publish(q):
    kind = q.get("type", "python")
    m = {"name": q.get("name", "素材检索"), "desc": "查 Share 里的图", "type": kind, "slug": q.get("slug", "art")}
    if q.get("shares"):
        m["shares"] = [s for s in q["shares"].split(",") if s]
    elif "shares" in q:
        m["shares"] = []
    if q.get("lab") == "1":
        m["lab"] = True
    if q.get("directory"):
        m["directory"] = [s for s in q["directory"].split(",") if s]
    files = {"app.json": json.dumps(m, ensure_ascii=False)}
    files.update({"app.py": "print(1)"} if kind == "python" else {"index.html": "<h1>hi</h1>"})
    s, _, body = req("/hub/api/publish", th.make_zip(files), {"Authorization": f"Bearer {KEY}"})
    return {"status": s, **json.loads(body)}


class Ctl(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query, keep_blank_values=True).items()}
        try:
            if u.path == "/login":
                out = {"sid": login(q["email"], q.get("avatar", ""))}
            elif u.path == "/publish":
                out = publish(q)
            elif u.path == "/download-examples":
                out = download_examples(q["enabled"] == "1")
            elif u.path == "/navigation-examples":
                out = navigation_examples(q["enabled"] == "1")
            elif u.path == "/state":
                out = srv.state.data
            elif u.path == "/set":
                with hubd.LOCK:
                    obj = srv.state.data
                    *head, last = q["path"].split(".")
                    for k in head:
                        obj = obj[k]
                    obj[last] = json.loads(q["value"])
                    srv.state.save()
                out = {"ok": True}
            else:
                out = {"error": "unknown"}
            code = 200
        except Exception as e:  # 控制口出错直接告诉脚本
            out, code = {"error": f"{type(e).__name__}: {e}"}, 500
        body = json.dumps(out, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


print(f"hub {BASE}  ctl http://127.0.0.1:{CTL}  data {tmp}", flush=True)
ThreadingHTTPServer(("127.0.0.1", CTL), Ctl).serve_forever()
