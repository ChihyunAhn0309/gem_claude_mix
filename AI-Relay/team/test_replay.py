"""Synthetic files in temporary directories only. No account or result-store access."""
from collections import Counter
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import replay as r
else:
    import replay as r


def select(rows, lead, *members):
    return next(row for row in rows if row["lead"] == lead and set(row["members"]) == set(members))


class ReplayTests(unittest.TestCase):
    def setUp(self):
        sandbox = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(sandbox)
        for model, effort in (("56","max"), ("55","max"), ("N","xhigh"), ("C","high")):
            for split in ("main","holdout"):
                # Manufacture perfect ballots so each intended error has a known cost.
                answers = {f"q{i}": row for i, row in enumerate(r.research_cases._key(split), 1)}
                self.write(f"{split}-solve-{model}.json", answers)
            self.write(f"effort-{model}-{effort}.json", r.system_effort.key())

    def write(self, name, answers):
        (self.root/name).write_text(json.dumps({"status":"ok","answers":answers}), encoding="utf8")

    def test_all_teams_and_leads(self):
        rows = r.replay(self.root)
        self.assertEqual(len({(row["lead"], tuple(row["members"])) for row in rows}), 32)
        self.assertEqual(Counter(len(row["members"]) for row in rows), {1:4, 2:12, 3:12, 4:4})
        for row in rows:
            self.assertIn(row["lead"], row["members"])
            self.assertEqual(row["unavailable"], [])
            self.assertEqual([row[s] for s in ("main","holdout","system","overall")], [100]*4)
            self.assertEqual(row["perfect"], 16)
        json.dumps(rows, allow_nan=False)

    def test_voting_and_item_weight(self):
        name = "main-solve-56.json"
        answers = json.loads((self.root/name).read_text())["answers"]
        answers["q1"] = [500]*4
        self.write(name, answers)
        rows = r.replay(self.root)
        solo = select(rows, "56", "56")
        self.assertEqual((solo["main"], solo["overall"], solo["perfect"]), (87.5,93.75,15))
        self.assertEqual(select(rows,"56","56","N")["perfect"],15)
        self.assertEqual(select(rows,"N","56","N")["perfect"],16)
        self.assertEqual(select(rows,"56","56","55","N")["perfect"],16)

    def test_scalar_majority_and_ties(self):
        self.assertEqual(r._pick([8,4,4,8], 1),4)  # two of four is not a majority
        self.assertEqual(r._pick([8,4,4,8], 3),8)
        self.assertEqual(r._pick([2,2.0001,9], 1),2.0001)
        self.assertEqual(r._pick([2,2.0001,9], 2),2)
        self.assertEqual(r._pick([2,2.00011,9], 2),9)
        self.assertEqual(r._pick([7,.1,.10003,.10009], 0),.10003)
        self.assertEqual(r._pick([0,.00007,.00014,1], 3),1)
        self.assertEqual(r._pick([1,1,9], 2),1)
        self.assertEqual(r._pick([7], 0),7)

    def test_missing_model_does_not_change_electorate(self):
        (self.root/"effort-N-xhigh.json").unlink()
        (self.root/"holdout-solve-55.json").write_text('{"status":"failed"}')
        rows = r.replay(self.root)
        missing = select(rows,"C","56","55","N","C")
        self.assertEqual(missing["unavailable"],["holdout","system"])
        self.assertEqual(missing["main"],100)
        for field in ("holdout","system","overall","perfect"):
            self.assertIsNone(missing[field])
        self.assertEqual(select(rows,"56","56","C")["perfect"],16)

    def test_malformed_and_nonfinite(self):
        name = "main-solve-C.json"
        ballot = json.loads((self.root/name).read_text())["answers"]
        for bad in (True, None, "1", float("nan"), float("inf")):
            ballot["q1"][0] = bad
            self.write(name, ballot)
            self.assertIsNone(r._load(self.root, "main", "C"))
        for raw in ("{broken", '{"status":"ok","answers":{}}', '[]'):
            (self.root/name).write_text(raw)
            self.assertIsNone(r._load(self.root, "main", "C"))

    def test_all_votes_precede_grading(self):
        original = r.research_cases.grade
        with patch.object(r, "_aggregate", wraps=r._aggregate) as aggregate:
            def guarded(data, split):
                self.assertEqual(aggregate.call_count, 32*3)
                return original(data, split)
            with patch.object(r.research_cases, "grade", side_effect=guarded):
                r.replay(self.root)


if __name__ == "__main__":
    unittest.main()
