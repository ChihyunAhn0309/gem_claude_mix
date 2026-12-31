"""Local Antigravity MCP adapter for one bounded batch of Claude Code agents.
Python 3.11+, stdlib only. No credentials or research text in the run ledger.
"""
import concurrent.futures
import datetime as dt
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
if __package__:
    from . import routing, response_checks, relay_status
    from .code_truncation import looks_truncated as _looks_truncated
    from .levels import team_plan, worker_max_output, prose_target, DEFAULT_LEAD, DEFAULT_OPUS, DEFAULT_LEVEL, PROFILES
else:
    # MCP uses python -I. Import the adjacent trusted module, never the project CWD.
    sys.path.insert(0,str(ROOT))
    import routing, response_checks, relay_status
    from code_truncation import looks_truncated as _looks_truncated
    from levels import team_plan, worker_max_output, prose_target, DEFAULT_LEAD, DEFAULT_OPUS, DEFAULT_LEVEL, PROFILES
def _installed(candidates):
    return next((p for p in candidates if p.is_file()),candidates[0])

HOME = Path.home()
if os.name == "nt":
    CLAUDE = HOME / ".local" / "bin" / "claude.exe"
    AGY = _installed([HOME / ".gemini/bin/agy.exe",
                      Path(os.environ.get("LOCALAPPDATA", HOME / "AppData/Local")) / "agy/bin/agy.exe"])
else:
    CLAUDE = _installed([p / "claude" for p in (HOME/".local/bin",Path("/usr/local/bin"),Path("/usr/bin"))])
    AGY = _installed([p / "agy" for p in (HOME/".local/bin",HOME/".gemini/bin",Path("/usr/local/bin"),Path("/usr/bin"))])
LEDGER = Path(os.environ.get("LOCALAPPDATA", HOME / ".local/state")) / "AI-Relay" / "runs"
ACCOUNT_DIRS = {"A":Path.home()/".claude", "B":Path.home()/".claude-2"}
ACCOUNT_PLANS = {"A":{"team"}, "B":{"pro","max","ultra"}}
AGENTS = ROOT / "agents.json"
ROLES = tuple(json.loads(AGENTS.read_text(encoding="utf8")))
BATCH = r"[a-zA-Z0-9_-]{3,64}"
SKIP_REASONS = frozenset(("effort_unavailable","quota_unknown","plus_exhausted","codex_exhausted","codex_not_ready"))
SUSPECTED_TRUNCATION = ("truncated_suspected","reported_above_request_limit_and_truncated")
SECRET=response_checks.SECRET
UNTRUSTED=response_checks.UNTRUSTED
PRIVATE_DETAIL=response_checks.PRIVATE_DETAIL
private_answer=response_checks.private_answer
TOOL = {
    "name":"delegate",
    "description":"Only for explicit team requests. check = login metadata, preview = local plan, run = one batch. dual public/synthetic only. Primary analyst/builder/optimizer, B critic/tester standalone <=900 chars NO context. dual L3-5 needs both. A or B alone allows one job. No secrets or retries. Unverified proposals only.",
    "inputSchema":{"type":"object","additionalProperties":False,"required":["action"],"properties":{
        "action":{"type":"string","enum":["check","preview","run"]},
        "accounts":{"type":"string","enum":["dual","A","B"],"description":"Fixed for the request. A Team, B personal, dual public or synthetic only."},
        "level":{"type":"integer","enum":list(PROFILES),"default":DEFAULT_LEVEL,
                 "description":"1 quick, 2 standard, 3 deep, 4 precision (Claude xhigh), 5 highest priority (Claude max, default)"},
        "lead":{"type":"string","enum":["neon","carbon"]},
        "opus":{"type":"string","enum":["mixed","56","55"],"description":"Only on explicit model selection. Never change to evade a restriction."},
        "claude_effort":{"type":"string","enum":["low","medium","high","xhigh","max"]},
        "panel":{"type":"boolean","description":"Extra Gemini reviewer only in dual L4 or L5 when requested, requires peer_task for run."},
        "peer_task":{"type":"string","maxLength":900,"description":"One independent public/synthetic question for the second Gemini in panel mode, separate from jobs."},
        "primary":{"type":"string","enum":["opus","astra"],"description":"Enabled Astra routing only, dual mixed non-panel. Astra replaces A, B stays an independent critic. Set from trusted user or hook only."},
        "astra_task":{"type":"string","maxLength":900,"description":"Only with primary opus. Distinct standalone public/synthetic GPT replication, optional L3-5, only a distinct method or falsifier. No answers, paths or context."},
        "astra_optional":{"type":"boolean","description":"Only for unsolicited additional peer. Never for explicitly required work."},
        "turn_tag":{"type":"string","pattern":"^[a-f0-9]{24}$","description":"Local hook only. Omit."},
        "batch":{"type":"string","description":"Required for run. Unique 3-64 ASCII letters, digits, - or _."},
        "jobs":{"type":"array","minItems":1,"maxItems":2,"items":{
            "type":"object","additionalProperties":False,"required":["role","task"],
            "properties":{"role":{"type":"string","enum":list(ROLES)},
                          "task":{"type":"string","maxLength":1800},
                          "context":{"type":"string","maxLength":10000}}}}}}
}

def invoke(args, cwd, env, seconds, data=""):
    return subprocess.run([str(x) for x in args], input=data.encode("utf8"),
        capture_output=True, cwd=cwd, env=env, timeout=seconds, shell=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

def clean_env():
    # Do not inherit API keys, third-party routes, plugin variables or a parent CLI session.
    keep = {"SYSTEMROOT","WINDIR","USERPROFILE","APPDATA","LOCALAPPDATA","PATH",
            "PATHEXT","COMSPEC","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH",
            "PROGRAMFILES","PROGRAMFILES(X86)","PROGRAMDATA","PROCESSOR_ARCHITECTURE",
              "USERNAME","LANG","USERDOMAIN","SYSTEMDRIVE","USER","LOGNAME",
              "LC_ALL","LC_CTYPE","XDG_RUNTIME_DIR","DBUS_SESSION_BUS_ADDRESS"}
    env = {k:v for k,v in os.environ.items() if k.upper() in keep}
    env.update(CLAUDE_CODE_DISABLE_ULTRATHINK="1", CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
               CLAUDE_CODE_DISABLE_BACKGROUND_TASKS="1", CLAUDE_CODE_MAX_RETRIES="0",
               DISABLE_AUTOUPDATER="1")
    return env

def account_env(account):
    """Construct a fresh child environment. Never mutate parent/global authentication."""
    if account not in ACCOUNT_DIRS:
        raise ValueError("unknown account")
    env=clean_env()
    # Keep native ~/.claude.json discovery in the default login. Setting an explicit
    # override even to ~/.claude can change the CLI's account metadata location.
    if account=="B":
        env["CLAUDE_CONFIG_DIR"]=str(ACCOUNT_DIRS["B"])
    return env

def _identity(account):
    """Return transient identity for comparison. Never publish CLI account JSON."""
    if not CLAUDE.is_file():
        return "cli_missing",None,None
    try:
        expected=ACCOUNT_DIRS[account]
        if not expected.exists():
            return "login_required",None,None
        if (not expected.is_dir() or expected.is_symlink() or
            getattr(expected.lstat(),"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return "unsafe_profile",None,None
        with tempfile.TemporaryDirectory(prefix="relay-auth-") as folder:
            proc=invoke([CLAUDE,"--restricted","auth","status","--json"],folder,account_env(account),15)
        info=json.loads(proc.stdout)
        if info.get("loggedIn") is not True:
            return "login_required",None,None
        plan=str(info.get("subscriptionType","")).lower()
        if (proc.returncode or info.get("authMethod")!="claude.ai" or
            info.get("apiProvider")!="firstParty" or plan not in ACCOUNT_PLANS[account]):
            return "subscription_not_confirmed",None,None
        actual=info.get("configDirectory")
        if not isinstance(actual,str) or not Path(actual).is_absolute() or Path(actual)!=expected:
            return "profile_mismatch",None,None
        email=info.get("email")
        if not isinstance(email,str) or not email.strip():
            return "identity_unconfirmed",None,None
        return "ready",plan,email.strip().casefold()
    except (OSError, ValueError, TypeError, AttributeError, subprocess.TimeoutExpired):
        return "auth_check_failed",None,None

def account_check(accounts):
    if accounts not in ("dual","A","B"):
        raise ValueError("unknown account mode")
    selected=("A","B") if accounts=="dual" else (accounts,)
    checks={account:_identity(account) for account in selected}
    public={k:{"status":state,"plan":plan} for k,(state,plan,_) in checks.items()}
    state=next((s for s,_,_ in checks.values() if s!="ready"),"ready")
    if state=="ready" and len(selected)==2:
        if not all(row[2] for row in checks.values()):
            state="identity_unconfirmed"
        elif checks["A"][2]==checks["B"][2]:
            state="duplicate_account"
    return {"status":state,"profiles":public,"distinct":state=="ready" if len(selected)==2 else None}

def status(account="A"):
    return account_check(account)["status"]

def interactive_login(account="A"):
    """Explicit local login only. Never registered as an MCP action."""
    if account not in ACCOUNT_DIRS:
        raise ValueError("login requires A or B")
    current=status(account)
    if current=="login_required":
        try:
            with tempfile.TemporaryDirectory(prefix="relay-login-") as folder:
                subprocess.run([str(CLAUDE),"auth","login","--claudeai"],cwd=folder,
                               env=account_env(account),check=False,shell=False)
            current=status(account)
        except (OSError,KeyboardInterrupt):
            current="login_interrupted"
    print("Claude Code",account,current)
    return 0 if current=="ready" else 1

OPTIONS={"level","accounts","lead","opus","claude_effort","panel"}

def profile(args):
    level=args.get("level",DEFAULT_LEVEL)
    lock=os.environ.get("AI_RELAY_LEVEL")
    if lock is not None:
        if lock not in {str(n) for n in PROFILES}:
            raise ValueError("invalid session level")
        # MCP clients can serialize the same locked level as 5, 5.0 or "5".
        # Only accept representations of the exact launcher choice. Never accept bool.
        if "level" in args and not ((type(level) in (int,float) and level==int(lock))
                                    or (type(level) is str and level==lock)):
            raise ValueError("requested level conflicts with session")
        level=int(lock)
    scope=os.environ.get("AI_RELAY_ACCOUNTS")
    if scope is not None and args.get("accounts",scope)!=scope:
        raise ValueError("accounts conflict with session")
    if args.get("action")=="run" and "accounts" not in args and scope is None:
        raise ValueError("specify accounts before sending a job")
    config={}
    for name,default in (("lead",DEFAULT_LEAD),("opus",DEFAULT_OPUS),("claude_effort",None),("panel",False)):
        locked=os.environ.get("AI_RELAY_"+name.upper())
        if name=="panel" and locked is not None:
            if locked not in ("0","1"):
                raise ValueError("invalid panel setting")
            locked=locked=="1"
        value=args.get(name,default if locked is None else locked)
        if locked is not None and name=="panel" and value in ("true","false"):
            value=value=="true"
        if locked is not None and name=="opus" and type(value) is int:
            value=str(value)
        if locked is not None and (type(value)!=type(locked) or value!=locked):
            raise ValueError("routing conflicts with session")
        config[name]=value
    return team_plan(level,args.get("accounts",scope if scope is not None else "dual"),**config)

def _check_turn(args):
    if (os.environ.get("AI_RELAY_BATCH") or not isinstance(args["turn_tag"],str)
            or not re.fullmatch(r"[a-f0-9]{24}",args["turn_tag"])):
        raise ValueError("invalid local turn tag")
    if __package__:
        from . import session_hook
    else:
        import session_hook
    if not session_hook.authorized_turn(args):
        raise ValueError("missing or expired local delegation")

def validate(args):
    # A hook claim predates schema and profile checks. Only the exact, live
    # payload may close that claim, including when its jobs are malformed.
    authorized=isinstance(args,dict) and "turn_tag" in args
    if authorized:
        _check_turn(args)
    try:
        if (not isinstance(args,dict) or set(args)-{"action","batch","jobs","peer_task","primary","astra_task","astra_optional","turn_tag"}-OPTIONS or
                args.get("action")!="run" or "batch" not in args or "jobs" not in args):
            raise ValueError("expected action run, accounts, batch, jobs and optional level")
        plan=profile(args)
        if not isinstance(args["batch"],str) or not re.fullmatch(BATCH,args["batch"]):
            raise ValueError("invalid batch")
        if "astra_optional" in args and (type(args["astra_optional"]) is not bool or "astra_task" not in args):
            raise ValueError("optional applies only to an extra Astra review")
        if os.environ.get("AI_RELAY_BATCH",args["batch"]) != args["batch"]:
            raise ValueError("wrong batch for this session")
        jobs=args["jobs"]
        if not isinstance(jobs,list) or not plan["min_workers"]<=len(jobs)<=plan["max_workers"]:
            raise ValueError("worker count conflicts with level and account mode")
        roles=set()
        total=0
        for job in jobs:
            if not isinstance(job,dict) or not set(job)<={"role","task","context"}:
                raise ValueError("unexpected job fields")
            if job.get("role") not in ROLES or job["role"] in roles:
                raise ValueError("use distinct worker roles")
            roles.add(job["role"])
            task,ctx=job.get("task"),job.get("context","")
            if (not isinstance(task,str) or not task.strip() or not isinstance(ctx,str) or
                len(task)>1800 or len(ctx)>10000):
                raise ValueError("task or evidence missing/too long")
            # Field boundaries cannot turn a credential into surrounding prose.
            # Retain the joined scan for a key and value split across fields.
            excerpt=task+"\n"+ctx
            if SECRET.search(task) or ctx and (SECRET.search(ctx) or SECRET.search(excerpt)):
                raise ValueError("possible credential in excerpt")
            if plan["accounts"]=="dual":
                if PRIVATE_DETAIL.search(excerpt):
                    raise ValueError("remove identifying paths or addresses from dual work")
                if plan["roles"][job["role"]]["account"]=="B" and (ctx or len(task)>900):
                    raise ValueError("dual reviewer needs a short standalone task without evidence context")
            total+=len(task)+len(ctx)
        if len({plan["roles"][r]["account"] for r in roles})!=len(jobs):
            raise ValueError("choose one primary role and one independent review role")
        fixed=os.environ.get("AI_RELAY_PRIMARY")
        if os.environ.get("AI_RELAY_BATCH") and not fixed and ("primary" in args or "astra_task" in args):
            raise ValueError("Codex not enabled for this batch")
        if fixed is not None and fixed not in ("opus","astra","auto"):
            raise ValueError("unknown primary lock")
        if fixed in ("opus","astra") and args.get("primary",fixed)!=fixed:
            raise ValueError("primary conflicts with session")
        if "primary" in args or "astra_task" in args or fixed:
            default="opus" if fixed=="auto" else fixed
            primary=args.get("primary",default)
            locked_claude=(fixed in ("opus","auto") and primary=="opus" and "astra_task" not in args
                           and os.environ.get("AI_RELAY_BATCH")==args["batch"] and plan["accounts"]=="dual"
                           and plan["opus"]=="mixed" and not plan["panel"])
            hook_claude=("turn_tag" in args and primary=="opus" and "astra_task" not in args
                         and plan["accounts"]=="dual" and plan["opus"]=="mixed" and not plan["panel"])
            if primary not in ("opus","astra") or not (locked_claude or hook_claude or routing.eligible(plan)):
                raise ValueError("automatic research requires enabled dual mixed mode without a panel")
            if not any(plan["roles"][r]["account"]=="A" for r in roles):
                raise ValueError("automatic assignment needs one primary job")
            if "astra_task" in args:
                task=args["astra_task"]
                if (primary!="opus" or plan["level"]<3 or not isinstance(task,str) or not task.strip()
                        or len(task)>900 or SECRET.search(task) or PRIVATE_DETAIL.search(task)
                        or any(routing.duplicate_task(task,j["task"]) for j in jobs)):
                    raise ValueError("expected distinct public astra_task in Opus L3-5 only")
                total+=len(task)
            plan["primary"]=primary
            if primary=="astra":
                for spec in plan["roles"].values():
                    if spec["account"]=="B":
                        spec["model"]="claude-opus-5-5"
        if {"builder","optimizer"} <= roles:
            raise ValueError("choose one implementation role")
        if plan["panel"]:
            peer=args.get("peer_task")
            if (not isinstance(peer,str) or not peer.strip() or len(peer)>900 or
                any(peer.strip()==j["task"].strip() for j in jobs) or SECRET.search(peer) or PRIVATE_DETAIL.search(peer)):
                raise ValueError("panel needs one distinct public or synthetic peer_task of at most 900 characters")
            total+=len(peer)
        elif "peer_task" in args:
            raise ValueError("peer_task outside panel")
        if total>14000:
            raise ValueError("combined input exceeds 14000 characters")
        if len(jobs)==2 and (jobs[0]["task"].strip()==jobs[1]["task"].strip() or
            (len(jobs[0].get("context",""))>1500 and jobs[0].get("context")==jobs[1].get("context"))):
            raise ValueError("duplicate assignment or long duplicated evidence")
        return plan
    except ValueError:
        if authorized:
            _record_app_rejection(args)
        raise

def tokens(data):
    usage=data.get("modelUsage")
    if not isinstance(usage,dict) or not usage:
        return None
    if not all(isinstance(m,str) and re.fullmatch(r"claude-(?:sonnet|opus|haiku)-[0-9-]{1,18}",m) for m in usage):
        return None
    counts={"model":"+".join(sorted(usage))}
    for field,name in (("inputTokens","input"),("outputTokens","output"),
                       ("cacheReadInputTokens","cache_read"),("cacheCreationInputTokens","cache_write")):
        numbers=[v.get(field) if isinstance(v,dict) else None for v in usage.values()]
        counts[name]=sum(numbers) if all(type(n)==int and n>=0 for n in numbers) else None
    return counts

def worker_command(role,level,plan=None):
    selection=(plan or team_plan(level))["roles"][role]
    return [CLAUDE,"-p","--output-format","stream-json","--verbose","--agents",AGENTS,"--agent",role,
            "--model",selection["model"],"--effort",selection["effort"],"--max-turns","1","--tools","",
            "--permission-mode","dontAsk","--permission-prompts","none","--restricted",
            "--strict-mcp-config","--disallowedTools","mcp__*","--no-session-persistence","--disable-slash-commands",
            "--no-chrome","--settings",'{"switchModelsOnFlag":false}']

def parse_events(raw,expected_effort=None):
    # Do not persist intermediate tokens, evidence or CLI error bodies.
    init=None
    final=None
    tool_seen=False
    sessions=set()
    models=set()
    for line in raw.splitlines():
        if not line.strip():
            continue
        event=json.loads(line)
        kind=event.get("type")
        initial=kind=="system" and event.get("subtype")=="init"
        if initial or kind in ("assistant","result"):
            # Ignore unrelated CLI notices such as rate-limit telemetry after a turn.
            if final is not None:
                raise ValueError("event after result")
            for fields in (event, event.get("message",{}) if kind=="assistant" else {}):
                if expected_effort is not None:
                    for key in ("effort","effortLevel","reasoningEffort"):
                        reported=fields.get(key)
                        if reported is not None and reported!=expected_effort:
                            raise ValueError("effort_unconfirmed")
                session=fields.get("session_id")
                model=fields.get("model")
                if isinstance(session,str) and session:
                    sessions.add(session)
                if isinstance(model,str) and model and model!="<synthetic>":
                    models.add(model)
        if initial:
            if init is not None:
                raise ValueError("duplicate init")
            init=event
        if kind=="assistant":
            for part in event.get("message",{}).get("content",[]):
                if isinstance(part,dict) and part.get("type") in ("tool_use","server_tool_use"):
                    tool_seen=True
        if kind=="result":
            final=event
    if not final:
        raise ValueError("missing result")
    if len(sessions)>1:
        raise ValueError("session_mismatch")
    if len(models)>1:
        raise ValueError("model_unconfirmed")
    return init or {},final,tool_seen

def inspect_response(init, data, tool_seen, requested):
    if (init.get("tools")!=[] or init.get("mcp_servers")!=[] or init.get("permissionMode")!="dontAsk"
        or tool_seen or data.get("permission_denials")):
        return "tool_policy_mismatch"
    if (init.get("model")!=requested or not isinstance(data.get("modelUsage"),dict)
        or set(data["modelUsage"])!={requested} or not isinstance(data["modelUsage"][requested],dict)):
        return "model_unconfirmed"
    if data.get("stop_reason")!="end_turn":
        return "incomplete_or_refused"
    text=data["result"]
    if len(text)>24000:
        return "oversize_not_forwarded"
    if response_checks.classify(text):
        return "quarantined"
    return "ok"

def worker_prompt(job, plan):
    # Guidance applies only to visible prose. Leave the task and evidence byte-for-byte intact.
    target=prose_target(plan,job["role"])
    payload={"assignment":job["task"]}
    if job.get("context"):
        payload["evidence"]=job["context"]
    payload["reply"]=f"No recap. Aim ≤{target} prose words. Required detail, evidence, tests, code and format take priority."
    return json.dumps(payload,ensure_ascii=False,separators=(",",":"))

def output_limits(plan):
    # Display metadata must not change the hash used by saved conversations.
    return {spec["account"]:worker_max_output(plan,role) for role,spec in plan["roles"].items()}

def usage_total(counts):
    if isinstance(counts,dict):
        parts=[counts.get(k) for k in ("input","output","cache_read","cache_write")]
        if all(type(n) is int and n>=0 for n in parts) and sum(parts):
            return sum(parts)
    return None

def worker(job,level=DEFAULT_LEVEL,accounts="dual",plan=None):
    role=job["role"]
    plan=plan or team_plan(level,accounts)
    selection=plan["roles"][role]
    max_output=worker_max_output(plan,role)
    prompt=worker_prompt(job,plan)
    command=worker_command(role,level,plan)
    env=account_env(selection["account"])
    env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"]=str(max_output)
    result={"role":role,"account":selection["account"],"status":"failed","input_chars":len(prompt),
            "context_chars":len(job.get("context","")),"tokens":None,
            "requested_model":selection["model"],"requested_effort":selection["effort"],
            "verification":"not_verified","tools_allowed":False}
    started=time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix="relay-job-") as folder:
            proc=invoke(command,folder,env,plan["timeout"],prompt)
        init,data,tool_seen=parse_events(proc.stdout,selection["effort"])
        result["tokens"]=tokens(data)
        if data.get("stop_reason")=="max_tokens":
            result["output_notice"]="truncated"
        answer=data.get("result")
        if data.get("stop_reason")=="refusal":
            result.update(status="incomplete_or_refused",stop_reason="refusal")
        elif (proc.returncode==0 and data.get("subtype")=="success" and data.get("is_error") is False
            and isinstance(answer,str) and answer.strip()):
            result["status"]=inspect_response(init,data,tool_seen,selection["model"])
            if result["status"]=="quarantined":
                result["quarantine_reason"]=response_checks.classify(answer)
            if result["status"]=="ok":
                # A usage total above a per-request limit isn't proof of truncation.
                # Keep a clean end_turn answer. Missing accounting cannot certify a batch.
                counts=result["tokens"] or {}
                truncated=_looks_truncated(answer)
                over=type(counts.get("output")) is int and counts["output"]>max_output
                if truncated:
                    result["status"]="truncation_suspected"
                    result["output_notice"]=("reported_above_request_limit_and_truncated"
                                             if over else "truncated_suspected")
                elif over:
                    result["output_notice"]="reported_above_request_limit"
                if usage_total(counts) is None:
                    result["status"]="usage_unconfirmed"
                result["answer"]=answer
        else:
            reason=str(answer or data.get("subtype",""))
            if re.search(r"not logged|login|authenticate|expired|invalid api key",reason,re.I):
                result["status"]="login_required"
            elif re.search(r"usage limit|rate limit|quota|overloaded|429",reason,re.I):
                result["status"]="limit"
            else:
                result["status"]="claude_failed"
    except subprocess.TimeoutExpired:
        result["status"]="timeout_no_retry"
    except (OSError,AttributeError,TypeError,ValueError) as exc:
        result["status"]=str(exc) if str(exc) in ("model_unconfirmed","effort_unconfirmed","session_mismatch") else "cli_or_format_error"
    result["seconds"]=round(time.monotonic()-started,2)
    return result

def ledger_file(batch):
    if not isinstance(batch,str) or not re.fullmatch(BATCH,batch):
        raise ValueError("invalid batch")
    return LEDGER / ("batch-"+batch.lower()+".json")

def astra_adapter():
    if __package__:
        from . import codex_peer
    else:
        import codex_peer
    return codex_peer

def astra_worker(job,plan):
    """No access to other jobs or evidence. Never infer the model from the text."""
    effort=plan["astra"]["effort"]
    job={k:job[k] for k in ("role","task","context") if k in job}
    result={"account":"GPT","role":job["role"],"requested_effort":effort,
            "requested_model":routing.MODEL,"verification":"not_verified",
            "tools_allowed":False,"input_chars":len(job["task"])+len(job.get("context","")),
            "context_chars":len(job.get("context","")),"tokens":None,"status":"codex_failed"}
    try:
        data=astra_adapter().run(job,effort,PROFILES[plan["level"]][4])
        state=data.get("status")
        if state not in ("ok","quarantined","usage_unconfirmed"):
            if isinstance(state,str) and re.fullmatch(r"[a-z_]{2,48}",state):
                result["status"]=state
            return result
        counts=data.get("tokens")
        text=data.get("answer")
        if (data.get("requested_model")!=routing.MODEL or data.get("requested_effort")!=effort
                or counts is not None and (not isinstance(counts,dict) or counts.get("model")!=routing.MODEL)):
            result["status"]="model_unconfirmed"
            return result
        # A verified turn can finish before or without accounting metadata.
        # Missing counts never promote the response, erase a quarantine or
        # excuse the second check of the actual text at this boundary.
        if usage_total(counts):
            result["tokens"]={k:counts[k] for k in ("model","input","output","cache_read","cache_write")}
        if state=="quarantined":
            reason=data.get("quarantine_reason")
            category=(reason if isinstance(reason,str) and reason in response_checks.QUARANTINE_REASONS
                      else "adapter_filter")
        else:
            category=response_checks.classify(text)
        if category:
            result.update(status="quarantined",quarantine_reason=category)
        else:
            result["answer"]=text
            if _looks_truncated(text):
                result.update(status="truncation_suspected",output_notice="truncated_suspected")
            elif state=="usage_unconfirmed" or result["tokens"] is None:
                result["status"]="usage_unconfirmed"
            else:
                result["status"]="ok"
    except (OSError,ValueError,TypeError,AttributeError,KeyError,subprocess.SubprocessError):
        pass
    return result

def plan_assignment(args,plan):
    primary=plan.get("primary")
    jobs=list(args["jobs"])
    if primary=="astra" or "astra_task" in args:
        if primary=="opus":
            jobs.append({"role":"peer","task":args["astra_task"]})
        for j in jobs:
            if is_gpt(j,plan) and UNTRUSTED.search(j["task"]+"\n"+j.get("context","")):
                raise ValueError("untrusted instructions in public assignment")
        def unavailable(reason):
            if primary=="opus" and args.get("astra_optional") and reason in SKIP_REASONS:
                plan.pop("astra",None)
                plan["skipped_astra"]=reason
                return jobs[:-1],None
            return jobs,reason

        caps=astra_adapter().capabilities()
        if caps.get("status")!="ready" or caps.get("model")!=routing.MODEL:
            if caps.get("status") in ("login_required","cli_missing","timeout_no_retry","model_unavailable",
                                      "limit","cli_or_format_error"):
                return unavailable("codex_not_ready")
            return jobs,"codex_not_ready"
        quota=caps.get("quota")
        if isinstance(quota,dict) and quota.get("blocked") is True:
            return unavailable("plus_exhausted" if quota.get("plan")=="plus" else "codex_exhausted")
        target=routing.target(plan["level"],primary)
        chosen=routing.choose(plan["level"],primary,caps.get("efforts"))
        plan["astra"]={"mode":"primary" if primary=="astra" else "peer",
                      "target":target,"effort":chosen,"limited":chosen!=target}
        if chosen!=target:
            return unavailable("effort_unavailable")
        if args.get("astra_optional") and not routing.known_quota(quota):
            return unavailable("quota_unknown")
    return jobs,None

def is_gpt(job,plan):
    role=job["role"]
    return role=="peer" or (plan.get("primary")=="astra" and plan["roles"][role]["account"]=="A")

def delegate(args):
    if isinstance(args,dict) and set(args)-OPTIONS=={"action"} and args.get("action") in ("check","preview"):
        plan=profile(args)
        report=account_check(plan["accounts"]) if args["action"]=="check" else {"status":"preview"}
        return {**report,"adapter":"claude-relay","plan":plan,"output_limits":output_limits(plan),"worker_calls":0}
    plan=validate(args)
    batch=args["batch"]
    jobs=args["jobs"]
    file=ledger_file(batch)
    if file.exists():
        return {"status":"duplicate_batch_no_retry","batch":batch,"worker_calls":0}
    try:
        jobs,problem=plan_assignment(args,plan)
    except ValueError:
        if "turn_tag" in args:
            _record_app_rejection(args)
        raise
    if not problem:
        auth=({"status":"ready"} if all(is_gpt(j,plan) for j in jobs) else
              account_check("B" if plan.get("primary")=="astra" else plan["accounts"]))
        if auth["status"]!="ready":
            if "turn_tag" not in args:
                return {**auth,"batch":batch,"accounts":plan["accounts"],"level":plan["level"],"worker_calls":0}
            # Close the app claim on an authoritative zero-dispatch outcome.
            # Never persist account details or arbitrary provider diagnostics.
            problem="account_unavailable"
    if plan["panel"]:
        if __package__:
            from .gemini_peer import run_peer
        else:
            from gemini_peer import run_peer
    LEDGER.mkdir(parents=True,exist_ok=True)
    source=("app" if "turn_tag" in args else
            "test" if re.fullmatch(r"(?:trial-[a-f0-9]{14}(?:-solo)?|dualtest-[a-f0-9]{32})",batch)
            else "launcher" if os.environ.get("AI_RELAY_BATCH") else "app")
    meta={"batch":batch,"source":source,"started":dt.datetime.now(dt.timezone.utc).isoformat(),
          "level":plan["level"],"accounts":plan["accounts"],"verification":"not_verified",
          "lead":plan["lead"],"opus":plan["opus"],"panel":plan["panel"],
          "status":"started","roles":[j["role"] for j in jobs]}
    if "turn_tag" in args:
        if __package__:
            from . import session_hook
        else:
            import session_hook
        meta["turn_tag"]=args["turn_tag"]
        meta["observed_lead"]=session_hook.observed_lead(args["turn_tag"])
    for k in ("primary","astra","skipped_astra"):
        if k in plan:
            meta[k]=plan[k]
    if problem:
        meta.update(status=problem,worker_calls=0,workers=[])
    if "turn_tag" in args:
        # Account and model probes can outlive the user turn or a /roff command.
        _check_turn(args)
    try:
        with file.open("x",encoding="utf8") as out:
            json.dump(meta,out)
    except FileExistsError:
        return {"status":"duplicate_batch_no_retry","batch":batch,"worker_calls":0}
    if problem:
        return {k:v for k,v in meta.items() if k!="turn_tag"}
    def dispatch(job):
        if is_gpt(job,plan):
            return astra_worker(job,plan)
        return worker(job,plan["level"],plan["accounts"],plan)
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)+int(plan["panel"])) as executor:
        extra=executor.submit(run_peer,args["peer_task"],plan["peer"]) if plan["panel"] else None
        results=list(executor.map(dispatch,jobs))
        if extra:
            try:
                peer=extra.result()
            except Exception:
                peer={"status":"peer_failed","verification":"not_verified"}
            meta["peer"]={k:v for k,v in peer.items() if k!="answer"}
    ok=sum(r["status"]=="ok" for r in results)
    ok+=int(extra is not None and peer.get("status")=="ok")
    state="ok" if ok==len(jobs)+int(plan["panel"]) else ("partial" if ok else "failed")
    # Store length, never the answer. Keep these counters local to avoid charging
    # the lead for extra telemetry on both ordinary chat and launcher requests.
    rows=[]
    for r in results:
        row={k:v for k,v in r.items() if k!="answer"}
        if r["account"]!="GPT":
            row["max_output"]=worker_max_output(plan,r["role"])
        row["answer_chars"]=len(r.get("answer",""))
        rows.append(row)
    meta.update(status=state,worker_calls=len(jobs),workers=rows)
    tmp=file.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding="utf8")
    tmp.replace(file)
    response=dict(meta,workers=results)
    response.pop("turn_tag",None)
    if extra:
        response["peer"]=peer
    return response

def _mcp_result(data):
    """Only omit redundant success counters already stored in the local ledger."""
    batch=os.environ.get("AI_RELAY_BATCH")
    app=not batch and data.get("source")=="app"
    compact=(app and os.environ.get("AI_RELAY_COMPACT","1")=="1" or
             batch and data.get("batch")==batch and os.environ.get("AI_RELAY_COMPACT")=="1")
    if app and data.get("observed_lead") and "workers" in data:
        # Emit a local receipt, never feed the answer back into a summarizer.
        data=dict(data,relay_team=relay_status.participants(data))
        # Remove planned defaults from the wire copy on every app path,
        # including partial and verbose responses. Keep the ledger intact.
        data.pop("lead",None)
        data.pop("opus",None)
    if data.get("status")!="ok" or not compact:
        return data

    def compact_worker(worker):
        row={k:v for k,v in worker.items() if k not in ("input_chars","context_chars","seconds")}
        counters=row.get("tokens")
        if isinstance(counters,dict):
            known=("input","output","cache_read","cache_write","total")
            row["tokens"]={k:v for k,v in counters.items() if k not in known or type(v) not in (int,float)}
        if app and "relay_team" in data:
            if isinstance(counters,dict) and counters.get("model")==row.get("requested_model"):
                row.pop("requested_model",None)
            if row.get("verification")==data.get("verification"):
                row.pop("verification",None)
        return row

    result={k:v for k,v in data.items() if k not in ("started","roles")}
    if isinstance(data.get("workers"),list):
        result["workers"]=[compact_worker(worker) for worker in data["workers"]]
    if isinstance(data.get("peer"),dict):
        result["peer"]=compact_worker(data["peer"])
    return result

def _record_app_rejection(args):
    """Close an already-authorized app turn claim when validation fails before dispatch."""
    if (not isinstance(args,dict) or os.environ.get("AI_RELAY_BATCH") or args.get("action")!="run"
            or "turn_tag" not in args):
        return
    batch=args.get("batch")
    if not isinstance(batch,str) or not re.fullmatch(BATCH,batch):
        return
    level=args.get("level",DEFAULT_LEVEL)
    if type(level) is not int or level not in PROFILES:
        return
    # A rejected profile can contain arbitrary strings or objects. Only the
    # identity fields required to retire the claim and fixed codes belong here.
    meta={"batch":batch,"source":"app","started":dt.datetime.now(dt.timezone.utc).isoformat(),
          "level":level,"verification":"not_verified","status":"invalid_input","roles":[],
          "turn_tag":args["turn_tag"],"worker_calls":0,"workers":[]}
    if args.get("primary") in ("opus","astra"):
        meta["primary"]=args["primary"]
    try:
        LEDGER.mkdir(parents=True,exist_ok=True)
        with ledger_file(batch).open("x",encoding="utf8") as out:
            json.dump(meta,out)
    except OSError:
        pass

def handle(request):
    # Newline-delimited JSON-RPC stdio. No server-initiated operations.
    if not isinstance(request,dict) or "id" not in request:
        return None
    method=request.get("method")
    response={"jsonrpc":"2.0","id":request["id"]}
    params=request.get("params") or {}
    if not isinstance(params,dict):
        return dict(response,error={"code":-32602,"message":"invalid params"})
    if method=="initialize":
        version=params.get("protocolVersion","2025-06-18")
        if version not in {"2024-11-05","2025-03-26","2025-06-18","2025-11-25"}:
            version="2025-06-18"
        value={"protocolVersion":version,"capabilities":{"tools":{}},
               "serverInfo":{"name":"claude-relay","version":"6.0.0"}}
    elif method=="ping":
        value={}
    elif method=="tools/list":
        value={"tools":[TOOL]}
    elif method=="tools/call" and params.get("name")=="delegate":
        try:
            args=params.get("arguments",{})
            if (isinstance(args,dict) and args.get("action")=="run"
                    and not os.environ.get("AI_RELAY_BATCH") and "turn_tag" not in args):
                raise ValueError("app runs require a current local hook authorization")
            data=delegate(args)
        except ValueError as exc:
            data={"status":"invalid_input","reason":str(exc),"worker_calls":0}
        except Exception:
            data={"status":"local_error_no_retry"}
        text=json.dumps(_mcp_result(data),ensure_ascii=False,separators=(",",":"))
        value={"content":[{"type":"text","text":text}],
               "isError":data.get("status") not in {"ready","ok","partial","preview"}}
    else:
        return dict(response,error={"code":-32601,"message":"method or tool not found"})
    return dict(response,result=value)

def serve():
    for raw in sys.stdin.buffer:
        try:
            response=handle(json.loads(raw))
        except (ValueError,RecursionError):
            response={"jsonrpc":"2.0","id":None,"error":{"code":-32700,"message":"parse error"}}
        if response is not None:
            sys.stdout.buffer.write((json.dumps(response,ensure_ascii=False)+"\n").encode("utf8"))
            sys.stdout.buffer.flush()

if __name__=="__main__":
    if sys.argv[1:]==["login"] or (len(sys.argv)==3 and sys.argv[1]=="login" and sys.argv[2] in ACCOUNT_DIRS):
        raise SystemExit(interactive_login(sys.argv[2] if len(sys.argv)==3 else "A"))
    elif sys.argv[1:]==["check"] or (len(sys.argv)==3 and sys.argv[1]=="check" and sys.argv[2] in ACCOUNT_DIRS):
        print(json.dumps(delegate({"action":"check","accounts":sys.argv[2] if len(sys.argv)==3 else "dual"})))
    elif sys.argv[1:]==["preview"]:
        print(json.dumps([dict(p,output_limits=output_limits(p))
                          for p in (team_plan(i) for i in PROFILES)],indent=2))
    elif not sys.argv[1:]:
        serve()
    else:
        raise SystemExit("bridge.py [check [A|B]|preview|login [A|B]]")
