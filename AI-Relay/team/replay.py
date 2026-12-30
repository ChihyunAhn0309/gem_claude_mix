"""Offline replay of fixed answers. No new model runs and no answer-key routing."""
from fractions import Fraction
from itertools import combinations
import json
import math
from pathlib import Path

if __package__:
    from . import research_cases, system_effort
else:
    import research_cases
    import system_effort


MODELS = ("56", "55", "N", "C")
EFFORT = {"56": "max", "55": "max", "N": "xhigh", "C": "high"}
# Field counts come from the response formats, not the numerical answer keys.
SHAPES = {"main": (4,5,4,4,5,5,5,4), "holdout": (4,5,4,5), "system": (4,5,5,5)}
TOLERANCE = Fraction(1, 10000)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def _load(root, split, model):
    name = (f"effort-{model}-{EFFORT[model]}.json" if split == "system"
            else f"{split}-solve-{model}.json")
    try:
        obj = json.loads((root/name).read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
        if not isinstance(obj, dict) or obj.get("status") != "ok":
            return None
        answers = obj.get("answers")
        if not isinstance(answers, dict):
            return None
        for i, count in enumerate(SHAPES[split], 1):
            row = answers.get(f"q{i}")
            if (not isinstance(row, list) or len(row) != count
                    or any(type(x) not in (int, float) or not math.isfinite(x) for x in row)):
                return None
        return answers
    except (OSError, ValueError, OverflowError, RecursionError):
        return None


def _pick(values, lead):
    """One scalar. Require pairwise agreement, not a chain of nearby values."""
    # Decimal strings avoid binary rounding of a tie at exactly 0.0001.
    numbers = [Fraction(str(v)) for v in values]
    n = len(numbers)
    for size in range(n, n//2, -1):
        eligible = []
        for group in combinations(range(n), size):
            subset = [numbers[i] for i in group]
            spread = max(subset) - min(subset)
            if spread <= TOLERANCE:
                # Equal-size overlapping majorities prefer the lead, then smaller
                # spread, then fixed model order. Never synthesize an answer.
                eligible.append((lead not in group, spread, group))
        if eligible:
            group = min(eligible)[2]
            center = sum(numbers[i] for i in group) / size
            best = min(group, key=lambda i: (abs(numbers[i]-center), i != lead, i))
            return values[best]
    return values[lead]


def _aggregate(records, split, members, lead):
    ballots = [records[split][m] for m in members]
    if any(b is None for b in ballots):
        return None
    position = members.index(lead)
    return {f"q{i}": [_pick([b[f"q{i}"][j] for b in ballots], position) for j in range(count)]
            for i,count in enumerate(SHAPES[split], 1)}


def replay(root):
    """One row per (team, lead). An incomplete split does not shrink the electorate."""
    root = Path(root)
    records = {s: {m: _load(root, s, m) for m in MODELS} for s in SHAPES}
    # Finish all voting before consulting either grader.
    voted = [(lead, members, {s: _aggregate(records, s, members, lead) for s in SHAPES})
             for n in range(1, len(MODELS)+1) for members in combinations(MODELS, n)
             for lead in members]
    rows = []
    for lead, members, answers in voted:
        row = {"lead": lead, "members": list(members), "unavailable": []}
        scores, perfect = [], 0
        for split, result in answers.items():
            if result is None:
                row[split] = None
                row["unavailable"].append(split)
                continue
            report = (system_effort.grade(result) if split == "system"
                      else research_cases.grade(result, split))
            row[split] = report["score"]
            scores.extend(report["per_case"].values())
            perfect += report["perfect"]
        row["overall"] = round(math.fsum(scores)/16, 6) if not row["unavailable"] else None
        row["perfect"] = perfect if not row["unavailable"] else None
        rows.append(row)
    return rows
