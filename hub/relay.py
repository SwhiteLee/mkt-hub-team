"""中枢自带的中转：把网页请求转到发布者电脑上的程序（app.json 里 type: relay）。

开发者不用写任何服务器代码。每个转过去的请求都带上：
  X-Hub-User   登录的公司邮箱          X-Hub-Name   姓名（URL 编码）
  X-Hub-Role   admin / developer / visitor   X-Hub-Owner  1 = 是这个应用的作者
  X-Hub-Time / X-Hub-Nonce / X-Hub-Signature   签名，证明这个请求确实是中枢转来的
签名 = HMAC-SHA256(中转签名钥匙, "方法\\n路径\\n邮箱\\n时间\\n随机数\\n请求体的sha256")
发布者电脑上的程序用模板里的 hub_user.py / hub_user.js 验证即可。
浏览器带来的中枢登录凭证（hub_sid）不会转给发布者电脑。
"""
import hashlib
import hmac
import http.client
import os
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

TARGET = urlsplit(os.environ["MKT_RELAY_TO"])
KEY = os.environ["MKT_RELAY_KEY"].encode()
PORT = int(os.environ["PORT"])
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade", "host", "content-length"}
IDENTITY = ("x-hub-user", "x-hub-name", "x-hub-role", "x-hub-owner", "x-hub-access")
HUB_COOKIES = ("hub_sid", "hub_next")


def strip_hub_cookies(value):
    parts = [p.strip() for p in (value or "").split(";") if p.strip()]
    keep = [p for p in parts if p.split("=", 1)[0].strip() not in HUB_COOKIES]
    return "; ".join(keep)


class Relay(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def handle_any(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        user = (self.headers.get("X-Hub-User") or "").strip().lower()
        stamp, nonce = str(int(time.time())), secrets.token_hex(16)
        msg = "\n".join((self.command, self.path, user, stamp, nonce, hashlib.sha256(body).hexdigest()))
        headers = {}
        for k, v in self.headers.items():
            lk = k.lower()
            if lk in HOP or lk.startswith("x-hub-") or lk.startswith("x-forwarded-"):
                continue
            if lk == "cookie":
                v = strip_hub_cookies(v)
                if not v:
                    continue
            headers[k] = v
        for k in IDENTITY:   # 只用中枢（nginx）给的身份，不用浏览器自己带的
            v = self.headers.get(k)
            if v:
                headers[k] = v
        headers.update({"X-Hub-Time": stamp, "X-Hub-Nonce": nonce,
                        "X-Hub-Signature": hmac.new(KEY, msg.encode(), hashlib.sha256).hexdigest(),
                        "X-Forwarded-Prefix": self.headers.get("X-Forwarded-Prefix", ""),
                        "Host": TARGET.netloc, "Content-Length": str(len(body)), "Connection": "close"})
        conn_cls = http.client.HTTPSConnection if TARGET.scheme == "https" else http.client.HTTPConnection
        conn = conn_cls(TARGET.hostname, TARGET.port, timeout=300)
        try:
            conn.request(self.command, self.path, body=body or None, headers=headers)
            resp = conn.getresponse()
        except OSError:
            conn.close()
            msg = "发布者电脑上的程序连不上（电脑可能没开机、断网或程序没打开）。".encode()
            self.send_response(503)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
            return
        self.send_response(resp.status, resp.reason)
        length = resp.getheader("Content-Length")
        for k, v in resp.getheaders():
            if k.lower() not in HOP:
                self.send_header(k, v)
        if length is not None:
            self.send_header("Content-Length", length)
        else:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if self.command != "HEAD":
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)
        conn.close()

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = handle_any

    def do_OPTIONS(self):
        if self.path != "*":
            return self.handle_any()
        # OPTIONS * 查询中转服务器本身，不占用发布者的业务路径。
        self.send_response(204)
        self.send_header("X-Mkt-Relay-Ready", "1")
        self.send_header("Connection", "close")
        self.end_headers()


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Relay)
    srv.daemon_threads = True
    print("中转已启动", flush=True)
    srv.serve_forever()
