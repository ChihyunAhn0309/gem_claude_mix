import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

if __package__:
    from . import guard_metrics as guard
else:
    import guard_metrics as guard


def case(name="private-id", times=(12, 12, 12), work=300, correct=True):
    return {"id": name, "work": work, "duration_ms": list(times), "correct": correct}


def data(*items):
    return json.dumps({"cases": items})


def thousand_cases():
    baseline = [case(f"private-{i}", [100] * 3, correct=i not in (1, 1000))
                for i in range(1, 1001)]
    candidate = [case(f"private-{i}", [100 + max(0, i - 990)] * 3, correct=i not in (2, 1000))
                 for i in range(1000, 0, -1)]
    return data(*baseline), data(*candidate)


class GuardTests(unittest.TestCase):
    def run_guard(self, a, b, expected, *opts):
        with patch.object(guard.Path, "read_text", side_effect=[a, b]), \
                redirect_stdout(io.StringIO()) as output:
            status = guard.main(["private-dir/base.json", "private-dir/new.json", *opts])
        self.assertEqual(status, expected)
        self.assertNotIn("private", output.getvalue())
        report = json.loads(output.getvalue())
        self.assertIs(report["pass"], expected == 0)
        return report

    def test_medians_and_gains(self):
        b = data(case(times=(8, 1000, 8)))
        row = self.run_guard(data(case()), b, 0)["cases"][0]
        self.assertEqual(row["throughput_gain_pct"], 50)
        self.assertAlmostEqual(row["time_increase_pct"], -100 / 3)
        self.assertEqual(row["sample_count"], 3)
        for name, minimum in (("p95", 20), ("p99", 100)):
            self.assertEqual(row["percentiles"][name],
                             {"status": "insufficient_samples", "min_samples": minimum})

    def test_required_tails_are_inconclusive_even_after_median_improvement(self):
        a = data(case(times=[10] * 3))
        b = data(case(times=[1, 1, 1000]))
        self.assertEqual(self.run_guard(a, b, 0)["cases"][0]["throughput_gain_pct"], 900)
        opts = ("--require-tail", "p99", "--require-tail", "p95")
        full = self.run_guard(a, b, 1, *opts)
        short = self.run_guard(a, b, 1, *opts, "--summary")
        for view in (full, short):
            self.assertEqual(view["status"], "inconclusive")
            self.assertEqual(view["inconclusive_count"], 1)
            self.assertEqual(view["required_tails"], ["p95", "p99"])
        self.assertEqual(short["first_failures"], full["cases"])
        self.assertEqual(full["cases"][0]["missing_required"], ["p95", "p99"])
        self.assertFalse(full["cases"][0]["regression"])

    def test_required_tails_validate_each_case_and_python_arguments(self):
        a = data(case("large", [10] * 100), case("smaller", [10] * 20))
        doc = json.loads(a)
        self.assertEqual(guard.compare(doc, doc, required_tails=("p95",))["status"], "pass")
        full = guard.compare(doc, doc, required_tails=["p99", "p99"])
        self.assertFalse(full["pass"])
        self.assertEqual([row["status"] for row in full["cases"]], ["pass", "inconclusive"])
        b = data(case("large", [12] * 100), case("smaller", [10] * 20))
        self.assertEqual(self.run_guard(a, b, 1, "--require-tail", "p95")["status"], "fail")
        self.run_guard(a, b, 2, "--require-tail", "p90")
        for invalid in ("p95", None, {}, ["p90"], [True], [[]]):
            with self.assertRaises(guard.Invalid):
                guard.compare(doc, doc, required_tails=invalid)

    def test_observed_work_rate_uses_explicit_wall_time_and_completion(self):
        a = dict(case(work=1, times=[10] * 3), completed=3, wall_ms=30)
        b = dict(case(work=1, times=[1, 1, 1000]), completed=3, wall_ms=1002)
        row = self.run_guard(data(a), data(b), 1)["cases"][0]
        self.assertFalse(row["pass"])
        self.assertTrue(row["observed_throughput"]["regression"])
        self.assertEqual(self.run_guard(data(a),data(b),1,"--summary")["regression_count"],1)
        self.assertEqual(row["throughput_gain_pct"], 900)
        self.assertEqual(row["throughput_gain_basis"], "reciprocal_median_estimate")
        observed = row["observed_throughput"]
        self.assertEqual(observed["baseline_work_per_s"], 100)
        self.assertAlmostEqual(observed["candidate_work_per_s"], 3 / 1.002)
        self.assertAlmostEqual(observed["gain_pct"], 3 / 1.002 - 100)
        for bad in (dict(b, completed=2), dict(b, wall_ms=False), dict(b, wall_ms=0),
                    case(work=1), dict(case(work=1), completed=3)):
            self.run_guard(data(a), data(bad), 2)
        legacy = self.run_guard(data(case()), data(case()), 0)["cases"][0]
        self.assertNotIn("observed_throughput", legacy)

    def test_fast_median_does_not_hide_p99_regression(self):
        a = data(case(times=[10] * 100))
        b = data(case(times=[500] * 5 + [9] * 95))
        row = self.run_guard(a, b, 1)["cases"][0]
        self.assertEqual(row["time_increase_pct"], -10)
        self.assertTrue(row["regression"])
        self.assertFalse(row["percentiles"]["p95"]["regression"])
        self.assertEqual(row["percentiles"]["p99"], {
            "status": "measured", "baseline_ms": 10, "candidate_ms": 500,
            "time_increase_pct": 4900, "regression": True,
        })
        short = self.run_guard(a, b, 1, "--summary")
        self.assertEqual(short["worst_slowdown"], row)
        self.assertEqual(short["percentiles"]["p99"]["regressions"], 1)
        self.assertEqual(short["regression_count"], 1)

    def test_nearest_rank_and_minimum_resolution(self):
        for n in (19, 20, 21, 99, 100, 101):
            timings = data(case(times=range(n, 0, -1)))
            tails = self.run_guard(timings, timings, 0)["cases"][0]["percentiles"]
            for name, minimum in (("p95", 20), ("p99", 100)):
                if n < minimum:
                    self.assertEqual(tails[name]["status"], "insufficient_samples")
                    self.assertNotIn("regression", tails[name])
                else:
                    self.assertEqual(tails[name]["status"], "measured")
                    self.assertEqual(tails[name]["candidate_ms"], n - n // minimum)
                    self.assertFalse(tails[name]["regression"])

    def test_p95_tolerance_uses_exact_decimals(self):
        a = data(case(times=[0.2] * 20))
        b = data(case(times=[0.22] * 2 + [0.1] * 18))
        self.run_guard(a, b, 0, "--tolerance-pct", "10")
        short = self.run_guard(a, b, 1, "--tolerance-pct", "9.999999999999999999", "--summary")
        self.assertEqual(short["percentiles"]["p95"]["regressions"], 1)
        self.assertEqual(short["percentiles"]["p99"]["unmeasured"], 1)
        self.assertEqual(short["worst_slowdown"]["candidate_median_ms"], 0.1)

    def test_multiple_conditions_count_tail_failures_once_per_case(self):
        a = data(case("ordinary"), case("small", [10] * 20), case("large", [10] * 100))
        b = data(case("large", [8] * 90 + [20] * 10), case("small", [13] * 20),
                 case("ordinary", [14] * 3))
        short = self.run_guard(a, b, 1, "--summary")
        self.assertEqual(short["failed_count"], 3)
        self.assertEqual(short["regression_count"], 3)
        self.assertEqual(short["worst_slowdown"]["case_index"], 3)
        self.assertEqual(short["percentiles"]["p95"],
                         {"min_samples": 20, "measured": 2, "unmeasured": 1, "regressions": 2})
        self.assertEqual(short["percentiles"]["p99"],
                         {"min_samples": 100, "measured": 1, "unmeasured": 2, "regressions": 1})

    def test_no_offset_and_order_independence(self):
        a = data(case(), case("slow"))
        b = data(case("slow", [13] * 3), case(times=[1] * 3))
        rows = self.run_guard(a, b, 1)["cases"]
        self.assertTrue(rows[0]["pass"])
        self.assertTrue(rows[1]["regression"])

    def test_tolerance_equality_and_even_median(self):
        a = data(case(times=[0.1, 0.2, 0.2, 0.3]))
        b = data(case(times=[0.21, 0.21, 0.23, 0.23]))
        self.run_guard(a, a, 0)
        self.run_guard(a, b, 0, "--tolerance-pct", "10")
        self.run_guard(a, b, 1, "--tolerance-pct", "9.9999")

    def test_either_correctness_flag_is_required(self):
        good, bad = data(case()), data(case(correct=False))
        self.run_guard(good, bad, 1, "--tolerance-pct", "100")
        self.run_guard(bad, good, 1)

    def test_case_mismatches(self):
        for b in [data(), data(case("other")), data(case(), case()), data(case(work=301)),
                  data(case(times=[12] * 4)), data(case(times=[12] * 2)),
                  data(case("")), data(case(correct=1)), data({"id": "private-id"})]:
            self.run_guard(data(case()), b, 2)

    def test_invalid_values_and_malformed_json(self):
        for invalid in (True, False, None, -1, 0, "12", float("nan"), float("inf")):
            self.run_guard(data(case()), data(case(times=[12, invalid, 12])), 2)
            self.run_guard(data(case(work=invalid)), data(case()), 2)
        for flag in ("NaN", "Infinity", "-1", "bad"):
            self.run_guard(data(case()), data(case()), 2, "--tolerance-pct", flag)
        for raw in ('{"cases":[],"cases": []}', "private malformed text", "[]"):
            self.run_guard(raw, data(case()), 2)

    def test_summary_counts_all_rows_including_omitted_failures(self):
        a, b = thousand_cases()
        opts = ("--tolerance-pct", "2")
        full = self.run_guard(a, b, 1, *opts)
        short = self.run_guard(a, b, 1, "--summary", *opts)
        self.assertEqual(set(full), {"pass", "tolerance_pct", "cases"})
        self.assertEqual(short, {
            "view": "summary", "pass": False, "tolerance_pct": 2.0,
            "case_count": 1000, "failed_count": 10, "regression_count": 8, "incorrect_count": 3,
            "percentiles": {
                "p95": {"min_samples": 20, "measured": 0, "unmeasured": 1000, "regressions": 0},
                "p99": {"min_samples": 100, "measured": 0, "unmeasured": 1000, "regressions": 0},
            },
            "worst_slowdown": full["cases"][-1],
            "first_failures": [full["cases"][i-1] for i in (1, 2, 993, 994, 995)],
            "omitted_failure_count": 5,
        })

    def test_summary_correctness_and_precision_at_threshold(self):
        a = data(case(times=[0.1, 0.2, 0.2, 0.3]))
        b = data(case(times=[0.21, 0.21, 0.23, 0.23]))
        for tolerance, expected in (("10", 0), ("9.999999999999999999", 1)):
            opts = ("--tolerance-pct", tolerance)
            full = self.run_guard(a, b, expected, *opts)
            short = self.run_guard(a, b, expected, *opts, "--summary")
            self.assertEqual(short["worst_slowdown"], full["cases"][0])
            self.assertEqual(short["regression_count"], expected)
            self.assertEqual(short["first_failures"], full["cases"] if expected else [])
            self.assertEqual(short["omitted_failure_count"], 0)
        short = self.run_guard(b, a, 0, "--summary")
        self.assertIsNone(short["worst_slowdown"])
        self.assertEqual(short["failed_count"], 0)
        # A tiny exact regression can round to zero in the displayed percentage.
        a = data(case(times=[1, 1, 1]))
        b = a.replace("[1, 1, 1]", "[" + ",".join(["1." + "0" * 350 + "1"] * 3) + "]")
        short = self.run_guard(a, b, 1, "--summary")
        self.assertTrue(short["worst_slowdown"]["regression"])
        self.assertEqual(short["worst_slowdown"]["time_increase_pct"], 0.0)

    def test_summary_does_not_hide_invalid_rows_or_change_errors(self):
        a, b = thousand_cases()
        broken = json.loads(b)
        broken["cases"][0]["work"] += 1  # Last case in baseline order, beyond the displayed rows.
        for before, after, opts in (
                (a, json.dumps(broken), ()), (data(case()), data(case(times=[1, 2])), ()),
                (data(case()), data(case(correct=1)), ()), ("private malformed", b, ()),
                (a, b, ("--tolerance-pct", "NaN")), (a, b, ("--bad",))):
            full = self.run_guard(before, after, 2, *opts)
            short = self.run_guard(before, after, 2, "--summary", *opts)
            self.assertEqual(short, full)
            self.assertEqual(set(full), {"pass", "error"})


if __name__ == "__main__":
    unittest.main()
