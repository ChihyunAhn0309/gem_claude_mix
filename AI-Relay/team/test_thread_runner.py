"""No network, subprocesses or login access. Use real temporary thread pointers."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

if __package__:
    from . import levels, thread_runner as runner
else:
    import levels
    import thread_runner as runner


class RunnerTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(root)))
        self.enterContext(patch.object(runner.bridge, "invoke", side_effect=AssertionError("no CLI")))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.folder = root / "project"
        self.folder.mkdir()
        self.args = SimpleNamespace(task="  first  ", protect=["baseline"], thread="fresh")
        self.plan = levels.team_plan(4)
        self.identifier = str(uuid.uuid4())
        self.turns = []

    def launch(self, task, plan, folder, protected, *, thread):
        self.assertIs(plan, self.plan)
        self.assertEqual(folder, self.folder.resolve(strict=True))
        self.assertIs(protected, self.args.protect)
        self.turns.append((task, thread))
        thread.commit(thread.conversation or self.identifier)
        return 0

    def call(self, prompts=(), launch=None, interactive=True):
        with patch("builtins.input", side_effect=prompts):
            return runner.run(self.args, self.plan, self.folder, interactive, launch or self.launch)

    def read_id(self):
        with contextlib.closing(runner.continuity.begin(self.folder, self.plan, "resume")) as handle:
            return handle.conversation

    def test_one_shot_and_explicit_resume(self):
        self.assertEqual(self.call(interactive=False), 0)
        self.args.thread = "resume"
        self.assertEqual(self.call(interactive=False), 0)
        self.assertIsNone(self.turns[0][1].conversation)
        self.assertEqual(self.turns[1][1].conversation, self.identifier)
        self.assertEqual(self.read_id(), self.identifier)

    def test_continue_after_local_and_exit_eof(self):
        self.assertEqual(self.call([" 설정 확인 ", " next ", "done", EOFError()]), 0)
        self.assertEqual([t for t, h in self.turns], ["first", "next", "done"])
        self.assertEqual(len({h for t, h in self.turns}), 3)
        self.assertEqual([h.conversation for t, h in self.turns],
                         [None, self.identifier, self.identifier])
        self.assertEqual(self.read_id(), self.identifier)

    def test_blank_and_local_do_not_consume_previous_pointer(self):
        self.assertEqual(self.call(["설정 확인", "  "]), 0)
        self.args.task = "  "
        self.assertEqual(self.call(), 0)
        self.assertEqual(len(self.turns), 1)
        self.assertEqual(self.read_id(), self.identifier)

    def test_no_mix_if_new_conversation_during_input(self):
        other = str(uuid.uuid4())

        def replace(_):
            with contextlib.closing(runner.continuity.begin(self.folder, self.plan, "fresh")) as handle:
                handle.commit(other)
            return "do not send"

        self.assertEqual(self.call(replace), 2)
        self.assertEqual(len(self.turns), 1)
        self.assertNotIn(other, self.output.getvalue())
        self.assertEqual(self.read_id(), other)

    def test_secret_and_interrupt_preserve_pointer(self):
        for value, expected in [("api_key=secret-test-1234567", 2), (KeyboardInterrupt(), 130)]:
            self.turns.clear()
            self.assertEqual(self.call([value]), expected)
            self.assertEqual(len(self.turns), 1)
            self.assertEqual(self.read_id(), self.identifier)
        self.assertNotIn("secret-test", self.output.getvalue())

    def test_failed_launch_never_continues(self):
        for code in (1, 3, 4, 130):
            def failure(*args, thread):
                thread.mark_dispatched()
                return code

            self.assertEqual(self.call(launch=failure), code)
            self.assertRaises(ValueError, self.read_id)

        self.assertEqual(self.call(launch=lambda *a, **k: 0), 3)
        self.assertRaises(ValueError, self.read_id)

    def test_session_and_folder_errors_never_launch(self):
        self.args.thread = "resume"
        self.assertEqual(self.call(), 2)
        self.args.thread = "fresh"
        self.folder /= "missing"
        self.assertEqual(self.call(), 2)
        self.assertEqual(self.turns, [])

    def test_callback_error_releases_lock_and_hides_details(self):
        def failure(*args, thread):
            raise ValueError("private-error")

        self.assertEqual(self.call(launch=failure), 2)
        self.assertNotIn("private-error", self.output.getvalue())
        self.assertEqual(self.call([""]), 0)


if __name__ == "__main__":
    unittest.main()
