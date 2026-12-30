"""Offline verification of the bundled 2026-12-31 synthetic evidence."""
import json
import unittest
from unittest.mock import patch

if __package__:
    from . import quality_report as qr
else:
    import quality_report as qr


class QualityReportTest(unittest.TestCase):
    def setUp(self):
        self.data=json.loads(qr.ARCHIVE.read_bytes())
        self.enterContext(patch.object(qr.rb.b,"invoke",side_effect=AssertionError("no CLI")))

    def test_regrade_and_check_denominators(self):
        records,simulation,grid=qr.analyze(self.data)
        self.assertEqual((len(self.data),len(records),len(simulation),len(grid)),(43,29,32,32))
        self.assertEqual(len({r["trial"] for r in grid}),14)
        self.assertEqual(sum(r["status"]=="ok" for r in records),27)
        self.assertEqual(sum(r["overall"] is not None for r in simulation),4)
        self.assertEqual(sum(r["score"]==100 for r in grid),32)
        self.assertEqual(sum(r.get("score")==100 for r in records if r["stage"]=="effort"),16)
        self.assertEqual(qr.quality_view.observed_tokens(self.data["effort-56-max"]),7298)
        self.assertEqual(qr.quality_view.observed_tokens(self.data["effort-N-xhigh"]),66302)
        self.assertIsNone(qr.quality_view.observed_tokens(self.data["main-solve-55"]))
        self.assertNotIn("account",qr.rb.dump(self.data))

    def test_reject_unrelated_record(self):
        for problem in (dict(effort="max"),dict(model="55"),dict(prompt_sha256="wrong"),dict(observed="other")):
            with self.subTest(change=problem):
                self.assertRaises(ValueError,qr.analyze,{**self.data,
                    "effort-56-low":{**self.data["effort-56-low"],**problem}})

    def test_reject_different_review_prompt(self):
        self.data["review-C"]["prompt_sha256"]="wrong"
        self.assertRaises(ValueError,qr.analyze,self.data)
