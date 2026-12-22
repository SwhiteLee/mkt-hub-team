"""从钉钉主动接收绑定消息。仅启用在专用机器人或统一消费者上，多个 Stream 连接会分流。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
from urllib.parse import urlsplit

from dingtalk import API

TOPIC = "/v1.0/im/bot/messages/get"
BRIDGE = Path(__file__).with_suffix(".mjs")


class GroupBindingStream:
    def __init__(self, ding, store):
        self.ding = ding
        self.store = store
        self._ready = threading.Event()
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._thread = None
        self._child = None

    def available(self):
        return self._ready.is_set() and not self._stopping.is_set()

    def start(self):
        if os.environ.get("DINGTALK_GROUP_STREAM") != "1" or self.ding is None or self.store is None:
            return
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stopping.clear()
            self._thread = threading.Thread(target=self._run, name="group-binding-stream", daemon=True)
            self._thread.start()

    def stop(self):
        with self._lock:
            self._stopping.set()
            self._ready.clear()
            thread, child = self._thread, self._child
            if child and child.poll() is None:
                child.terminate()
        if thread and thread is not threading.current_thread():
            thread.join(timeout=15)

    def _ticket(self):
        status, reply = self.ding._call("POST", API + "/v1.0/gateway/connections/open", {
            "clientId": self.ding.app_key, "clientSecret": self.ding.secret,
            "subscriptions": [{"type": "CALLBACK", "topic": TOPIC}],
        })
        if status != 200 or not isinstance(reply, dict):
            raise ValueError("钉钉没有签发连接票据")
        endpoint, ticket = reply.get("endpoint"), reply.get("ticket")
        if not isinstance(endpoint, str) or not isinstance(ticket, str) or not ticket.strip():
            raise ValueError("钉钉连接凭证不完整")
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "wss" or not parsed.hostname or not parsed.hostname.endswith(".dingtalk.com")
                or parsed.username is not None or parsed.password is not None or parsed.port not in (None, 443)
                or parsed.fragment or "\\" in endpoint):
            raise ValueError("钉钉连接地址无效")
        return {"endpoint": endpoint, "ticket": ticket}

    def _reply(self, frame):
        headers = frame.get("headers")
        if not isinstance(headers, dict) or not isinstance(headers.get("messageId"), str) or not headers["messageId"]:
            return None
        code, data = 404, {}
        kind, topic = frame.get("type"), headers.get("topic")
        try:
            if kind == "SYSTEM" and topic == "ping":
                code, data = 200, json.loads(frame["data"])
            elif kind == "CALLBACK" and topic == TOPIC:
                evidence = self.ding.group_binding_event(json.loads(frame["data"]))
                if evidence:
                    self.store.consume_challenge(evidence["code"], evidence["userid"],
                                                 evidence["open_conversation_id"], evidence["title"])
                code, data = 200, {"response": None}
        except Exception as exc:
            # 有效但过期、错人、重复的命令已处理。数据库错误不能回复成功。不要记录回调内容。
            status = getattr(exc, "http_status", None)
            code = 200 if isinstance(status, int) and 400 <= status < 500 else 500
            data = {"response": None}
        message = {200: "OK", 404: "topic not found", 500: "internal error"}[code]
        return {"code": code, "message": message, "data": json.dumps(data),
                "headers": {"messageId": headers["messageId"], "contentType": "application/json"}}

    @staticmethod
    def _write(pipe, message):
        pipe.write(json.dumps(message, ensure_ascii=True) + "\n")
        pipe.flush()

    def _session(self, node):
        ticket = self._ticket()
        with self._lock:
            if self._stopping.is_set():
                return
            # Node 只需一次性票据，不能继承应用密钥、调试输出或进程注入选项。
            env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "TMP", "TEMP", "TMPDIR") if k in os.environ}
            child = subprocess.Popen([node, str(BRIDGE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, encoding="utf-8", env=env)
            self._child = child
        try:
            self._write(child.stdin, ticket)
            for line in child.stdout:
                if self._stopping.is_set():
                    break
                frame = json.loads(line)
                if frame == "READY":
                    self._ready.set()
                elif isinstance(frame, dict) and self._ready.is_set():
                    reply = self._reply(frame)
                    if reply:
                        self._write(child.stdin, reply)
        finally:
            self._ready.clear()
            with self._lock:
                self._child = None
                if child.poll() is None:
                    child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
            child.stdout.close()
            child.stdin.close()

    def _run(self):
        delay = 1
        while not self._stopping.is_set():
            started = time.monotonic()
            try:
                node = shutil.which("node")
                if node:
                    self._session(node)
            except (OSError, ValueError, subprocess.SubprocessError):
                # 网络失败及失效票据均重新通过官方接口申请；票据和原始异常不写日志。
                pass
            if time.monotonic() - started >= 60:
                delay = 1
            if self._stopping.wait(delay):
                return
            delay = min(delay * 2, 60)
