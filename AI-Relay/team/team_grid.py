"""Directed combinations on a single fixed AI-serving subproblem.
Inputs are anonymous numeric suggestions from actual independent low-effort runs.
Equal suggestions rounded to 5 decimals are collapsed before the lead sees them.
Identical model+prompt pairs are intentionally evaluated only once.
"""
from itertools import combinations
from pathlib import Path
import json, hashlib, sys
import concurrent.futures
if __package__:
    from . import research_bench as rb, system_effort as se
else:
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import research_bench as rb, system_effort as se

INTRO=("Evaluate an inference service. No tools or files. Return only JSON {\"q4\":[numbers]} with at least five decimals for noninteger answers. A flag is 1 if true else 0. "
       "Independently calculate. Candidate answers (if any) are unverified and may be wrong. No explanations.\n")

def scenarios(root):
    drafts={}
    for k in rb.ORDER:
        r=json.loads((root/f"effort-{k}-low.json").read_bytes())
        if r["status"]!="ok" or r["requested"]!=r["observed"]:
            raise ValueError("invalid draft")
        drafts[k]=tuple(round(float(x),5) for x in r["answers"]["q4"])
    result=[]
    for lead in rb.ORDER:
        for n in range(4):
            for peers in combinations([k for k in rb.ORDER if k!=lead],n):
                ballots=sorted({drafts[k] for k in peers})
                question=INTRO+se.TASKS.splitlines()[-1]+"\nAnonymous candidate arrays: "+rb.dump(ballots)
                h=hashlib.sha256(question.encode()).hexdigest()
                result.append({"lead":lead,"members":[lead,*peers],"question":question,
                               "prompt_sha256":h,"trial":"grid-"+lead+"-"+h[:12]})
    return result

def run_one(group):
    name=group["lead"]
    path=rb.OUTPUT/(group["trial"]+".json")
    if path.exists():
        prior=json.loads(path.read_bytes())
        return prior["status"]=="ok" and prior["prompt_sha256"]==group["prompt_sha256"]
    lock=path.with_suffix(".lock")
    with lock.open("x") as f:f.write("one trial")
    meta,text=rb.call(name,group["question"])
    meta.update(stage="grid",model=name,prompt_sha256=group["prompt_sha256"])
    if meta["status"]=="ok":
        try:
            answers=rb.decode(text)
            meta.update(answers=answers,score=se.grade(answers)["per_case"]["q4"])
        except (ValueError,TypeError,KeyError,OverflowError):
            meta["status"]="invalid_response"
    with path.open("x") as f:json.dump(meta,f,indent=2)
    lock.unlink()
    print(group["trial"],meta["status"],meta.get("score"),flush=True)
    return meta["status"]=="ok"

def run_all(rows):
    for case in rows:
        if not run_one(case):
            return False
    return True

if __name__=="__main__":
    if sys.argv[1:]!=["--live"]:
        print("Offline. --live evaluates unique prompts in 32 member/lead configurations.")
    else:
        if rb.b.account_check("dual")["status"]!="ready":
            raise SystemExit("unconfirmed accounts")
        unique={row["trial"]:row for row in scenarios(rb.OUTPUT)}
        print("Distinct lead calls",len(unique),flush=True)
        groups=[[row for row in unique.values() if row["lead"]==m] for m in rb.ORDER]
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            ok=list(pool.map(run_all,groups))
        raise SystemExit(0 if all(ok) else 1)
