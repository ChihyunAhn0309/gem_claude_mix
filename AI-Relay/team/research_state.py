"""Local evidence gate and opt-in, project-bound research journal.

Use only trusted, separately produced test/measurement files. This checks
consistency, not who ran the experiment. Nothing is executed or sent. Keep
the journal and any pinned hashes outside the experimenter's write scope.
Goal and next are short public identifiers. Never supply prose or credentials.
Example manifest (paths are always relative to the workspace)::

    {"experiment":"trial-1","goal":"latency","next":"replicate",
     "required_tests":["unit"],"tests":"tests.json","artifacts":["model.py"],
     "measurements":{"baseline":"base.json","candidate":"candidate.json",
                     "required_tails":["p99"],"tolerance_pct":0}}

tests.json is {"experiment":"trial-1","exit_code":0,"tests":{"unit":"pass"}}.
Measurements use guard_metrics input. Omit the measurements section for
test-only gates. Optional sha256 pins map listed paths to expected digests.
Use a new experiment identifier and matching test report for changed inputs.
"""

import argparse
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

if __package__:
    from . import continuity, guard_files as guard, guard_metrics as metrics
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import continuity
    import guard_files as guard
    import guard_metrics as metrics


_DELIVERIES = ("complete", "partial", "failed", "unknown")
_MAX_STATE = 4 * 1024 * 1024


class Invalid(ValueError):
    """Errors contain static codes only."""


def _identifier(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[\w-]{1,48}", value)
            or value.lower().startswith(("sk-", "ghp_", "github_pat_", "akia", "xoxb-"))):
        raise Invalid("invalid_identifier")
    return value


def _relative(name):
    value = guard._relative(os.fspath(name) if isinstance(name, os.PathLike) else name)
    for part in value.casefold().split("/"):
        if ((part.startswith(".") and part != ".ai-relay")
                or re.search(r"(?:^|[-_.])(?:credentials?|passwords?|secrets?|tokens?|auth|"
                             r"api[-_]?key|chats?|transcripts?|logs?|pem|pfx|key|id_rsa)(?:$|[-_.])", part)):
            raise Invalid("unsafe_evidence")
    return value


def _read(path, limit):
    before = guard._inspect(path)
    if before.st_nlink != 1 or before.st_size > limit:
        raise Invalid("unsafe_or_oversize_file")
    with path.open("rb") as src:
        continuity._check_file(path, src, before)
        raw = src.read(limit + 1)
        continuity._check_file(path, src, before)
        if len(raw) != before.st_size or os.fstat(src.fileno()).st_mtime_ns != before.st_mtime_ns:
            raise Invalid("file_changed")
    return raw


def _fingerprint(root, name):
    path = root / _relative(name)
    guard._base(path.parent)
    if guard._inspect(path).st_nlink != 1:
        raise Invalid("unsafe_evidence")
    return guard._fingerprint(root, name)


def _experiment(root, manifest, research_id, labels):
    files = []

    def document(name, limit=8 * 1024 * 1024):
        name = _relative(name)
        path = root / name
        guard._base(path.parent)
        raw = _read(path, limit)
        files.append(dict(path=name, size=len(raw), sha256=hashlib.sha256(raw).hexdigest()))
        return json.loads(raw.decode("utf-8-sig"), parse_float=Decimal,
                          object_pairs_hook=metrics._unique_fields)

    plan = document(manifest, 65536)
    required = {"experiment", "goal", "next", "required_tests", "tests"}
    if (not isinstance(plan, dict) or not required <= plan.keys()
            or plan.keys() - required - {"measurements", "artifacts", "sha256", "research_id"}):
        raise Invalid("invalid_manifest")
    if "research_id" in plan and _identifier(plan["research_id"]) != research_id:
        raise Invalid("research_mismatch")
    labels.update({k: _identifier(plan[k]) for k in ("experiment", "goal", "next")})
    tests = plan["required_tests"]
    if (not isinstance(tests, list) or not 1 <= len(tests) <= 128
            or len({_identifier(t) for t in tests}) != len(tests)):
        raise Invalid("missing_or_invalid_tests")
    evidence = document(plan["tests"])
    if (not isinstance(evidence, dict) or set(evidence) != {"experiment", "exit_code", "tests"}
            or evidence["experiment"] != plan["experiment"]):
        raise Invalid("invalid_test_evidence")
    if type(evidence["exit_code"]) is not int or evidence["exit_code"] != 0:
        raise Invalid("command_failed")
    results = evidence["tests"]
    if (not isinstance(results, dict) or set(results) != set(tests)
            or any(v not in ("pass", "fail") for v in results.values())):
        raise Invalid("tests_unconfirmed")
    reasons = ["test_failed"] if "fail" in results.values() else []
    info = {"tests": results}

    if "measurements" in plan:
        spec = plan["measurements"]
        if (not isinstance(spec, dict) or not {"baseline", "candidate"} <= spec.keys()
                or spec.keys() - {"baseline", "candidate", "required_tails", "tolerance_pct", "require_throughput"}
                or type(spec.get("require_throughput",False)) is not bool):
            raise Invalid("invalid_measurement_plan")
        report = metrics.compare(document(spec["baseline"]), document(spec["candidate"]),
                                 spec.get("tolerance_pct", 0), required_tails=spec.get("required_tails", []))
        rows = report["cases"]
        if any(not row["baseline_correct"] for row in rows):
            raise Invalid("baseline_incorrect")
        if report.get("status") == "inconclusive":
            raise Invalid("insufficient_samples")
        if spec.get("require_throughput") and any("observed_throughput" not in row for row in rows):
            raise Invalid("missing_throughput")
        if not report["pass"]:
            reasons.append("measurement_failed")
        info["measurements"] = dict(passed=report["pass"], cases=len(rows),
                                    throughput_cases=sum("observed_throughput" in r for r in rows),
                                    required_tails=report.get("required_tails", []),
                                    tolerance_pct=report["tolerance_pct"],
                                    min_samples=min(row["sample_count"] for row in rows))

    artifacts = plan.get("artifacts", [])
    if not isinstance(artifacts, list) or len(artifacts) > 128:
        raise Invalid("invalid_artifacts")
    files.extend(_fingerprint(root, _relative(name)) for name in artifacts)
    info["files"] = guard._validate(files)
    hashes = {row["path"]: row["sha256"] for row in files[1:]}
    pins = plan.get("sha256", {})
    if not isinstance(pins, dict) or any(k not in hashes or hashes[k] != v for k, v in pins.items()):
        raise Invalid("pinned_evidence_mismatch")
    return dict(info, decision="reject" if reasons else "adopt", reasons=reasons)


def evaluate(folder, manifest, delivery="complete", *, research_id=None):
    """Read an explicit evidence set. Incomplete delivery never reads project data."""
    if delivery not in _DELIVERIES:
        raise Invalid("invalid_delivery")
    result = dict(delivery=delivery, decision="hold")
    if delivery != "complete":
        return dict(result, reasons=["delivery_" + delivery])
    if manifest is None:
        return dict(result, reasons=["missing_manifest"])
    try:
        result.update(_experiment(guard._base(Path(folder)), manifest, research_id, result))
        return result
    except (Invalid, guard.Invalid, metrics.Invalid) as exc:
        return dict(result, reasons=[str(exc)])
    except (OSError, RuntimeError, TypeError, ValueError, OverflowError, InvalidOperation):
        return dict(result, reasons=["unreadable_or_invalid_evidence"])


def _location(folder, research_id, *, create=False):
    root = guard._base(Path(folder))
    stat = root.lstat()
    key = continuity._hash([os.path.normcase(str(root)), stat.st_dev, stat.st_ino,
                            _identifier(research_id)])
    if "LOCALAPPDATA" in os.environ:
        base, parts = Path(os.environ["LOCALAPPDATA"]), ()
    else:
        base, parts = Path.home(), (".local", "state")
    base = guard._base(base)
    for part in (*parts, "AI-Relay", "research"):
        base /= part
        if create:
            base.mkdir(mode=0o700, exist_ok=True)
        try:
            guard._inspect(base, directory=True)
        except FileNotFoundError:
            if create:
                raise
            return root, None
    return root, base / (key + ".json")


@contextmanager
def _locked(target):
    path = target.with_suffix(".lock")
    try:
        prior = guard._inspect(path)
    except FileNotFoundError:
        prior = None
    with path.open("x+b" if prior is None else "r+b", buffering=0) as stream:
        continuity._check_file(path, stream, prior)
        try:
            continuity._lock(stream)
        except ValueError:
            raise Invalid("research_locked") from None
        yield stream


def _load(path):
    if path is None:
        return []
    try:
        raw = _read(path, _MAX_STATE)
    except FileNotFoundError:
        return []
    state = json.loads(raw)
    events = state["events"]
    if (state.get("version") != 1 or state.get("project") != path.stem
            or not isinstance(events, list) or not events or state.pop("checksum") != continuity._hash(state)
            or any(e["revision"] != i or e["delivery"] not in _DELIVERIES
                   or e["decision"] not in ("hold", "adopt", "reject")
                   for i, e in enumerate(events, 1))):
        raise Invalid("invalid_journal")
    return events


def _save(path, events):
    state = dict(version=1, project=path.stem, events=events)
    raw = continuity._encode(dict(state, checksum=continuity._hash(state)))
    if len(raw) > _MAX_STATE:
        raise Invalid("journal_full")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as dest:
            temporary = Path(dest.name)
            continuity._check_file(temporary, dest)
            dest.write(raw)
            dest.flush()
            os.fsync(dest.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _unchanged(root, verified):
    try:
        return all(_fingerprint(root, row["path"]) == row for row in guard._validate(verified["files"]))
    except (OSError, ValueError, RuntimeError):
        return False


def _view(root, events):
    last = events[-1] if events else {}
    verified = next((e for e in reversed(events) if e["decision"] != "hold"), None)
    stale = verified is not None and not _unchanged(root, verified)
    return dict(revision=len(events), delivery=last.get("delivery"),
                decision="hold" if stale else last.get("decision", "not_applicable"),
                reasons=last.get("reasons", []) + (["evidence_changed"] if stale else []),
                stale=stale, verified=None if stale else verified,
                pending=[event for event in events if event["decision"] == "hold"])


@contextmanager
def _safe_errors():
    try:
        yield
    except Invalid:
        raise
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise Invalid("invalid_or_unavailable_journal") from None


def current_revision(folder, research_id):
    """Read the version to compare before saving, without creating state."""
    with _safe_errors():
        _, path = _location(folder, research_id)
        return len(_load(path))


def recover(folder, research_id):
    """Retrieve only still-valid evidence. This cannot unlock or resume a remote thread."""
    with _safe_errors():
        root, path = _location(folder, research_id)
        return _view(root, _load(path))


def record(folder, research_id, *, expected_revision, level, delivery, manifest=None):
    """Atomically append one outcome, preserving prior decisions and unverified attempts."""
    if type(level) is not int or not 1 <= level <= 5 or delivery not in _DELIVERIES:
        raise Invalid("invalid_level_or_delivery")
    if type(expected_revision) is not int or expected_revision < 0:
        raise Invalid("invalid_revision")
    with _safe_errors():
        root, path = _location(folder, research_id, create=True)
        with _locked(path) as lock:
            events = _load(path)
            if len(events) != expected_revision:
                raise Invalid("revision_conflict")
            event = evaluate(root, manifest, delivery, research_id=research_id)
            # Re-recording the old test report after source changes cannot
            # make a stale result valid. A fresh trial needs its own report.
            if event["decision"] != "hold" and any(
                    old["decision"] != "hold" and old["experiment"] == event["experiment"]
                    and old["files"] != event["files"] for old in events):
                event = dict(delivery=delivery, decision="hold", reasons=["experiment_changed"],
                             experiment=event["experiment"], goal=event["goal"], next=event["next"])
            event.update(revision=expected_revision + 1, level=level)
            view = _view(root, events + [event])
            if event["decision"] != "hold" and view["stale"]:
                raise Invalid("evidence_changed_during_record")
            continuity._check_file(path.with_suffix(".lock"), lock)
            if _location(root, research_id)[1] != path or _load(path) != events:
                raise Invalid("revision_conflict")
            _save(path, events + [event])
            return view


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Invalid("invalid_arguments")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("evaluate", "record", "recover"))
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--id", help="Local research identifier, required for record and recover")
    parser.add_argument("--manifest", help="Project-relative evidence manifest")
    parser.add_argument("--delivery", choices=_DELIVERIES)
    parser.add_argument("--level", type=int)
    parser.add_argument("--revision", type=int, help="Expected current revision, initially 0")
    try:
        args = parser.parse_args(argv)
        folder = Path(args.workspace).absolute()
        if args.action == "record":
            result = record(folder, args.id, expected_revision=args.revision,
                            level=args.level, delivery=args.delivery, manifest=args.manifest)
        elif args.level is not None or args.revision is not None:
            raise Invalid("invalid_arguments")
        elif args.action == "recover":
            if args.manifest is not None or args.delivery is not None:
                raise Invalid("invalid_arguments")
            result = recover(folder, args.id)
        else:
            result = evaluate(folder, args.manifest, args.delivery or "complete", research_id=args.id)
        print(json.dumps(result, allow_nan=False, sort_keys=True))
        return 0 if args.action == "recover" or result["decision"] == "adopt" else 1
    except Invalid as exc:
        print(json.dumps({"error": str(exc)}))
        return 2
    except (OSError, ValueError, RuntimeError):
        print(json.dumps({"error": "invalid_or_unreadable_input"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
