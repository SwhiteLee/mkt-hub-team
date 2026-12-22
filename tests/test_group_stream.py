"""钉钉群绑定 Stream 本地协议及连接生命周期，不与钉钉联网。"""
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

HUB = Path(__file__).resolve().parents[1] / "hub"
sys.path.insert(0, str(HUB))
import dingtalk
import group_stream


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.fetch = Mock()
        self.ding = dingtalk.DingTalk("demo-app", "fake-client-secret", "company", "", self.fetch)
        self.store = Mock()
        self.stream = group_stream.GroupBindingStream(self.ding, self.store)
        self.addCleanup(self.stream.stop)
        self.event = {
            "senderCorpId": "company", "chatbotCorpId": "company", "robotCode": "demo-app",
            "senderStaffId": "staff", "conversationId": "cid-example", "conversationTitle": "策划组",
            "conversationType": "2", "isInAtList": True, "msgtype": "text",
            "text": {"content": "绑定 XYZ123456789"},
        }
        self.frame = {"type": "CALLBACK", "headers": {
            "topic": "/v1.0/im/bot/messages/get", "messageId": "m1"}, "data": json.dumps(self.event)}

    def test_disabled_by_default(self):
        with patch.dict(os.environ, {"DINGTALK_GROUP_STREAM": "0"}):
            self.stream.start()
            self.assertFalse(self.stream.available())
            self.fetch.assert_not_called()

    def test_ticket_request_only_subscribes_to_robot_messages(self):
        response = {"endpoint": "wss://wss-open-connection.dingtalk.com/connect", "ticket": "sample-ticket"}
        self.fetch.return_value = (200, response)
        self.assertEqual(self.stream._ticket(), response)
        method, url, body, headers = self.fetch.call_args.args
        self.assertEqual((method, url), ("POST", "https://api.dingtalk.com/v1.0/gateway/connections/open"))
        self.assertEqual(body["subscriptions"], [{"type": "CALLBACK", "topic": "/v1.0/im/bot/messages/get"}])
        self.assertEqual((body["clientId"], body["clientSecret"]), ("demo-app", "fake-client-secret"))

    def test_ticket_only_targets_a_secure_dingtalk_host(self):
        for url in ("ws://abc.dingtalk.com", "wss://outside.invalid", "wss://abc.dingtalk.com@outside.invalid",
                    "wss://a@abc.dingtalk.com/connect", "wss://abc.dingtalk.com:1234/connect"):
            self.fetch.return_value = (200, {"endpoint": url, "ticket": "sample-ticket"})
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.stream._ticket()

    def test_callback_is_acknowledged_after_storage(self):
        reply = self.stream._reply(self.frame)
        self.store.consume_challenge.assert_called_once_with("XYZ123456789", "staff", "cid-example", "策划组")
        self.assertEqual(reply["code"], 200)
        self.assertEqual(reply["headers"], {"messageId": "m1", "contentType": "application/json"})
        self.assertEqual(json.loads(reply["data"]), {"response": None})
        self.store.consume_challenge.side_effect = OSError("模拟数据库写入失败")
        self.assertEqual(self.stream._reply(self.frame)["code"], 500)

    def test_irrelevant_message_ping_and_other_topic_do_not_consume(self):
        for change in ({"senderCorpId": "outside"}, {"text": {"content": "普通问候"}}):
            frame = {**self.frame, "data": json.dumps({**self.event, **change})}
            self.assertEqual(self.stream._reply(frame)["code"], 200)
        ping = {"type": "SYSTEM", "headers": {"messageId": "p1", "topic": "ping"}, "data": '{"opaque":"ok"}'}
        self.assertEqual(json.loads(self.stream._reply(ping)["data"]), {"opaque": "ok"})
        wrong = {**self.frame, "headers": {"messageId": "m2", "topic": "other"}}
        self.assertEqual(self.stream._reply(wrong)["code"], 404)
        self.store.consume_challenge.assert_not_called()

    def test_disconnect_reopens_with_fresh_ticket_and_stop_clears_ready(self):
        first_ready, second_ready, release, stop_child = (threading.Event() for _ in range(4))
        streams = []
        started = []
        tickets = []
        def get_ticket(method, url, body, headers):
            tickets.append(f"ticket-{len(tickets) + 1}")
            return 200, {"endpoint": "wss://wss.dingtalk.com/connect", "ticket": tickets[-1]}

        def launch(args, **kwargs):
            index = len(streams)
            pipe = io.StringIO()
            proc = Mock(stdin=pipe)
            proc.poll.return_value = None
            proc.terminate.side_effect = (release if index == 0 else stop_child).set
            def lines():
                yield '"READY"\n'
                (first_ready if index == 0 else second_ready).set()
                (release if index == 0 else stop_child).wait(6)
            proc.stdout = lines()
            started.append((args, kwargs))
            streams.append(pipe)
            return proc

        self.fetch.side_effect = get_ticket
        with patch.dict(os.environ, {"DINGTALK_GROUP_STREAM": "1", "NODE_OPTIONS": "secret-test"}), \
                patch("group_stream.subprocess.Popen", side_effect=launch):
            self.stream.start()
            self.stream.start()
            self.assertTrue(first_ready.wait(4))
            self.assertTrue(self.stream.available())
            release.set()
            self.assertTrue(second_ready.wait(5))
            self.assertTrue(self.stream.available())
            self.assertEqual(tickets, ["ticket-1", "ticket-2"])
            self.assertNotIn("ticket-", str(started))
            self.assertNotIn("fake-client-secret", str(started))
            self.assertNotIn("NODE_OPTIONS", started[0][1]["env"])
            self.assertEqual(json.loads(streams[-1].getvalue())["ticket"], "ticket-2")
            self.stream.stop()
            self.assertFalse(self.stream.available())

    @unittest.skipUnless(shutil.which("node"), "需要 Node 来验证实际桥接进程")
    def test_node_bridge_reads_ticket_from_pipe_and_forwards_wire_ack(self):
        # 在离线子进程替换 WebSocket，执行与正式环境相同的 Node 入口及双向匿名管道。
        fake = """
        class Socket extends EventTarget {
          static OPEN=1;
          readyState=1;
          constructor(url) {
            super();
            if (new URL(url).searchParams.get('ticket') !== 'opaque +/?') process.exit(21);
            setImmediate(() => {
              this.dispatchEvent(new Event('open'));
              this.dispatchEvent(new MessageEvent('message', {data: JSON.stringify({type:'SYSTEM',headers:{topic:'ping',messageId:'n1'},data:'{}'})}));
            });
          }
          send(value) {
            if (JSON.parse(value).headers.messageId !== 'n1') process.exit(22);
            this.dispatchEvent(new Event('close'));
          }
          close() { this.dispatchEvent(new Event('close')); }
        }
        globalThis.WebSocket = Socket;
        """
        from urllib.parse import quote
        preload = "data:text/javascript," + quote(fake, safe="")
        with subprocess.Popen([shutil.which("node"), "--import", preload, str(HUB / "group_stream.mjs")],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              encoding="utf-8") as proc:
            self.addCleanup(proc.kill)
            config = {"endpoint": "wss://wss.dingtalk.com/connect", "ticket": "opaque +/?"}
            proc.stdin.write(json.dumps(config) + "\n")
            proc.stdin.flush()
            self.assertEqual(json.loads(proc.stdout.readline()), "READY")
            frame = json.loads(proc.stdout.readline())
            proc.stdin.write(json.dumps(self.stream._reply(frame)) + "\n")
            proc.stdin.flush()
            self.assertEqual(proc.wait(timeout=5), 0)
            self.assertEqual(proc.stderr.read(), "")
