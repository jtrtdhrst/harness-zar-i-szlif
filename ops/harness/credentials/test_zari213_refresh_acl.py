#!/usr/bin/env python3
"""Negative security regressions for root-only GitHub App token refresh paths.

No real provider calls, token reads, or persistent system paths are used.
Execute as a non-root test user. UID-0 ownership is simulated in fstat only.
"""
import importlib.util
import json
import os
import pathlib
import stat
import tempfile
import types
import unittest
from unittest.mock import call, patch

SOURCE = pathlib.Path(__file__).with_name("multica-zar-github-app-refresh.py")
spec = importlib.util.spec_from_file_location("refresh_acl_under_test", SOURCE)
refresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(refresh)


class ScopedWorkflowPermissionTests(unittest.TestCase):
    def test_only_scoped_implementer_and_release_roles_receive_workflows_write(self):
        allowed = {
            "implementer-harness", "implementer-product",
            "release-harness", "release-product",
        }
        for role in allowed:
            expected = dict(refresh.ROLE_PERMISSIONS[role.split("-", 1)[0]])
            expected["workflows"] = "write"
            self.assertEqual(refresh.ROLE_PERMISSIONS[role], expected)

        for role, permissions in refresh.ROLE_PERMISSIONS.items():
            if role not in allowed:
                with self.subTest(role=role):
                    self.assertNotIn("workflows", permissions)

    def test_mint_requests_only_the_exact_role_repository_and_permissions(self):
        with patch.dict(refresh.os.environ, {
                refresh.REVIEWER_OPT_IN: "true",
                refresh.REVIEWER_IDENTITY_MODE: "runtime",
                refresh.COO_RELEASE_APPROVAL_OPT_IN: "true"}):
            self._assert_mint_payloads_are_exact()

    def _assert_mint_payloads_are_exact(self):
        for role, permissions in refresh.ROLE_PERMISSIONS.items():
            with self.subTest(role=role):
                repos = refresh.ROLE_REPOS.get(role, refresh.REPOS)
                names = refresh.ROLE_REPO_NAMES.get(role, refresh.REPO_NAMES)
                app_id, installation_id = refresh._issuer_for_role(role)
                payload = {
                    "status": 201,
                    "app_id": app_id,
                    "installation_id": installation_id,
                    "token": "ghs_" + "x" * 50,
                    "expires_at": "2099-01-01T00:00:00Z",
                    "repositories": list(repos),
                    "permissions": permissions,
                }
                calls = []

                def fake_run(args, **kwargs):
                    calls.append(args[-1].split("--execute=", 1)[1])
                    return types.SimpleNamespace(
                        returncode=0, stdout=json.dumps(payload), stderr="")

                if role in (*refresh.INDEPENDENT_REVIEWER_ROLES,
                            *refresh.COO_RELEASE_APPROVAL_ROLES):
                    requests = []
                    response = {
                        "token": payload["token"],
                        "expires_at": payload["expires_at"],
                        "repositories": [{"full_name": repo} for repo in repos],
                        "permissions": permissions,
                    }

                    def fake_request(method, path, jwt, body=None):
                        requests.append((method, path, jwt, body))
                        if method == "GET" and path == "/app":
                            return 200, {"id": app_id, "slug": "multica-zar-i-szlif"}
                        if method == "GET" and path == f"/app/installations/{installation_id}":
                            return 200, {
                                "id": installation_id,
                                "app_id": app_id,
                                "account": {"login": refresh.REVIEWER_APP_OWNER},
                                "permissions": {**permissions, "contents": "write"},
                            }
                        if method == "POST":
                            return 201, response
                        raise AssertionError((method, path))

                    with patch.object(refresh, "_verify_reviewer_workspace_git_identity",
                                      return_value=True), \
                            patch.object(refresh, "_github_app_jwt", return_value="fixture.jwt"), \
                            patch.object(refresh, "_github_app_request", side_effect=fake_request):
                        grant = refresh.mint(role)
                    self.assertEqual([call[:2] for call in requests], [
                        ("GET", "/app"),
                        ("GET", f"/app/installations/{installation_id}"),
                        ("POST", f"/app/installations/{installation_id}/access_tokens"),
                    ])
                    self.assertEqual(requests[-1][2], "fixture.jwt")
                    self.assertEqual(requests[-1][3], {
                        "repositories": list(names), "permissions": permissions,
                    })
                else:
                    with patch.object(refresh.subprocess, "run", side_effect=fake_run):
                        grant = refresh.mint(role)
                    self.assertIn('"repositories"=>'+refresh.php_list(names), calls[0])
                    self.assertIn('"permissions"=>'+refresh.php_map(permissions), calls[0])

                self.assertEqual(grant["repositories"], list(repos))
                self.assertEqual(grant["permissions"], permissions)


class SafeRefreshPathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.parent = pathlib.Path(self.tmp.name) / "etc-multica-git-credential"
        self.parent.mkdir(mode=0o700)
        self.target = self.parent / "roles"
        self.original_fstat = os.fstat

    def run_refresh(self, *, uid=0, gid=0, lock_uid=0, writer_enabled='false', writer_denied=False,
                    publisher_enabled='false', publisher_denied=False):
        def root_fstat(fd):
            info = self.original_fstat(fd)
            owner = lock_uid if stat.S_ISREG(info.st_mode) else uid
            return types.SimpleNamespace(st_mode=info.st_mode, st_uid=owner,
                                         st_gid=gid, st_nlink=info.st_nlink)
        def mint_role(role):
            if writer_denied and role == refresh.WRITER_ROLE:
                raise RuntimeError("GitHub App writer permission not granted")
            if publisher_denied and role == refresh.CHECK_PUBLISHER_ROLE:
                raise RuntimeError("GitHub App checks permission not granted")
            return {"expires_at": "2099-01-01T00:00:00Z"}
        with patch.dict(refresh.os.environ, {
                refresh.WRITER_OPT_IN: writer_enabled,
                refresh.CHECK_PUBLISHER_OPT_IN: publisher_enabled}), \
             patch.object(refresh, "DEST", self.target), \
             patch.object(refresh.os, "geteuid", return_value=0), \
             patch.object(refresh.os, "fstat", side_effect=root_fstat), \
             patch.object(refresh, "mint", side_effect=mint_role) as minted, \
             patch.object(refresh, "write_token") as wrote, \
             patch.object(refresh, "cleanup_failed_writer", side_effect=refresh.retire_writer_grant) as cleanup:
            try:
                refresh.main()
            finally:
                self.minted_count = minted.call_count
                self.wrote_count = wrote.call_count
                self.cleanup_count = cleanup.call_count

    def test_good_0700_real_directory_and_0600_lock(self):
        self.run_refresh()
        expected = (len(refresh.ROLE_PERMISSIONS) - 2 -
                    len(refresh.INDEPENDENT_REVIEWER_ROLES) -
                    len(refresh.COO_RELEASE_APPROVAL_ROLES))
        self.assertEqual(self.minted_count, expected)
        self.assertEqual(self.wrote_count, expected)
        lock = self.target / ".refresh.lock"
        self.assertTrue(lock.is_file())
        self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o600)

    def test_writer_mint_requires_explicit_root_service_opt_in(self):
        self.run_refresh(writer_enabled='true')
        expected = (len(refresh.ROLE_PERMISSIONS) - 1 -
                    len(refresh.INDEPENDENT_REVIEWER_ROLES) -
                    len(refresh.COO_RELEASE_APPROVAL_ROLES))
        self.assertEqual(self.minted_count, expected)
        self.assertEqual(self.wrote_count, expected)

    def test_invalid_writer_gate_denied_before_any_token_issuance(self):
        with self.assertRaisesRegex(RuntimeError, "Invalid writer mint gate"):
            self.run_refresh(writer_enabled='yes')
        self.assertEqual(self.minted_count, 0)
        self.assertEqual(self.wrote_count, 0)

    def test_refused_optional_writer_grant_does_not_break_reader_rotation(self):
        self.run_refresh(writer_enabled='true', writer_denied=True)
        expected = (len(refresh.ROLE_PERMISSIONS) - 1 -
                    len(refresh.INDEPENDENT_REVIEWER_ROLES) -
                    len(refresh.COO_RELEASE_APPROVAL_ROLES))
        self.assertEqual(self.minted_count, expected)
        self.assertEqual(self.wrote_count, expected - 1)

    def test_refused_optional_publisher_grant_does_not_break_other_role_rotation(self):
        self.run_refresh(writer_enabled='true', publisher_enabled='true', publisher_denied=True)
        expected = (len(refresh.ROLE_PERMISSIONS) -
                    len(refresh.INDEPENDENT_REVIEWER_ROLES) -
                    len(refresh.COO_RELEASE_APPROVAL_ROLES))
        self.assertEqual(self.minted_count, expected)
        self.assertEqual(self.wrote_count, expected - 1)
        self.assertEqual(self.cleanup_count, 0,
                         "publisher refusal must not trigger writer cleanup")

    def test_disabled_writer_revokes_stale_role_file(self):
        self.target.mkdir(mode=0o700)
        stale = self.target / 'github-ops-writer.json'
        stale.write_text('nonsecret-test-marker')
        stale.chmod(0o600)
        self.run_refresh(writer_enabled='false')
        self.assertFalse(stale.exists(), "opt-out must revoke the stale role file")
        self.assertEqual(self.minted_count,
                         len(refresh.ROLE_PERMISSIONS) - 2 -
                         len(refresh.INDEPENDENT_REVIEWER_ROLES) -
                         len(refresh.COO_RELEASE_APPROVAL_ROLES))

    def test_disabled_writer_refuses_symlink_without_touching_target(self):
        self.target.mkdir(mode=0o700)
        victim = pathlib.Path(self.tmp.name) / 'victim-writer'
        victim.write_text('unchanged')
        (self.target / 'github-ops-writer.json').symlink_to(victim)
        with self.assertRaises(OSError):
            self.run_refresh(writer_enabled='false')
        self.assertEqual(victim.read_text(), 'unchanged')
        self.assertEqual(self.minted_count, 0)

    def test_symlinked_token_dir_refused_without_chmod_target(self):
        victim = pathlib.Path(self.tmp.name) / "victim"
        victim.mkdir(mode=0o755)
        victim.chmod(0o755)  # independent of CI/agent umask
        self.target.symlink_to(victim, target_is_directory=True)
        with self.assertRaises(OSError):
            self.run_refresh()
        self.assertEqual(stat.S_IMODE(victim.stat().st_mode), 0o755)
        self.assertEqual(self.minted_count, 0)

    def test_unsafe_directory_mode_refused(self):
        self.target.mkdir(mode=0o700)
        self.target.chmod(0o777)
        with self.assertRaisesRegex(RuntimeError, "Untrusted root-only"):
            self.run_refresh()
        self.assertEqual(self.minted_count, 0)

    def test_lock_symlink_refused(self):
        self.target.mkdir(mode=0o700)
        victim = pathlib.Path(self.tmp.name) / "victim-lock"
        victim.write_text("unchanged")
        (self.target / ".refresh.lock").symlink_to(victim)
        with self.assertRaises(OSError):
            self.run_refresh()
        self.assertEqual(victim.read_text(), "unchanged")
        self.assertEqual(self.minted_count, 0)

    def test_nonroot_directory_uid_refused(self):
        self.target.mkdir(mode=0o700)
        with self.assertRaisesRegex(RuntimeError, "Untrusted root-only"):
            self.run_refresh(uid=997)
        self.assertEqual(self.minted_count, 0)

    def test_nonroot_directory_gid_refused(self):
        self.target.mkdir(mode=0o700)
        with self.assertRaisesRegex(RuntimeError, "Untrusted root-only"):
            self.run_refresh(gid=981)
        self.assertEqual(self.minted_count, 0)

    def test_nonroot_lock_owner_refused(self):
        self.target.mkdir(mode=0o700)
        with self.assertRaisesRegex(RuntimeError, "Untrusted refresh lock"):
            self.run_refresh(lock_uid=997)
        self.assertEqual(self.minted_count, 0)

    def test_lock_mode_0644_refused(self):
        self.target.mkdir(mode=0o700)
        lock = self.target / ".refresh.lock"
        lock.write_text("existing")
        lock.chmod(0o644)
        with self.assertRaisesRegex(RuntimeError, "Untrusted refresh lock"):
            self.run_refresh()
        self.assertEqual(self.minted_count, 0)


class BghReaderOnlyTests(unittest.TestCase):
    def test_reader_only_projects_exact_grant_without_other_roles(self):
        from unittest.mock import Mock
        import runpy
        role = "github-ops-reader"
        image_role = refresh.IMAGE_READER_ROLE
        permissions = refresh.ROLE_PERMISSIONS[role]
        repos = set(refresh.REPOS)
        legacy_directory = pathlib.Path("/fixture/bgh-volume")
        image_directory = pathlib.Path("/fixture/image-volume")
        volume = {
            "validated_volume": Mock(side_effect=[image_directory, legacy_directory]),
            "project": Mock(),
            "PERMISSIONS": refresh.ROLE_PERMISSIONS[image_role],
            "REPOS": list(refresh.REPOS),
        }
        projector = {"check_dir": Mock(), "NODE_GID": 1000,
                     "PERMISSIONS": permissions, "REPOS": repos,
                     "SOURCE": "fixture-source", "TARGET": "fixture-target",
                     "project": Mock()}
        grants = {
            name: {"role": name, "permissions": refresh.ROLE_PERMISSIONS[name],
                   "repositories": sorted(refresh.ROLE_REPOS.get(name, refresh.REPOS)),
                   "expires_at": "2099-01-01T00:00:00Z"}
            for name in (role, image_role)
        }
        with patch.object(runpy, "run_path", side_effect=[volume, projector]), \
             patch.object(refresh, "mint", side_effect=lambda name: grants[name]) as mint, \
             patch.object(refresh, "write_token") as write, \
             patch.dict(os.environ, {
                 "GITHUB_OPS_IMAGE_APP_UUID": refresh.IMAGE_READER_APP_UUID,
                 "GITHUB_OPS_IMAGE_READER_VOLUME": refresh.IMAGE_READER_VOLUME,
             }):
            self.assertEqual(refresh.refresh_bgh_reader(), 0)
        self.assertEqual([call.args[0] for call in mint.call_args_list],
                         [role, image_role])
        self.assertEqual([call.args[0] for call in write.call_args_list],
                         [role, image_role])
        self.assertEqual(volume["project"].call_args_list,
                         [call(grants[role], legacy_directory),
                          call(grants[image_role], image_directory)])
        projector["project"].assert_called_once_with(
            "fixture-source", "fixture-target", role, permissions)

    def test_invalid_volume_fails_before_issuing_any_grant(self):
        from unittest.mock import Mock
        import runpy
        volume = {"validated_volume": Mock(side_effect=RuntimeError("denied"))}
        with patch.object(runpy, "run_path", side_effect=[volume, {}]), \
             patch.object(refresh, "mint") as mint, \
             patch.dict(os.environ, {
                 "GITHUB_OPS_IMAGE_APP_UUID": refresh.IMAGE_READER_APP_UUID,
                 "GITHUB_OPS_IMAGE_READER_VOLUME": refresh.IMAGE_READER_VOLUME,
             }):
            with self.assertRaisesRegex(RuntimeError, "denied"):
                refresh.refresh_bgh_reader()
        mint.assert_not_called()

    def test_image_reader_scope_mismatch_is_not_persisted_or_projected(self):
        from unittest.mock import Mock
        import runpy
        legacy_role = "github-ops-reader"
        image_role = refresh.IMAGE_READER_ROLE
        legacy_directory = pathlib.Path("/fixture/bgh-volume")
        image_directory = pathlib.Path("/fixture/image-volume")
        volume = {"validated_volume": Mock(side_effect=[image_directory, legacy_directory]),
                  "project": Mock(),
                  "PERMISSIONS": refresh.ROLE_PERMISSIONS[image_role],
                  "REPOS": list(refresh.REPOS)}
        projector = {"check_dir": Mock(), "NODE_GID": 1000,
                     "PERMISSIONS": refresh.ROLE_PERMISSIONS[legacy_role],
                     "REPOS": set(refresh.REPOS), "SOURCE": "source",
                     "TARGET": "target", "project": Mock()}
        legacy_grant = {"role": legacy_role,
                        "permissions": refresh.ROLE_PERMISSIONS[legacy_role],
                        "repositories": list(refresh.REPOS),
                        "expires_at": "2099-01-01T00:00:00Z"}
        invalid_image_grant = {"role": image_role,
                               "permissions": {"contents": "write"},
                               "repositories": list(refresh.REPOS),
                               "expires_at": "2099-01-01T00:00:00Z"}
        with patch.object(runpy, "run_path", side_effect=[volume, projector]), \
             patch.object(refresh, "mint",
                          side_effect=[legacy_grant, invalid_image_grant]) as mint, \
             patch.object(refresh, "write_token") as write, \
             patch.dict(os.environ, {
                 "GITHUB_OPS_IMAGE_APP_UUID": refresh.IMAGE_READER_APP_UUID,
                 "GITHUB_OPS_IMAGE_READER_VOLUME": refresh.IMAGE_READER_VOLUME,
             }):
            with self.assertRaisesRegex(RuntimeError, "Image-reader grant scope mismatch"):
                refresh.refresh_bgh_reader()
        self.assertEqual([call.args[0] for call in mint.call_args_list],
                         [legacy_role, image_role])
        write.assert_called_once_with(legacy_role, legacy_grant)
        self.assertEqual(volume["project"].call_args_list,
                         [call(legacy_grant, legacy_directory)])

    def test_reader_mode_never_enters_legacy_role_loop(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = pathlib.Path(temp) / "root"
            parent.mkdir(mode=0o700)
            original = os.fstat
            def root_owned(fd):
                st = original(fd)
                return types.SimpleNamespace(st_mode=st.st_mode,
                    st_uid=0, st_gid=0, st_nlink=st.st_nlink)
            with patch.object(refresh, "DEST", parent / "roles"), \
                 patch.object(refresh.os, "geteuid", return_value=0), \
                 patch.object(refresh.os, "fstat", side_effect=root_owned), \
                 patch.object(refresh, "refresh_bgh_reader", return_value=0) as reader, \
                 patch.object(refresh, "selected_roles") as legacy, \
                 patch.object(refresh, "retire_writer_grant") as retire:
                self.assertEqual(refresh.main(reader_only=True), 0)
            reader.assert_called_once_with()
            legacy.assert_not_called()
            retire.assert_not_called()


if __name__ == "__main__":
    unittest.main()



class FailClosedRefreshIntegration(unittest.TestCase):
    def test_later_refresh_failure_revokes_publisher_but_preserves_unrelated_roles(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = pathlib.Path(temporary) / "roles"
            target.mkdir(mode=0o700)
            unrelated = target / "release.json"
            unrelated.write_text('{"role":"release","marker":"preserve"}\n')
            unrelated.chmod(0o600)
            publisher_role = refresh.CHECK_PUBLISHER_ROLE
            publisher = {
                "token": "ghs_" + "p" * 50,
                "expires_at": "2099-01-01T00:00:00Z",
                "app_id": refresh.APP_ID,
                "installation_id": refresh.INSTALLATION_ID,
                "repositories": sorted(refresh.REPOS),
                "permissions": refresh.ROLE_PERMISSIONS[publisher_role],
                "role": publisher_role,
            }
            writer = {
                "token": "ghs_" + "w" * 50,
                "expires_at": "2099-01-01T00:00:00Z",
                "app_id": refresh.APP_ID,
                "installation_id": refresh.INSTALLATION_ID,
                "repositories": sorted(refresh.REPOS),
                "permissions": refresh.ROLE_PERMISSIONS[refresh.WRITER_ROLE],
                "role": refresh.WRITER_ROLE,
            }
            original_fstat = os.fstat

            def root_owned_fstat(fd):
                info = original_fstat(fd)
                return types.SimpleNamespace(st_mode=info.st_mode, st_uid=0,
                                             st_gid=0, st_nlink=info.st_nlink)

            with patch.object(refresh, "DEST", target), \
                 patch.object(refresh.os, "geteuid", return_value=0), \
                 patch.object(refresh.os, "fstat", side_effect=root_owned_fstat), \
                 patch.object(refresh.os, "fchown"), \
                 patch.object(refresh, "selected_roles",
                              return_value=[refresh.WRITER_ROLE, publisher_role]), \
                 patch.object(refresh, "mint",
                              side_effect=[writer, publisher]), \
                 patch.object(refresh, "cleanup_failed_writer") as writer_cleanup, \
                 patch.object(refresh, "revoke_new_writer_token", return_value=True) as revoke, \
                 patch.dict(os.environ, {
                     "GITHUB_OPS_IMAGE_APP_UUID": "fixture-app",
                     "GITHUB_OPS_IMAGE_READER_VOLUME": "",
                 }, clear=True):
                with self.assertRaisesRegex(RuntimeError,
                                            "Incomplete image-reader rotation configuration"):
                    refresh._refresh_core()

            self.assertFalse((target / f"{publisher_role}.json").exists())
            self.assertEqual(unrelated.read_text(),
                             '{"role":"release","marker":"preserve"}\n')
            writer_cleanup.assert_called_once_with()
            revoke.assert_called_once_with(publisher["token"])

    def test_main_does_not_cleanup_after_core_releases_lock(self):
        # Lifecycle cleanup is performed inside _refresh_core while flock is
        # held. An outer catch would reintroduce a cross-refresh race.
        with patch.object(refresh, "_refresh_core", side_effect=RuntimeError("nonwriter mint failed")), \
             patch.object(refresh, "cleanup_failed_writer") as cleanup:
            with self.assertRaisesRegex(RuntimeError, "nonwriter mint failed"):
                refresh.main()
            cleanup.assert_not_called()

    def test_failed_reader_only_does_not_create_writer_cleanup(self):
        with patch.object(refresh, "_refresh_core", side_effect=RuntimeError("reader unavailable")), \
             patch.object(refresh, "cleanup_failed_writer") as cleanup:
            with self.assertRaisesRegex(RuntimeError, "reader unavailable"):
                refresh.main(reader_only=True)
            cleanup.assert_not_called()

    def test_provider_failure_still_retire_all_writer_locations(self):
        from unittest.mock import call
        fake = {
            "WRITER_TARGET": pathlib.Path("/test/projection/writer.json"),
            "WRITER_RUNTIME": pathlib.Path("/test/runtime/writer.json"),
        }
        retire = unittest.mock.Mock(return_value=True)
        fake["retire_writer_target"] = retire
        with patch.object(refresh, "revoke_existing_writer_at_github",
                          side_effect=RuntimeError("provider unavailable")), \
             patch.object(refresh, "retire_writer_grant") as source_retire, \
             patch("runpy.run_path", return_value=fake):
            with self.assertRaisesRegex(RuntimeError, "cleanup incomplete"):
                refresh.cleanup_failed_writer()
            source_retire.assert_called_once_with()
            self.assertEqual(retire.call_args_list,
                             [call(fake["WRITER_TARGET"]), call(fake["WRITER_RUNTIME"])])

    def test_provider_revoke_uses_scoped_root_file_and_delete_method(self):
        import stat
        import json
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            path = root / "github-ops-writer.json"
            payload = {
                "role": refresh.WRITER_ROLE,
                "app_id": refresh.APP_ID,
                "installation_id": refresh.INSTALLATION_ID,
                "repositories": list(refresh.REPOS),
                "permissions": refresh.ROLE_PERMISSIONS[refresh.WRITER_ROLE],
                "token": "ghs_" + "x" * 55,
            }
            path.write_text(json.dumps(payload))
            path.chmod(0o600)
            answer = MagicMock()
            answer.status = 204
            response = MagicMock()
            response.__enter__.return_value = answer
            trusted_stat = os.fstat
            def root_owned_stat(fd):
                original = trusted_stat(fd)
                return type("RootStat", (), dict(st_mode=original.st_mode, st_uid=0,
                                                 st_gid=0, st_nlink=original.st_nlink))()
            opener = MagicMock()
            opener.open.return_value = response
            with patch.object(refresh, "DEST", root), \
                 patch.object(refresh.os, "fstat", side_effect=root_owned_stat), \
                 patch.object(refresh, "_github_api_opener", return_value=opener):
                self.assertTrue(refresh.revoke_existing_writer_at_github())
                request = opener.open.call_args.args[0]
                self.assertEqual(request.get_method(), "DELETE")
                self.assertEqual(request.full_url, "https://api.github.com/installation/token")
            self.assertTrue(path.exists())
