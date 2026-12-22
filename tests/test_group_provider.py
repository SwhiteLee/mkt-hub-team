"""用模拟钉钉响应检查内部群绑定证据、发送内容及回执分类。"""
import http.client
import json
import sys
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hub"))
import dingtalk


class GroupProviderTests(unittest.TestCase):
    def setUp(self):
        self.fetch = Mock()
        self.ding = dingtalk.DingTalk("app-id", "test-only", "company", "", self.fetch)
        self.url = "https://mkt.example.test/app?q=早报"
        self.group = "cidAb+/123=="
        self.event = {
            "msgtype": "text", "text": {"content": " 绑定 AbCd_1234-Ef "},
            "senderCorpId": "company", "chatbotCorpId": "company",
            "senderStaffId": "employee-1", "robotCode": "app-id",
            "conversationType": "2", "conversationId": self.group,
            "conversationTitle": "选题讨论", "isInAtList": True,
        }

    def test_picker_uses_same_group_for_membership_and_robot(self):
        bot = self.ding
        responses = [(200, {"accessToken":"example"}), (200, {"errcode":0, "chat_info":{
            "name":"周报", "useridlist":["staff"]}}), (200, {"openConversationId":"cidABC"}),
            (200, {"chatbotInstanceVOList":[{"robotCode":"app-id"}]})]
        self.fetch.side_effect = responses
        self.assertEqual(bot.verified_group_name("chat123", "cidABC", "staff"), "周报")
        self.fetch.side_effect = responses[1:3]
        with self.assertRaises(ValueError):
            bot.verified_group_name("chat123", "cidDIFFERENT", "staff")
        self.fetch.side_effect = [responses[1]]
        with self.assertRaises(ValueError):
            bot.verified_group_name("chat123", "cidABC", "other")
        self.fetch.side_effect = [*responses[1:3], (404, {})]
        with self.assertRaises(ValueError):
            bot.verified_group_name("chat123", "cidABC", "staff")

    def test_picker_signs_config_and_reuses_server_ticket(self):
        import hashlib
        self.ding.agent_id = "123"
        self.fetch.side_effect = [(200, {"accessToken":"example"}), (200, {"jsapiTicket":"fixture", "expireIn":7200})]
        url = "https://example.test/hub/me"
        for _ in range(2):
            cfg = self.ding.picker_config(url)
            material = f"jsapi_ticket=fixture&noncestr={cfg['nonceStr']}&timestamp={cfg['timeStamp']}&url={url}"
            self.assertEqual(cfg["signature"], hashlib.sha1(material.encode()).hexdigest())
            self.assertNotIn("fixture", str(cfg))
        self.assertEqual(self.fetch.call_count, 2)

    def send(self, response):
        self.fetch.side_effect = [(200, {"accessToken": "test-access"}), response]
        return self.ding.send_group_card(self.group, "今日选题", "有新选题", self.url)

    def test_sends_one_action_card_to_the_bound_group(self):
        self.assertTrue(self.send((200, {"processQueryKey": "query-1"})))
        method, endpoint, body, headers = self.fetch.call_args.args
        self.assertEqual((method, endpoint), ("POST", "https://api.dingtalk.com/v1.0/robot/groupMessages/send"))
        self.assertEqual(headers, {"x-acs-dingtalk-access-token": "test-access"})
        self.assertEqual((body["robotCode"], body["openConversationId"], body["msgKey"]),
                         ("app-id", self.group, "sampleActionCard"))
        card = json.loads(body["msgParam"])
        self.assertEqual(card["title"], "今日选题")
        self.assertIn("有新选题", card["text"])
        self.assertIn(self.url, card["text"])
        self.assertEqual(card["singleTitle"], "打开看看")
        link = urllib.parse.urlsplit(card["singleURL"])
        self.assertEqual((link.hostname, link.path), ("applink.dingtalk.com", "/page/link"))
        self.assertEqual(urllib.parse.parse_qs(link.query)["url"], [self.url])

    def test_explicit_dingtalk_rejection_is_unsuccessful(self):
        self.assertFalse(self.send((400, {"code": "bot.stopped", "message": "机器人已停用"})))

    def test_indeterminate_outcomes_never_retry_the_post(self):
        for result in ((200, {}), (200, {"processQueryKey": " "}), (200, []),
                       (400, {"code": "unknown.send.result"}), (408, {"code": "RequestTimeout"}),
                       (400, {}), (502, {"code": "InternalError"}), TimeoutError(),
                       http.client.IncompleteRead(b"")):
            with self.subTest(result=result):
                self.setUp()
                with self.assertRaises(ValueError):
                    self.send(result)
                self.assertEqual(self.fetch.call_count, 2)

    def test_missing_authorization_fails_before_send(self):
        for error in (TimeoutError(), http.client.IncompleteRead(b"")):
            with self.subTest(error=type(error).__name__):
                self.fetch.reset_mock()
                self.fetch.side_effect = error
                with self.assertRaises(dingtalk.NotificationNotSent):
                    self.ding.send_group_card(self.group, "今日选题", "消息", self.url)
                self.assertEqual(self.fetch.call_count, 1)

    def test_rejects_invalid_destination_before_contacting_dingtalk(self):
        with self.assertRaises(dingtalk.NotificationNotSent):
            self.ding.send_group_card("", "今日选题", "消息", self.url)
        self.fetch.assert_not_called()

    def test_explicit_robot_code_applies_to_receiving_and_sending(self):
        self.ding.robot_code = "configured-robot"
        self.assertIsNone(self.ding.group_binding_event(self.event))
        self.assertIsNotNone(self.ding.group_binding_event({**self.event, "robotCode": "configured-robot"}))
        self.assertTrue(self.send((200, {"processQueryKey": "ok"})))
        self.assertEqual(self.fetch.call_args.args[2]["robotCode"], "configured-robot")

    def test_extracts_only_binding_evidence_from_stream_message(self):
        self.assertEqual(self.ding.group_binding_event(self.event), {
            "code": "AbCd_1234-Ef", "userid": "employee-1",
            "open_conversation_id": self.group, "title": "选题讨论",
        })

    def test_irrelevant_incomplete_or_foreign_messages_cannot_bind(self):
        changes = [
            {"senderCorpId": "outside"}, {"chatbotCorpId": "outside"},
            {"robotCode": "other"}, {"conversationType": "1"},
            {"isInAtList": 1}, {"msgtype": "picture"}, {"senderStaffId": ""},
            {"conversationId": ""}, {"conversationTitle": ""}, {"conversationTitle": "bad\ntitle"},
            {"text": {"content": "聊天时提到 绑定 AbCd_1234-Ef"}},
            {"text": {"content": "绑定 AbCd_1234-Ef 还有别的内容"}},
            {"text": {"content": "绑定 123"}}, {"text": []},
        ]
        for field in self.event:
            with self.subTest(missing=field):
                self.assertIsNone(self.ding.group_binding_event({k:v for k,v in self.event.items() if k != field}))
        for change in changes:
            with self.subTest(change=change):
                self.assertIsNone(self.ding.group_binding_event({**self.event, **change}))
