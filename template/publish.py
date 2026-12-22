"""把当前项目发布到 mkt.bolegames.com（给 AI 用）。

用法（在项目根目录）：
    python publish.py            发布
    python publish.py --personal 发布为个人使用，不展示在公司首页
    python publish.py --status   看我发布过的应用、有没有被退回、退回原因
    python publish.py --lab      管理员也先发到内测区（同事发布本来就先进内测区）

需要：
- 根目录有 app.json（name 名字、desc 一句话简介、type 类型 static/python/node、slug 网址名）
- .env 里有 MKT_PUBLISH_KEY=管理员给的发布钥匙
- 程序要用到的密码、密钥也写在 .env 里（会单独保管，不和代码放一起），代码里用环境变量读取

只用 Python 自带的库，不需要安装任何东西。
"""
import tempfile
import json
import os
import socket
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

NEW_SERVER = "https://mkt-admin.bolegames.com"   # 管理网址（发布接口搬到这里）
OLD_SERVER = "https://mkt.bolegames.com"         # 旧地址：新地址解析不到或连不上时自动退回
SERVER = os.environ.get("MKT_HUB_URL") or NEW_SERVER
SKIP_DIRS = {"data", ".git", "node_modules", "__pycache__", ".venv", "venv", ".idea", ".vscode", "对话记录", ".claude", ".impeccable", "dist-zip"}
SKIP_FILES = {"publish.py", ".DS_Store", "Thumbs.db", "开始看这里.txt"}
MAX = 1024 * 1024 * 1024          # 软件下载类型最大 1GB
MAX_WEB = 200 * 1024 * 1024       # 网页类最大 200MB


def read_env(root):
    env = {}
    p = root / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip().removeprefix("export ").strip()] = v.strip().strip('"').strip("'")
    return env


def pack(root, out_path, limit):
    """打包到临时文件（不占内存）。返回文件数。"""
    n = 0
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                if f in SKIP_FILES or f.endswith((".zip", ".log")):
                    continue
                p = Path(dirpath) / f
                if p.is_symlink():
                    continue
                rel = p.relative_to(root).as_posix()
                if rel == ".env":
                    # 发布钥匙只用来证明身份，不跟着上传
                    lines = [l for l in p.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
                             if not l.strip().startswith(("MKT_PUBLISH_KEY", "export MKT_PUBLISH_KEY"))]
                    z.writestr(".env", "\n".join(lines) + "\n")
                else:
                    z.write(p, rel)
                n += 1
    if os.path.getsize(out_path) > limit:
        if limit == MAX_WEB:
            sys.exit("打包后超过 200MB。视频、素材这类大文件不要放在网页项目里，用链接；要让同事下载的软件，app.json 的 type 用 download。")
        sys.exit("打包后超过 1GB，太大了。可以分成几个文件，或者放共享盘。")
    return n


def _cannot_connect(e):
    """连接还没建立就失败（解析不到、拒绝连接）：这时什么都没上传，可以安全换旧地址重试。"""
    r = getattr(e, "reason", e)
    return isinstance(r, (socket.gaierror, ConnectionRefusedError))


def call(path, key, data=None, size=None):
    global SERVER
    r = _call(path, key, data, size)
    if r is None and SERVER == NEW_SERVER and not os.environ.get("MKT_HUB_URL"):
        SERVER = OLD_SERVER
        if hasattr(data, "seek"):
            data.seek(0)
        r = _call(path, key, data, size)
    if r is None:
        return {"ok": False, "message": f"连不上 {SERVER}。请确认电脑在公司网络里。"}
    return r


def _call(path, key, data=None, size=None):
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/zip", "User-Agent": "mkt-publish"}
    if size is not None:
        headers["Content-Length"] = str(size)
    if path == "/hub/api/publish-personal":
        headers["X-Publish-Stage"] = "personal"
    elif "--lab" in sys.argv:
        headers["X-Publish-Stage"] = "lab"   # 管理员也先发到内测区
    req = urllib.request.Request(SERVER + path, data=data, method="POST" if data is not None else "GET", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=1200) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read())
        except ValueError:
            return {"ok": False, "message": f"服务器返回错误 {e.code}，请稍后再试或告诉管理员。"}
    except OSError as e:
        if _cannot_connect(e):
            return None
        return {"ok": False, "message": f"连不上 {SERVER}（{e}）。请确认电脑在公司网络里。"}


def main():
    unknown = set(sys.argv[1:]) - {"--lab", "--status", "--personal"}
    if unknown:
        sys.exit("发布参数不正确。可用参数为 --personal、--lab 或 --status。")
    root = Path.cwd()
    key = os.environ.get("MKT_PUBLISH_KEY") or read_env(root).get("MKT_PUBLISH_KEY")
    if not key:
        sys.exit("没找到发布钥匙。请在项目根目录的 .env 里加一行：MKT_PUBLISH_KEY=管理员给你的钥匙")
    if "--status" in sys.argv:
        r = call("/hub/api/status", key)
        if not r.get("ok"):
            sys.exit(r.get("message"))
        if r.get("supports_personal") is True:
            print("个人发布入口：可用")
        if not r["apps"]:
            print("你还没有发布过应用。")
        names = {"draft": "内测草稿", "pending": "已提交上架", "approved": "此内测版本已上架",
                 "listed": "在主页上", "unlisted": "已下架", "rejected": "被退回"}
        try:
            manifest = json.loads((root / "app.json").read_text(encoding="utf-8-sig"))
            slug = manifest.get("slug") if isinstance(manifest, dict) else None
        except (OSError, ValueError):
            slug = None
        for a in sorted(r["apps"], key=lambda app: bool(slug and app.get("slug") != slug)):
            current = "【当前项目】" if slug and a.get("slug") == slug else ""
            stage = "内测" if a["stage"] == "lab" else "正式"
            label = "个人使用" if a.get("personal") else names.get(a["status"], a["status"])
            print(f"- {current}{a['name']}（{stage}）：{label}  {a['url']}")
            if a.get("reason"):
                print("  管理员说：" + a["reason"])
            if a.get("diagnosis"):
                print("  " + a["diagnosis"].replace("\n", "\n  "))
        if r.get("guide_url"):
            print(f"我的发布：{r['manage_url']}\n当前中枢接入说明（含通知示例）：{r['guide_url']}")
        elif r["apps"]:
            print("当前中枢仅返回基础状态；未返回的权限无法判断。")
        return
    if not (root / "app.json").exists():
        sys.exit("根目录没有 app.json。请先写好：name（名字）、desc（一句话简介）、type（static/python/node）、slug（网址名，小写字母数字横线）。")
    try:
        manifest = json.loads((root / "app.json").read_text(encoding="utf-8-sig"))
    except ValueError:
        sys.exit("app.json 格式不对，请检查逗号和引号。")
    if not isinstance(manifest, dict) or not isinstance(manifest.get("personal", False), bool):
        sys.exit("app.json 必须是对象，personal 请填 true 或 false。")
    kind = manifest.get("type", "static")
    personal = "--personal" in sys.argv or manifest.get("personal", False)
    # 旧中枢不认识专用入口，个人应用不会被它按普通内测或正式版发布。
    endpoint = "/hub/api/publish-personal" if personal else "/hub/api/publish"
    fd, tmp = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    try:
        n = pack(root, tmp, MAX if kind == "download" else MAX_WEB)
        size = os.path.getsize(tmp)
        print(f"已打包 {n} 个文件（{size / 1048576:.1f} MB），正在上传…" + ("文件比较大，要等几分钟。" if size > 50 * 1048576 else ""), flush=True)
        with open(tmp, "rb") as f:
            r = call(endpoint, key, f, size)
    finally:
        os.unlink(tmp)
    if personal and not r.get("ok"):
        print(r.get("message") or "个人发布失败，请核对中枢是否支持个人使用。")
    else:
        print(r.get("message", "服务器没有说明结果"))
    sys.exit(0 if r.get("ok") else 1)


if __name__ == "__main__":
    main()
