"""Isolated homes and dummy executables only. No live registry, logins or downloads."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

import setup

ROOT = Path(__file__).resolve().parent
WIN = os.name == "nt"


class Bootstrap(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "user name"
        self.bin = self.home / ".local/bin"
        self.bin.mkdir(parents=True)
        self.work = self.home / "Documents/AI-Relay"
        self.env = {k:os.environ[k] for k in ("TEMP","TMP","SYSTEMROOT","WINDIR","PATHEXT","COMSPEC") if k in os.environ}
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home),
                        PATH=os.pathsep.join([str(self.bin),os.defpath]), LANG="C.UTF-8", SHELL="/bin/bash")
        if WIN:
            self.env["LOCALAPPDATA"]=str(self.home/"AppData/Local")
        self.claude = self.bin / ("claude.exe" if WIN else "claude")
        self.agy = self.home/"AppData/Local/agy/bin/agy.exe" if WIN else self.bin/"agy"
        self.agy.parent.mkdir(parents=True, exist_ok=True)
        for p in (self.agy,self.claude):
            p.touch(mode=0o700)

    def call(self,*opts,rc=0):
        result = subprocess.run([sys.executable,"-I","-B","-X","utf8",str(ROOT/"setup.py"),*opts],
                                env=self.env,cwd=self.home,input=b"",capture_output=True,timeout=30)
        self.assertEqual(result.returncode,rc,result.stdout+result.stderr)
        self.assertNotIn(b"Traceback",result.stdout+result.stderr)
        return result.stdout

    def test_fresh_repeat_and_conflict(self):
        self.call()
        self.assertFalse(self.work.exists())
        notice = self.call("--apply","--no-path").decode("utf-8")
        self.assertEqual(notice.count("Codex CLI"),1)
        self.assertIn("미설치·미로그인", notice)
        self.call("--apply","--no-path")
        cfg = self.home/".gemini/config"
        self.assertEqual(len(list((cfg/"skills").glob("*/SKILL.md"))),7)
        self.assertIn("ai-relay-chat-level",json.loads((cfg/"hooks.json").read_bytes()))
        self.assertEqual(json.loads((cfg/"mcp_config.json").read_bytes())["mcpServers"]["claude-relay"]["args"][-1],
                         str(self.work/"team/bridge.py"))
        script = self.work/"team/bridge.py"
        script.write_bytes(b"local edit")
        self.call("--apply","--no-path",rc=2)
        self.assertEqual(script.read_bytes(),b"local edit")

    def test_empty_settings_initialize_and_repeat(self):
        cfg = self.home/".gemini/config"
        cfg.mkdir(parents=True)
        mcp, hooks = cfg/"mcp_config.json", cfg/"hooks.json"
        mcp.touch()
        hooks.write_bytes(b"\xef\xbb\xbf \r\n")
        self.assertEqual(setup.registered_python(self.home), sys.executable)
        self.call("--apply","--no-path")
        before = mcp.read_bytes(), hooks.read_bytes()
        entry = json.loads(before[0])["mcpServers"]["claude-relay"]
        self.assertEqual(entry["command"], sys.executable)
        self.assertEqual(entry["args"][-1], str(self.work/"team/bridge.py"))
        self.assertIn("ai-relay-chat-level", json.loads(before[1]))
        self.call("--apply","--no-path")
        self.assertEqual((mcp.read_bytes(), hooks.read_bytes()), before)

    def test_check_leaves_blank_settings_for_apply_to_repair(self):
        cfg = self.home/".gemini/config"
        mcp, hooks = cfg/"mcp_config.json", cfg/"hooks.json"
        self.call("--apply","--no-path")
        configs = {p: json.loads(p.read_bytes()) for p in (mcp, hooks)}
        configs[mcp]["mcpServers"]["personal"] = {"command": "other"}
        configs[hooks]["personal"] = {"PreInvocation": []}
        for blank, raw, neighbor in ((mcp, b"", hooks), (hooks, b"", mcp),
                                     (hooks, b" \t\r\n", mcp), (mcp, b"\xef\xbb\xbf", hooks)):
            with self.subTest(file=blank.name, raw=raw):
                blank.write_bytes(raw)
                original = json.dumps(configs[neighbor]).encode()
                neighbor.write_bytes(original)
                before = {p: p.stat().st_mtime_ns for p in self.home.rglob("*")}
                self.assertIn(b"--apply", self.call("--check",rc=2))
                self.assertEqual({p: p.stat().st_mtime_ns for p in self.home.rglob("*")}, before)
                self.assertEqual(blank.read_bytes(), raw)
                self.call("--apply","--no-path")
                self.assertIn("claude-relay", json.loads(mcp.read_bytes())["mcpServers"])
                self.assertIn("ai-relay-chat-level", json.loads(hooks.read_bytes()))
                self.assertEqual(neighbor.read_bytes(), original)

    def test_malformed_nonempty_settings_stop_before_registration(self):
        cfg = self.home/".gemini/config"
        cfg.mkdir(parents=True)
        mcp, hooks = cfg/"mcp_config.json", cfg/"hooks.json"
        for broken, other in ((mcp, hooks), (hooks, mcp)):
            with self.subTest(file=broken.name):
                raw = b'\xef\xbb\xbf \n{"personal":'
                broken.write_bytes(raw)
                other.write_bytes(b"{}")
                self.assertIn(broken.name.encode(), self.call("--apply","--no-path",rc=2))
                self.assertEqual(broken.read_bytes(), raw)
                self.assertEqual(other.read_bytes(), b"{}")
                self.assertFalse((cfg/"skills").exists())
                self.assertFalse((self.bin/("claude-2.cmd" if WIN else "claude-2")).exists())

    def test_retry_upgrades_only_the_exact_previous_installer(self):
        installer = self.work/"install_relay.py"
        bridge = self.work/"team/bridge.py"
        previous = b"# previous release\n"
        with (setup.source_archive() as archive,
              patch.object(setup, "PREVIOUS_INSTALLER_SHA256", hashlib.sha256(previous).hexdigest()),
              patch("builtins.print")):
            archive.extractall(self.work.parent)
            current = installer.read_bytes()
            bridge_original = bridge.read_bytes()
            installer.write_bytes(previous)
            bridge.write_bytes(previous)
            with self.assertRaises(ValueError):
                setup.deploy(archive, self.work)
            self.assertEqual(installer.read_bytes(), previous)
            self.assertEqual(bridge.read_bytes(), previous)
            bridge.write_bytes(bridge_original)
            installer.write_bytes(previous + b"# local edit\n")
            with self.assertRaises(ValueError):
                setup.deploy(archive, self.work)
            self.assertEqual(installer.read_bytes(), previous + b"# local edit\n")
            installer.write_bytes(previous)
            if not WIN:
                installer.chmod(0o750)
            setup.deploy(archive, self.work)
            self.assertEqual(installer.read_bytes(), current)
            if not WIN:
                self.assertEqual(installer.stat().st_mode & 0o777, 0o750)

    def test_multi_file_update_rolls_back_and_retries(self):
        names = ("AI-Relay/install_relay.py", "AI-Relay/team/bridge.py")
        old = {name: name.encode() for name in names}
        pins = {name: hashlib.sha256(raw).hexdigest() for name, raw in old.items()}
        replace = os.replace

        def interrupt(src, dest):
            if dest.name == "bridge.py":
                raise OSError("simulated interruption")
            replace(src, dest)

        with (setup.source_archive() as archive, patch.object(setup, "PREVIOUS_FILES", pins),
              patch("builtins.print")):
            archive.extractall(self.work.parent)
            for name in names:
                (self.work.parent/name).write_bytes(old[name])
            with patch.object(setup.os, "replace", side_effect=interrupt), self.assertRaises(OSError):
                setup.deploy(archive, self.work)
            for name in names:
                self.assertEqual((self.work.parent/name).read_bytes(), old[name])
            setup.deploy(archive, self.work)
            for name in names:
                self.assertEqual((self.work.parent/name).read_bytes(), archive.read(name))

    def test_transient_windows_lock_rechecks_destination(self):
        lock = PermissionError("simulated lock")
        lock.winerror = 5

        def create_conflict(_):
            self.work.mkdir()
            (self.work/"personal").write_bytes(b"keep")

        with (setup.source_archive() as archive, patch.object(Path, "rename", side_effect=lock) as rename,
              patch.object(setup.time, "sleep", side_effect=create_conflict), self.assertRaises(ValueError)):
            setup.deploy(archive, self.work)
        rename.assert_called_once()
        self.assertEqual((self.work/"personal").read_bytes(), b"keep")

    def test_commands_only_and_foreign_environment(self):
        self.env["CLAUDE_CONFIG_DIR"]="alternate"
        self.call("--commands-only","--no-path",rc=2)
        self.env.pop("CLAUDE_CONFIG_DIR")
        self.call("--commands-only","--no-path")
        self.assertFalse(self.work.exists())
        self.assertTrue((self.bin/("claude-2.cmd" if WIN else "claude-2")).exists())

    def test_explicit_codex_login_check_requires_apply_or_check(self):
        for options in (("--with-codex",), ("--commands-only", "--with-codex", "--no-path")):
            with (patch.dict(os.environ, self.env, clear=True),
                  patch.object(sys, "argv", ["setup.py", *options]), patch.object(sys, "stderr")):
                with self.assertRaises(SystemExit) as result:
                    setup.main()
                self.assertEqual(result.exception.code, 2)
        self.assertFalse(self.work.exists())
        self.assertFalse((self.home/".gemini/config").exists())

    def test_codex_login_prompt_is_opt_in_and_follows_account_checks(self):
        registration = Mock()
        registration.bridge.CLAUDE, registration.bridge.AGY = self.claude, self.agy
        self.env["SSH_CONNECTION"] = "synthetic"
        with (patch.dict(os.environ, self.env, clear=True),
              patch.dict(sys.modules, {"install_relay":registration}),
              patch.object(sys, "path", sys.path.copy()),
              patch.object(setup, "install_commands"),
              patch.object(setup, "verify_accounts", side_effect=[3,0,0]),
              patch.object(setup, "check_registration"), patch("builtins.print")):
            def main(*argv):
                with patch.object(sys, "argv", ["setup.py", *argv]):
                    return setup.main()

            self.assertEqual(main("--apply"), 0)
            self.assertEqual(main("--apply","--with-codex","--login"), 3)
            registration.register_codex.assert_not_called()
            self.assertEqual(main("--apply","--with-codex","--login"), 0)
            registration.register_codex.assert_called_once_with(
                self.home, self.work, apply=True, login=True, headless=True)
            registration.register_codex.reset_mock()
            self.assertEqual(main("--check","--with-codex"), 0)
            registration.register_codex.assert_called_once_with(self.home, self.work, apply=False)

    def test_duplicate_account_cannot_pass(self):
        bridge=Mock()
        bridge.AGY=Path("unused")
        bridge.clean_env.return_value={}
        bridge.account_check.return_value=dict(status="duplicate_account",profiles={
            k: {"status":"ready"} for k in "AB"},distinct=False)
        with patch.object(setup.subprocess,"run",return_value=Mock(returncode=0)),patch("builtins.print"):
            self.assertEqual(setup.verify_accounts(bridge,False,True),3)
        bridge.interactive_login.assert_not_called()

    @unittest.skipIf(WIN,"POSIX shell integration")
    def test_same_executable_through_alias_only(self):
        cfg=self.home/".gemini/config/mcp_config.json"
        cfg.parent.mkdir(parents=True)
        alias=self.home/"bin-alias"
        alias.symlink_to(Path(sys.executable).parent, target_is_directory=True)
        for folder,expected in [(alias, str(alias/Path(sys.executable).name)),(self.bin,sys.executable)]:
            p=folder/Path(sys.executable).name
            if not p.exists():
                p.symlink_to(sys.executable)
            cfg.write_text(json.dumps({"mcpServers":{"claude-relay":{"command":str(p)}}}))
            self.assertEqual(setup.registered_python(self.home), expected)

    @unittest.skipIf(WIN,"POSIX shell integration")
    def test_three_signins_ssh_repeat_and_commands(self):
        self.agy.write_text("""#!/bin/sh
case "$*" in
  "login --status") test -f "$HOME/agy-ok" ;;
  "login --no-browser") echo agy >> "$HOME/signins"; touch "$HOME/agy-ok" ;;
  *) exit 90 ;;
esac
""")
        self.claude.write_text("""#!/bin/sh
folder="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
if [ "$folder" = "$HOME/.claude" ]; then plan=team; else plan=pro; fi
case "$*" in
  "auth login --claudeai") mkdir -p "$folder"; echo "$plan" >> "$HOME/signins" ;;
  "--restricted auth status --json") printf '{"loggedIn":true,"subscriptionType":"%s","configDirectory":"%s","email":"%s@example.invalid","authMethod":"claude.ai","apiProvider":"firstParty"}' "$plan" "$folder" "$plan" ;;
  who) echo "$plan" ;;
  *) exit 91 ;;
esac
""")
        self.env["SSH_CONNECTION"]="synthetic"
        for _ in range(2):
            self.assertIn(b"distinct True",self.call("--apply","--login","--no-path"))
        self.assertIn(b"dual ready",self.call("--check"))
        self.assertEqual((self.home/"signins").read_text().splitlines(),["agy","team","pro"])
        for name,plan in (("claude","team"),("claude-2","pro")):
            self.assertEqual(subprocess.check_output([name,"who"],env=self.env,text=True).strip(),plan)


if __name__ == "__main__":
    unittest.main()
