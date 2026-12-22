import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hub"))
import dingtalk

BJ = 43508191


class EmploymentDirectoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "source"
        self.ding = dingtalk.DingTalk("app", "fixture", "corp", "", fetch=self.fetch)
        self.ding.employment_folder = self.source
        self.clock = 1700000000
        self.tree = {1: [(BJ, "海外市场"), (9, "研发")],
                     BJ: [(2, "UA投放"), (3, "广告创意组"), (8, "设计师")],
                     3: [(4, "广告策划一组"), (5, "广告策划二组")]}
        self.rows = {2: [self.user("aa", 2)], 4: [self.user("bb", 4)],
                     9: [self.user("cc", 9, active=False)]}
        self.scopes = [[1], [1]]
        self.bad_page = False

    @staticmethod
    def user(uid, dept, **fields):
        return dict({"userid": uid, "org_email": uid + "@example.invalid",
                     "dept_id_list": [dept], "name": "虚构人员"}, **fields)

    def fetch(self, method, url, body=None, headers=None):
        if "accessToken" in url:
            return 200, {"accessToken": "fixture"}
        if "/auth/scopes?" in url:
            self.assertEqual(method, "GET")
            ids = self.scopes.pop(0) if len(self.scopes) > 1 else self.scopes[0]
            return 200, {"errcode": 0, "condition_field": [],
                         "auth_org_scopes": {"authed_dept": ids, "authed_user": []}}
        if "/user/get?" in url:
            return 200, {"errcode": 0, "result": getattr(self, "details", {}).get(body["userid"], {})}
        dept = body["dept_id"]
        if "/department/listsub?" in url:
            result = [{"dept_id": i, "name": n} for i, n in self.tree.get(dept, [])]
        else:
            self.assertIn("/user/list?", url)
            result = {"list": self.rows.get(dept, []), "has_more": False}
            if dept == 4 and self.bad_page:
                result = {"list": [], "has_more": True}
        return 200, {"errcode": 0, "result": result}

    def sync(self):
        self.clock += 1
        with mock.patch.object(dingtalk.time, "time", return_value=self.clock):
            self.ding._load_directory()

    def people(self):
        self.assertTrue((self.source / "attestation.json").is_file(), "全员同步应产生批次证明")
        return {u["email"].split("@")[0]: u for u in json.loads((self.source / "rows.json").read_bytes())}

    def test_detail_only_title_checked_against_same_identity(self):
        self.rows[2][0]["name"] = "aa@example.invalid"
        self.details = {"aa": self.user("aa", 2, title="海外投放优化师"),
                        "bb": self.user("wrong", 4, title="其他人的岗位")}
        self.sync()
        self.assertEqual(self.people()["aa"]["profile"]["title"], "海外投放优化师")
        self.assertEqual(self.people()["aa"]["profile"]["name"], "虚构人员")
        self.assertEqual(self.people()["bb"]["profile"]["title"], "")

    def test_invalid_detail_payload_leaves_employment_evidence_available(self):
        for body in ([], None):
            with self.subTest(body=body):
                self.ding.fetch = lambda method, url, *args: ((200, body) if "/user/get?" in url
                                                             else self.fetch(method, url, *args))
                self.sync()
                self.assertEqual(self.people()["aa"]["profile"]["title"], "")

    def test_detail_rotation_retains_verified_profiles_until_rechecked(self):
        source = dingtalk.employment_source
        ids = [f"u{i}" for i in range(92)]
        emails = {uid + "@example.invalid": uid for uid in ids}
        cache = {}
        titles = dict.fromkeys(ids, "原岗位")
        for hour in range(0, 28, 2):
            rows = [dict(person_key=uid, email=email, profile=dict(name="虚构人员", title=""))
                    for email, uid in emails.items()]
            if hour >= 12:
                titles["u0"] = "新岗位"
            if hour >= 20:
                rows[0]["person_key"] = "第二次任职"
                titles["u0"] = ""
            lookup = mock.Mock(side_effect=lambda path, args: self.user(
                args["userid"], 2, title=titles[args["userid"]]))
            with mock.patch.object(source.time, "monotonic", return_value=hour * 3600):
                source.supplement_profiles(rows, emails, lookup, cache)
            self.assertLessEqual(lookup.call_count, 24)
            if hour >= 6:
                self.assertTrue(all(r["profile"]["title"] for r in rows[1:]), hour)
            if hour == 18:
                self.assertEqual(rows[0]["profile"]["title"], "新岗位")
            if hour >= 20:
                self.assertEqual(rows[0]["profile"]["title"], "")

    def test_missing_department_name_does_not_withdraw_the_roster(self):
        self.tree[1][1] = (9, None)
        self.sync()
        self.assertEqual(self.people()["cc"]["profile"]["department"], "")

    def test_multiple_memberships_export_only_display_fields(self):
        self.rows[9].append(self.user("aa", 9, title="投放优化师", mobile="fixture"))
        self.sync()
        self.assertEqual(self.people()["aa"]["profile"],
                         dict(name="虚构人员", title="投放优化师", department="UA投放、研发"))

    def test_hub_opt_in_uses_existing_client_and_disabling_withdraws_last_batch(self):
        import hubd
        from types import SimpleNamespace
        srv = SimpleNamespace(ding=self.ding, state_dir=self.source.parent)
        self.assertTrue(hasattr(hubd, "configure_employment"), "中枢正常启动应可接入钉钉全员同步")
        hubd.configure_employment(srv, enabled=True)
        self.source = self.ding.employment_folder
        self.sync()
        self.people()
        hubd.configure_employment(srv, enabled=False)
        self.assertIsNone(self.ding.employment_folder)
        self.assertFalse((self.source / "attestation.json").exists())

    def test_real_refresh_classifies_hierarchy_preserves_unactivated_and_stable_keys(self):
        self.sync()
        people = self.people()
        self.assertEqual(set(people), {"aa", "bb", "cc"})
        self.assertEqual([(people[i]["overseas"], people[i]["job_group"]) for i in ("aa", "bb", "cc")],
                         [(True, "ua"), (True, "ad_planning"), (False, "other")])
        key = people["aa"]["person_key"]
        self.assertEqual(uuid.UUID(key).version, 4)
        self.rows[2] = []
        self.rows[9].append(self.user("aa", 9, org_email="renamed@example.invalid"))
        self.sync()
        self.assertEqual(self.people()["renamed"], dict(people["aa"], email="renamed@example.invalid",
                                                         overseas=False, job_group="other",
                                                         profile=dict(name="虚构人员", department="研发", title="")))
        self.rows[9].pop()
        self.sync()
        self.assertNotIn("renamed", self.people())
        self.rows[2] = [self.user("aa", 2)]
        self.sync()
        self.assertNotEqual(key, self.people()["aa"]["person_key"])

    def test_partial_or_ambiguous_batch_withdraws_evidence_and_preserves_identity(self):
        self.sync()
        original = self.people()["aa"]["person_key"]
        for row in [self.user("", 8, org_email=""), self.user("dup", 8, org_email="aa@example.invalid"),
                    self.user("aa", 8, org_email="new@example.invalid")]:
            self.rows[8] = [row]
            self.sync()
            self.assertFalse((self.source / "attestation.json").exists())
        self.rows[8] = []
        for scopes in ([[9], [1]], [[1], [9]]):
            self.scopes = scopes.copy()
            self.sync()
            self.assertFalse((self.source / "attestation.json").exists())
        self.scopes = [[1]]
        self.bad_page = True
        with self.assertRaises(ValueError):
            self.sync()
        self.assertFalse((self.source / "attestation.json").exists())
        self.bad_page = False
        self.sync()
        self.assertEqual(self.people()["aa"]["person_key"], original)

    def test_new_unmatched_identifiers_count_once_then_first_appear_when_email_is_filled(self):
        self.rows[8] = [self.user("special", 8, org_email="")]
        self.rows[9].append(self.user("special", 9, org_email=""))
        self.sync()
        self.assertEqual(set(self.people()), {"aa", "bb", "cc"})
        proof = json.loads((self.source / "attestation.json").read_bytes())
        self.assertEqual((proof["company_count"], proof["count"], proof["unmatched_count"]), (4, 3, 1))
        self.assertIn("1", self.ding.employment_error)
        self.rows[8] = []
        self.rows[2].append(self.user("special", 2))
        self.rows[9].pop()
        self.sync()
        self.assertEqual((self.people()["special"]["overseas"], self.people()["special"]["job_group"]),
                         (False, "other"))
        self.sync()
        self.assertFalse(self.people()["special"]["overseas"])
        self.assertEqual(json.loads((self.source / "attestation.json").read_bytes())["unmatched_count"], 0)
        self.assertEqual(self.ding.employment_error, "")

    def test_missing_previously_linked_email_and_large_visibility_loss_never_retire_people(self):
        self.sync()
        key = self.people()["aa"]["person_key"]
        self.rows[2] = [self.user("aa", 2, org_email="")]
        self.sync()
        self.assertFalse((self.source / "attestation.json").exists())
        self.rows[2] = []
        self.rows[8] = [self.user("unknown", 8, org_email="")]
        self.sync()
        self.assertFalse((self.source / "attestation.json").exists())
        self.rows[2] = [self.user("aa", 2)]
        self.rows[8] = [self.user("new" + str(i), 8, org_email="") for i in range(4)]
        self.sync()
        self.assertFalse((self.source / "attestation.json").exists())
        self.rows[8] = []
        self.sync()
        self.assertEqual(self.people()["aa"]["person_key"], key)

    def test_missing_page_flag_nested_scope_filter_and_duplicate_role_names(self):
        original_fetch = self.ding.fetch
        def filtered(method, url, body=None, headers=None):
            status, response = original_fetch(method, url, body, headers)
            if "/auth/scopes?" in url:
                response["auth_org_scopes"]["condition_field"] = ["limited"]
            return status, response
        self.ding.fetch = filtered
        self.sync()
        self.assertTrue(self.ding.userid("aa@example.invalid"))
        self.assertFalse((self.source / "attestation.json").exists())
        def partial(method, url, body=None, headers=None):
            status, response = original_fetch(method, url, body, headers)
            if "/user/list?" in url:
                response["result"].pop("has_more")
            return status, response
        self.ding.fetch = partial
        self.sync()
        self.assertFalse((self.source / "attestation.json").exists())
        self.ding.fetch = original_fetch
        self.tree[BJ].append((22, "UA投放"))
        self.sync()
        self.assertFalse(self.people()["aa"]["overseas"])

    def test_mixed_membership_and_similarly_named_departments_are_not_job_matches(self):
        self.rows[8] = [self.user("aa", 8)]
        self.tree[9] = [(16, "UA投放"), (17, "广告策划一组")]
        self.rows[16] = [self.user("outsider", 16)]
        self.rows[3] = [self.user("designer", 3, title="广告策划")]
        self.sync()
        people = self.people()
        self.assertEqual([people[n]["job_group"] for n in ("aa", "outsider", "designer")], ["other"] * 3)
        self.assertFalse(people["aa"]["overseas"])
