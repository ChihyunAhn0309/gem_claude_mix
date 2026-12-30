import hashlib
import io
import json
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

if __package__:
    from . import guard_files as guard
else:
    import guard_files as guard


class GuardFilesTests(unittest.TestCase):
    def setUp(self):
        isolated = tempfile.TemporaryDirectory()
        self.addCleanup(isolated.cleanup)
        self.base = Path(isolated.name).resolve()
        self.project = self.base / "private-project"
        self.local = self.base / "private-cache"
        self.project.mkdir()
        self.local.mkdir()
        environment = patch.dict(os.environ, {"LOCALAPPDATA": str(self.local)})
        environment.start()
        self.addCleanup(environment.stop)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.project)
        self.first = Path("private-a.txt")
        self.first.write_bytes(b"private-data")
        self.second = Path("dir/private-b.py")
        self.second.parent.mkdir()
        self.second.write_bytes(b"raise SystemExit('never run this')")
        self.args = ["seal", "sample", str(self.first), str(self.second)]

    def run_guard(self, expected, *args):
        with redirect_stdout(io.StringIO()) as out:
            status = guard.main(args)
        self.assertEqual(status, expected, out.getvalue())
        self.assertNotIn("private", out.getvalue())
        result = json.loads(out.getvalue())
        self.assertIs(result["pass"], expected == 0)
        return result

    def snapshot(self):
        files = list((self.local / "AI-Relay" / "guards").glob("*.json"))
        self.assertEqual(len(files), 1)
        return files[0]

    def test_snapshot_change_and_no_overwrite(self):
        self.run_guard(0, *self.args)
        self.run_guard(0, "verify", "sample")
        content = self.snapshot().read_bytes()
        self.assertNotIn(b"private-data", content)
        self.assertNotIn(b"private-project", content)
        row = json.loads(content)["files"][0]
        self.assertEqual(row, {"path": self.first.name, "size": 12,
                               "sha256": hashlib.sha256(b"private-data").hexdigest()})
        self.second.write_bytes(b"changed")
        self.assertEqual(self.run_guard(1, "verify", "sample")["changed_indices"], [2])
        self.first.write_bytes(b"private-DATA")
        self.assertEqual(self.run_guard(1, "verify", "sample")["changed_indices"], [1, 2])
        self.run_guard(2, *self.args)
        self.assertEqual(self.snapshot().read_bytes(), content)

    def test_other_project_and_missing_file(self):
        self.run_guard(0, *self.args)
        self.second.unlink()
        self.assertEqual(self.run_guard(2, "verify", "sample")["invalid_indices"], [2])
        other = self.base / "other"
        other.mkdir()
        os.chdir(other)
        self.first.write_bytes(b"private-data")
        self.assertEqual(self.run_guard(2, "verify", "sample")["error"], "project_mismatch")
        self.run_guard(2, "seal", "sample", str(self.first))

    def test_invalid_inputs(self):
        for name in ("", ".", "..", "dir/../private-a.txt", "../outside", "C:foo",
                     "C:/file", "/file", r"\\server\share\file", "file:stream", "NUL",
                     "dir", "missing", "file.", str(self.first.absolute())):
            self.run_guard(2, "seal", "sample", name)
        self.run_guard(2, "seal", "sample", str(self.first), "./" + str(self.first))
        self.run_guard(2, "seal", "../private", str(self.first))
        self.run_guard(2, "seal", "sample")
        self.run_guard(2, "verify", "missing")
        self.run_guard(2, "verify", "sample", "unexpected")

    def test_reparse_and_symlink_rejected(self):
        for mode, attrs in ((stat.S_IFREG, 0x400), (stat.S_IFLNK, 0)):
            fake = SimpleNamespace(st_mode=mode, st_file_attributes=attrs)
            with patch.object(Path, "lstat", return_value=fake):
                with self.assertRaises(guard.Invalid):
                    guard._inspect(self.first)

    def test_real_links_or_windows_junction(self):
        try:
            Path("private-link").symlink_to(self.first)
            Path("linked-dir").symlink_to("dir", target_is_directory=True)
        except (OSError, NotImplementedError):
            if os.name != "nt":
                self.skipTest("This account cannot create symlinks")
            # Windows junctions are available without the symlink privilege.
            import _winapi
            _winapi.CreateJunction(str(self.project / "dir"), str(self.project / "linked-dir"))
        else:
            self.run_guard(2, "seal", "sample", "private-link")
        self.run_guard(2, "seal", "sample", "linked-dir/private-b.py")

    def test_invalid_snapshot(self):
        self.run_guard(0, *self.args)
        path = self.snapshot()
        data = json.loads(path.read_bytes())
        data["files"][0]["path"] = "../private-outside"
        path.write_text(json.dumps(data), encoding="utf-8")
        self.run_guard(2, "verify", "sample")
        path.write_text("{invalid", encoding="utf-8")
        self.run_guard(2, "verify", "sample")


if __name__ == "__main__":
    unittest.main()
