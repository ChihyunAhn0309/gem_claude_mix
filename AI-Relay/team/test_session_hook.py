"""Native hook contracts exercised with synthetic stdin and isolated chat state."""

from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import session_hook as hook
else:
    import session_hook as hook


ONE = "12345678-1234-4234-8234-123456789abc"
TWO = "98765432-9876-4876-8876-987654321abc"
POWERS = ("low", "medium", "high", "xhigh", "max")
EAGER = "mcp_claude-relay_delegate"


def event(prompt, chat=ONE, num=0):
    return {"hookEventName": "PreInvocation", "conversationId": chat,
            "rootConversationId": chat, "lastUserInput": prompt, "invocationNum": num,
            "modelName": "gemini-4-neon-xhigh", "workspacePaths": ["private-workspace"],
            "transcriptPath": "private-transcript", "cwd": "private-project"}


def tool(prompt, args=None, name=EAGER, chat=ONE):
    return dict(event(prompt, chat), hookEventName="PreToolUse", stepIdx=9,
                toolCall={"name": name, "id": "tool-1", "args": args or {"action": "preview"}})


def lazy(arguments):
    return {"ServerName": "claude-relay", "ToolName": "delegate", "Arguments": arguments,
            "toolSummary": "independent calculation"}


class SessionHookTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.temp)))
        self.enterContext(patch.object(hook.routing,"enabled",return_value=False))
        os.environ.pop("AI_RELAY_BATCH", None)
        self.folder = self.temp / "AI-Relay" / "chat-levels"

    def state(self):
        return {p.name: p.read_bytes() for p in self.temp.rglob("*") if p.is_file()}

    def hint(self, prompt, chat=ONE, num=0):
        result = hook.handle(event(prompt, chat, num))
        step, = result["injectSteps"]
        self.assertIn("systemMessage", step)
        return step["systemMessage"]["systemMessage"]

    def test_levels_switch_and_continue_without_repeating_or_logging(self):
        for level, effort in enumerate(POWERS, 1):
            with self.subTest(level=level):
                prompt = f"/r{level} private-question 원문"
                self.assertIn(f"/r{level}", self.hint(prompt))
                self.assertEqual(hook.handle(event(prompt, num=1)), {})
                reminder = self.hint("private-question 계속")
                self.assertIn(f"level={level}", reminder)
                self.assertIn(f"claude_effort={effort}", reminder)
                self.assertNotIn("private-question", reminder)
                self.assertEqual(hook.handle(event("계속", num=2)), {})
                self.assertEqual(hook.handle(tool("계속")), {
                    "overwrite": {"level": level, "claude_effort": effort}})
                files = self.state()
                self.assertEqual(list(files.values()), [str(level).encode()])
                filename, = files
                self.assertRegex(filename, r"^[0-9a-f]{64}\.level$")
                self.assertTrue((self.folder / filename).is_file())

    def test_indicator_never_routes_another_chat_and_header_respects_formats(self):
        import hashlib
        workspace = str(self.temp/"Synthetic project")
        key = hashlib.sha256(os.path.normcase(os.path.abspath(workspace)).encode()).hexdigest()
        file = self.temp/"AI-Relay"/"indicators"/(key+".level")
        def invoke(text, chat=ONE):
            data = dict(event(text,chat),workspacePaths=[workspace])
            return str(hook.handle(data))
        self.assertIn("[L3 · High]",invoke("/r3 work"))
        self.assertIn("Omit for exact formats",invoke("JSON only"))
        self.assertEqual(file.read_bytes(),b"3 neon xhigh high")
        self.assertEqual(invoke("plain",TWO),"{}")
        self.assertIn("[L5 · Max]",invoke("/r5 next",TWO))
        self.assertEqual(file.read_bytes(),b"5 neon xhigh match")
        self.assertIn("[L3 · High]",invoke("continue"))
        self.assertEqual(file.read_bytes(),b"3 neon xhigh high")
        self.assertNotIn(workspace,str(self.state()))
        invoke("/roff")
        self.assertEqual(file.read_bytes(),b"0")
        self.assertIn("[L5 · Max]",invoke("next",TWO))

    def test_setting_without_task_and_off_block_delegation(self):
        self.assertIn("/r3", self.hint("  /r3  "))
        self.assertEqual(hook.handle(tool("/r3"))["decision"], "deny")
        self.assertEqual(hook.handle(tool("/r3\n작업"))["overwrite"]["level"], 3)
        self.assertIn("OFF", self.hint("/roff"))
        self.assertEqual(hook.handle(tool("/roff"))["decision"], "deny")
        self.assertEqual(hook.handle(event("/roff", num=2)), {})
        self.assertEqual(hook.handle(event("계속")), {})
        self.assertEqual(hook.handle(tool("계속")), {})
        self.assertEqual(hook.handle(tool("계속",{"action":"run"}))["decision"],"deny")
        self.assertEqual(list(self.state().values()),[b"0"])

    def test_cross_chat_isolation(self):
        self.hint("/r2")
        self.assertEqual(hook.handle(event("계속", TWO)), {})
        self.assertEqual(hook.handle(tool("계속", chat=TWO)), {})
        self.hint("/r5", TWO)
        self.assertCountEqual(self.state().values(), [b"2", b"5"])
        for cid, expected in ((ONE, 2), (TWO, 5), (ONE.upper(), 2)):
            self.assertEqual(hook.handle(tool("계속", chat=cid))["overwrite"]["level"], expected)
        self.hint("/roff", TWO)
        self.assertCountEqual(self.state().values(), [b"2",b"0"])
        self.assertEqual(hook.handle(tool("계속", chat=TWO)), {})
        self.assertEqual(hook.handle(tool("계속",{"action":"run"},chat=TWO))["decision"],"deny")
        self.assertIn("/r2", self.hint("계속"))

    def test_non_commands_never_start_a_chat_or_read_transcripts(self):
        with patch.object(Path, "open", side_effect=AssertionError("unrelated file read")):
            for prompt in ("설명 /r3", "설명\n/r2", '"/r1"', "'/r4'", "> /r5", "\x60/r2\x60",
                           "\x60\x60\x60\n/r4\n\x60\x60\x60", "/r10", "/r0", "/r6", "/r1suffix", "/r3: 작업",
                           "/roffice", "/effort high", " ", None):
                with self.subTest(prompt=prompt):
                    self.assertEqual(hook.handle(event(prompt)), {})
                    self.assertEqual(hook.handle(tool(prompt)), {})
        self.assertFalse(list(self.temp.iterdir()))
        self.hint("/r4")
        self.assertIn("/r4", self.hint("문서에 '/roff'와 '/r1'이 있음"))
        self.assertEqual(list(self.state().values()), [b"4"])

    def test_invalid_ids_and_worker_subagents_never_touch_state(self):
        for cid in (None, False, [], "", ONE.replace("-", ""), "../" + "a"*33,
                    "z"*36, "00000000-0000-0000-0000-000000000000"):
            self.assertEqual(hook.handle(event("/r5", cid)), {})
            self.assertEqual(hook.handle(tool("/r5 test", chat=cid)), {})
        self.assertFalse(list(self.temp.iterdir()))
        self.hint("/r2", TWO)
        for payload in (event("/r1", TWO), event("/roff", TWO), tool("/r1 task", chat=TWO)):
            self.assertEqual(hook.handle(dict(payload, rootConversationId=ONE)), {})
        self.assertEqual(list(self.state().values()), [b"2"])

    def test_launcher_and_manual_team_are_not_overridden(self):
        self.hint("/r2")
        with patch.dict(os.environ, AI_RELAY_BATCH="cli-fixed"):
            for prompt in ("/r4", "/roff", "continue"):
                self.assertEqual(hook.handle(event(prompt)), {})
                self.assertEqual(hook.handle(tool(prompt)), {})
        self.assertIn("[L5 · Max]",self.hint("/claude-team L5 검산"))
        self.assertEqual(hook.handle(tool("/claude-team L5 검산")), {})
        for prompt in ("   /claude-team", "/effort low"):
            self.assertEqual(hook.handle(event(prompt)), {})
            self.assertEqual(hook.handle(tool(prompt)), {})
        self.assertIn("/r2", self.hint("계속"))

    def test_unrelated_tools_and_events_are_ignored(self):
        self.hint("/r3")
        args = lazy({"action": "run", "level": 5})
        for payload in (
                None, [], {}, dict(event("/roff"), hookEventName="PostInvocation"),
                dict(tool("작업"), hookEventName="PostToolUse"),
                tool("작업", args, "run_command"), tool("작업", args, "mcp_other_delegate"),
                tool("작업", dict(args, ToolName="other"), "call_mcp_tool"),
                tool("작업", dict(args, ServerName="other"), "call_mcp_tool"),
                tool("작업", {"action": "other"}), dict(tool("작업"), toolCall=None)):
            self.assertEqual(hook.handle(payload), {})
        self.assertEqual(list(self.state().values()), [b"3"])

    def test_eager_and_lazy_overwrites_preserve_original_fields_and_encoding(self):
        self.hint("/r4")
        args = {"action": "run", "batch": "synthetic", "accounts": "dual", "level": 5,
                "claude_effort": "max", "panel": True, "peer_task": "별도 검산",
                "lead": "carbon", "opus": "mixed",
                "jobs": [{"role": "analyst", "task": "합계", "context": "가상 예시"},
                         {"role": "critic", "task": "반례"}]}
        tag = hook.handle(tool("계속",args))["overwrite"]["turn_tag"]
        self.assertRegex(tag,r"^[0-9a-f]{24}$")
        # A Neon host must not get a second Neon just because a tool proposed lead=carbon.
        changes = {"level": 4, "claude_effort": "xhigh", "turn_tag":tag, "lead":"neon"}
        expected = dict(args, **changes)
        self.assertTrue(hook.authorized_turn(expected))
        for name in (EAGER, "mcp_claude_relay_delegate"):
            call = tool("계속", args, name)
            original = deepcopy(call)
            self.assertEqual(hook.handle(call), {"overwrite": changes})
            self.assertEqual(call, original)
            self.assertEqual(hook.handle(tool("계속", expected, name)), {})
        for encoded in (False, True):
            wrapped = lazy(json.dumps(args) if encoded else args)
            call = tool("계속", wrapped, "call_mcp_tool")
            original = deepcopy(call)
            update = hook.handle(call)
            self.assertEqual(set(update), {"overwrite"})
            self.assertEqual(set(update["overwrite"]), {"Arguments"})
            actual = update["overwrite"]["Arguments"]
            self.assertEqual(json.loads(actual) if encoded else actual, expected)
            self.assertEqual(call, original)
            merged = dict(wrapped, **update["overwrite"])
            self.assertEqual(hook.handle(tool("계속", merged, "call_mcp_tool")), {})

    def test_panel_rejects_escalation_and_bad_arguments(self):
        self.hint("/r1")
        self.assertEqual(hook.handle(tool("계속", {"action": "run", "panel": True}))["decision"], "deny")
        self.assertEqual(hook.handle(tool("계속", lazy("{}"), "call_mcp_tool")), {})
        for bad in (None, [], "[]", '{"action":"check","action":"run"}', "{private"):
            result = hook.handle(tool("계속", lazy(bad), "call_mcp_tool"))
            self.assertEqual(result["decision"], "deny")
            self.assertNotIn("private", json.dumps(result))
        for action in ("check", "preview", "run"):
            args = {"action": action, "level": True, "claude_effort": "low"}
            result = hook.handle(tool("계속", args))
            self.assertIs(type(result["overwrite"]["level"]), int)
            self.assertEqual(result["overwrite"]["level"], 1)

    def test_bad_state_cannot_delegate_and_explicit_reset_recovers(self):
        self.hint("/r5")
        path, = self.folder.iterdir()
        for bad in (b"", b"5\n", b"0\n", b"6", b"private-data"):
            path.write_bytes(bad)
            result = hook.handle(tool("계속"))
            self.assertEqual(result["decision"], "deny")
            self.assertNotIn("private", json.dumps(result))
            self.assertEqual(hook.handle(event("계속")), {})
        self.hint("/r3")
        self.assertEqual(path.read_bytes(), b"3")
        path.unlink()
        path.mkdir()
        self.assertEqual(hook.handle(tool("계속"))["decision"], "deny")
        self.assertEqual(hook.handle(event("/r2"))["terminationBehavior"], "terminate")

    def test_atomic_save_failure_keeps_old_level_and_removes_temp(self):
        self.hint("/r1")
        before = self.state()
        with patch.object(hook.os, "replace", side_effect=OSError("private-error")):
            result = hook.handle(event("/r5 private-task"))
        self.assertEqual(result["terminationBehavior"], "terminate")
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(self.state(), before)

    def test_existing_level_cannot_be_a_link_to_another_file(self):
        self.hint("/r2")
        path, = self.folder.iterdir()
        target = self.temp / "other-file"
        target.write_bytes(b"5")
        path.unlink()
        try:
            os.link(target, path)
        except OSError:
            self.skipTest("Hard links are not supported by this temporary filesystem")
        self.assertEqual(hook.handle(tool("계속"))["decision"], "deny")
        self.assertEqual(hook.handle(event("/r3"))["terminationBehavior"], "terminate")
        self.assertEqual(target.read_bytes(), b"5")

    def test_standalone_stdio_across_processes(self):
        # Run only this local Python handler, with temporary state and fictitious payloads.
        def invoke(raw):
            proc = subprocess.run([sys.executable, "-I", "-B", hook.__file__],
                                  input=raw, capture_output=True, cwd=self.temp, timeout=10)
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stderr, b"")
            return json.loads(proc.stdout)
        self.assertIn("injectSteps", invoke(json.dumps(event("/r5")).encode()))
        self.assertEqual(invoke(json.dumps(tool("계속")).encode()),
                         {"overwrite": {"level": 5, "claude_effort": "max"}})
        self.assertEqual(invoke(b'{"a":1,"a":2}'), {})
        self.assertEqual(invoke(b'not-json'), {})
        self.assertEqual(list(self.state().values()), [b"5"])


if __name__ == "__main__":
    unittest.main()
