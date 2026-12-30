"""Compare trusted timings per case. Percentiles describe the supplied durations only.

Use individual request latencies for request p95/p99. A list of batch timings
describes batches. Neither correctness nor statistical significance is inferred.
"""

import argparse
import json
import math
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path


# Require at least one observation above the nearest rank. This is a resolution
# floor, not a confidence bound. Keep the median gate for smaller, legacy runs.
_PERCENTILES = {"p95": (95, 20), "p99": (99, 100)}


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
        ordered = sorted(_number(v) for v in values)
        n = len(ordered)
        elapsed = (ordered[(n - 1) // 2] + ordered[n // 2]) / 2
        tails = {name: ordered[(pct * n + 99) // 100 - 1]
                 for name, (pct, minimum) in _PERCENTILES.items() if n >= minimum}
        result[key] = (_number(item["work"]), n, elapsed, item["correct"], tails)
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
        tails = {}
        regression = increase > limit
        for name, (_, minimum) in _PERCENTILES.items():
            if name not in before[4]:
                tails[name] = {"status": "insufficient_samples", "min_samples": minimum}
                continue
            start, end = before[4][name], after[4][name]
            change = 100 * (end - start) / start
            tails[name] = {"status": "measured", "baseline_ms": float(start),
                           "candidate_ms": float(end), "time_increase_pct": float(change),
                           "regression": change > limit}
            regression = regression or change > limit
        cases.append({
            "case_index": index, "baseline_median_ms": float(a), "candidate_median_ms": float(b),
            "time_increase_pct": float(increase), "throughput_gain_pct": float(gain),
            "baseline_correct": before[3], "candidate_correct": after[3],
            "sample_count": before[1], "percentiles": tails,
            "regression": regression,
            "pass": before[3] and after[3] and not regression,
        })
    return {"pass": all(row["pass"] for row in cases), "tolerance_pct": float(limit),
            "cases": cases}


def _summary(report):
    """Short view of the validated report, using the original per-case decisions."""
    rows = report["cases"]
    failed = [row for row in rows if not row["pass"]]
    coverage = {}
    for name, (_, minimum) in _PERCENTILES.items():
        measured = [r["percentiles"][name] for r in rows if r["percentiles"][name]["status"] == "measured"]
        coverage[name] = {"min_samples": minimum, "measured": len(measured),
                          "unmeasured": len(rows) - len(measured),
                          "regressions": sum(p["regression"] for p in measured)}

    def slowdown(row):
        increases = [row["time_increase_pct"]]
        increases.extend(v["time_increase_pct"] for v in row["percentiles"].values()
                         if v["status"] == "measured")
        return max(increases), row["regression"]

    worst = max(rows, key=slowdown)
    return {
        "view": "summary", "pass": report["pass"], "tolerance_pct": report["tolerance_pct"],
        "case_count": len(rows), "failed_count": len(failed),
        "regression_count": sum(row["regression"] for row in rows),
        "incorrect_count": sum(not (row["baseline_correct"] and row["candidate_correct"]) for row in rows),
        "percentiles": coverage,
        "worst_slowdown": worst if worst["regression"] or slowdown(worst)[0] > 0 else None,
        "first_failures": failed[:5], "omitted_failure_count": max(0, len(failed) - 5),
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Invalid("invalid_arguments")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("baseline")
    parser.add_argument("candidate")
    parser.add_argument("--tolerance-pct", default="0",
                        help="Maximum increase (%%) for median and measured nearest-rank p95/p99")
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
