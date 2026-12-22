"""本机验收个人使用；只开放示例应用、我的发布和个人模式开关。"""
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_hub import FakeBole, core, hubd


HOST = "127.0.0.17"
PORT = 8798
ORIGIN = f"http://{HOST}:{PORT}"
AUTHOR = "author@example.test"
COLLEAGUE = "reader@example.test"
APP = {"name": "个人周报（验收）", "slug": "weekly", "id": "lab-demo-weekly",
       "stage": "lab", "status": "draft", "type": "static", "desc": "用于验证个人链接的访问范围",
       "owner_slug": "demo", "owner_email": AUTHOR, "port": 9101}


class Preview(hubd.Handler):
    def host_allows(self, path):
        if self.headers.get("Host") != f"{HOST}:{PORT}":
            self.send(403)
            return False
        if self.command == "GET" and path in ("/", "/colleague"):
            author = path == "/"
            session = self.server.sessions.create(AUTHOR if author else COLLEAGUE, "示例作者" if author else "示例同事")
            target = "/hub/me" if author else core.url_path(APP)
            self.redirect(target, [("Set-Cookie", f"hub_sid={session}; Path=/; HttpOnly; SameSite=Strict")])
            return False
        if self.command == "GET" and path == core.url_path(APP):
            user = self.me()
            if not user or not self.may_use(self.server.state.app(APP["id"]), user["email"]):
                self.send(403, "无权打开这个应用。", "text/plain; charset=utf-8")
            else:
                self.send(200, "已打开个人周报（验收）。", "text/plain; charset=utf-8")
            return False
        allowed = (self.command == "GET" and path in ("/hub/me", "/hub/api/mine")) or (
            self.command == "POST" and self.path == "/hub/api/mine?op=personal")
        if not allowed:
            self.send(404)
            return False
        return super().host_allows(path)


def main():
    os.environ["HUB_MAIN_ORIGIN"] = ORIGIN
    os.environ["HUB_ADMIN_ORIGIN"] = f"http://localhost:{PORT}"
    with tempfile.TemporaryDirectory(prefix="personal-preview-") as directory:
        with hubd.Server((HOST, PORT), Path(directory), FakeBole(), dry=True) as server:
            server.RequestHandlerClass = Preview
            server.state.add_person(AUTHOR, "示例作者", "demo")
            server.state.data["apps"][APP["id"]] = dict(APP, published_at=core.now())
            server.state.save()
            try:
                server.serve_forever()
            finally:
                server.activity.db.close()


if __name__ == "__main__":
    main()
