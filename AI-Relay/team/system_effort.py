"""AI-system diagnostics, independent synthetic tasks. No user data or answer keys sent."""
import concurrent.futures
import hashlib
import json
import math
from pathlib import Path
import sys
if __package__:
    from . import research_bench as rb
else:
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import research_bench as rb

POWERS={"56":("low","medium","high","xhigh","max"), "55":("low","medium","high","xhigh","max"),
        "N":("low","medium","high","xhigh"),"C":("low","medium","high")}

TASKS="""Synthetic inference-system audit. q1..q4 must be JSON arrays of numbers. Use exact integers or at least 5 decimal places for other numbers (absolute tolerance 0.0001). Flags are 0=no,1=yes.
q1. A 28-layer inference service caches keys and values in 8 KV heads per layer, width 128 each, 2 bytes per scalar, 16 token slots per page. Four requests have total lengths [97,128,143,159]. The first three share a 65-token prefix. Only complete identical prefix pages may be shared, no sharing with the fourth. All other pages private. Add 256 bytes metadata per distinct physical page. Pool capacity 64 MiB (2^20 bytes each). All requests will next grow by exactly k tokens each, with no further sharing or eviction. Return [initial distinct page count, initial bytes including metadata,maximum integer k that fits,internal unused token slots across physical pages at that k].
q2. An inference scheduler starts idle at t=0. Jobs A..H arrive at [0,1,3,3,8,12,13,20] ms with lengths [2,6,2,4,1,3,5,1]. Each time it becomes free, immediately take up to three waiting jobs in FCFS then alphabetic order, including same-time arrivals. No waiting to fill. If empty jump to next arrival. One nonpreemptive batch at a time, duration 1+max(length in batch)+batch size ms. All in batch complete together. Return [last completion time, sum of individual arrival-to-completion latencies,nearest-rank p90 latency,count with latency strictly over 10 ms,number of batches].
q3. Paired classifier evaluation, counts [both right,only new right,only old right,both wrong]. Easy=[60,8,2,10], hard=[9,1,7,3]. Deployment is 25% easy, 75% hard. Define d=new correct indicator minus old. Within-stratum estimate variance of mean d by unbiased sample variance divided by n. Strata independent, deployment weights fixed. Exact two-sided McNemar p on pooled discordant pairs is twice smaller inclusive binomial tail capped at 1. Return [raw pooled mean d, deployment mean d, deployment SE, pooled exact p,flag that deployment mean is positive].
q4. Two independent deployment sites. For each request at site i, two identical replicas have marginal timeout probability p_i conditional on site and pairwise Bernoulli correlation rho_i. Traffic share, p, rho are [0.7,0.10,0.2], [0.3,0.30,0.6]. Both replicas for a request always in the same site. Use simultaneous hedging; a request fails iff both timeout. Return [marginal single timeout probability, hedged failure probability,posterior probability of site 2 given failure,unconditional correlation of timeout flags,flag that hedged failure <=0.08]."""

def key():
    def pages(k):
        sizes=[n+k for n in [97,128,143,159]]
        allocated=sum((n+15)//16 for n in sizes)-2*(65//16)
        return allocated,16*allocated-sum(sizes)+2*64
    page_bytes=16*2*28*8*128*2+256
    k=0
    while pages(k+1)[0]*page_bytes<=64*2**20:
        k+=1
    q1=[pages(0)[0],pages(0)[0]*page_bytes,k,pages(k)[1]]
    jobs=list(zip([0,1,3,3,8,12,13,20],[2,6,2,4,1,3,5,1]))
    t=batches=0
    lat=[]
    while jobs:
        t=max(t,jobs[0][0])
        group=[j for j in jobs[:3] if j[0]<=t]
        t+=1+len(group)+max(j[1] for j in group)
        lat.extend(t-arr for arr,_ in group)
        jobs=jobs[len(group):]
        batches+=1
    q2=[t,sum(lat),sorted(lat)[math.ceil(.9*len(lat))-1],sum(x>10 for x in lat),batches]
    def variance(a,b,n):
        return ((a+b)-(a-b)**2/n)/(n-1)/n
    q3=[0,.25*6/80-.75*6/20,math.sqrt(.25**2*variance(8,2,80)+.75**2*variance(1,7,20)),1,0]
    p=.7*.1+.3*.3
    joint=.7*(.1**2+.2*.1*.9)+.3*(.3**2+.6*.3*.7)
    q4=[p,joint,.3*(.3**2+.6*.3*.7)/joint,(joint-p*p)/(p*(1-p)),int(joint<=.08)]
    return dict(q1=q1,q2=q2,q3=q3,q4=q4)

def grade(result):
    scores={}
    fields=total=0
    for label,expected in key().items():
        row=result.get(label)
        hits=0
        if type(row) is list and len(row)==len(expected):
            hits=sum(type(a) in (int,float) and abs(a-b)<=(0 if type(b) is int else 1e-4+1e-12) for a,b in zip(row,expected))
        scores[label]=100*hits/len(expected)
        fields+=hits
        total+=len(expected)
    return {"score":sum(scores.values())/len(scores),"perfect":sum(v==100 for v in scores.values()),
            "per_case":scores,"fields_correct":fields,"fields_total":total}

def run_model(model):
    for effort in POWERS[model]:
        p=rb.OUTPUT/("effort-"+model+"-"+effort+".json")
        question=rb.PROMPT+TASKS
        digest=hashlib.sha256(question.encode()).hexdigest()
        if p.exists():
            prior=json.loads(p.read_bytes())
            if prior["prompt_sha256"]!=digest or prior["status"]!="ok":
                return False
            continue
        lock=p.with_suffix(".lock")
        with lock.open("x") as f:f.write("single run")
        meta,text=rb.call(model,question,effort=effort)
        meta.update(model=model,stage="effort",prompt_sha256=digest)
        if meta["status"]=="ok":
            try:
                answers=rb.decode(text)
                meta.update(answers=answers,grade=grade(answers))
            except (ValueError,KeyError,TypeError,OverflowError,RecursionError):
                meta.update(status="invalid_response",response_length=len(text))
        with p.open("x") as f:json.dump(meta,f,indent=2)
        lock.unlink()
        print(model,effort,meta["status"],meta.get("grade",{}).get("score"),flush=True)
        if meta["status"] not in ("ok","invalid_response"):
            return False
    return True

if __name__=="__main__":
    if sys.argv[1:2]!=["--live"]:
        print("Offline. Use --live [56 55 N C] for up to 17 real calls.")
    else:
        names=sys.argv[2:] or list(POWERS)
        if len(set(names))!=len(names) or not all(n in POWERS for n in names) or rb.b.account_check("dual")["status"]!="ready":
            raise SystemExit("Check model names and both accounts.")
        rb.OUTPUT.mkdir(exist_ok=True,parents=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            outcome=list(pool.map(run_model,names))
        raise SystemExit(0 if all(outcome) else 1)
