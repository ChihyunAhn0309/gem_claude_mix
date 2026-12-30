"""Fixed, synthetic research probes. Only prompt() goes to a model, never the key.

The key is computed from the specifications without external libraries, randomness,
model output, or per-model adjustments. No cross-case transfer of evidence.
"""
from fractions import Fraction
from math import cos, isfinite, pi, sin, sqrt


_RULES = (
    "Synthetic studies. Solve independently without tools. Return ONLY one JSON object, "
    "keys q1 through q{n}, each an ordered list of numbers as requested. Flags 1=yes, 0=no. "
    "Use -999 for a requested quantity not point-identified. Probabilities are fractions, "
    "not percents. Round nonintegers to at least 4 decimal places. Integers, counts, flags "
    "and sentinel exact, other fields absolute tolerance 0.0005. Equal weight per case, "
    "equal credit per field within case.\n"
)

_MAIN = (
    "Six matched pairs of sites, one randomized to T in each. [target weight %,T successes/n,"
    "C successes/n]: [12,18/90,3/20],[18,30/100,5/20],[8,21/50,8/20],[26,13/20,55/100],"
    "[21,17/20,80/100],[15,18/20,91/100]. For T minus C return [pooled individual difference "
    "in percentage points, target-weighted difference in pp, exact two-sided randomization p "
    "using absolute weighted difference including ties, reject at 0.05].",

    "Observed absolute test statistics A-D [2.8,3.4,1.9,2.1]. Joint null draws grouped as "
    "[multiplicity,A,B,C,D]: [1,1,3.4,1,1],[1,3.5,1,1,1],[2,2.2,1,2.9,1],[2,1,3.2,1,2.2],"
    "[6,1,1,1.7,2.5],[5,2.8,1,1,1],[8,1,1,1.9,1],[74,1,1,1,1]. Apply step-down maxT "
    "in descending observed order, maxima over remaining hypotheses, inclusive ties, add one "
    "to each tail count and denominator, enforce monotone adjusted p. Return [pA,pB,pC,pD,"
    "rejection bitmask at <=0.10 with A=1 B=2 C=4 D=8].",

    "Sensor readings at t=[0,1,2,3,5,6,7,8] are y=[5,8,7,6,10,8,11,9]. Intervention x="
    "[0,1,1,0,1,0,1,0]. Fit y=a+b*t+d*x+error by GLS with known Gaussian covariance "
    "Cov(i,j)=1.44*(0.6^abs(t_i-t_j)). No estimated scale. Return [d,SE(d),d-1.96*SE(d),"
    "does the lower endpoint exceed 1].",

    "Real x[n] sums A*cos(2*pi*(k*n/96+phase)) for (A,k,phase)=(1.6,23,1/6),(0.8,9,-1/8),"
    "(1.2,41,1/4). y[m]=x[3m+2]-0.5*x[3m+1], m=0..31. Y is the 32-point unnormalized "
    "DFT, negative exponent. Return [real Y[9],imag Y[9],mean y^2,can all original complex "
    "tone amplitudes be uniquely recovered from y if only frequencies are known].",

    "A depth-5 FIFO starts empty. Cycles t=0..29. First drain up to [2,0,1,3,1][t mod 5] "
    "oldest items. Then offer [3,0,0,4,1,2][t mod 6], admit as many as fit and discard excess. "
    "No final flush. Return [first cycle with loss,total discarded,total departed,final queue "
    "length,sum over departed items of departure cycle minus arrival cycle].",

    "FPGA clock phases A=0,B=s. s is a multiple of 25 ps in [-300,300]. Routes "
    "[launch->capture,setup cycles,max path,min path,setup,hold] in ps: [A->B,1,2390,260,90,60],"
    "[B->A,1,2010,105,80,60],[A->B,2,4730,310,65,80],[B->A,2,4320,210,110,65]. "
    "Path includes clock-to-Q. Setup uses indicated capture cycles, hold uses same nominal "
    "cycle. Actual capture-minus-launch phase has additive error in [-35,35] ps per check. "
    "Minimize continuous period robustly, break ties toward smaller s. Return [s,period ps,"
    "frequency MHz,min hold slack ps,1-based setup-limiting route index].",

    "Two redundant detectors share an unknown dependence structure within each mode. "
    "Rows [target mode weight, P(A misses|mode), P(B misses|mode)]: [0.2,0.8,0.7],"
    "[0.5,0.1,0.6],[0.3,0.55,0.45]. Failure means both miss. No other information. "
    "Return [sharp lower bound on overall failure probability,sharp upper bound,exact overall "
    "failure probability,sharp upper bound on P(first mode|failure),is failure guaranteed <=0.30].",

    "Competing risks with delayed entry. At each time add entrants immediately before events, "
    "then censor survivors. [time,entrants,target events,other terminal events,censored]: "
    "[0,20,0,0,0],[1,0,3,2,1],[3,4,2,4,2],[4,2,3,1,2],[7,0,2,1,0]. Return [Aalen-Johansen "
    "target cumulative incidence through 7,all-event survival after 7,naive 1-KM for target with "
    "other events censored just after target events,restricted mean event-free time to 7].",
)

_HOLDOUT = (
    "One production lot has latent defect probability 0.30 with prior probability 0.18, "
    "otherwise 0.05. Parts independent given lot type. Independent tests conditional on true "
    "defect have sensitivity 0.9 and false-positive probability 0.06. Exactly two alarms among "
    "eight tested parts. Conditional on this observation return [posterior high-defect lot "
    "probability,expected actual defects among the eight,probability of at least two actual "
    "defects in four NEW parts of this lot,probability a randomly chosen alarm is a true defect].",

    "Oscillator phase error x in ns at integer seconds 0..12 is "
    "[0,1,5,-2,3,missing,4,9,3,7,12,8,15]. Compute overlapping Allan variance from phase "
    "second differences at spacings m=2 and 3. Exclude a start iff a required phase endpoint "
    "or midpoint is missing, no interpolation. Report fractional-frequency variance scaled by "
    "1e18. Return [valid count m2,variance m2,valid count m3,variance m3,ratio of Allan "
    "deviations m3/m2].",

    "Two engines repeat power traces U=[6,1,4,1,0,2] and V=[0,7,0,3,1,0]. For a fixed "
    "integer shift s in 0..5, P[t]=U[t mod 6]+V[(t-s) mod 6]. Temperature evolves as "
    "T[t+1]=0.75*T[t]+0.25*(25+2*P[t]). In periodic steady state minimize the peak over "
    "a period, ties to smallest s. Return [optimal s,min peak,unshifted peak,number of "
    "steady-state samples strictly above 34 at optimum].",

    "Weighted split conformal with absolute residuals. Calibration [residual,weight]: "
    "[0.1,1],[0.3,2],[0.3,1],[0.6,3],[1.1,2],[2.4,1]. Include the new point's weight "
    "as an atom at +infinity. Radius is the smallest value with at least 80% cumulative "
    "mass after normalization. Prediction=5.25. Return [radius for new weight 1,lower endpoint "
    "for new weight 2,upper endpoint for new weight 2,finite-radius flag for new weight 3,"
    "largest real new weight giving a finite radius].",
)


def _items(split):
    if split not in ("main", "holdout"):
        raise ValueError("split must be main or holdout")
    return _MAIN if split == "main" else _HOLDOUT


def prompt(split="main"):
    rows = _items(split)
    return _RULES.format(n=len(rows)) + "\n".join(f"q{i}. {s}" for i, s in enumerate(rows, 1))


def _paired():
    rows = [(12,18,90,3,20),(18,30,100,5,20),(8,21,50,8,20),
            (26,13,20,55,100),(21,17,20,80,100),(15,18,20,91,100)]
    _, a, n, b, k = map(sum, zip(*rows))
    terms = [w*(Fraction(x,u)-Fraction(y,v)) for w,x,u,y,v in rows]
    # Enumerate all assignments including the observed one. Exact rationals preserve ties.
    p = sum(abs(sum(-v if mask >> i & 1 else v for i,v in enumerate(terms)))
            >= abs(sum(terms)) for mask in range(64)) / 64
    return [100*(a/n-b/k), float(sum(terms)), p, int(p <= .05)]


def _maxt():
    obs = [2.8,3.4,1.9,2.1]
    null = [(1,1,3.4,1,1),(1,3.5,1,1,1),(2,2.2,1,2.9,1),(2,1,3.2,1,2.2),
            (6,1,1,1.7,2.5),(5,2.8,1,1,1),(8,1,1,1.9,1),(74,1,1,1,1)]
    order = sorted(range(4), key=obs.__getitem__, reverse=True)
    adjusted = [0.0]*4
    for step, j in enumerate(order):
        tail = sum(n for n,*v in null if max(v[k] for k in order[step:]) >= obs[j])
        adjusted[j] = max(max(adjusted), (1+tail)/(1+sum(r[0] for r in null)))
    return adjusted + [sum(1 << k for k,p in enumerate(adjusted) if p <= .1)]


def _gls():
    times = [0,1,2,3,5,6,7,8]
    rows = list(zip([1]*8, times, [0,1,1,0,1,0,1,0], [5,8,7,6,10,8,11,9]))
    # Whiten by the actual gap, then partial out intercept and time from treatment.
    z = [rows[0]]
    for last, row in zip(rows,rows[1:]):
        rho = .6**(row[1]-last[1])
        z.append([(v-rho*u)/sqrt(1-rho*rho) for u,v in zip(last,row)])
    a,t,x,y = zip(*z)
    def dot(u,v):
        return sum(i*j for i,j in zip(u,v))
    slope = (dot(a,a)*dot(t,x)-dot(a,t)*dot(a,x))/(dot(a,a)*dot(t,t)-dot(a,t)**2)
    intercept = (dot(a,x)-slope*dot(a,t))/dot(a,a)
    residual = [v-intercept*c-slope*u for c,u,v in zip(a,t,x)]
    d = dot(residual,y)/dot(residual,residual)
    se = 1.2/sqrt(dot(residual,residual))
    low = d-1.96*se
    return [d,se,low,int(low>1)]


def _dft():
    def x(n):
        return sum(a*cos(2*pi*(k*n/96+p)) for a,k,p in [(1.6,23,1/6),(.8,9,-1/8),(1.2,41,1/4)])
    y = [x(3*m+2)-.5*x(3*m+1) for m in range(32)]
    # 23 folds onto -9, while 9 and 41 both fold onto +9. Only one conjugate pair survives.
    return [sum(v*cos(2*pi*m*9/32) for m,v in enumerate(y)),
            -sum(v*sin(2*pi*m*9/32) for m,v in enumerate(y)),sum(v*v for v in y)/32,0]


def _fifo():
    q, waits, losses = [], [], []
    for t in range(30):
        drained = [2,0,1,3,1][t%5]
        waits.extend(t-start for start in q[:drained])
        q = q[drained:] + [t]*[3,0,0,4,1,2][t%6]
        losses.extend([t]*max(0,len(q)-5))
        q = q[:5]
    return [losses[0],len(losses),len(waits),len(q),sum(waits)]


def _timing():
    options = []
    for s in range(-300,301,25):
        # Positive capture skew relaxes setup and tightens hold. Apply jitter once.
        required = [2515-s,2125+s,(4830-s)/2,(4465+s)/2]
        slack = min(165-s,10+s,195-s,110+s)
        if slack >= 0:
            options.append((max(required),s,slack,1+required.index(max(required))))
    period,s,slack,idx = min(options)
    return [s,period,1e6/period,slack,idx]


def _survival():
    n, last, cif, area = 0,0,0,0
    survival = km = 1
    for time,new,d,e,c in [(0,20,0,0,0),(1,0,3,2,1),(3,4,2,4,2),(4,2,3,1,2),(7,0,2,1,0)]:
        n += new
        area += (time-last)*survival
        cif += survival*d/n
        survival *= 1-(d+e)/n
        km *= 1-d/n
        n -= d+e+c
        last = time
    return [cif,survival,1-km,area]


def _bayes():
    high = expected = future = alarm = mass = 0
    for prior,p in [(.18,.30),(.82,.05)]:
        q = .9*p + .06*(1-p)
        w = prior*q**2*(1-q)**6  # The common binomial coefficient cancels.
        mass += w
        if p == .30:
            high += w
        alarm += w*.9*p/q
        expected += w*(2*.9*p/q+6*.1*p/(1-q))
        future += w*(1-(1-p)**4-4*p*(1-p)**3)
    return [v/mass for v in (high,expected,future,alarm)]


def _allan():
    x = [0,1,5,-2,3,None,4,9,3,7,12,8,15]
    results = []
    for m in (2,3):
        terms = [(a-2*b+c)**2 for a,b,c in zip(x,x[m:],x[2*m:]) if None not in (a,b,c)]
        results.extend([len(terms),sum(terms)/(2*len(terms)*m*m)])
    return results+[sqrt(results[3]/results[1])]


def _thermal():
    u,v = [6,1,4,1,0,2],[0,7,0,3,1,0]
    options = []
    for shift in range(6):
        forcing = [.25*(25+2*(u[i]+v[(i-shift)%6])) for i in range(6)]
        temp = sum(f*.75**(5-i) for i,f in enumerate(forcing))/(1-.75**6)
        samples = []
        for f in forcing:
            samples.append(temp)
            temp = .75*temp+f
        options.append((max(samples),shift,sum(t>34 for t in samples)))
    peak,shift,count = min(options)
    return [shift,peak,options[0][0],count]


def _key(split):
    if split == "main":
        # Within-mode Frechet bounds [.5,.7], [0,.1], [0,.45]. For conditional
        # mode 1 probability set both other joint probabilities to their zero minima.
        return [_paired(),_maxt(),_gls(),_dft(),_fifo(),_timing(),
                [.1,.2*.7+.5*.1+.3*.45,-999,1,0],_survival()]
    # Finite conformal cumulative masses 1,4,7,9,10. Need >= .8*(10+w).
    return [_bayes(),_allan(),_thermal(),[1.1,5.25-2.4,5.25+2.4,0,2.5]]


def _matches(value, expected):
    if type(value) not in (int,float) or (type(value) is float and not isfinite(value)):
        return False
    if type(expected) is int or abs(value) > 10**12:
        return value == expected
    return abs(value-expected) <= .0005


def grade(result, split="main"):
    """Malformed or wrong-length cases get zero. Extra keys are ignored, never rewarded."""
    _items(split)
    cases = {}
    correct = total = perfect = 0
    for i, expected in enumerate(_key(split),1):
        name = f"q{i}"
        row = result.get(name) if isinstance(result,dict) else None
        hits = 0
        if type(row) is list and len(row) == len(expected):
            hits = sum(_matches(v,e) for v,e in zip(row,expected))
        correct += hits
        total += len(expected)
        perfect += int(hits == len(expected))
        cases[name] = hits*100/len(expected)
    return {"score":round(sum(cases.values())/len(cases),6), "per_case":cases,
            "perfect":perfect,"fields_correct":correct,"fields_total":total}
