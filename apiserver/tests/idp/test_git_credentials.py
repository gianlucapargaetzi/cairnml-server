import os
import uuid
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from apiserver.apierrors import errors
from apiserver.database.model.audit import AuditEvent
from apiserver.database.model.user_access import UserAccess
from apiserver.idp import git_credentials as store
from apiserver.idp.secrets import read_secret
from apiserver.tests.db import ensure_db

KEY = "key-material-for-the-tests"
SECRET = "stored-value-for-the-tests"


class TestEncryption(TestCase):
    def test_a_value_survives_the_round_trip_and_is_not_stored_in_clear(self):
        token = store.encrypt(SECRET, KEY)
        self.assertNotIn(SECRET, token)
        self.assertEqual(store.decrypt(token, KEY), SECRET)

    def test_the_same_value_encrypts_differently_each_time(self):
        self.assertNotEqual(store.encrypt(SECRET, KEY), store.encrypt(SECRET, KEY))

    def test_another_key_cannot_decrypt_and_the_error_does_not_carry_the_value(self):
        token = store.encrypt(SECRET, KEY)
        with self.assertRaises(store.CredentialUnreadable) as ctx:
            store.decrypt(token, KEY + "other")
        self.assertNotIn(SECRET, str(ctx.exception))

    def test_a_tampered_token_is_refused(self):
        token = store.encrypt(SECRET, KEY)
        tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
        with self.assertRaises(store.CredentialUnreadable):
            store.decrypt(tampered, KEY)

    def test_the_key_is_read_from_the_secrets_directory(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"CAIRNML_SECRETS_DIR": folder}):
            with open(os.path.join(folder, store.KEY_SECRET), "w") as handle:
                handle.write(KEY + "\n")
            self.assertEqual(store.key_material(), KEY)
            self.assertEqual(read_secret(store.KEY_SECRET), KEY)

    def test_a_missing_or_empty_key_refuses_the_store(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"CAIRNML_SECRETS_DIR": folder}):
            with self.assertRaises(errors.server_error.ConfigError):
                store.key_material()
            open(os.path.join(folder, store.KEY_SECRET), "w").close()
            with self.assertRaises(errors.server_error.ConfigError):
                store.key_material()


class TestHostsAndPaths(TestCase):
    def test_a_host_must_be_a_host_name(self):
        for bad in ("https://gitlab.example.com", "gitlab example.com", "", "a/b"):
            with self.assertRaises(errors.bad_request.ValidationError):
                store.normalise_host(bad)

    def test_a_path_must_be_plain(self):
        self.assertEqual(store.normalise_path("/Team/"), "team")
        for bad in ("team/../x", "a//b", "team?x", "a b"):
            with self.assertRaises(errors.bad_request.ValidationError):
                store.normalise_path(bad)

class TestCredentialStore(TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_db()

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with open(os.path.join(folder.name, store.KEY_SECRET), "w") as handle:
            handle.write(KEY)
        env = patch.dict(os.environ, {"CAIRNML_SECRETS_DIR": folder.name})
        env.start()
        self.addCleanup(env.stop)
        self.company = f"company-{uuid.uuid4().hex}"
        self.actor = "tester-" + self.company
        self.addCleanup(lambda: UserAccess.objects(company=self.company).delete())
        self.addCleanup(lambda: AuditEvent.objects(actor=self.actor).delete())

    def test_the_stored_value_is_encrypted_and_the_answers_never_carry_it(self):
        view = store.set_credential(self.company, "gitlab.example.com", "team", "ci-bot", SECRET, self.actor)
        self.assertEqual(
            view, {"host": "gitlab.example.com", "path": "team", "username": "ci-bot", "updated": view["updated"]}
        )
        stored = UserAccess.objects(company=self.company).get()
        self.assertNotIn(SECRET, stored.secret)
        listed = store.list_credentials(self.company)
        self.assertEqual(len(listed), 1)
        self.assertNotIn(SECRET, repr(listed))
        self.assertEqual(set(listed[0]), {"host", "path", "username", "updated"})

    def test_setting_again_replaces_the_entry(self):
        store.set_credential(self.company, "gitlab.example.com", "team", "ci-bot", SECRET, self.actor)
        store.set_credential(self.company, "gitlab.example.com", "/Team/", "ci-bot-2", "new-value", self.actor)
        self.assertEqual(UserAccess.objects(company=self.company).count(), 1)
        entry = UserAccess.objects(company=self.company).get()
        self.assertEqual((entry.username, entry.host, entry.path), ("ci-bot-2", "gitlab.example.com", "team"))
        self.assertEqual(store.decrypt(entry.secret, store.key_material()), "new-value")

    def test_a_stored_token_is_a_company_credential_that_can_be_assigned_to_a_repository_of_any_host(self):
        from apiserver.bll import repositories as repositories_bll

        store.set_credential(self.company, "gitlab.example.com", "team", "ci-bot", SECRET, self.actor)
        entry = UserAccess.objects(company=self.company).get()
        self.assertEqual((entry.scope, entry.kind), ("company", "token"))
        for shared in (True, False):
            listed = repositories_bll.eligible_credentials(self.company, "somebody", shared)
            self.assertEqual([e.id for e in listed], [entry.id])  # whatever the host of the repository

    def test_deleting_removes_the_entry_and_is_audited_without_the_value(self):
        store.set_credential(self.company, "gitlab.example.com", "team", "u", SECRET, self.actor)
        self.assertEqual(store.delete_credential(self.company, "gitlab.example.com", "team", self.actor), 1)
        self.assertEqual(store.list_credentials(self.company), [])
        self.assertEqual(store.delete_credential(self.company, "gitlab.example.com", "team", self.actor), 0)
        events = list(AuditEvent.objects(actor=self.actor).order_by("id"))
        self.assertEqual([event.action for event in events], ["git_credential.set", "git_credential.deleted"])
        self.assertNotIn(SECRET, repr([event.to_mongo().to_dict() for event in events]))

    def _task(self, repository):
        from types import SimpleNamespace

        return SimpleNamespace(
            user=self.actor, project=None, execution=None, script=SimpleNamespace(repository=repository)
        )

    def _not_a_hosted_repository(self):
        from unittest import mock

        from apiserver.bll import repositories as repositories_bll

        return mock.patch.object(repositories_bll, "record_use_quietly", lambda *args, **kwargs: None)

    def test_a_stored_token_is_never_matched_to_an_address_that_names_no_hosted_repository(self):
        from apiserver.bll import git_access

        store.set_credential(self.company, "gitlab.example.com", "team", "ci-bot", SECRET, self.actor)
        with self._not_a_hosted_repository(), self.assertRaises(errors.bad_request.ValidationError) as ctx:
            git_access.issue_for_task(
                self.company,
                self.actor,
                None,
                self._task("https://gitlab.example.com/team/project.git"),
                "task-x",
                None,
                None,
            )
        self.assertIn("assign a credential", str(ctx.exception))
        refused = AuditEvent.objects(actor=self.actor, action="git_token.refused").get()
        self.assertEqual(refused.detail["task"], "task-x")
        self.assertNotIn(SECRET, repr(refused.to_mongo().to_dict()))
        self.assertEqual(AuditEvent.objects(actor=self.actor, action="git_token.issued").count(), 0)
