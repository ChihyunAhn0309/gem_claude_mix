"""Opt-in thread reuse, offline tests on temporary folders only."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

if __package__:
    from . import continuity as reuse, levels
else:
    import continuity as reuse
    import levels


# Fixed hashes from the four-level release, before any migration code runs.
_OLD_MAX = "040003b1d4abbefd50fd7dae178dfef4a86593dc047eedb732427a0d68ea6b9d"
_OLD_XHIGH = "9b22275678e4239ce9d1f325c1f0b521680f74c15622116d406acd0556492eb4"
# Five-level L4 before the 26k -> 32k XHigh allowance update.
_L4_XHIGH_26K = "73679763c8ae6ce8a55e7223643ee13eb7373fd91d05477cdca0d53eb1d193d5"


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(root)))
        self.directory = root / "AI-Relay" / "threads"
        self.folder = root / "private-research"
        self.other = root / "second-research"
        self.folder.mkdir()
        self.other.mkdir()
        self.plan = levels.team_plan(4, "dual")
        self.conversation = str(uuid.uuid4())

    def open(self, mode="fresh", **options):
        handle = reuse.begin(options.get("folder", self.folder), options.get("plan", self.plan), mode,
                             expected=options.get("expected"), expected_revision=options.get("expected_revision"))
        self.addCleanup(handle.close)
        return handle

    def seed(self):
        handle = self.open()
        self.assertIsNone(handle.conversation)
        handle.commit(self.conversation)
        handle.close()
        return next(self.directory.glob("*.json"))

    def test_reuse_with_exact_id_and_no_private_metadata(self):
        pointer = self.seed()
        data = json.loads(pointer.read_bytes())
        self.assertEqual(data["conversation"], self.conversation)
        self.assertNotIn("private-research", pointer.read_text())
        self.assertEqual(list(self.folder.iterdir()), [])
        active = self.open("resume", plan=dict(reversed(self.plan.items())))
        self.assertEqual(active.conversation, self.conversation)
        active.commit(self.conversation)
        self.assertRaises(ValueError, active.commit, self.conversation)
        active.close()
        self.assertEqual(self.open("resume").conversation, self.conversation)

    def test_invalid_route_or_missing_preserves_verified_state(self):
        self.assertRaises(ValueError, self.open, "resume")
        self.assertRaises(ValueError, self.open, "continue")
        pointer = self.seed()
        for plan in (levels.team_plan(4, "A"), levels.team_plan(4, "B"),
                     levels.team_plan(4, lead="carbon"), levels.team_plan(3),
                     levels.team_plan(4, claude_effort="max"),
                     levels.team_plan(4, opus="55"), {}):
            self.assertRaises(ValueError, self.open, "resume", plan=plan)
        self.assertRaises(ValueError, self.open, "resume", folder=self.other)
        sibling = self.open(folder=self.other)
        sibling.commit(str(uuid.uuid4()))
        sibling.close()
        target = next(f for f in self.directory.glob("*.json") if f != pointer)
        target.write_bytes(pointer.read_bytes())
        self.assertRaises(ValueError, self.open, "resume", folder=self.other)
        self.assertEqual(self.open("resume").conversation, self.conversation)

    def test_expected_id_checked_before_consuming_pointer(self):
        pointer = self.seed()
        data = pointer.read_bytes()
        self.assertRaises(ValueError, self.open, "fresh", expected=self.conversation)
        self.assertRaises(ValueError, self.open, "resume", expected="bad")
        self.assertRaises(ValueError, self.open, "resume", expected=str(uuid.uuid4()))
        self.assertEqual(pointer.read_bytes(), data)
        active = self.open("resume", expected=self.conversation)
        self.assertIsNone(active.committed)
        active.commit(self.conversation)
        self.assertEqual(active.committed, self.conversation)

    def test_legacy_and_cumulative_usage_round_trip(self):
        pointer = self.write_history(1)
        self.assertEqual(json.loads(pointer.read_bytes())["version"], 1)
        handle = self.open("resume")
        self.assertIsNone(handle.previous_usage)
        counts = dict(input_tokens=70, output_tokens=30, total_tokens=100,
                      thinking_tokens=None, cache_read_tokens=0)
        handle.commit(self.conversation, usage={**counts, "prompt": "not-for-storage", "other": 5})
        handle.close()
        raw = pointer.read_bytes()
        self.assertNotIn(b"not-for-storage", raw)
        self.assertEqual(json.loads(raw)["version"], 3)
        self.assertEqual(json.loads(raw)["revision"], handle.committed_revision)
        self.assertEqual(json.loads(raw)["usage"], counts)
        handle = self.open("resume")
        self.assertEqual(handle.previous_usage, counts)
        handle.previous_usage.clear()
        self.assertEqual(handle.previous_usage, counts)
        handle.commit(self.conversation, {"total_tokens": 175})
        handle.close()
        self.assertEqual(self.open("resume").previous_usage, {"total_tokens": 175})

    def test_unusable_usage_does_not_prevent_resume(self):
        for source in (None, {}, "private", {"other": "private"}, {"total_tokens": None},
                       {"output_tokens": -1}, {"input_tokens": True, "output_tokens": 7},
                       {"cache_read_tokens": 3.5}, {"total_tokens": "private"},
                       {"thinking_tokens": 10**3000}):
            handle = self.open()
            self.assertIsNone(handle.previous_usage)
            handle.commit(self.conversation, source)
            handle.close()
            pointer = next(self.directory.glob("*.json"))
            self.assertNotIn(b"private", pointer.read_bytes())
            resumed = self.open("resume")
            self.assertEqual(resumed.conversation, self.conversation)
            self.assertIsNone(resumed.previous_usage)
            resumed.close()

    def test_usage_must_match_checksum(self):
        handle = self.open()
        handle.commit(self.conversation, {"total_tokens": 17})
        handle.close()
        pointer = next(self.directory.glob("*.json"))
        pointer.write_bytes(pointer.read_bytes().replace(b'"total_tokens":17', b'"total_tokens":18'))
        self.assertRaises(ValueError, self.open, "resume")

    def test_valid_pointer_without_valid_optional_counters(self):
        pointer = self.write_history(1)
        item = json.loads(pointer.read_bytes())
        item.pop("checksum")
        item["version"] = 2
        for record in (item, dict(item, usage={"total_tokens": -1}), dict(item, usage="bad")):
            pointer.write_bytes(reuse._encode(dict(record, checksum=reuse._hash(record))))
            handle = self.open("resume")
            self.assertIsNone(handle.previous_usage)
            self.assertEqual(handle.conversation, self.conversation)
            handle.close()

    def test_same_id_concurrent_commit_or_pending_blocks_runner_before_next_launch(self):
        if __package__:
            from . import thread_runner
        else:
            import thread_runner
        args = SimpleNamespace(task="first", protect=[], thread="fresh", research_id="study")
        for pending in (False, True):
            sent = []
            after = []

            def launch(task, plan, folder, protected, *, thread, research_id):
                sent.append(task)
                self.assertEqual(research_id, "study")
                self.assertIsNone(thread.committed_revision)
                thread.commit(self.conversation)
                return 0

            def during_input():
                if after:
                    return ""
                other = self.open("resume")
                other.mark_dispatched()
                if not pending:
                    other.commit(self.conversation)
                other.close()
                after.append(next(self.directory.glob("*.json")).read_bytes())
                return "must not be sent"

            with patch.object(reuse.time, "time", return_value=100), \
                    patch.object(thread_runner, "_next", side_effect=during_input), \
                    patch.object(thread_runner.local_ops, "route", return_value=None), \
                    redirect_stdout(io.StringIO()) as output:
                self.assertEqual(thread_runner.run(args, self.plan, self.folder, True, launch), 2)
            self.assertEqual(sent, ["first"])
            self.assertNotIn(self.conversation, output.getvalue())
            self.assertEqual(after[0], next(self.directory.glob("*.json")).read_bytes())
            if pending:
                self.assertEqual(after[0], reuse._PENDING)
                self.assertRaises(ValueError, self.open, "resume")
            else:
                self.assertEqual(json.loads(after[0])["conversation"], self.conversation)
                self.assertIn("갱신", output.getvalue())

    def test_revision_required_on_new_format_and_checked_under_lock(self):
        pointer = self.seed()
        item = json.loads(pointer.read_bytes())
        self.assertEqual(item["version"], 3)
        revision = item.pop("revision")
        self.open("resume", expected=self.conversation, expected_revision=revision).close()
        self.assertRaises(ValueError, self.open, "resume", expected_revision=revision)
        self.assertRaises(ValueError, self.open, "resume", expected=self.conversation,
                          expected_revision=str(uuid.uuid4()))
        item.pop("checksum")
        for malformed in (item, dict(item, revision="private")):
            pointer.write_bytes(reuse._encode(dict(malformed, checksum=reuse._hash(malformed))))
            self.assertRaises(ValueError, self.open, "resume")
        self.write_history(1)
        self.assertRaises(ValueError, self.open, "resume", expected=self.conversation,
                          expected_revision=revision)

    def write_history(self, stamp, route=None, usage=None):
        project, current = reuse._binding(self.folder, self.plan)
        pointer = reuse._pointer(project)
        pointer.write_bytes(reuse._record((project, route or current), self.conversation, stamp, usage))
        return pointer

    def test_old_pointers_do_not_expire_and_refresh_on_commit(self):
        now = 100_000_000
        with patch.object(reuse.time, "time", return_value=now):
            for age in (0, 86_399, 86_400, 86_401, 365 * 86_400, now):
                for usage in (None, {"total_tokens": 83}):
                    with self.subTest(age=age, usage=usage):
                        pointer = self.write_history(now - age, usage=usage)
                        handle = self.open("resume")
                        self.assertEqual(handle.conversation, self.conversation)
                        self.assertEqual(handle.previous_usage, usage)
                        handle.commit(self.conversation, {"total_tokens": 97})
                        handle.close()
                        self.assertEqual(json.loads(pointer.read_bytes())["saved"], now)

    def test_invalid_timestamps_preserve_record(self):
        with patch.object(reuse.time, "time", return_value=100_000):
            for invalid in (100_001, -1, True, "1234", 12.3, None):
                with self.subTest(stamp=invalid):
                    pointer = self.write_history(invalid)
                    raw = pointer.read_bytes()
                    self.assertRaises(ValueError, self.open, "resume")
                    self.assertEqual(pointer.read_bytes(), raw)

    def test_old_routes_require_matching_settings_and_upgrade_on_success(self):
        cases = ((_OLD_MAX, 5, 4, None), (_OLD_XHIGH, 4, 5, {"total_tokens": 13}),
                 (_L4_XHIGH_26K, 4, 5, {"total_tokens": 29}))
        for route, level, incorrect, usage in cases:
            with self.subTest(old=route):
                pointer = self.write_history(100_000, route, usage)
                before = pointer.read_bytes()
                same_effort = levels.team_plan(level)["claude_effort"]
                for other in (levels.team_plan(incorrect), levels.team_plan(incorrect, claude_effort=same_effort),
                              levels.team_plan(level, "A"), levels.team_plan(level, lead="carbon"),
                              levels.team_plan(level, opus="55"), levels.team_plan(level, panel=True)):
                    with self.assertRaisesRegex(ValueError, "L5"):
                        self.open("resume", plan=other)
                    self.assertEqual(pointer.read_bytes(), before)
                plan = levels.team_plan(level)
                handle = self.open("resume", plan=plan)
                self.assertEqual(handle.conversation, self.conversation)
                self.assertEqual(handle.previous_usage, usage)
                handle.commit(self.conversation, {"total_tokens": 77})
                handle.close()
                updated = json.loads(pointer.read_bytes())
                self.assertEqual(updated["route"], reuse._hash(plan))
                self.assertNotEqual(updated["route"], route)
                self.assertEqual(updated["usage"], {"total_tokens": 77})

    def test_xhigh_overrides_resume_only_the_same_26k_route(self):
        for level in range(1, 6):
            for accounts in ("dual", "A", "B"):
                with self.subTest(level=level, accounts=accounts):
                    plan = levels.team_plan(level, accounts, lead="carbon", opus="55",
                                            claude_effort="xhigh", panel=accounts=="dual" and level>=4)
                    self.assertEqual(plan["max_output"], 32000)
                    former = dict(plan, max_output=26000)
                    pointer = self.write_history(1, reuse._hash(former), {"total_tokens": 19})
                    handle = self.open("resume", plan=plan, expected=self.conversation)
                    self.assertEqual(handle.previous_usage, {"total_tokens": 19})
                    handle.commit(self.conversation)
                    handle.close()
                    self.assertEqual(json.loads(pointer.read_bytes())["route"], reuse._hash(plan))

    def test_cap_upgrade_does_not_admit_other_historical_routes(self):
        old = dict(self.plan, max_output=26000)
        for other in (dict(old, max_output=25999), dict(old, timeout=601),
                      dict(old, roles={}), dict(old, label="other"),
                      dict(old, claude_effort="high"), dict(old, label="최우선", level=5)):
            pointer = self.write_history(1, reuse._hash(other))
            before = pointer.read_bytes()
            self.assertRaises(ValueError, self.open, "resume")
            self.assertEqual(pointer.read_bytes(), before)

    def test_new_pointers_never_cross_levels_even_with_matching_effort(self):
        for source, target in ((4, 5), (5, 4)):
            for effort in ("xhigh", "max", "high"):
                with self.subTest(source=source, effort=effort):
                    plan = levels.team_plan(source, claude_effort=effort)
                    handle = self.open(plan=plan)
                    handle.commit(self.conversation)
                    handle.close()
                    other = levels.team_plan(target, claude_effort=effort)
                    self.assertRaises(ValueError, self.open, "resume", plan=other)
                    self.open("resume", plan=plan).close()

    def test_no_resume_after_failed_or_replaced_session(self):
        for mode in ("fresh", "resume"):
            self.seed()
            handle = self.open(mode)
            handle.mark_dispatched()
            handle.close()
            self.assertRaises(ValueError, handle.commit, self.conversation)
            with self.assertRaisesRegex(ValueError, "STATE.md"):
                self.open("resume")
        self.seed()
        active = self.open("resume")
        active.mark_dispatched()
        self.assertRaises(ValueError, active.commit, str(uuid.uuid4()))
        active.close()
        self.assertRaises(ValueError, self.open, "resume")

    def test_preflight_close_preserves_exact_pointer_even_on_fresh_request(self):
        pointer = self.seed()
        before = pointer.read_bytes()
        for mode in ("fresh", "resume"):
            handle = self.open(mode)
            self.assertFalse(handle.dispatched)
            handle.close()
            self.assertRaises(ValueError, handle.mark_dispatched)
            self.assertEqual(pointer.read_bytes(), before)
            self.assertFalse(pointer.with_suffix(".checkpoint").exists())
        self.assertEqual(self.open("resume").conversation, self.conversation)

    def test_interruption_retains_metadata_but_cannot_resume_unverified_remote(self):
        pointer = self.seed()
        previous = json.loads(pointer.read_bytes())
        active = self.open("resume")
        active.mark_dispatched()
        self.assertTrue(active.dispatched)
        self.assertRaises(ValueError, active.mark_dispatched)
        active.close()
        checkpoint = pointer.with_suffix(".checkpoint").read_bytes()
        self.assertNotIn(self.conversation.encode(), checkpoint)
        self.assertNotIn(b"private-research", checkpoint)
        record = json.loads(checkpoint)
        self.assertEqual(record.pop("checksum"), reuse._hash(record))
        self.assertEqual(record["saved"], previous["saved"])
        self.assertEqual(record["route"], previous["route"])
        self.assertEqual(record["project"], previous["project"])
        self.assertRaises(ValueError, reuse._read, checkpoint, reuse._binding(self.folder, self.plan))
        with self.assertRaisesRegex(ValueError, "마지막 성공 시각 .* UTC.*STATE.md"):
            reuse.resume_level(self.folder)
        with self.assertRaisesRegex(ValueError, "STATE.md"):
            self.open("resume")
        replacement = self.open()
        replacement.mark_dispatched()
        new_id = str(uuid.uuid4())
        replacement.commit(new_id)
        replacement.close()
        self.assertEqual(self.open("resume").conversation, new_id)
        self.assertEqual(pointer.with_suffix(".checkpoint").read_bytes(), checkpoint)

    def test_invalid_checkpoint_neither_reopens_remote_nor_reports_untrusted_data(self):
        pointer = self.seed()
        active = self.open("resume")
        active.mark_dispatched()
        active.close()
        path = pointer.with_suffix(".checkpoint")
        for invalid in (b"bad", b'{"saved":"private"}', b"[]" * 500):
            path.write_bytes(invalid)
            with self.assertRaises(ValueError) as error:
                self.open("resume")
            self.assertEqual(str(error.exception), reuse.RECOVERY_NOTICE)

    def test_failed_pending_write_restores_previous_verified_pointer(self):
        pointer = self.seed()
        before = pointer.read_bytes()
        active = self.open("resume")
        with patch.object(os, "fsync", side_effect=[None, OSError, None]):
            self.assertRaises(ValueError, active.mark_dispatched)
        self.assertFalse(active.dispatched)
        active.close()
        self.assertEqual(pointer.read_bytes(), before)
        self.assertEqual(self.open("resume").conversation, self.conversation)

    def test_failed_checkpoint_does_not_consume_verified_pointer(self):
        pointer = self.seed()
        before = pointer.read_bytes()
        active = self.open("resume")
        with patch.object(os, "replace", side_effect=OSError):
            self.assertRaises(ValueError, active.mark_dispatched)
        self.assertFalse(active.dispatched)
        active.close()
        self.assertEqual(pointer.read_bytes(), before)
        self.assertEqual(list(self.directory.iterdir()), [pointer])
        self.assertEqual(self.open("resume").conversation, self.conversation)

    def test_auto_resume_uses_saved_level_and_rechecks_other_settings(self):
        self.assertRaises(ValueError, reuse.resume_level, self.folder)
        self.assertFalse(self.directory.exists())
        for level in levels.PROFILES:
            options = dict(lead="carbon", opus="55", panel=level >= 4, claude_effort="high")
            plan = levels.team_plan(level, "dual", **options)
            handle = self.open(plan=plan)
            handle.commit(self.conversation, {"total_tokens": 27})
            handle.close()
            pointer = next(self.directory.glob("*.json"))
            before = pointer.read_bytes()
            self.assertEqual(reuse.resume_level(self.folder, "dual", **options), level)
            self.assertRaises(ValueError, reuse.resume_level, self.folder)
            self.assertRaises(ValueError, reuse.resume_level, self.other)
            self.assertRaises(ValueError, reuse.resume_level, self.folder, "A")
            self.assertEqual(before, pointer.read_bytes())
            handle = self.open("resume", plan=plan)
            self.assertRaises(ValueError, reuse.resume_level, self.folder, "dual", **options)
            self.assertEqual(handle.previous_usage, {"total_tokens": 27})
            handle.close()

    def test_auto_resume_migrates_only_recognized_legacy_profiles(self):
        for route, level in ((_OLD_MAX, 5), (_OLD_XHIGH, 4), (_L4_XHIGH_26K, 4)):
            pointer = self.write_history(1, route)
            before = pointer.read_bytes()
            self.assertEqual(reuse.resume_level(self.folder), level)
            self.assertEqual(before, pointer.read_bytes())
        pointer.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "손상"):
            reuse.resume_level(self.folder)

    def test_reject_noncanonical_ids_and_corrupt_files(self):
        for bad in [None, "", "not-an-id", " " + self.conversation, "A"*32, str(uuid.UUID(int=0)),
                    "A" + self.conversation[1:], self.conversation.replace("-", "")]:
            handle = self.open()
            self.assertRaises(ValueError, handle.commit, bad)
            handle.close()
            self.assertRaises(ValueError, self.open, "resume")
        pointer = self.seed()
        raw = pointer.read_bytes()
        for broken in (b"{}", b"x" * 4096, raw[:-1], raw + raw, b"\xff",
                       raw.replace(self.conversation.encode(), str(uuid.uuid4()).encode())):
            pointer.write_bytes(broken)
            self.assertRaises(ValueError, self.open, "resume")

    def test_lock_covers_commit_and_release(self):
        active = self.open()
        self.assertRaises(ValueError, self.open)
        self.assertRaises(ValueError, self.open, "resume")
        self.open(folder=self.other).close()
        active.commit(self.conversation)
        self.assertRaises(ValueError, self.open, "resume")
        active.close()
        active.close()
        self.assertEqual(self.open("resume").conversation, self.conversation)

    def test_plan_and_directory_changes_during_launch(self):
        active = self.open()
        self.plan["lead"] = "carbon"
        self.assertRaises(ValueError, active.commit, self.conversation)
        active.close()
        self.plan = levels.team_plan(4, "dual")
        active = self.open()
        self.folder.rename(self.folder.parent / "former")
        self.folder.mkdir()
        self.assertRaises(ValueError, active.commit, self.conversation)
        active.close()
        self.assertRaises(ValueError, self.open, "resume")

    def test_hard_link_and_directory_alias_rejected(self):
        pointer = self.seed()
        target = self.other / "safe"
        os.link(pointer, target)
        before = target.read_bytes()
        self.assertRaises(ValueError, self.open, "resume")
        self.assertRaises(ValueError, self.open)
        self.assertEqual(target.read_bytes(), before)
        alias = self.other / "alias"
        try:
            alias.symlink_to(self.folder, target_is_directory=True)
        except (OSError, NotImplementedError):
            if os.name != "nt":
                self.skipTest("Unable to create a directory link")
            import _winapi
            _winapi.CreateJunction(str(self.folder), str(alias))
        self.assertRaises(ValueError, self.open, folder=alias)

    def test_failed_save_invalidates_old_pointer(self):
        self.seed()
        active = self.open("resume")
        active.mark_dispatched()
        with patch.object(os, "fsync", side_effect=OSError):
            self.assertRaises(ValueError, active.commit, self.conversation)
        active.close()
        self.assertRaises(ValueError, self.open, "resume")


if __name__ == "__main__":
    unittest.main()
