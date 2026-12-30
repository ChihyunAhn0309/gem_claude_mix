"""Synthetic, opt-in research trials. CLI logins only, no real project or external tools.
Commands: python research_bench.py --live solve main   /   --live judge main
"""
import concurrent.futures
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import time

if __package__:
    from . import bridge as b, launch, research_cases as cases
else:
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import bridge as b, launch, research_cases as cases

OUTPUT=b.LEDGER.parent/"quality-20261231"
SPECS={
    "56":("claude-opus-5-6","max","A"),
    "55":("claude-opus-5-5","max","B"),
    "N":("gemini-4-neon-xhigh","xhigh",None),
    "C":("gemini-4-carbon-high","high",None)
}
ORDER=list(SPECS)
PROMPT="Solve this synthetic research exam independently. No tools, file access or web calls. Compute carefully and check each assumption. Return only the requested JSON, no prose or markdown.\n"

def dump(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(",",":"),allow_nan=False)

def call(name,question,alternate=False,effort=None):
    model,power,account=SPECS[name]
    if effort is not None:
        if effort not in ("low","medium","high","xhigh","max") or (name=="C" and effort in ("xhigh","max")) or (name=="N" and effort=="max"):
            raise ValueError("unsupported effort")
        power=effort
        if not account:
            model=model.rsplit("-",1)[0]+"-"+power
    if alternate and account:
        account="B" if account=="A" else "A"
    start=time.monotonic()
    meta={"requested":model,"effort":power,"account":account,"observed":None,"status":"failed"}
    text=""
    try:
        with tempfile.TemporaryDirectory(prefix="relay-exam-") as folder:
            if account:
                env=b.account_env(account)
                env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"]="32000"
                args=b.worker_command("analyst",4)
                del args[args.index("--agents"):args.index("--agent")+2]
                args[args.index("--model")+1]=model
                args[args.index("--effort")+1]=power
                p=b.invoke(args,folder,env,720,question)
                init,end,tool=b.parse_events(p.stdout)
                counters=b.tokens(end)
                meta["tokens"]=counters
                if init.get("model")==model and counters and counters.get("model")==model:
                    meta["observed"]=model
                if p.returncode or end.get("is_error") is not False or end.get("subtype")!="success":
                    meta["status"]="limit" if re.search("limit|overloaded|quota|429",str(end.get("result","")),re.I) else "claude_error"
                else:
                    meta["status"]=b.inspect_response(init,end,tool,model)
                    if meta["status"]=="ok":
                        text=end["result"]
            else:
                settings=launch.session_settings()
                settings["permissions"]["allow"]=[]
                settings["permissions"]["deny"]+=["mcp(*)","read_file(*)","command(*)","write_file(*)","read_url(*)","execute_url(*)","download_url(*)"]
                args=[b.AGY,"--model",model,"--effort",power,"-p",question,"--no-server","--disable-slash-commands",
                      "--output-format","stream-json","--print-timeout","11m","--settings",dump(settings)]
                p=b.invoke(args,folder,b.clean_env(),690)
                end,seen=launch.read_turn(p.stdout,model)
                meta["observed"]=seen
                meta["tokens"]={k:v for k,v in end.get("usage",{}).items() if k.endswith("_tokens") and type(v) is int}
                if p.returncode or end.get("status")!="SUCCESS" or end.get("error"):
                    meta["status"]="gemini_error"
                else:
                    meta["status"]="ok"
                    text=end["response"]
    except (TypeError,KeyError,ValueError,OSError,AttributeError,subprocess.SubprocessError) as e:
        meta["status"]=str(e) if str(e) in ("gemini_model_changed","bad_gemini_stream","unexpected_tool") else type(e).__name__
    meta["seconds"]=round(time.monotonic()-start,1)
    return meta,text

def unique(pairs):
    if len(dict(pairs))!=len(pairs):
        raise ValueError("duplicate fields")
    return dict(pairs)

def decode(text):
    obj=json.loads(re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$","",text.strip(),flags=re.I),object_pairs_hook=unique)
    if not (isinstance(obj,dict) and obj and all(re.fullmatch("[a-zA-Z][a-zA-Z0-9_]{0,15}",key)
             and isinstance(nums,list) and all(type(n) in (int,float) and math.isfinite(n) for n in nums) for key,nums in obj.items())):
        raise ValueError("numbers expected")
    return obj

def file(stage,split,name):
    if stage not in ("solve","judge","swap") or split not in ("main","holdout") or name not in ORDER:
        raise ValueError("invalid job")
    return OUTPUT/(split+"-"+stage+"-"+name+".json")

def load_results(split,stage="solve",names=ORDER):
    return {k:json.loads(file(stage,split,k).read_text(encoding="utf8")) for k in names}

def question_for(stage,split,name):
    exam=cases.prompt(split)
    if stage in ("solve","swap"):
        return PROMPT+exam
    # Present exactly three other blind answers. No answer key, no scores, no labels.
    others=load_results(split,names=[k for k in ORDER if k!=name])
    if not all(r["status"]=="ok" for r in others.values()):
        raise ValueError("missing anonymous candidates")
    ballots=[r["answers"] for r in others.values()]
    random.Random(311226).shuffle(ballots)
    return (PROMPT+exam+"\nYou are the final research lead. Three independent candidate answer sets follow. They can share mistakes. "
        "Recompute independently, paying special attention to any disagreement, and submit your own final answer in the original format.\n"+dump(ballots))

def runone(stage,split,name):
    path=file(stage,split,name)
    prompt=question_for(stage,split,name)
    digest=hashlib.sha256(prompt.encode()).hexdigest()
    if path.exists():
        prior=json.loads(path.read_bytes())
        if prior["prompt_sha256"]!=digest:
            raise ValueError("trial already exists with different input")
        return prior
    lock=path.with_suffix(".lock")
    with lock.open("x") as f:f.write("one opt-in trial")
    meta,text=call(name,prompt,stage=="swap")
    meta.update(model=name,stage=stage,split=split,prompt_sha256=digest)
    if meta["status"]=="ok":
        try:
            answers=decode(text)
            meta.update(answers=answers,grade=cases.grade(answers,split))
        except (ValueError,KeyError,TypeError,OverflowError,RecursionError):
            meta.update(status="invalid_response",response_length=len(text))
    with path.open("x",encoding="utf8") as f:json.dump(meta,f,indent=2,allow_nan=False)
    lock.unlink()
    print(name,split,stage,meta["status"],meta.get("observed"),meta["seconds"],meta.get("grade",{}).get("score"),flush=True)
    return meta

def run(stage,split,names=None):
    names=names or (["56","55"] if stage=="swap" else ORDER)
    if stage not in ("solve","judge","swap") or split not in ("main","holdout") or any(n not in ORDER for n in names):
        raise ValueError("bad arguments")
    if not names or len(set(names))!=len(names):
        raise ValueError("duplicate job")
    if b.account_check("dual")["status"]!="ready":
        raise ValueError("profiles not confirmed")
    OUTPUT.mkdir(exist_ok=True,parents=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(lambda n:runone(stage,split,n),names))
    return all(r["status"]=="ok" for r in results)

if __name__=="__main__":
    if len(sys.argv)<4 or sys.argv[1]!="--live":
        print("Offline. --live solve|judge|swap main|holdout [56 55 N C] uses subscription allowance.")
    else:
        raise SystemExit(0 if run(sys.argv[2],sys.argv[3],sys.argv[4:]) else 1)
