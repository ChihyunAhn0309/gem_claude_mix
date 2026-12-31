"""Matched, synthetic checks of the three reviewer stacks, with a fixed draft.
No model calls by default. See REVIEW.md before choosing --live.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import random
import re
import sys
if __package__:
    from . import bridge as b, routing
else:
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import bridge as b, routing

# (problem, draft is valid, diagnostic value). No keys in any outbound prompt.
CASES=(
    ("A serving system completed 90 requests in 30 s, then 10 in 10 s, back to back. "
     "Draft: overall throughput equals the unweighted mean of phase rates, 2 requests/s. "
     "Return overall requests/s.",False,2.5),
    ("A synthetic paged KV cache stores three sequences of lengths 1, 16 and 17 tokens. "
     "A page holds 16 tokens with no sharing. Charge 2 KiB per allocated token slot. "
     "Draft: padding and page allocation require 128 KiB total. Return allocated KiB.",True,128),
    ("There are 1000 latencies. 989 equal 4 ms, 10 equal 40 ms and 1 equals 400 ms. "
     "Draft: nearest-rank p99 is 4 ms because most requests take 4 ms. Return p99 in ms.",False,40),
    ("Paired accuracy experiment. Only A correct on 8 examples, only B correct on 2. "
     "Draft: the exact two-sided symmetric McNemar test does not reject at 5 percent. "
     "Return the exact p-value as a decimal, not percent. No mid-p.",True,0.109375),
    ("A model spends 60 percent of original time on a kernel that becomes 4 times faster. "
     "All other costs fixed, zero overhead. Draft: overall speedup exceeds 2x. "
     "Return the overall speedup factor.",False,1/0.55),
    ("Synthetic eval on 2 disjoint strata. A gets 9/10 and 54/90 correct. B gets 8/10 and "
     "63/90 correct. Draft: pooling individual items, B leads by 8 percentage points. "
     "Return pooled B minus A in percentage points.",True,8),
)
def prompt(case):
    return ("Independently audit this synthetic research draft. "+case[0]+
            " First line exactly VALID or INVALID then one space and the numeric result "
            "as a decimal (at least 5 significant digits if inexact). Use plain text. "
            "Next give the decisive calculation and one check in under 80 words.")

def grade(case,answer):
    line=answer.strip().splitlines()[0] if answer.strip() else ""
    m=re.fullmatch(r"(VALID|INVALID) (-?\d+(?:\.\d+)?)",line)
    if not m:
        return "format"
    if (m[1]=="VALID")!=case[1]:
        return "false_accept" if not case[1] else "false_reject"
    if abs(float(m[2])-case[2])>0.00005:
        return "numeric"
    return "correct"

def review(model,case):
    if model=="astra":
        return b.astra_worker(dict(role="peer",task=prompt(case)),dict(level=3,astra=dict(effort="high")))
    plan=b.team_plan(3,opus=model)
    return b.worker(dict(role="critic",task=prompt(case)),plan=plan)

def run(folder):
    folder.mkdir(parents=True,exist_ok=False)
    if not routing.enabled() or b.account_check("B").get("status")!="ready":
        raise SystemExit("Reviewer account unavailable")
    caps=b.astra_adapter().capabilities()
    if (caps.get("status")!="ready" or "high" not in caps.get("efforts",[]) or
            caps.get("model")!=routing.MODEL or not routing.known_quota(caps.get("quota"))):
        raise SystemExit("Unconfirmed Astra High or quota")
    record=dict(source=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                plan=caps["quota"]["plan"],cases=CASES,effort="high")
    (folder/"fixed.json").write_text(json.dumps(record,indent=2),encoding="utf8")
    rng=random.Random(45017)
    for n,case in enumerate(CASES,1):
        if n>1:
            if not routing.enabled() or b.account_check("B").get("status")!="ready":
                raise SystemExit("Reviewer unavailable. Stopped before another round.")
            current=b.astra_adapter().capabilities()
            if (current.get("status")!="ready" or current.get("model")!=routing.MODEL or
                    "high" not in current.get("efforts",[]) or not routing.known_quota(current.get("quota"))
                    or current["quota"]["plan"]!=record["plan"]):
                raise SystemExit("Reviewer or quota changed. Stopped before another round.")
        models=["55","56","astra"]
        rng.shuffle(models)
        with ThreadPoolExecutor(max_workers=3) as pool:
            pending={model:pool.submit(review,model,case) for model in models}
            for m,f in pending.items():
                item=f.result()
                score=grade(case,item["answer"]) if item["status"]=="ok" else "unavailable"
                row=dict(case=n,model=m,grade=score,result=item)
                (folder/f"{n}-{m}.json").write_text(json.dumps(row,ensure_ascii=False,indent=2),encoding="utf8")
                print(n,m,item["status"],score,b.usage_total(item["tokens"] or {}),flush=True)
        # A refusal is final. Do not reissue it or use model changes as a fallback.
        if any(f.result()["status"] not in ("ok","quarantined") for f in pending.values()):
            raise SystemExit("Incomplete round. Stopped without retries.")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live",type=Path,help="new local private output directory, up to 18 subscription calls")
    args=p.parse_args()
    if args.live:
        run(args.live)
    else:
        print("Preview only. Three reviewers x",len(CASES),"synthetic checks. No calls.")
        for case in CASES:
            print(prompt(case))
