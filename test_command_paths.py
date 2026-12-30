"""Offline launcher tests. No live shell profiles, registry, credentials or model calls."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from command_paths import install_commands


WINDOWS = os.name == "nt"


class CommandPaths(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = root / "user's home"
        self.bin = self.home / ".local/bin"
        self.bin.mkdir(parents=True)
        self.cli = self.bin / ("claude.exe" if WINDOWS else "claude")
        self.agy = self.home / "agy bin" / ("agy.exe" if WINDOWS else "agy")
        self.agy.parent.mkdir()
        self.agy.touch(mode=0o700)
        if WINDOWS:
            shutil.copyfile(os.environ["COMSPEC"], self.cli)
        else:
            self.cli.write_text('#!/bin/sh\nprintf "%s\\n" "$CLAUDE_CONFIG_DIR" "$@"\nexit 17\n')
            self.cli.chmod(0o700)
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                                     PATH=os.defpath, SHELL="/bin/bash", CLAUDE_CONFIG_DIR="parent"))

    def install(self, path=False):
        return install_commands(self.home, self.cli, self.agy, update_path=path)

    def test_wrapper_and_conflict(self):
        before = dict(os.environ)
        wrapper = self.install()
        self.assertEqual(wrapper, self.install())
        self.assertEqual(before, dict(os.environ))
        self.assertFalse((self.home / ".bashrc").exists())
        self.assertFalse((self.home / ".claude-2").exists())
        wrapper.write_bytes(b"local edit")
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(wrapper.read_bytes(), b"local edit")

    def test_command_uses_second_profile_and_preserves_exit(self):
        wrapper = self.install()
        if WINDOWS:
            cmd = [os.environ["COMSPEC"], "/d", "/c", wrapper.name, "/d", "/q", "/c"]
            result = subprocess.run(cmd + ["set", "CLAUDE_CONFIG_DIR"], cwd=self.bin,
                                    stdout=subprocess.PIPE, text=True, check=True)
            self.assertIn("CLAUDE_CONFIG_DIR=" + str(self.home / ".claude-2"), result.stdout)
            self.assertEqual(subprocess.run(cmd + ["exit", "17"], cwd=self.bin).returncode, 17)
        else:
            args = ["auth", "login", "arg with spaces", "$HOME", "*", "a'b"]
            result = subprocess.run([wrapper, *args], capture_output=True, text=True)
            self.assertEqual(result.stdout.splitlines(), [str(self.home / ".claude-2"), *args])
            self.assertEqual(result.returncode, 17)
        self.assertEqual(os.environ["CLAUDE_CONFIG_DIR"], "parent")

    @unittest.skipIf(WINDOWS, "POSIX only")
    def test_duplicate_path_registration_and_shell_quoting(self):
        rc = self.home / ".bashrc"
        rc.write_bytes(b"# previous edits")
        self.install(path=True)
        first = rc.read_bytes()
        self.install(path=True)
        self.assertEqual(first, rc.read_bytes())
        self.assertTrue(first.startswith(b"# previous edits\n"))
        result = subprocess.run(["/bin/sh", "-c", '. "$1"; . "$1"; printf "%s" "$PATH"', "sh", rc],
                                capture_output=True, check=True, text=True)
        entries = result.stdout.split(":")
        for path in (self.bin, self.agy.parent):
            self.assertEqual(entries.count(str(path)), 1)

    @unittest.skipIf(WINDOWS, "POSIX only")
    def test_reject_linked_profile(self):
        target = self.home / "elsewhere"
        target.write_bytes(b"untouched")
        (self.home / ".profile").symlink_to(target)
        with self.assertRaises(ValueError):
            self.install(path=True)
        self.assertEqual(target.read_bytes(), b"untouched")
        self.assertFalse((self.home / ".bashrc").exists())


if __name__ == "__main__":
    unittest.main()
