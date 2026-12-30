"""Offline, independent checks of the synthetic systems exam. No CLI or log reads."""
from fractions import Fraction as F
import math
from statistics import variance
import unittest

if __package__:
    from . import system_effort as exam
else:
    import system_effort as exam


ANSWERS = {
    "q1": [26, 47716864, 33, 29],
    "q2": [26, 81, 15, 5, 4],
    "q3": [0, -0.20625, 0.09629, 1, 0],
    "q4": [0.16, 0.08440, 0.76777, 0.43750, 0],
}


class SystemsKey(unittest.TestCase):
    def test_physical_slots_and_growth_boundary(self):
        # Mark occupied physical slots, including three private copies of prefix token 65.
        def occupy(extra):
            occupied = {(0 if req <= 3 and token < 64 else req, token // 16, token % 16)
                        for req, size in enumerate((97, 128, 143, 159), 1)
                        for token in range(size + extra)}
            return len({(r, p) for r, p, _ in occupied}), len(occupied)

        page_bytes = 16 * 114688 + 256
        self.assertEqual((64 << 20) // page_bytes, 36)
        self.assertEqual(occupy(33), (35, 531))
        self.assertEqual(occupy(34)[0], 37)
        pages, _ = occupy(0)
        self.assertEqual(exam.key()["q1"], [pages, pages*page_bytes, 33, 35*16-531])

    def test_fcfs_schedule_and_strict_cutoff(self):
        # Fixed by hand from the arrivals. A starts immediately. BCD, EFG, H then follow.
        starts = (0, 4, 14, 23)
        durations = (1+2+1, 1+6+3, 1+5+3, 1+1+1)
        ends = [t+d for t, d in zip(starts, durations)]
        self.assertEqual(ends, [4, 14, 23, 26])
        completion = [ends[i] for i in (0, 1, 1, 1, 2, 2, 2, 3)]
        lat = [t-a for t, a in zip(completion, (0, 1, 3, 3, 8, 12, 13, 20))]
        self.assertEqual(lat, [4, 13, 11, 11, 15, 11, 10, 6])
        self.assertEqual(exam.key()["q2"], [26, sum(lat), max(lat), 5, 4])

    def test_paired_strata_and_exact_tail(self):
        easy = [0]*70 + [1]*8 + [-1]*2
        hard = [0]*12 + [1] + [-1]*7
        weighted = F(sum(easy), 4*80) + F(3*sum(hard), 4*20)
        var = F(1,16)*variance(list(map(F,easy)))/80 + F(9,16)*variance(list(map(F,hard)))/20
        self.assertEqual(var, F(71257,7685120))
        tail = F(sum(math.comb(18,i) for i in range(10)), 2**18)
        expected = [F(sum(easy+hard),100), weighted, math.sqrt(var), min(1, 2*tail), 0]
        for actual, target in zip(exam.key()["q3"], expected):
            self.assertAlmostEqual(actual, target, places=12)

    def test_site_mixture_and_unconditional_correlation(self):
        # Correlated indicators can be represented by a shared draw with probability rho,
        # otherwise two independent draws. Compute the covariance from all four cells.
        sites = [(F(7,10), F(1,10), F(1,5)), (F(3,10), F(3,10), F(3,5))]
        by_site = []
        for weight,p,rho in sites:
            cells = [(1-p)**2, p*(1-p), p*(1-p), p**2]
            shared = [1-p, 0, 0, p]
            by_site.append([weight*((1-rho)*c+rho*s) for c,s in zip(cells,shared)])
        n00,n01,n10,n11 = map(sum, zip(*by_site))
        self.assertEqual(n00+n01+n10+n11, 1)
        p = n10+n11
        corr = (n00*n11-n01*n10)/(p*(1-p))
        self.assertEqual(corr,F(7,16))
        expected = [p, n11, by_site[1][-1]/n11, corr, int(n11 <= F(8,100))]
        for actual, target in zip(exam.key()["q4"], expected):
            self.assertAlmostEqual(actual, target, places=12)


class SystemsScoring(unittest.TestCase):
    def test_rounding_and_case_weight(self):
        report = exam.grade(ANSWERS)
        self.assertEqual((report["score"], report["perfect"], report["fields_correct"],
                          report["fields_total"]), (100, 4, 19, 19))
        for name, row in ANSWERS.items():
            self.assertEqual(exam.grade({name: row})["score"], 25)
        # One missed field has a different weight on a four-field vs a five-field item.
        self.assertEqual(exam.grade({**ANSWERS, "q1": [26,47716864,34,29]})["score"],93.75)
        self.assertEqual(exam.grade({**ANSWERS, "q2": [26,81,15,6,4]})["score"],95)

    def test_tolerance_boundaries_and_bad_shapes(self):
        self.assertEqual(exam.grade({"q4":[.16010,.08440,.76777,.43750,0]})["fields_correct"],5)
        row = [.16009,.08451,.76777,.43750,0]
        self.assertEqual(exam.grade({"q4": row})["fields_correct"],4)
        for value in (False, .00001, None, "0", math.nan, math.inf):
            row = ANSWERS["q4"][:-1]+[value]
            self.assertEqual(exam.grade({"q4": row})["fields_correct"],4)
        for row in (None, "26", [], ANSWERS["q1"]+[0], ANSWERS["q1"][:-1]):
            self.assertEqual(exam.grade({"q1": row})["fields_correct"],0)


if __name__ == "__main__":
    unittest.main()
