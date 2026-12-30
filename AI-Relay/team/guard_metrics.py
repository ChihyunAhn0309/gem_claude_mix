"""Compare trusted measurements. This program neither measures nor checks outputs."""

import argparse
import json
import math
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from statistics import median


class Invalid(ValueError):
    """Only static error codes may be exposed to the caller."""


def _unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise Invalid("duplicate_field")
    return obj


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"),
                      parse_float=Decimal, object_pairs_hook=_unique_fields)


def _number(value, allow_zero=False):
    if type(value) not in (int, float, Decimal) or not math.isfinite(value):
        raise Invalid("invalid_number")
    if value == 0 and allow_zero:
        return Fraction(0)
    if float(value) <= 0:
        raise Invalid("invalid_number")
    # Preserve decimal inputs exactly when checking the tolerance boundary.
    return Fraction(str(value))


def _cases(data):
    if not isinstance(data, dict) or set(data) != {"cases"}:
        raise Invalid("invalid_document")
    if not isinstance(data["cases"], list) or not data["cases"]:
        raise Invalid("missing_cases")
    result = {}
    for item in data["cases"]:
        if not isinstance(item, dict) or set(item) != {"id", "work", "duration_ms", "correct"}:
            raise Invalid("invalid_case")
        key = item["id"]
        if not isinstance(key, str) or not key.strip() or key in result:
            raise Invalid("invalid_or_duplicate_id")
        if type(item["correct"]) is not bool:
            raise Invalid("invalid_correct_flag")
        values = item["duration_ms"]
        if not isinstance(values, list) or len(values) < 3:
            raise Invalid("insufficient_repetitions")
        elapsed = median(_number(v) for v in values)
        result[key] = (_number(item["work"]), len(values), elapsed, item["correct"])
    return result


def compare(baseline, candidate, tolerance_pct=0):
    """Compare each case by ID. Output numbers refer to baseline order, starting at 1."""
    limit = _number(tolerance_pct, allow_zero=True)
    original, new = _cases(baseline), _cases(candidate)
    if original.keys() != new.keys():
        raise Invalid("case_set_mismatch")
    cases = []
    for index, (key, before) in enumerate(original.items(), 1):
        after = new[key]
        if before[0] != after[0]:
            raise Invalid("work_mismatch")
        if before[1] != after[1]:
            raise Invalid("repetition_mismatch")
        a, b = before[2], after[2]
        increase = 100 * (b - a) / a
        gain = 100 * (a - b) / b
        cases.append({
            "case_index": index, "baseline_median_ms": float(a), "candidate_median_ms": float(b),
            "time_increase_pct": float(increase), "throughput_gain_pct": float(gain),
            "baseline_correct": before[3], "candidate_correct": after[3],
            "regression": increase > limit,
            "pass": before[3] and after[3] and increase <= limit,
        })
    return {"pass": all(row["pass"] for row in cases), "tolerance_pct": float(limit),
            "cases": cases}


def _summary(report):
    """Short view of the validated report, using the original per-case decisions."""
    rows = report["cases"]
    failed = [row for row in rows if not row["pass"]]
    worst = max(rows, key=lambda row: (row["time_increase_pct"], row["regression"]))
    return {
        "view": "summary", "pass": report["pass"], "tolerance_pct": report["tolerance_pct"],
        "case_count": len(rows), "failed_count": len(failed),
        "regression_count": sum(row["regression"] for row in rows),
        "incorrect_count": sum(not (row["baseline_correct"] and row["candidate_correct"]) for row in rows),
        "worst_slowdown": worst if worst["regression"] or worst["time_increase_pct"] > 0 else None,
        "first_failures": failed[:5], "omitted_failure_count": max(0, len(failed) - 5),
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Invalid("invalid_arguments")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("baseline")
    parser.add_argument("candidate")
    parser.add_argument("--tolerance-pct", default="0", help="Maximum median time increase (%%)")
    parser.add_argument("--summary", action="store_true",
                        help="Check all cases and show counts, worst slowdown and first five failures")
    try:
        args = parser.parse_args(argv)
        report = compare(_read(args.baseline), _read(args.candidate), Decimal(args.tolerance_pct))
        if args.summary:
            print(json.dumps(_summary(report), allow_nan=False, separators=(",", ":")))
        else:
            print(json.dumps(report, allow_nan=False))
        return 0 if report["pass"] else 1
    except Invalid as exc:
        error = str(exc)
    except (OSError, ValueError, OverflowError, InvalidOperation, RecursionError):
        error = "unreadable_or_invalid_input"
    print(json.dumps({"pass": False, "error": error}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
