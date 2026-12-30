"""Offline registration tests. All configuration writes target temporary homes."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import re
import shlex
import shutil
import sys
import tempfile
import unittest
from unittest import mock
import install_relay as setup


class Registration(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.base = self.home/"Documents/AI-Relay"
        (self.base/"team").mkdir(parents=True)
        for file in ("SKILL.md","bridge.py","session_hook.py"):
            shutil.copyfile(setup.ROOT/"team"/file,self.base/"team"/file)
        self.script=self.base/"team/session_hook.py"
        self.config=self.home/".gemini/config/mcp_config.json"
        self.hooks=self.config.with_name("hooks.json")
        self.off=self.config.with_name("ai-relay-astra.off")
        self.skill=self.config.parent/"skills/claude-team/SKILL.md"
        self.state=self.home/".local/state"
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def register(self, apply=True):
        setup.register(self.home,self.base,sys.executable,self.state,apply)

    def test_clean_and_idempotent(self):
        self.register(False)
        self.assertFalse(self.config.exists())
        self.assertFalse(self.hooks.exists())
        self.assertFalse(self.state.exists())
        self.assertFalse(self.skill.exists())
        self.register()
        self.assertFalse(list(self.config.parent.glob("ai-relay-astra.*")))
        self.assertTrue(self.state.is_dir())
        self.assertEqual(self.skill.read_bytes(),(self.base/"team/SKILL.md").read_bytes())
        off=(self.skill.parent.parent/"roff"/"SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: roff\n",off)
        self.assertIn("/roff",off)
        for level, effort in ((1,"low"),(2,"medium"),(3,"high"),(4,"xhigh"),(5,"max")):
            name=f"r{level}"
            with self.subTest(shortcut=name):
                text=(self.skill.parent.parent/name/"SKILL.md").read_text(encoding="utf-8")
                self.assertIn(f"name: {name}\n",text)
                self.assertIn(f"`level={level}`",text)
                self.assertIn(f"`claude_effort={effort}`",text)
        before=self.config.read_bytes()
        entry=json.loads(before)["mcpServers"]["claude-relay"]
        self.assertEqual(entry["command"],sys.executable)
        self.assertEqual(entry["timeoutSeconds"],1380)
        self.assertEqual(entry["args"],["-I","-B",str(self.base/"team/bridge.py")])
        before_hooks=self.hooks.read_bytes()
        doc=json.loads(before_hooks)
        group=doc["ai-relay-chat-level"]
        self.assertEqual(group,setup.hook_config(sys.executable,self.script))
        handler=group["PreInvocation"][0]
        self.assertEqual(handler,{"type":"command","command":setup._hook_command(
            sys.executable,self.script,windows=sys.platform=="win32"),"timeout":5})
        match=group["PreToolUse"][0]
        self.assertEqual(match["hooks"],[handler])
        for name in ("call_mcp_tool","mcp_claude-relay_delegate","mcp_claude_relay_delegate"):
            self.assertIsNotNone(re.fullmatch(match["matcher"],name))
        self.register()
        self.assertEqual(before,self.config.read_bytes())
        self.assertEqual(before_hooks,self.hooks.read_bytes())

    def test_preserve_other_hooks_and_existing_format(self):
        self.hooks.parent.mkdir(parents=True)
        other={"PreInvocation":[{"type":"command","command":"custom","timeout":20}]}
        self.hooks.write_text(json.dumps({"personal":other}))
        self.register()
        data=json.loads(self.hooks.read_bytes())
        self.assertEqual(data["personal"],other)
        self.assertEqual(set(data),{"ai-relay-chat-level","personal"})
        raw=json.dumps(data,separators=(",",":")).encode()
        self.hooks.write_bytes(raw)
        self.register()
        self.assertEqual(self.hooks.read_bytes(),raw)

    def test_default_codex_notice_and_explicit_opt_out_without_cli(self):
        with mock.patch.object(setup.subprocess, "run") as run:
            with contextlib.redirect_stdout(io.StringIO()) as log:
                self.register()
            self.assertEqual(log.getvalue().count("Codex CLI"), 1)
            self.assertIn("자동 참여", log.getvalue())
            self.assertIn("미설치·미로그인", log.getvalue())
            self.off.write_bytes(b"manual opt out")
            with contextlib.redirect_stdout(io.StringIO()) as log:
                self.register()
            self.assertIn("Codex를 제외", log.getvalue())
            self.assertEqual(self.off.read_bytes(), b"manual opt out")
            run.assert_not_called()

    def test_conflicting_or_invalid_hooks_are_blocked_before_any_write(self):
        self.hooks.parent.mkdir(parents=True)
        for raw in (b"{",b"[]",b'{"x":1,"x":2}',b'{"x":{"key":1,"key":2}}',
                    b'{"x":NaN}',b'{"x":1e999}',b'{"ai-relay-chat-level":null}',
                    b'{"ai-relay-chat-level":{"PreInvocation":[]}}'):
            with self.subTest(raw=raw):
                self.hooks.write_bytes(raw)
                with self.assertRaises(ValueError):
                    self.register()
                self.assertFalse(self.config.exists())
                self.assertFalse(self.skill.exists())
                self.assertFalse(self.state.exists())
                self.assertEqual(self.hooks.read_bytes(),raw)

    def test_unsafe_hook_destination_and_missing_script(self):
        self.hooks.parent.mkdir(parents=True)
        original=self.home/"other.json"
        original.write_bytes(b"{}")
        self.hooks.hardlink_to(original)
        with self.assertRaises(ValueError):
            self.register()
        self.assertFalse(self.config.exists())
        self.assertFalse(self.skill.exists())
        self.assertEqual(original.read_bytes(),b"{}")
        self.hooks.unlink()
        self.script.unlink()
        with self.assertRaises(ValueError):
            self.register()
        self.assertFalse(self.hooks.exists())
        self.assertFalse(self.config.exists())
        self.assertFalse(self.skill.exists())

    def test_known_upgrades_are_exact_and_skill_specific(self):
        alias=self.skill.parent.parent/"r3"/"SKILL.md"
        alias.parent.mkdir(parents=True)
        old=b"unmodified r3"
        digest=hashlib.sha256(old).hexdigest()
        with mock.patch.dict(setup.OLDER_SKILLS,{"r3":{digest}}):
            alias.write_bytes(old+b"\n")
            with self.assertRaises(ValueError):
                self.register()
            self.assertEqual(alias.read_bytes(),old+b"\n")
            self.assertFalse(self.hooks.exists())
            alias.write_bytes(old)
            wrong=self.skill.parent.parent/"r4"/"SKILL.md"
            wrong.parent.mkdir(parents=True)
            wrong.write_bytes(old)
            with self.assertRaises(ValueError):
                self.register()
            self.assertEqual(alias.read_bytes(),old)
            self.assertFalse(self.hooks.exists())
            wrong.unlink()
            self.register()
            self.assertEqual(alias.read_bytes(),setup.shortcuts.render(self.skill.read_bytes())["r3"])

    def test_preserve_other_entries_and_block_conflict(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text('{"other":true,"mcpServers":{"existing":{"disabled":true}}}')
        self.register()
        doc=json.loads(self.config.read_bytes())
        self.assertTrue(doc["other"])
        self.assertEqual(doc["mcpServers"]["existing"],{"disabled":True})
        self.skill.write_text("custom")
        with self.assertRaises(ValueError):
            self.register()
        self.assertEqual(self.skill.read_text(),"custom")

    def test_preserve_conflicting_shortcut_before_registration(self):
        self.check_shortcut_conflict("r5")

    def test_preserve_conflicting_r3_before_registration(self):
        self.check_shortcut_conflict("r3")

    def check_shortcut_conflict(self, name):
        alias=self.skill.parent.parent/name/"SKILL.md"
        alias.parent.mkdir(parents=True)
        alias.write_bytes(b"custom")
        with self.assertRaises(ValueError):
            self.register()
        self.assertFalse(self.config.exists())
        self.assertFalse(self.skill.exists())
        self.assertFalse(self.hooks.exists())
        self.assertEqual(alias.read_bytes(),b"custom")

    def test_invalid_or_conflicting_mcp(self):
        self.config.parent.mkdir(parents=True)
        for raw in (b'{',b'[]',b'{"mcpServers":{},"mcpServers":{}}',
                    b'{"mcpServers":{"claude-relay":{"command":"custom"}}}'):
            self.config.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.register()
            self.assertFalse(self.skill.exists())
            self.assertFalse(self.hooks.exists())
            self.assertEqual(self.config.read_bytes(),raw)


class CodexRegistration(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home / "Documents/AI-Relay"
        self.script = self.root / "team/codex_peer.py"
        self.script.parent.mkdir(parents=True)
        self.script.touch()
        self.off = self.home / ".gemini/config/ai-relay-astra.off"
        self.run = self.enterContext(mock.patch.object(setup.subprocess, "run"))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    @staticmethod
    def check(status="ready", model="gpt-6.3-astra", efforts=("medium", "high")):
        data = {"status":status, "model":model, "efforts":efforts}
        return mock.Mock(stdout=json.dumps(data).encode(), returncode=int(status != "ready"))

    def verify(self, apply=True, login=False, headless=False):
        setup.register_codex(self.home, self.root, apply=apply, login=login, headless=headless)

    def test_ssh_login_then_ready_and_idempotent(self):
        self.run.side_effect = [self.check("login_required"),mock.Mock(),self.check()]
        self.verify(login=True, headless=True)
        self.assertEqual([c.args[0][4:] for c in self.run.call_args_list],
                         [["check"],["login","--device-auth"],["check"]])
        self.assertFalse(self.off.parent.exists())
        self.run.side_effect = [self.check(),self.check()]
        with mock.patch.object(setup, "_replace") as replace:
            self.verify(login=True)
            self.verify(apply=False)
            replace.assert_not_called()
        self.assertEqual(self.run.call_count,5)

    def test_check_needs_no_files_and_login_revalidated(self):
        self.run.return_value = self.check()
        self.verify(apply=False)
        self.assertFalse(self.off.parent.exists())
        self.run.side_effect = [self.check("login_required"),mock.Mock(),self.check("subscription_not_confirmed")]
        with self.assertRaises(ValueError):
            self.verify(login=True)
        self.assertFalse(self.off.parent.exists())

    def test_no_login_or_activation_on_invalid_status(self):
        for reply in (self.check("subscription_not_confirmed"),self.check("cli_missing"),
                      self.check("model_unavailable"),self.check(model="gpt-6.2-sol"),
                      self.check(efforts=[]),mock.Mock(stdout=b"{}"),mock.Mock(stdout=b"not json")):
            self.run.reset_mock()
            self.run.return_value = reply
            with self.assertRaises(ValueError):
                self.verify(login=True)
            self.assertEqual(self.run.call_count,1)
            self.assertFalse(self.off.parent.exists())

    def test_manual_opt_out_prevents_checks_and_login(self):
        self.off.parent.mkdir(parents=True)
        self.off.write_bytes(b"custom")
        with self.assertRaises(ValueError):
            self.verify(login=True)
        self.assertEqual(self.off.read_bytes(), b"custom")
        self.off.unlink()
        self.off.mkdir()
        with self.assertRaises(ValueError):
            self.verify(apply=False)
        self.run.assert_not_called()

    def test_broken_opt_out_symlink_never_follows_target(self):
        self.off.parent.mkdir(parents=True)
        try:
            self.off.symlink_to(self.home/"missing")
        except OSError:
            self.skipTest("Symlink creation unavailable")
        with self.assertRaises(ValueError):
            self.verify(login=True)
        self.assertTrue(self.off.is_symlink())
        self.run.assert_not_called()


class HookCommand(unittest.TestCase):
    def test_windows(self):
        exe=r"C:\Tools\python.exe"
        script=r"C:\Home\AI Relay\session_hook.py"
        self.assertEqual(setup._hook_command(exe,script,windows=True),
                         r'C:\Tools\python.exe -I -S -B "C:\Home\AI Relay\session_hook.py"')
        self.assertEqual(setup._hook_command(r"C:\Program Files\python.exe",script,windows=True),
                         r'@"C:\Program Files\python.exe" -I -S -B "C:\Home\AI Relay\session_hook.py"')
        for bad in ('a&b','a|b','a^b','%user%','!path!','<','>','a"b',"a\nb","a:b",".."):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                setup._hook_command(exe,"C:\\home\\"+bad+"\\hook.py",windows=True)
        with self.assertRaises(ValueError):
            setup._hook_command("python",script,windows=True)

    def test_posix(self):
        exe="/usr/local/with space/python3"
        script="/home/it's a test/$(ignored)/session_hook.py"
        self.assertEqual(shlex.split(setup._hook_command(exe,script,windows=False)),
                         [exe,"-I","-S","-B",script])
        for bad in ("hook.py","/tmp/../hook.py","/tmp/a\nb.py"):
            with self.assertRaises(ValueError):
                setup._hook_command(exe,bad,windows=False)


if __name__=="__main__":
    unittest.main()
