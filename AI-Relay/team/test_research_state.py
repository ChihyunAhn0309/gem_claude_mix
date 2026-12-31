"""Offline research gates. Every project and journal lives in a temporary directory."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import research_state as state
else:
    import research_state as state


def metrics(times, **changes):
    case = dict(id="private-case", work=1, correct=True, duration_ms=times)
    return {"cases": [dict(case, **changes)]}


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.base)))
        self.directory = self.base / "AI-Relay/research"
        self.root = self.base / "private-project"
        self.root.mkdir()
        self.manifest = dict(experiment="trial-1", goal="latency", next="replicate",
                             required_tests=["unit"], tests="tests.json", artifacts=["model.py"],
                             measurements=dict(baseline="base.json", candidate="candidate.json",
                                               required_tails=["p99"], tolerance_pct=0))
        self.tests = dict(experiment="trial-1", exit_code=0, tests={"unit": "pass"})
        self.write("plan.json", self.manifest)
        self.write("tests.json", self.tests)
        self.write("base.json", metrics([10] * 100))
        self.write("candidate.json", metrics([9] * 100))
        (self.root / "model.py").write_bytes(b"private research content")

    def write(self, name, data):
        (self.root / name).write_text(json.dumps(data), encoding="utf-8")

    def test_required_actual_throughput_cannot_use_the_reciprocal_estimate(self):
        self.manifest["measurements"]["require_throughput"]=True
        self.write("plan.json",self.manifest)
        self.assertEqual(self.run_gate("hold")["reasons"],["missing_throughput"])
        self.write("base.json",metrics([10]*100,completed=100,wall_ms=1000))
        self.write("candidate.json",metrics([9]*100,completed=100,wall_ms=1100))
        self.assertEqual(self.run_gate("reject")["reasons"],["measurement_failed"])
        self.write("candidate.json",metrics([9]*100,completed=100,wall_ms=900))
        self.assertEqual(self.run_gate("adopt")["measurements"]["throughput_cases"],1)

    def run_gate(self, expected, manifest="plan.json", **opts):
        result = state.evaluate(self.root, manifest, **opts)
        self.assertEqual(result["decision"], expected, result)
        self.assertNotIn("private", json.dumps(result))
        return result

    def record(self, rev=0, level=4, delivery="complete", manifest="plan.json"):
        return state.record(self.root, "study", expected_revision=rev, level=level,
                            delivery=delivery, manifest=manifest)

    def read(self):
        return state.recover(self.root, "study")

    def journal(self):
        return next(self.directory.glob("*.json"))

    def test_verified_decision_is_reproducible_and_read_only(self):
        self.assertEqual(state.current_revision(self.root, "study"), 0)
        self.assertEqual(self.read()["decision"], "not_applicable")
        result = self.run_gate("adopt")
        self.assertEqual(self.run_gate("adopt"), result)
        self.assertEqual(result["measurements"]["min_samples"], 100)
        self.assertEqual(len(result["files"]), 5)
        self.assertFalse(self.directory.exists())

    def test_missing_or_unknown_test_and_command_error_hold(self):
        for changed in (dict(exit_code=1), dict(exit_code=False), dict(experiment="other"),
                        dict(tests={}), dict(tests={"unit": "unknown"}), dict(tests={"unit": "skipped"}),
                        dict(tests={"unit": True}), dict(tests={"unit": "pass", "extra": "fail"}),
                        dict(stdout="private experiment output")):
            with self.subTest(changed=changed):
                self.write("tests.json", dict(self.tests, **changed))
                self.run_gate("hold")
        (self.root / "tests.json").unlink()
        self.run_gate("hold")

    def test_confirmed_failure_is_rejection_only_with_valid_measurements(self):
        self.write("tests.json", dict(self.tests, tests={"unit": "fail"}))
        self.assertEqual(self.run_gate("reject")["reasons"], ["test_failed"])
        self.write("candidate.json", metrics([8] * 95 + [500] * 5))
        self.assertEqual(self.run_gate("reject")["reasons"], ["test_failed", "measurement_failed"])
        self.write("candidate.json", metrics([8] * 100, work=2))
        self.assertEqual(self.run_gate("hold")["reasons"], ["work_mismatch"])
        self.manifest.pop("measurements")
        self.write("plan.json", self.manifest)
        self.assertEqual(self.run_gate("reject")["reasons"], ["test_failed"])
        self.write("tests.json", self.tests)
        self.run_gate("adopt")

    def test_required_percentiles_bad_control_incomplete_or_incorrect_candidate(self):
        self.write("base.json", metrics([10] * 3))
        self.write("candidate.json", metrics([1, 1, 1000]))
        self.assertEqual(self.run_gate("hold")["reasons"], ["insufficient_samples"])
        self.write("base.json", metrics([10] * 100, correct=False))
        self.write("candidate.json", metrics([10] * 100))
        self.assertEqual(self.run_gate("hold")["reasons"], ["baseline_incorrect"])
        self.write("base.json", metrics([10] * 100))
        self.write("candidate.json", metrics([8] * 100, correct=False))
        self.assertEqual(self.run_gate("reject")["reasons"], ["measurement_failed"])
        self.write("candidate.json", metrics([8] * 99))
        self.assertEqual(self.run_gate("hold")["reasons"], ["repetition_mismatch"])
        (self.root / "candidate.json").unlink()
        self.run_gate("hold")

    def test_pinned_measurement_data_and_project_identity(self):
        expected = hashlib.sha256((self.root / "base.json").read_bytes()).hexdigest()
        plan = dict(self.manifest, sha256={"base.json": expected}, research_id="study")
        self.write("plan.json", plan)
        self.run_gate("adopt", research_id="study")
        self.assertEqual(self.run_gate("hold", research_id="another")["reasons"], ["research_mismatch"])
        self.write("base.json", metrics([1000] * 100))
        self.assertEqual(self.record()["reasons"], ["pinned_evidence_mismatch"])

    def test_invalid_untrusted_and_duplicate_inputs(self):
        for change in (dict(tests="candidate.json"), dict(required_tests=[]),
                       dict(required_tests=["unit", "unit"]), dict(goal="private project info"),
                       dict(experiment="sk-private"), dict(log="private"), dict(measurements=None),
                       dict(artifacts=["model.py", "./model.py"]), dict(artifacts=["tests.json"])):
            self.write("plan.json", dict(self.manifest, **change))
            self.run_gate("hold")
        (self.root / "plan.json").write_bytes(b'{"goal":"a","goal":"b"}')
        self.assertEqual(self.run_gate("hold")["reasons"], ["duplicate_field"])
        self.assertEqual(self.run_gate("hold", None)["reasons"], ["missing_manifest"])

    def test_unsafe_names_and_hard_links_never_accepted(self):
        for name in ("../outside", "/private", "a:b", r"\\host\share", "AUX.txt",
                     ".env", ".git/config", "private.log", "chat.txt", "credentials.json", "id_rsa"):
            self.write("plan.json", dict(self.manifest, artifacts=[name]))
            self.run_gate("hold")
        os.link(self.root / "model.py", self.base / "outside")
        self.write("plan.json", self.manifest)
        self.assertEqual(self.run_gate("hold")["reasons"], ["unsafe_evidence"])
        os.link(self.root / "plan.json", self.base / "outside-plan")
        self.assertEqual(self.run_gate("hold")["reasons"], ["unsafe_or_oversize_file"])

    def test_reject_linked_parent_directory(self):
        destination = self.base / "outside"
        destination.mkdir()
        (destination / "outside.txt").write_bytes(b"private")
        alias = self.root / "link"
        try:
            alias.symlink_to(destination, target_is_directory=True)
        except (OSError, NotImplementedError):
            if os.name != "nt":
                self.skipTest("Unable to create directory link")
            import _winapi
            _winapi.CreateJunction(str(destination), str(alias))
        self.write("plan.json", dict(self.manifest, artifacts=["link/outside.txt"]))
        self.run_gate("hold")

    def test_unverified_delivery_does_not_read_new_evidence(self):
        with patch.object(state, "_experiment", side_effect=AssertionError):
            for outcome in ("partial", "unknown", "failed"):
                result = self.run_gate("hold", delivery=outcome)
                self.assertEqual(result["reasons"], ["delivery_" + outcome])
        with self.assertRaises(state.Invalid):
            state.evaluate(self.root, "plan.json", "ok")

    def test_unknown_preserves_prior_verified_and_later_recovery_at_new_level(self):
        initial = self.record()
        self.assertEqual(initial, self.read())
        self.assertEqual(initial["verified"]["level"], 4)
        pending = self.record(1, 5, "unknown", "missing.json")
        self.assertEqual(pending["verified"], initial["verified"])
        self.assertEqual(pending["decision"], "hold")
        self.assertEqual(pending["pending"][0]["delivery"], "unknown")
        unconfirmed = self.record(2, 3, manifest="missing.json")
        self.assertEqual(unconfirmed["verified"], initial["verified"])
        self.assertEqual(len(unconfirmed["pending"]), 2)
        self.assertEqual(state.current_revision(self.root, "study"), 3)
        latest = self.record(3, 3)
        self.assertEqual(latest["verified"]["level"], 3)
        self.assertEqual(latest["pending"], unconfirmed["pending"])
        self.assertEqual(latest, self.read())
        self.assertNotIn("private", self.journal().read_text())
        self.assertFalse((self.directory.parent / "threads").exists())

    def test_previous_rejection_and_pending_metadata_survive_level_change(self):
        self.write("candidate.json", metrics([15] * 100))
        initial = self.record()
        self.assertEqual(initial["decision"], "reject")
        self.write("plan2.json", dict(self.manifest, experiment="trial-2"))
        waiting = self.record(1, 5, manifest="plan2.json")
        self.assertEqual(waiting["verified"], initial["verified"])
        self.assertEqual(waiting["pending"][0]["experiment"], "trial-2")
        self.assertEqual(waiting["pending"][0]["next"], "replicate")

    def test_changed_or_missing_inputs_invalidate_prior_conclusion_without_rewriting(self):
        saved = self.record()
        raw = self.journal().read_bytes()
        for item in saved["verified"]["files"]:
            path = self.root / item["path"]
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            stale = self.read()
            self.assertTrue(stale["stale"])
            self.assertEqual(stale["decision"], "hold")
            self.assertIsNone(stale["verified"])
            path.unlink()
            self.assertTrue(self.read()["stale"])
            path.write_bytes(original)
        self.assertEqual(raw, self.journal().read_bytes())
        self.assertEqual(self.read(), saved)

    def test_corrupt_journal_cannot_be_reused_even_at_revision_zero(self):
        self.record()
        file = self.journal()
        file.write_bytes(file.read_bytes().replace(b'"adopt"', b'"other"'))
        for fn in (self.read, self.record):
            with self.assertRaises(state.Invalid):
                fn()

    def test_changed_code_cannot_be_accepted_again_with_prior_trial_id(self):
        self.record()
        (self.root / "model.py").write_bytes(b"changed")
        held = self.record(1, manifest=Path("plan.json"))
        self.assertEqual(held["decision"], "hold")
        self.assertIn("experiment_changed", held["reasons"])
        self.assertIsNone(held["verified"])
        self.write("plan.json", dict(self.manifest, experiment="trial-2"))
        self.write("tests.json", dict(self.tests, experiment="trial-2"))
        self.assertEqual(self.record(2)["decision"], "adopt")

    def test_missing_default_local_state_is_created_only_on_record(self):
        with patch.dict(os.environ, {}), patch.object(state.Path, "home", return_value=self.base):
            os.environ.pop("LOCALAPPDATA", None)
            self.assertEqual(state.current_revision(self.root, "study"), 0)
            self.assertFalse((self.base / ".local").exists())
            self.assertEqual(self.record(), self.read())
            self.assertTrue((self.base / ".local/state/AI-Relay/research").is_dir())

    def test_workspace_and_research_keys_cannot_mix(self):
        self.record()
        self.assertEqual(state.current_revision(self.root, "other"), 0)
        second = self.base / "different-workspace"
        second.mkdir()
        self.assertEqual(state.current_revision(second, "study"), 0)
        _, second_path = state._location(second, "study", create=True)
        second_path.write_bytes(self.journal().read_bytes())
        with self.assertRaises(state.Invalid):
            state.recover(second, "study")

    def test_lock_revision_conflict_and_atomic_failure_do_not_lose_journal(self):
        original = self.record()
        path = self.journal()
        with self.assertRaisesRegex(state.Invalid, "revision_conflict"):
            self.record()
        with state._locked(path), self.assertRaisesRegex(state.Invalid, "research_locked"):
            self.record(1)
        for operation in ("replace", "fsync"):
            with patch.object(state.os, operation, side_effect=OSError("private")):
                with self.assertRaisesRegex(state.Invalid, "^invalid_or_unavailable_journal$"):
                    self.record(1, 5, "unknown")
            self.assertEqual(self.read(), original)
        self.assertEqual(set(self.directory.iterdir()), {path, path.with_suffix(".lock")})

    def test_evidence_change_during_record_does_not_save_decision(self):
        evaluate = state.evaluate

        def race(*args, **kwargs):
            result = evaluate(*args, **kwargs)
            (self.root / "model.py").write_bytes(b"modified")
            return result

        with patch.object(state, "evaluate", race), self.assertRaisesRegex(state.Invalid, "changed"):
            self.record()
        self.assertEqual(state.current_revision(self.root, "study"), 0)

    def test_journal_hardlinks_invalid_revisions_and_levels(self):
        for revision, level in ((-1, 4), (True, 4), (0, True), (0, 6), (0, 0)):
            with self.assertRaises(state.Invalid):
                self.record(revision, level)
        self.record()
        os.link(self.journal(), self.base / "outside")
        with self.assertRaises(state.Invalid):
            self.record(1)

    def test_cli_checks_exits_and_redaction(self):
        def cli(action, expected, *opts):
            with redirect_stdout(io.StringIO()) as output:
                status = state.main([action, "--workspace", str(self.root), *opts])
            self.assertEqual(status, expected, output.getvalue())
            self.assertNotIn("private", output.getvalue())
            return json.loads(output.getvalue())

        manifest = ("--manifest", "plan.json")
        self.assertEqual(cli("evaluate", 0, *manifest)["decision"], "adopt")
        settings = ("--id", "study", "--level", "4", "--delivery", "complete", *manifest)
        result = cli("record", 0, *settings, "--revision", "0")
        self.assertEqual(cli("recover", 0, "--id", "study"), result)
        cli("record", 2, *settings, "--revision", "0")
        cli("record", 2, *settings)
        cli("evaluate", 1, "--manifest", "private-missing.json")
        cli("record", 1, "--id", "study", "--level", "5", "--revision", "1", "--delivery", "unknown")
        cli("recover", 2, "--id", "private id")
        cli("private-invalid-argument", 2)


if __name__ == "__main__":
    unittest.main()
