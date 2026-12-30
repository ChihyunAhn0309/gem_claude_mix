"""Offline CSV fixtures only."""
from contextlib import redirect_stdout
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import paired_study as pilot
else:
    import paired_study as pilot


class PairedStudyTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "study.csv"
        pilot.template(self.path)
        with self.path.open(encoding="utf-8-sig", newline="") as f:
            self.rows = list(csv.DictReader(f))

    def report(self):
        with self.path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, pilot.FIELDS)
            writer.writeheader()
            writer.writerows(self.rows)
        return pilot.summarize(self.path)

    def test_blank_and_no_overwrite(self):
        with self.assertRaises(FileExistsError):
            pilot.template(self.path)
        self.assertEqual("".join(r["arm"] for r in self.rows), "ABBABAABABBA")
        with redirect_stdout(io.StringIO()) as out:
            pilot.main([str(self.path)])
        result = json.loads(out.getvalue())
        self.assertEqual(result["pairs"]["observed"], 0)
        self.assertEqual(result["A"]["missing"], 6)
        self.assertIsNone(result["A_minus_B_fix_min"]["median"])
        with redirect_stdout(io.StringIO()) as out:
            pilot.main(["--cases"])
        self.assertNotIn("0.14599609375", out.getvalue())
        self.assertEqual(len(out.getvalue().splitlines()), 6)

    def test_missing_failure_critical_and_routes(self):
        self.rows[0].update(outcome="pass", route="none", fix_min="5", wait_s="3")
        self.rows[1].update(outcome="pass", route="primary", fix_min="1", wait_s="8", gpt_output="10")
        self.rows[2].update(outcome="failed", route="peer", failure="timeout", gpt_output="20")
        self.rows[3].update(outcome="pass", route="none", fix_min="900")
        self.rows[4].update(outcome="critical", route="none")
        self.rows[5].update(outcome="wrong", route="none")
        self.rows[7].update(outcome="pass", route="peer")
        result = self.report()
        self.assertEqual(result["B"]["critical"], 1)
        self.assertEqual(result["B"]["completed"], 3)
        self.assertEqual(result["B"]["missing"], 2)
        self.assertEqual(result["B"]["failures"], {"timeout":1})
        self.assertEqual(result["B"]["routes"], {"primary":1, "peer":2, "none":1})
        self.assertEqual(result["B"]["outcomes_by_route"]["peer"], {"failed":1, "pass":1})
        self.assertEqual(result["B"]["services"]["gpt"],
                         {"called":3, "not_called":1, "unknown":0, "output":{"sum":30, "n":2}})
        self.assertEqual(result["pairs"], {"observed":3, "both_pass":1, "A_only_pass":1, "B_only_pass":0})
        self.assertEqual(result["A_minus_B_fix_min"], {"median":4, "n":1})
        self.assertEqual(result["A_minus_B_wait_s"], {"median":-5, "n":1})

    def test_unobserved_not_zero_or_undisclosed_text(self):
        self.rows[0].update(outcome="failed", claude_a_model="?", claude_b_model="-", gemini_output="0")
        self.rows[1].update(outcome="failed", gpt_model="private", gpt_role="private")
        report = self.report()
        services = report["A"]["services"]
        self.assertEqual(services["gemini"]["output"], {"sum":0, "n":1})
        self.assertEqual(services["claude_b"]["not_called"], 1)
        self.assertEqual(services["claude_a"]["called"], 1)
        self.assertNotIn("private", json.dumps(report))

    def test_reject_crossovers_partial_rows_invalid_numbers_and_duplicates(self):
        for change in (dict(level="4"), dict(route="primary"), dict(gpt_input="1"), dict(outcome="pending"),
                       dict(gemini_model="-"), dict(outcome="", wait_s="3"), dict(failure="quota"),
                       dict(fix_min="nan"), dict(wait_s="-1"), dict(claude_b_input="1.2")):
            with self.subTest(change=change):
                self.rows[0] = dict.fromkeys(pilot.FIELDS, "")
                self.rows[0].update(case="S1", arm="A", level="3", outcome="pass", route="none")
                self.rows[0].update(change)
                with self.assertRaises(ValueError):
                    self.report()
        self.rows[0] = self.rows[1]
        with self.assertRaises(ValueError):
            self.report()


if __name__ == "__main__":
    unittest.main()
