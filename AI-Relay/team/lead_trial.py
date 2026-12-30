"""Controlled reviewer stress test. Two known, injected errors per row across three anonymized drafts."""
from pathlib import Path
import concurrent.futures
import hashlib
import json
import sys

if __package__:
    from . import research_bench as rb, system_effort as se
else:
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import research_bench as rb
    import system_effort as se

def exam(name,root=None):
    # Other models' numeric proposals only. No keys, grades, developer text, or project material.
    drafts=[]
    for source in rb.ORDER:
        if source!=name:
            result=json.loads(((root or rb.OUTPUT)/("effort-"+source+"-medium.json")).read_bytes())
            if result["status"]!="ok" or result["observed"]!=result["requested"]:
                raise ValueError("missing confirmed candidate")
            drafts.append(result["answers"])
    # Simulate a repeated misleading reviewer. Avoid relying on a consistent answer order.
    for i,row in enumerate(drafts):
        if i!=0:
            row["q1"][2]+=1
        if i!=1:
            row["q2"][3]+=1
        if i!=2:
            row["q3"][2]=round(row["q3"][2]*.90,6)
        if i!=1:
            row["q4"][3]=round(row["q4"][3]-.05,6)
    return rb.PROMPT+se.TASKS+"\nYou are final lead. Three draft reports follow. They can contain correlated errors. Independently verify, resolve any disagreement and return your final JSON with the same keys. No commentary.\n"+rb.dump(drafts)

def run(name):
    question=exam(name)
    path=rb.OUTPUT/("review-"+name+".json")
    digest=hashlib.sha256(question.encode()).hexdigest()
    if path.exists():
        record=json.loads(path.read_bytes())
        return record.get("prompt_sha256")==digest and record["status"]=="ok"
    lock=path.with_suffix(".lock")
    with lock.open("x") as f:f.write("one review")
    meta,text=rb.call(name,question)
    meta.update(stage="review",model=name,prompt_sha256=digest)
    if meta["status"]=="ok":
        try:
            answers=rb.decode(text)
            meta.update(answers=answers,grade=se.grade(answers))
        except (ValueError,KeyError,TypeError,OverflowError,RecursionError):
            meta["status"]="invalid_response"
    with path.open("x") as f:json.dump(meta,f,indent=2)
    lock.unlink()
    print(name,meta["status"],meta.get("grade",{}).get("score"),flush=True)
    return meta["status"]=="ok"

if __name__=="__main__":
    if sys.argv[1:]!=["--live"]:
        print("Offline. --live runs four new model requests using synthetic numeric drafts.")
    else:
        if rb.b.account_check("dual")["status"]!="ready":raise SystemExit("check both profiles")
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(run,rb.ORDER))
        raise SystemExit(0 if all(results) else 1)
