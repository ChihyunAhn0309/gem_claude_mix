"""One synthetic team run or an opt-in three-run comparison. No private project files."""
import argparse
import json
import re
import subprocess
import tempfile
import uuid

if __package__:
    from . import bridge
    from .compare_usage import compare
else:
    import bridge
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

def correct(text):
    if not isinstance(text,str):
        return False
    try:
        stripped=re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$","",text.strip())
        return json.loads(stripped)==EXPECTED
    except ValueError:
        return False

def gemini(batch=None):
    settings={"useG1Credits":False,"permissions":{"allow":["mcp(claude-relay/delegate)"] if batch else [],
                             "deny":["command(*)","write_file(*)","read_url(*)","execute_url(*)"]
                                    + ([] if batch else ["mcp(*)"])}}
    instruction=("/claude-team L1 A Explicit single-account team trial. Exactly once use claude-relay delegate action run accounts A level 1 "
                 f"with exact batch ID {batch}. Give ONLY A to one analyst, solve B yourself, "
                 "verify both and combine. No files, no other tools. " if batch else
                 "Work alone. No tools or files. ")
    args=[bridge.AGY,"-p",instruction+PROBLEM,"--output-format","json","--model",MODEL,
          "--effort","low","--no-server","--print-timeout","160s","--settings",json.dumps(settings)]
    try:
        with tempfile.TemporaryDirectory(prefix="relay-bench-") as folder:
            env=bridge.clean_env()
            if batch:
                env.update(AI_RELAY_LEVEL="1",AI_RELAY_BATCH=batch,AI_RELAY_ACCOUNTS="A")
            result=bridge.invoke(args,folder,env,180)
        data=json.loads(result.stdout)
        usage=data.get("usage",{})
        return {"pass":result.returncode==0 and data.get("status")=="SUCCESS" and correct(data.get("response")),
                "gemini":{"model":MODEL,"total":usage.get("total_tokens"),
                          **{k:usage.get(k) for k in ("input_tokens","output_tokens","thinking_tokens","cache_read_tokens")}}}
    except (OSError,ValueError,AttributeError,subprocess.TimeoutExpired):
        return {"pass":False,"error":"agy_run_or_output_error"}

def run(compare_solos=False):
    auth=bridge.status()
    if auth!="ready":
        return {"status":auth,"worker_calls":0,"verdict":"inconclusive"}
    if not bridge.AGY.is_file():
        return {"status":"agy_missing","worker_calls":0,"verdict":"inconclusive"}
    batch="trial-"+uuid.uuid4().hex[:14]
    result={"batch":batch,"team":gemini(batch)}
    log=bridge.ledger_file(batch)
    ledger={}
    if log.exists():
        try:
            ledger=json.loads(log.read_text(encoding="utf-8"))
        except (ValueError,OSError):
            pass
    workers=ledger.get("workers",[])
    # An answer from Gemini alone is never proof of delegation.
    delegated=(ledger.get("status")=="ok" and ledger.get("level")==1 and ledger.get("batch")==batch
               and ledger.get("accounts")=="A" and len(workers)==1 and workers[0].get("account")=="A"
               and workers[0].get("role")=="analyst" and workers[0].get("status")=="ok")
    result["worker_status"]=ledger.get("status","no_correlated_batch")
    result["team"]["delegated"]=delegated
    result["team"]["pass"]=result["team"]["pass"] and delegated
    result["team"]["claude"]=workers[0].get("tokens") if delegated else None
    if compare_solos and result["team"]["pass"]:
        solo=bridge.delegate({"action":"run","accounts":"A","level":1,"batch":batch+"-solo",
            "jobs":[{"role":"analyst","task":PROBLEM}]})
        item=(solo.get("workers") or [{}])[0]
        result["claude_only"]={"pass":item.get("status")=="ok" and correct(item.get("answer")),
                               "claude":item.get("tokens")}
        result["gemini_only"]=gemini()
    result["comparison"]=compare(result)
    result["verdict"]=result["comparison"]["verdict"]
    result["status"]="ok" if result["team"]["pass"] else "team_not_verified"
    output=bridge.LEDGER/("measure-"+batch+".json")
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(result,indent=2),encoding="utf8")
    result["report"]=str(output)
    return result

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare",action="store_true",help="also run both solo baselines if team passes")
    parser.add_argument("--login",action="store_true",help="interactive Claude plan login if expired")
    flags=parser.parse_args()
    if flags.login and bridge.status()=="login_required":
        bridge.interactive_login("A")
    result=run(flags.compare)
    print(json.dumps(result,indent=2))
    raise SystemExit(0 if result["status"]=="ok" else 1)
