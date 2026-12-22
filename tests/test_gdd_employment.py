import hashlib
import json
import sys
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import gdd_employment as feed


class EmploymentOutputTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "out"
        self.out.mkdir()
        self.source = self.root / "hr"
        self.source.mkdir()
        self.grant = self.root / "grant.json"
        self.state = self.root / "state.json"
        self.target = self.out / "_gdd_employment.json"
        self.now = 20000
        self.app = dict(id="ad-account-pool", slug="ad-account-pool", stage="live", status="listed",
                        type="python", owner_email="owner@example.invalid", port=9123)
        self.approval = dict(app_id=self.app["id"], owner_email=self.app["owner_email"], port=9123,
                             scope_id="demo-scope", source_id="dingtalk-directory", approved=True)
        self.people = [dict(email="user@example.invalid", person_key="183a236b-71fc-4852-a10e-949ea6c8ba22",
                            overseas=True, job_group="ua")]
        self.write(self.grant, self.approval)
        self.save_app()
        self.save_batch()

    def write(self, path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def save_app(self):
        self.write(self.state, {"apps": {self.app["id"]: self.app}, "admins": []})

    def save_batch(self):
        raw = json.dumps(self.people).encode()
        (self.source / "rows.json").write_bytes(raw)
        self.proof = dict(source_id="dingtalk-directory", scope="company-employment", scope_id="demo-scope",
                          registry_id="38e9eea8-34bd-483c-b8f3-c33c8e3ef94a",
                          complete=True, observed_at=self.now, count=len(self.people),
                          company_count=len(self.people), unmatched_count=0,
                          sha256=hashlib.sha256(raw).hexdigest())
        self.write(self.source / "attestation.json", self.proof)

    def sync(self):
        with mock.patch.object(feed, "prepare_group"), mock.patch.object(feed.dirlists.shutil, "chown", create=True), \
                mock.patch.object(feed, "require_trusted_input"):
            return feed.synchronize(self.grant, self.source, self.state, self.out, now=self.now)

    def test_input_requires_private_root_owned_file_and_safe_ancestors(self):
        path = Path("authority/rows.json").absolute()
        regular = SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o600)
        directory = SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o755)
        for uid, mode, bad_parent in ((0, stat.S_IFREG | 0o600, False),
                                      (17, stat.S_IFREG | 0o600, False),
                                      (0, stat.S_IFREG | 0o644, False),
                                      (0, stat.S_IFLNK | 0o600, False),
                                      (0, stat.S_IFREG | 0o600, True)):
            with self.subTest(uid=uid, mode=mode, bad_parent=bad_parent):
                selected = SimpleNamespace(st_uid=uid, st_mode=mode)
                parent = SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o777) if bad_parent else directory
                def info(entry):
                    return selected if entry == path else parent
                with mock.patch.object(Path, "lstat", info), mock.patch.object(Path, "stat", info):
                    if selected == regular and not bad_parent:
                        feed.require_trusted_input(path)
                    else:
                        with self.assertRaises(ValueError):
                            feed.require_trusted_input(path)

    def test_display_fields_pass_through_without_allowing_extra_fields(self):
        profile = dict(name="虚构人员", title="投放优化师", department="海外市场")
        self.people[0]["profile"] = profile
        self.save_batch()
        self.assertTrue(self.sync())
        self.assertEqual(json.loads(self.target.read_bytes())["people"][0]["profile"], profile)
        profile["mobile"] = "fixture"
        self.now += 1
        self.save_batch()
        self.assertFalse(self.sync())

    def test_approved_complete_output_and_hub_roles(self):
        self.app["perm"] = {"users": {self.people[0]["email"]: "view"}}
        self.save_app()
        self.assertTrue(self.sync())
        payload = json.loads(self.target.read_bytes())
        self.assertEqual(payload, dict(schema=1, scope="company-employment", scope_id="demo-scope",
                         complete=True, observed_at=self.now,
                         people=[dict(self.people[0], hub_editable=False, hub_manager=False)]))
        self.app["owner_email"] = self.people[0]["email"]
        self.approval["owner_email"] = self.people[0]["email"]
        self.save_app()
        self.write(self.grant, self.approval)
        self.assertTrue(self.sync())
        self.assertTrue(json.loads(self.target.read_bytes())["people"][0]["hub_manager"])

    def test_partial_wrong_identity_stale_and_tamper_remove_previous(self):
        for key, bad in (("complete", False), ("source_id", "other"), ("scope_id", "department"),
                         ("observed_at", 1), ("observed_at", self.now + 20), ("count", 4),
                         ("sha256", "0" * 64), ("count", True), ("company_count", 9), ("unmatched_count", True)):
            with self.subTest(key=key):
                self.save_batch()
                self.assertTrue(self.sync())
                self.write(self.source / "attestation.json", dict(self.proof, **{key: bad}))
                self.assertFalse(self.sync())
                self.assertFalse(self.target.exists())

    def test_missing_input_or_grant_removes_previous(self):
        for path in (self.source / "rows.json", self.source / "attestation.json", self.grant, self.state):
            original = path.read_bytes()
            self.assertTrue(self.sync())
            path.unlink()
            self.assertFalse(self.sync())
            self.assertFalse(self.target.exists())
            path.write_bytes(original)

    def test_older_or_rewritten_batches_stay_blocked_after_withdrawal(self):
        self.assertTrue(self.sync())
        self.grant.unlink()
        self.assertFalse(self.sync())
        self.write(self.grant, self.approval)
        self.now -= 1
        self.save_batch()
        self.assertFalse(self.sync())
        self.now += 1
        self.people[0]["job_group"] = "other"
        self.save_batch()
        self.assertFalse(self.sync())
        self.now += 1
        self.save_batch()
        self.assertTrue(self.sync())

    def test_rebuilt_identity_registry_cannot_retire_previous_people(self):
        self.assertTrue(self.sync())
        self.now += 1
        self.save_batch()
        self.write(self.source / "attestation.json",
                   dict(self.proof, registry_id="a04acc6d-3404-4999-95a9-1635e88906ee"))
        self.assertFalse(self.sync())
        self.assertFalse(self.target.exists())

    def test_reused_runtime_group_is_rejected(self):
        other = dict(self.app, id="different-app", slug="different-app")
        self.write(self.state, {"apps": {self.app["id"]: self.app, other["id"]: other}, "admins": []})
        self.assertFalse(self.sync())

    def test_binding_to_live_publisher_and_runtime(self):
        for key, bad in (("owner_email", "other@example.invalid"), ("stage", "lab"), ("port", 9124),
                         ("slug", "other"), ("status", "offline")):
            with self.subTest(key=key):
                old = self.app[key]
                self.app[key] = bad
                self.save_app()
                self.assertFalse(self.sync())
                self.app[key] = old

    def test_ambiguous_rows_or_department_access_policy_fail_closed(self):
        for changes in ({"email": ""}, {"person_key": "raw-dingtalk-id"}, {"job_group": "unknown"},
                        {"overseas": 1}, {"hub_editable": True}):
            original = self.people[0]
            self.people[0] = dict(original, **changes)
            self.save_batch()
            self.assertFalse(self.sync())
            self.people[0] = original
        self.people.append(self.people[0].copy())
        self.save_batch()
        self.assertFalse(self.sync())
        self.people.pop()
        self.save_batch()
        self.app["perm"] = {"depts": {"department": "view"}}
        self.save_app()
        self.assertFalse(self.sync())
