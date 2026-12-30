"""Snapshot explicitly listed files and later compare their bytes, without running them.

Run in the project folder. Keep the guard and its local snapshots outside the
worker's write permissions. A checksum in a writable manifest is not authentication.
"""

import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path


class Invalid(ValueError):
    """Messages are fixed error codes, never paths or file data."""


def _inspect(path, directory=False):
    info = path.lstat()
    check = stat.S_ISDIR if directory else stat.S_ISREG
    if not check(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        # Windows reparse points include junctions as well as symbolic links.
        raise Invalid("unsafe_file_or_directory")
    return info


def _base(path):
    if not path.is_absolute() or ".." in path.parts or str(path).startswith(("//", "\\\\")):
        raise Invalid("invalid_base")
    for part in (*reversed(path.parents), path):
        _inspect(part, directory=True)
    return path.resolve(strict=True)


def _manifest(batch, create):
    if not re.fullmatch(r"[\w-][\w.-]{0,79}", batch) or batch.endswith("."):
        raise Invalid("invalid_batch")
    base = _base(Path(os.environ.get("LOCALAPPDATA", Path.home()/".local/state")))
    for name in ("AI-Relay", "guards"):
        base /= name
        if create:
            base.mkdir(exist_ok=True)
        _inspect(base, directory=True)
    return base / ("batch-" + batch.casefold() + ".json")


def _relative(name):
    if not isinstance(name, str) or re.search(r'[<>:"|?*\x00-\x1f]', name):
        raise Invalid("invalid_relative_name")
    parts = name.replace("\\", "/").split("/")
    if parts and parts[0] == ".":
        parts = parts[1:]
    for part in parts:
        device = part.split(".")[0].rstrip().upper()
        if not part or part.endswith((" ", ".")) or re.fullmatch(
                r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]", device):
            raise Invalid("invalid_relative_name")
    if not parts:
        raise Invalid("invalid_relative_name")
    return "/".join(parts)


def _fingerprint(root, name):
    path = root / _relative(name)
    for directory in reversed(list(path.relative_to(root).parents)):
        _inspect(root / directory, directory=True)
    before = _inspect(path)
    if root not in path.resolve(strict=True).parents:
        raise Invalid("outside_project")
    digest = hashlib.sha256()
    length = 0
    with path.open("rb") as source:
        if not os.path.samestat(before, os.fstat(source.fileno())):
            raise Invalid("file_replaced")
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
            length += len(block)
    after = _inspect(path)
    if (not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns
            or before.st_size != length or after.st_size != length):
        raise Invalid("file_changed_during_read")
    return {"path": name, "size": length, "sha256": digest.hexdigest()}


def _validate(rows):
    if not isinstance(rows, list) or not rows:
        raise Invalid("missing_files")
    seen = set()
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {"path", "size", "sha256"}
                or type(row["size"]) is not int or row["size"] < 0
                or not isinstance(row["sha256"], str)
                or not re.fullmatch("[0-9a-f]{64}", row["sha256"])):
            raise Invalid("invalid_snapshot")
        name = _relative(row["path"])
        if name != row["path"] or os.path.normcase(name) in seen:
            raise Invalid("invalid_or_duplicate_file")
        seen.add(os.path.normcase(name))
    return rows


def _run(argv):
    if len(argv) < 2:
        raise Invalid("invalid_arguments")
    action, batch, *files = argv
    if action not in ("seal", "verify") or (action == "seal") != bool(files):
        raise Invalid("invalid_arguments")
    root = _base(Path.cwd())
    project = hashlib.sha256(os.fsencode(os.path.normcase(str(root)))).hexdigest()
    target = _manifest(batch, action == "seal")
    if action == "seal":
        rows = _validate([_fingerprint(root, _relative(f)) for f in files])
        snapshot = {"version": 1, "project": project, "batch": batch.casefold(), "files": rows}
        with target.open("x", encoding="utf-8") as dest:
            json.dump(snapshot, dest, ensure_ascii=False, indent=2)
        return {"pass": True, "count": len(rows), "changed_indices": []}, 0

    _inspect(target)
    snapshot = json.loads(target.read_text(encoding="utf-8"))
    if (not isinstance(snapshot, dict) or snapshot.get("version") != 1
            or snapshot.get("batch") != batch.casefold()):
        raise Invalid("invalid_snapshot")
    if snapshot.get("project") != project:
        raise Invalid("project_mismatch")
    rows = _validate(snapshot.get("files"))
    changed, invalid = [], []
    for index, expected in enumerate(rows, 1):
        try:
            if _fingerprint(root, expected["path"]) != expected:
                changed.append(index)
        except (OSError, Invalid, RuntimeError):
            invalid.append(index)
    report = {"pass": not (changed or invalid), "count": len(rows), "changed_indices": changed}
    if invalid:
        report.update(error="missing_unsafe_or_unreadable", invalid_indices=invalid)
        return report, 2
    return report, 1 if changed else 0


def main(argv=None):
    try:
        result, status = _run(sys.argv[1:] if argv is None else argv)
    except Invalid as exc:
        result, status = {"pass": False, "error": str(exc)}, 2
    except FileExistsError:
        result, status = {"pass": False, "error": "already_exists"}, 2
    except (OSError, ValueError, RuntimeError, OverflowError):
        result, status = {"pass": False, "error": "invalid_or_unreadable_input"}, 2
    print(json.dumps(result))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
