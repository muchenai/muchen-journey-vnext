"""Protected host orchestration using doubles for all production services."""
from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deploy.tester_exploration_reset import host


class ResetHostTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.work = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.lock = self.work / ".schema-upgrade.lock"
        self.lock.touch()
        stack.enter_context(patch.object(host, "ROOT", self.work))
        stack.enter_context(patch.object(host.socket, "gethostname", return_value="journey-next-staging"))
        stack.enter_context(patch.dict(sys.modules, fcntl=types.SimpleNamespace(LOCK_EX=1, LOCK_NB=2, flock=lambda *_: None)))
        if not hasattr(os, "O_NOFOLLOW"):
            stack.enter_context(patch.object(os, "O_NOFOLLOW", 0, create=True))
        self.guard = stack.enter_context(patch.object(host, "guard_live", return_value=(self.work, {})))
        self.db = stack.enter_context(patch.object(host, "invoke_db"))
        self.backup = stack.enter_context(patch.object(host, "verified_backup"))
        self.sha = "a" * 64
        self.fp = "b" * 64
        self.plan = {"accounts": [{"ordinal": 1}, {"ordinal": 2}], "fingerprint": self.fp}
        self.result = {"status": "APPLIED", "counts": {"reviews": 3}, "accounts": [{"ordinal": 1}, {"ordinal": 2}],
                       "fingerprint": self.fp, "backup_digest": self.sha}
        self.observation = {"marker": self.result, "observed_after_commit": [
            {"ordinal": 1, "counts": {"work": 1}}, {"ordinal": 2, "counts": {"work": 0}}]}
        self.backup.return_value = (self.sha, self.result)

    def apply(self):
        return host.remote(self.work, "apply", self.fp, "x" * 32, "12345678", "1")

    def test_plan_only_reads(self):
        self.db.return_value = self.plan
        self.assertEqual(host.remote(self.work, "plan", "", "", "12345678", "1"), self.plan)
        self.assertEqual([call.args[3] for call in self.db.call_args_list], ["plan"])
        self.backup.assert_not_called()

    def test_scope_change_prevents_rehearsal_and_apply(self):
        self.db.side_effect = [None, {**self.plan, "fingerprint": "c" * 64}]
        with self.assertRaisesRegex(RuntimeError, "LIVE_SCOPE_CHANGED"):
            self.apply()
        self.backup.assert_not_called()

    def test_restore_failure_prevents_live_write(self):
        self.db.side_effect = [None, self.plan]
        self.backup.side_effect = RuntimeError("RESTORE_FAILED")
        with self.assertRaisesRegex(RuntimeError, "RESTORE_FAILED"):
            self.apply()
        self.assertEqual([call.args[3] for call in self.db.call_args_list], ["receipt", "plan"])

    def test_release_changed_after_rehearsal_prevents_live_write(self):
        self.db.side_effect = [None, self.plan]
        self.guard.side_effect = [(self.work, {}), RuntimeError("RELEASE_PATH")]
        with self.assertRaisesRegex(RuntimeError, "RELEASE_PATH"):
            self.apply()
        self.assertEqual([call.args[3] for call in self.db.call_args_list], ["receipt", "plan"])

    def test_exact_rehearsal_then_one_live_application(self):
        self.db.side_effect = [None, self.plan, self.result, self.observation]
        receipt = self.apply()
        self.assertEqual(receipt["status"], "APPLIED")
        self.assertEqual(receipt["observed_after_commit"], self.observation["observed_after_commit"])
        self.assertEqual([call.args[3] for call in self.db.call_args_list], ["receipt", "plan", "apply", "receipt"])
        self.assertEqual(self.db.call_args_list[-2].args[-2:], (self.fp, self.sha))

    def test_replay_returns_original_without_touching_new_work(self):
        self.db.return_value = self.observation
        with patch.object(host, "verify_previous_backup") as verify:
            self.assertEqual(self.apply()["status"], "ALREADY_APPLIED")
            verify.assert_called_once_with(self.result)
        self.backup.assert_not_called()
        self.assertEqual([call.args[3] for call in self.db.call_args_list], ["receipt"])

    def test_committed_receipt_must_match_new_read_only_transaction(self):
        self.observation["marker"] = {**self.result, "backup_digest": "d" * 64}
        self.db.side_effect = [None, self.plan, self.result, self.observation]
        with self.assertRaisesRegex(RuntimeError, "COMMITTED_AUDIT_MISMATCH"):
            self.apply()

    def test_wrong_host_and_unrestricted_inputs_refused(self):
        with patch.object(host.socket, "gethostname", return_value="other"):
            with self.assertRaisesRegex(RuntimeError, "HOST_SCOPE"):
                self.apply()
        for mode, fingerprint in [("drop", self.fp), ("apply", "scope"), ("plan", self.fp)]:
            with self.assertRaises(RuntimeError):
                host.check_parameters(mode, fingerprint, "", "12345678", "1")
        self.db.assert_not_called()

    def test_real_archive_of_code_only_compiles(self):
        from contextlib import redirect_stdout
        from io import StringIO
        import ast

        sink = StringIO()
        with patch.dict(os.environ, GITHUB_RUN_ID="12345678", GITHUB_RUN_ATTEMPT="1"), \
                patch.object(sys, "argv", ["host.py", "plan"]), redirect_stdout(sink):
            host.render()
        script = sink.getvalue()
        compile(script, "<ssh-stdin>", "exec")
        data = next(s.value for s in ast.parse(script).body if isinstance(s, ast.Assign)
                    and isinstance(s.targets[0], ast.Name) and s.targets[0].id == "files")
        self.assertEqual(set(ast.literal_eval(data)), set(host.SOURCES))
        self.assertNotIn(".env", host.SOURCES)


if __name__ == "__main__":
    unittest.main()
