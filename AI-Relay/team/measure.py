"""One synthetic team run or an opt-in three-run comparison. No private project files."""
import argparse
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import uuid

if __package__:
    from . import bridge, launch
    from .gemini_peer import STREAM_ERRORS
    from .compare_usage import compare
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import bridge
    import launch
    from gemini_peer import STREAM_ERRORS
    from compare_usage import compare

MODEL="gemini-4-neon-low"
# Same quantity within each row. A and B deliberately include a regression.
PROBLEM=(
    "Synthetic timing audit. Equal outputs per method within each row. "
    "A has 240 outputs, baseline 15ms, new 10ms. "
    "B has 150 outputs, baseline 8ms, new 10ms. "
    "For each row compute signed percent throughput increase and percent elapsed-time reduction "
    "relative to baseline. Round to 2 decimal places. "
    'Return ONLY a JSON object like {"A":[gain,reduction],"B":[gain,reduction]} using numbers.'
)
EXPECTED={"A":[50.0,33.33],"B":[-20.0,-25.0]}

def _unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate")
    return dict(pairs)

def grade(text):
    """Distinguish a valid wrong answer from an unusable or refused reply."""
    if not isinstance(text,str):
        return None
    try:
        stripped=re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$","",text.strip(),flags=re.I)
        obj=json.loads(stripped,object_pairs_hook=_unique)
        if (isinstance(obj,dict) and obj.keys()==EXPECTED.keys() and
                all(isinstance(r,list) and len(r)==2 and
                    all(type(v) in (int,float) and math.isfinite(v) for v in r) for r in obj.values())):
            return obj==EXPECTED
    except (ValueError,OverflowError,RecursionError):
        pass
    return None

def correct(text):
    return grade(text) is True

def gemini(batch=None):
    instruction=("/claude-team L1 A Explicit single-account team trial. Exactly once use claude-relay delegate action run accounts A level 1 "
                 f"with exact batch ID {batch}. Give ONLY A to one analyst, solve B yourself, "
                 "verify both and combine. No files, no other tools. " if batch else
                 "Work alone. No tools or files. ")
    try:
        settings=launch.session_settings()
        perms=settings["permissions"]
        perms["allow"]=[launch.TOOL] if batch else []
        perms["deny"]+=["command(*)","read_file(*)","write_file(*)","read_url(*)","execute_url(*)","download_url(*)"]
        if not batch:
            perms["deny"].append("mcp(*)")
        args=[bridge.AGY,"-p",instruction+PROBLEM,"--output-format","stream-json","--model",MODEL,
              "--effort","low","--no-server","--print-timeout","160s","--settings",json.dumps(settings)]
        with tempfile.TemporaryDirectory(prefix="relay-bench-") as folder:
            env=bridge.clean_env()
            if batch:
                env.update(AI_RELAY_LEVEL="1",AI_RELAY_BATCH=batch,AI_RELAY_ACCOUNTS="A")
            result=bridge.invoke(args,folder,env,180)
        data,seen=launch.read_turn(result.stdout,MODEL,allow_tools=bool(batch),delegate_batch=batch)
        usage=data.get("usage") if isinstance(data.get("usage"),dict) else {}
        counts={k:v for k,v in usage.items() if k in ("total_tokens","input_tokens","output_tokens",
                "thinking_tokens","cache_read_tokens") and type(v) is int and v>=0}
        success=(result.returncode==0 and data.get("status")=="SUCCESS" and not data.get("error")
                 and not launch.DENIED.search(result.stderr.decode("utf8","replace")))
        quality=grade(data.get("response")) if success else None
        return {"pass":quality is True,"completed":quality is not None,
                "gemini":{"model":seen,"requested_model":MODEL,"observed_model":seen,
                          "total":counts.pop("total_tokens",None),**counts}}
    except (OSError,TypeError,ValueError,AttributeError,KeyError,RecursionError,subprocess.SubprocessError) as exc:
        return {"pass":False,"completed":False,
                "error":str(exc) if str(exc) in STREAM_ERRORS else "agy_run_or_output_error"}

def run(compare_solos=False, *, paired=False):
    auth=bridge.status()
    if auth!="ready":
        return {"status":auth,"worker_calls":0,"verdict":"inconclusive"}
    if not bridge.AGY.is_file():
        return {"status":"agy_missing","worker_calls":0,"verdict":"inconclusive"}
    batch="trial-"+uuid.uuid4().hex[:14]
    log=bridge.ledger_file(batch)
    if log.exists():
        return {"status":"batch_collision","worker_calls":0,"verdict":"inconclusive"}
    result={"batch":batch,"design":"paired" if paired else ("pass_only" if compare_solos else "team_only"),
            "team":gemini(batch)}
    ledger={}
    if log.exists():
        try:
            row=json.loads(log.read_text(encoding="utf-8"),object_pairs_hook=_unique)
            if isinstance(row,dict):
                ledger=row
        except (ValueError,OSError,RecursionError):
            pass
    workers=ledger.get("workers",[])
    worker=workers[0] if isinstance(workers,list) and len(workers)==1 and isinstance(workers[0],dict) else {}
    tokens=worker.get("tokens")
    model=bridge.team_plan(1,"A")["roles"]["analyst"]["model"]
    # An answer from Gemini alone is never proof of delegation.
    delegated=(ledger.get("status")=="ok" and type(ledger.get("level")) is int and ledger["level"]==1
               and ledger.get("batch")==batch and ledger.get("accounts")=="A" and ledger.get("roles")==["analyst"]
               and type(ledger.get("worker_calls")) is int and ledger["worker_calls"]==1
               and worker.get("account")=="A" and worker.get("role")=="analyst" and worker.get("status")=="ok"
               and worker.get("tools_allowed") is False and worker.get("requested_effort")=="low"
               and isinstance(tokens,dict) and tokens.get("model")==worker.get("requested_model")==model
               and bridge.usage_total(tokens) is not None)
    result["worker_status"]="ok" if delegated else "unverified"
    result["team"]["delegated"]=delegated
    result["team"]["pass"]=result["team"]["pass"] and delegated
    result["team"]["claude"]=({k:tokens[k] for k in ("model","input","output","cache_read","cache_write")}
                              if delegated else None)
    # A normal, wrong team answer still gets controls in the predeclared paired design.
    # Never resend after a refusal, limit, missing delegation, or invalid stream.
    result["team"]["completed"]=delegated and result["team"].get("completed") is True
    if (paired and result["team"]["completed"]) or (compare_solos and result["team"]["pass"]):
        solo=bridge.delegate({"action":"run","accounts":"A","level":1,"batch":batch+"-solo",
            "jobs":[{"role":"analyst","task":PROBLEM}]})
        item=(solo.get("workers") or [{}])[0]
        quality=grade(item.get("answer")) if item.get("status")=="ok" else None
        result["claude_only"]={"pass":quality is True,"completed":quality is not None,"claude":item.get("tokens")}
        if quality is not None:
            result["gemini_only"]=gemini()
    result["comparison"]=compare(result)
    result["verdict"]=result["comparison"]["verdict"]
    result["status"]=("ok" if result["team"]["pass"] else
                      "team_incorrect" if result["team"]["completed"] else "team_not_verified")
    output=bridge.LEDGER/("measure-"+batch+".json")
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(result,indent=2),encoding="utf8")
    result["report"]=str(output)
    return result

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group()
    group.add_argument("--compare",action="store_true",help="legacy check, run solo baselines only if team passes")
    group.add_argument("--paired",action="store_true",help="run solo baselines even after a valid wrong team answer")
    parser.add_argument("--login",action="store_true",help="interactive Claude plan login if expired")
    flags=parser.parse_args()
    if flags.login and bridge.status()=="login_required":
        bridge.interactive_login("A")
    result=run(flags.compare,paired=flags.paired)
    print(json.dumps(result,indent=2))
    raise SystemExit(0 if result["status"]=="ok" else 1)
