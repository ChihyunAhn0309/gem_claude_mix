"""Compare observed token counts within each provider, never plan usage or cost."""

import json
import sys
from pathlib import Path


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _usage(provider, raw):
    row = _mapping(raw)
    model = row.get("model")
    model = model.strip() if isinstance(model, str) else ""
    if model.lower() in {"unknown", "n/a", "none", "null", "auto"}:
        model = ""
    result = {"model": model or None}
    if provider == "claude":
        # These must be disjoint counters. No cache pricing weights are applied.
        counts = {k: row.get(k) for k in ("input", "output", "cache_read", "cache_write")}
    else:
        # Older L1 trials recorded only a requested model. They cannot prove
        # which model actually produced the solo or delegated answer.
        result["verified"] = bool(model and row.get("observed_model") == model == row.get("requested_model"))
        counts = {"total": row.get("total", row.get("total_tokens"))}
        if "total_tokens" in row and (type(row["total_tokens"]) is not int
                                      or row["total_tokens"] != counts["total"]):
            counts["total"] = None
    for key, count in counts.items():
        result[key] = count if type(count) is int and count >= 0 else None
    values = [result[k] for k in counts]
    result["total"] = None if None in values else sum(values)
    return result


def _pair(provider, solo, team):
    a = _usage(provider, solo.get(provider))
    b = _usage(provider, team.get(provider))
    issues = []
    if solo.get("pass") is not True or team.get("pass") is not True:
        issues.append("quality_not_confirmed")
    if not a["model"] or not b["model"]:
        issues.append("missing_model")
    elif a["model"] != b["model"]:
        issues.append("model_mismatch")
    if provider == "gemini" and not (a["verified"] and b["verified"]):
        issues.append("model_unconfirmed")
    if not a["total"] or not b["total"]:
        issues.append("missing_invalid_or_zero_total")
    result = {"solo": a, "team": b, "issues": issues, "lower": None,
              "solo_minus_team": None, "reduction_pct": None}
    if not issues:
        delta = a["total"] - b["total"]
        result.update(lower=delta > 0, solo_minus_team=delta,
                      reduction_pct=round(100 * delta / a["total"], 2))
    return result


def compare(record):
    """Positive reduction_pct means fewer tokens in the team run than solo."""
    record = _mapping(record)
    team = _mapping(record.get("team"))
    pairs = {p: _pair(p, _mapping(record.get(p + "_only")), team)
             for p in ("claude", "gemini")}
    lower = [pair["lower"] for pair in pairs.values()]
    verdict = "inconclusive" if None in lower else (
        "both_lower" if all(lower) else "not_both_lower")
    return {"verdict": verdict, **pairs, "scope": "observed_tokens_only"}


def main():
    if len(sys.argv) != 2:
        print(json.dumps({"verdict": "inconclusive", "error": "expected one JSON file"}))
        return 2
    try:
        record = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        print(json.dumps({"verdict": "inconclusive", "error": "unreadable or invalid JSON"}))
        return 2
    print(json.dumps(compare(record), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
