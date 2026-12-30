"""Independent numerical cross-checks and grading invariants. No CLI or model calls."""
import cmath
import itertools
import json
import math
import unittest

if __package__:
    from . import research_cases as r
else:
    import research_cases as r


MAIN = {
    "q1": [-28.2222, 5.16, .0625, 0], "q2": [.09, .03, .11, .11, 3],
    "q3": [2.3461, .4985, 1.3690, 1], "q4": [20.0855, 53.8663, 6.4551, 0],
    "q5": [6, 8, 38, 4, 105], "q6": [150, 2365, 422.8330, 15, 1],
    "q7": [.1, .325, -999, 1, 0], "q8": [.4694, .1667, .6222, 4],
}
HOLD = {
    "q1": [.2935, 1.2317, .1121, .5657], "q2": [6, 4.3125, 5, 1.3667, .5629],
    "q3": [4, 34.5515, 34.8913, 3], "q4": [1.1, 2.85, 7.65, 0, 2.5],
}


def solve(matrix, vector):
    # Gauss-Jordan on the small, positive-definite test matrices.
    rows = [list(v)+[y] for v,y in zip(matrix,vector)]
    for i in range(len(rows)):
        pivot = rows[i][i]
        rows[i] = [x/pivot for x in rows[i]]
        for j,row in enumerate(rows):
            if i != j:
                rows[j] = [x-row[i]*v for x,v in zip(row,rows[i])]
    return [row[-1] for row in rows]


class Grading(unittest.TestCase):
    def test_full_credit_and_lengths(self):
        for split,key,n in (("main", MAIN,36),("holdout", HOLD,18)):
            report = r.grade(key,split)
            self.assertEqual(report["score"],100)
            self.assertEqual(report["perfect"],len(key))
            self.assertEqual(report["fields_total"],n)
            self.assertEqual(report["fields_correct"],n)
            self.assertEqual(set(report["per_case"]),set(key))
            self.assertTrue(all(f"{k}." in r.prompt(split) for k in key))
            json.dumps(report, allow_nan=False)
        self.assertEqual(r.prompt(),r.prompt("main"))
        self.assertRaises(ValueError,r.prompt,"other")
        self.assertRaises(ValueError,r.grade,{},"other")

    def test_weights_and_malformed_values(self):
        # A 4-field and a 5-field item carry equal total weight.
        self.assertEqual(r.grade({"q1":MAIN["q1"]})["score"],12.5)
        self.assertEqual(r.grade({"q2":MAIN["q2"]})["score"],12.5)
        self.assertEqual(r.grade({**MAIN,"bonus":[1,2]})["fields_correct"],36)
        for wrong in (None,[],False,"x",{"q1":MAIN["q1"]+[1]},{"q1":MAIN["q1"][:3]}):
            self.assertEqual(r.grade(wrong)["score"],0)
        for value in (False, 0.00001, None, [], "0", math.nan, math.inf, 10**400):
            self.assertEqual(r.grade({"q1":MAIN["q1"][:3]+[value]})["fields_correct"],3)
        self.assertEqual(r.grade({"q7":[.1004,.3256,-998.9999,True,False]})["fields_correct"],1)

    def test_gls_direct_covariance(self):
        times = [0,1,2,3,5,6,7,8]
        cov = [[1.44*.6**abs(i-j) for j in times] for i in times]
        xt = [[1]*8,times,[0,1,1,0,1,0,1,0]]
        y = [5,8,7,6,10,8,11,9]
        def weighted(v):
            z = solve(cov,v)
            return [sum(a*b for a,b in zip(row,z)) for row in xt]
        normal = [weighted(v) for v in xt]
        self.assertAlmostEqual(solve(normal,weighted(y))[2],r._gls()[0])
        self.assertAlmostEqual(math.sqrt(solve(normal,[0,0,1])[2]),r._gls()[1])

    def test_alias_sum(self):
        def phasor(a,k,p):
            w = 2j*math.pi
            return 16*a*cmath.exp(w*p)*(cmath.exp(w*2*k/96)-.5*cmath.exp(w*k/96))
        z = phasor(1.6,23,1/6).conjugate()+phasor(.8,9,-1/8)+phasor(1.2,41,1/4)
        for expected,got in zip([z.real,z.imag,2*abs(z/32)**2],r._dft()):
            self.assertAlmostEqual(expected,got)

    def test_timing_and_queue(self):
        options = []
        for s in range(-300,301,25):
            hold = [260-60-s,105-60+s,310-80-s,210-65+s]
            if min(hold) >= 35:
                for half in range(4000,6000):
                    t = half/2
                    slack = [t+s-2390-90,t-s-2010-80,2*t+s-4730-65,2*t-s-4320-110]
                    if min(slack) >= 35:
                        options.append((t,s,min(hold)-35,1+slack.index(min(slack))))
                        break
        self.assertEqual(min(options),(2365,150,15,1))
        q = lost = done = area = 0
        for arrivals,capacity in zip([3,0,0,4,1,2]*5,[2,0,1,3,1]*6):
            done += min(q,capacity)
            q = max(q-capacity,0)+arrivals
            lost += max(0,q-5)
            q = min(5,q)
            area += q
        # Four survivors entered in cycles 27, 28, 29, 29.
        self.assertEqual([lost,done,q,area-(3+2+1+1)],r._fifo()[1:])

    def test_bayes_and_thermal(self):
        # By exchangeability, assume the observed alarms were positions 0 and 1.
        weights = []
        for prior,p in [(.18,.3),(.82,.05)]:
            for flags in itertools.product([0,1],repeat=8):
                w = prior
                for i,flag in enumerate(flags):
                    alarm = .9 if flag else .06
                    w *= (p if flag else 1-p)*(alarm if i<2 else 1-alarm)
                future = sum(math.comb(4,k)*p**k*(1-p)**(4-k) for k in range(2,5))
                weights.append((w,p==.3,sum(flags),future,flags[0]))
        mass = sum(row[0] for row in weights)
        for j,actual in enumerate(r._bayes(),1):
            self.assertAlmostEqual(actual,sum(row[0]*row[j] for row in weights)/mass)
        peaks = []
        for s in range(6):
            u,v = [6,1,4,1,0,2],[0,7,0,3,1,0]
            ts = [25]
            for t in range(150):
                ts.append(.75*ts[-1]+.25*(25+2*(u[t%6]+v[(t-s)%6])))
            peaks.append(max(ts[-6:]))
        self.assertEqual(peaks.index(min(peaks)),r._thermal()[0])
        self.assertAlmostEqual(min(peaks),r._thermal()[1])


if __name__ == "__main__":
    unittest.main()
