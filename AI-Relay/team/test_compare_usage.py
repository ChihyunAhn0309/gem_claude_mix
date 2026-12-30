import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

if __package__:
    from . import compare_usage as usage
else:
    import compare_usage as usage


def example():
    claude = dict(model="sonnet", input=30, output=20, cache_read=40, cache_write=10)
    gemini = dict(model="neon", requested_model="neon", observed_model="neon")
    return {
        "claude_only": {"pass": True, "claude": claude},
        "gemini_only": {"pass": True, "gemini": dict(gemini, total=80)},
        "team": {"pass": True, "claude": dict(claude, cache_read=0),
                 "gemini": dict(gemini, total_tokens=60)},
    }


class CompareTests(unittest.TestCase):
    def test_lower_separately(self):
        report = usage.compare(example())
        self.assertEqual(report["verdict"], "both_lower")
        self.assertEqual(report["claude"]["solo"]["total"], 100)
        self.assertEqual(report["claude"]["team"]["cache_read"], 0)
        self.assertEqual(report["claude"]["team"]["cache_write"], 10)
        self.assertEqual(report["claude"]["reduction_pct"], 40)
        self.assertEqual(report["gemini"]["reduction_pct"], 25)
        self.assertEqual(report["gemini"]["solo_minus_team"], 20)
        json.dumps(report, allow_nan=False)

    def test_no_cross_provider_offset(self):
        for total in (80, 81):
            data = example()
            data["team"]["gemini"]["total_tokens"] = total
            report = usage.compare(data)
            self.assertEqual(report["verdict"], "not_both_lower")
            self.assertLessEqual(report["gemini"]["reduction_pct"], 0)
            self.assertTrue(report["claude"]["lower"])

    def test_quality_and_model_must_match(self):
        for arm in ("team", "gemini_only"):
            for observed in ("other", None):
                data = example()
                data[arm]["gemini"]["observed_model"] = observed
                report = usage.compare(data)
                self.assertIn("model_unconfirmed", report["gemini"]["issues"])
                self.assertEqual(report["verdict"], "inconclusive")
        for arm in ("claude_only", "gemini_only", "team"):
            for flag in (False, 1, None, "true"):
                data = example()
                data[arm]["pass"] = flag
                self.assertEqual(usage.compare(data)["verdict"], "inconclusive")
        for model in ("different", "", None, "unknown"):
            data = example()
            data["team"]["claude"]["model"] = model
            report = usage.compare(data)
            self.assertEqual(report["verdict"], "inconclusive")
            self.assertIsNone(report["claude"]["reduction_pct"])
            self.assertTrue(report["gemini"]["lower"])

    def test_unavailable_or_impossible_counts(self):
        for value in (None, -1, True, "1", 0.2):
            data = example()
            data["team"]["claude"]["cache_write"] = value
            self.assertEqual(usage.compare(data)["verdict"], "inconclusive")
        for arm in ("team", "gemini_only"):
            data = example()
            data[arm]["gemini"].update(total_tokens=0, total=0)
            self.assertEqual(usage.compare(data)["verdict"], "inconclusive")
        data = example()
        data["team"]["gemini"]["total"] = 61
        self.assertEqual(usage.compare(data)["verdict"], "inconclusive")
        data = example()
        del data["team"]["claude"]["cache_read"]
        self.assertEqual(usage.compare(data)["verdict"], "inconclusive")
        for data in ({}, None, {"team": []}):
            self.assertEqual(usage.compare(data)["verdict"], "inconclusive")

    def test_cli_json(self):
        for raw, status in ((json.dumps(example()), 0), ("{bad", 2)):
            with patch.object(usage.sys, "argv", ["compare_usage.py", "record.json"]), \
                    patch.object(usage.Path, "read_text", return_value=raw), \
                    redirect_stdout(io.StringIO()) as out:
                self.assertEqual(usage.main(), status)
            self.assertIn("verdict", json.loads(out.getvalue()))


if __name__ == "__main__":
    unittest.main()
