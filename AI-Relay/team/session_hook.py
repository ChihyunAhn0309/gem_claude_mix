"""Antigravity native hooks. No network access, transcript reads or prompt logging."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

if __package__:
    from . import routing, relay_status
    from .levels import DEFAULT_LEVEL, PROFILES, team_plan, PREVIOUS
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import routing, relay_status
    from levels import DEFAULT_LEVEL, PROFILES, team_plan, PREVIOUS


PREFIX = re.compile(r"^/r([1-5]|off)(?=\s|$)", re.ASCII)
EXPLICIT_TEAM = re.compile(r"^/claude-team(?=\s|$)(?:\s+L([1-5])(?=\s|$))?(?:\s+([AB]|dual)(?=\s|$))?")
BAD_STATE = "AI Relay cannot confirm this chat's level. Send /r1 through /r5 again or /roff."
STALE = "AI Relay blocked a late event for an earlier user turn. Do not retry."
OFF = ("AI Relay is OFF in this conversation. Cancel older /r defaults. No delegation on "
       "this command or subsequent messages unless the user explicitly requests it again.")
LABELS = relay_status.LABELS


def _key(payload):
    raw = payload.get("conversationId")
    if not isinstance(raw,str) or not re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",raw,re.I | re.ASCII):
        return None
    root = payload.get("rootConversationId")
    if root and root != raw:
        return None
    cid = bytes.fromhex(raw.replace("-",""))
    if not any(cid):
        return None
    return hashlib.sha256(cid).hexdigest()


def _local_dir():
    root = Path(os.environ.get("LOCALAPPDATA",Path.home()/".local/state"))
    if not root.is_absolute() or ".." in root.parts:
        raise ValueError
    return root/"AI-Relay"/"chat-levels"


def _checked(path, directory):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if getattr(info,"st_file_attributes",0) & 0x400:
        raise ValueError
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError
    return True


def _path(folder, key, create):
    for directory in (folder.parent,folder):
        if not _checked(directory,True):
            if not create:
                return None
            directory.mkdir(mode=0o700,exist_ok=True)
            if not _checked(directory,True):
                raise ValueError
    path = folder/(key+".level")
    _checked(path,False)
    return path


def _read(path):
    if path is None or not _checked(path,False):
        return None
    with path.open("rb") as f:
        data = f.read(2)
    if not re.fullmatch(rb"[0-5]", data):
        raise ValueError
    return int(data)


def _save(path, level):
    import tempfile
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as out:
            temp = Path(out.name)
            out.write(str(level).encode("ascii"))
        _checked(path,False)
        os.replace(temp,path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _indicator(payload, folder, level):
    """Best-effort, one-way display. Never use workspace history for chat routing."""
    paths = payload.get("workspacePaths") or [payload.get("cwd")]
    if not isinstance(paths,list):
        return
    for name in paths[:32]:
        if not isinstance(name,str) or not os.path.isabs(name) or "\0" in name:
            continue
        try:
            canonical = os.path.normcase(os.path.normpath(os.path.abspath(name)))
            key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            path = _path(folder.parent/"indicators",key,True)
            # One atomic display record per workspace. Chat routing still uses
            # its own separate digit. Never pair a new level with a stale model.
            record=relay_status.indicator(level,payload.get("modelName")) if level else "0"
            _save(path,record)
        except (OSError,ValueError):
            pass

def _owner_path(conversation_id,create,folder=None):
    key=_key({"conversationId":conversation_id})
    if not key:
        return None
    return _path((folder or _local_dir()).parent/"chat-primaries",key,create)

def _turn_path(conversation_id,folder,create=False):
    key=_key({"conversationId":conversation_id})
    if key:
        return _path((folder or _local_dir()).parent/"chat-turns",key,create)


_TURN = rb"([a-f0-9]{24}) ([a-f0-9]{64}|-) ([a-f0-9]{64})"
_RETIRED_LIMIT = 64
_CLAIM = (rb"([a-f0-9]{64}) ([a-zA-Z0-9_-]{3,64}) (opus|astra|-) ([1-5]) ([a-f0-9]{64}) "
          rb"(manual|chat)(?: ([a-z0-9-]{1,32})(?: ([a-f0-9]{64}))?)?")


def _record(path, pattern):
    if path is None or not _checked(path,False):
        return None
    with path.open("rb") as stream:
        match = re.fullmatch(pattern,stream.read(320))
    if not match:
        raise ValueError("invalid local turn")
    return tuple((field or b"unknown").decode("ascii") for field in match.groups())


def _reserve(path, fields, pattern):
    """One writer wins. A concurrent incomplete write cannot grant permission."""
    try:
        with path.open("xb") as stream:
            stream.write(" ".join(fields).encode("ascii"))
        return fields
    except FileExistsError:
        return _record(path,pattern)


def _digest(*items):
    data=json.dumps(items,sort_keys=True,allow_nan=False,separators=(",",":"))
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def _request(payload):
    # Never treat invocation numbers or tool-call IDs as user-turn identities.
    for name in ("turnId","userMessageId","lastUserInputId"):
        value=payload.get(name)
        if (isinstance(value,str) and value.strip()) or type(value) is int:
            return _digest(name,value)
    return "-"


def _retired(folder,key):
    """Only the most recent completed user ID hashes, scoped to this chat."""
    path=_path(folder.parent/"chat-retired",key,False)
    if path is None or not _checked(path,False):
        return []
    with path.open("rb") as stream:
        # No trailing newline. Read one byte past the largest valid record.
        entries=stream.read(65*_RETIRED_LIMIT).split(b"\n")
    if len(entries)>_RETIRED_LIMIT or any(not re.fullmatch(rb"[0-9a-f]{64}",item) for item in entries):
        raise ValueError("invalid retired turns")
    return [item.decode("ascii") for item in entries]


def _new_turn(path,request,text):
    tag=os.urandom(12).hex()
    return _reserve(path,(tag,request,_digest(tag,text)),_TURN)


def _claim_path(folder,tag,create=False):
    return _path(folder.parent/"chat-claims",tag,create)


def _current_turn(path,folder):
    current=_record(path,_TURN)
    if current and current[1]=="-":
        claim=_record(_claim_path(folder,current[0]),_CLAIM)
        if claim and claim[0]==path.stem and claim[7]!="unknown":
            return current[0],claim[7],current[2]
    return current


def _claim_turn(conversation_id,folder,args,level,text,request,model):
    """Pin one effective tool payload, including tasks, scopes and overrides."""
    batch=args.get("batch")
    if not isinstance(batch,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{3,64}",batch):
        return False
    path=_turn_path(conversation_id,folder,True)
    tag,identity,prompt=_record(path,_TURN) or _new_turn(path,request,text)
    if (prompt!=_digest(tag,text) or identity!="-" and request not in ("-",identity)
            or args.get("turn_tag",tag)!=tag):
        return False
    effective=dict(args,turn_tag=tag)
    mode="manual" if EXPLICIT_TEAM.match(text) else "chat"
    fields=(path.stem,batch,args.get("primary","-"),str(level),_digest(effective),mode,relay_status.normalized(model))
    if fields[2] not in ("opus","astra","-"):
        return False
    # Some hosts first report a stable ID on the tool event. Bind it in
    # the immutable claim without replacing a potentially newer marker.
    proposed=fields+(request,) if identity=="-" and request!="-" else fields
    saved=_reserve(_claim_path(folder,tag,True),proposed,_CLAIM)
    if (saved and saved[:7]==fields and (len(saved)==7 or saved[7]=="unknown" or request in ("-",saved[7]))
            and _record(path,_TURN)==(tag,identity,prompt)):
        return tag
    return False


def authorized_turn(args,folder=None):
    """The bridge can verify a live, unchanged request without a transcript or a directory scan."""
    if not isinstance(args,dict):
        return False
    tag=args.get("turn_tag")
    if not isinstance(tag,str) or not re.fullmatch(r"[a-f0-9]{24}",tag):
        return False
    try:
        folder=folder or _local_dir()
        claim=_record(_claim_path(folder,tag),_CLAIM)
        if not claim:
            return False
        key,batch,owner,level,digest,mode,_,_=claim
        if (digest!=_digest(args) or batch!=args.get("batch") or owner!=args.get("primary","-")
                or int(level)!=args.get("level",DEFAULT_LEVEL)):
            return False
        if mode=="chat" and _read(_path(folder,key,False))!=int(level):
            return False
        current=_record(_path(folder.parent/"chat-turns",key,False),_TURN)
        if not current or current[0]!=tag:
            return False
        request=claim[7] if claim[7]!="unknown" else current[1]
        return request=="-" or request not in _retired(folder,key)
    except (OSError,ValueError,TypeError,RecursionError):
        return False


def observed_lead(tag,folder=None):
    """Model ID reported by the host at dispatch. Never take it from tool arguments."""
    if not isinstance(tag,str) or not re.fullmatch(r"[a-f0-9]{24}",tag):
        return "unknown"
    try:
        claim=_record(_claim_path(folder or _local_dir(),tag),_CLAIM)
        if claim:
            return relay_status.normalized(claim[6])
    except (ValueError,OSError):
        pass
    return "unknown"


def _verified_workers(data,owner,level):
    """Check that the ledger is complete before changing follow-up ownership."""
    jobs=data.get("workers")
    if not isinstance(jobs,list) or len(jobs)!=data.get("worker_calls"):
        return False
    plan=team_plan(level)
    peer=owner=="opus" and "astra" in data
    if (peer and level<3) or not plan["min_workers"]<=len(jobs)-int(peer)<=plan["max_workers"]:
        return False
    seen=set()
    for w in jobs:
        if (not isinstance(w,dict) or w.get("status")!="ok" or w.get("tools_allowed") is not False
                or w.get("output_notice") in ("truncated","truncated_suspected","reported_above_request_limit_and_truncated")):
            return False
        role=w.get("role")
        spec=plan["roles"].get(role)
        if role=="peer" and peer or spec and spec["account"]=="A" and owner=="astra":
            account,model,power="GPT",routing.MODEL,routing.target(level,owner)
            if data.get("astra")!=dict(mode="peer" if peer else "primary",target=power,effort=power,limited=False):
                return False
        elif spec:
            account,power=spec["account"],spec["effort"]
            model=PREVIOUS if owner=="astra" else spec["model"]
        else:
            return False
        counts=w.get("tokens")
        if (w.get("account")!=account or account in seen or w.get("requested_effort")!=power
                or w.get("requested_model")!=model or not isinstance(counts,dict) or counts.get("model")!=model):
            return False
        counters=[counts.get(k) for k in ("input","output","cache_read","cache_write")]
        if any(type(n) is not int or n<0 for n in counters) or not sum(counters):
            return False
        seen.add(account)
    return (("GPT" if owner=="astra" else "A") in seen and (level<3 or "B" in seen)
            and (not peer or "GPT" in seen))


def _receipt(conversation_id,folder,*,for_owner=False):
    """Read only a bounded, matching app receipt. Never consume other chats' results."""
    folder=folder or _local_dir()
    path=_turn_path(conversation_id,folder)
    current=_record(path,_TURN)
    if not current:
        return None
    tag=current[0]
    claim=_record(_claim_path(folder,tag),_CLAIM)
    if not claim or claim[0]!=path.stem:
        return None
    _,batch,owner,level,_,mode,_,_=claim
    if for_owner and mode=="manual":
        return None
    directory=path.parent.parent/"runs"
    receipt=directory/("batch-"+batch.lower()+".json")
    if not _checked(directory,True) or not _checked(receipt,False):
        return None
    with receipt.open("rb") as stream:
        data=json.loads(stream.read(65537),object_pairs_hook=_unique)
    if (isinstance(data,dict) and data.get("batch")==batch and data.get("source")=="app"
            and data.get("turn_tag")==tag and data.get("level")==int(level)
            and data.get("primary","-")==owner):
        return data
    return None


def previous_primary(conversation_id,folder=None):
    try:
        data=_receipt(conversation_id,folder,for_owner=True)
        if (data and data.get("status")=="ok" and data.get("accounts")=="dual"
                and data.get("opus")=="mixed" and data.get("panel") is False):
            # Claude-only app calls can omit primary. Require a verified A
            # worker in a primary role, even at levels allowing B alone.
            owner=data.get("primary")
            if "primary" not in data and "astra" not in data:
                owner="opus"
            if owner in ("opus","astra") and _verified_workers(data,owner,data["level"]):
                return owner
    except (OSError,ValueError,TypeError,RecursionError):
        pass
    try:
        value=_read(_owner_path(conversation_id,False,folder))
        return {1:"opus",2:"astra"}.get(value)
    except (ValueError,OSError):
        return None

def remember_primary(conversation_id,primary,folder=None):
    try:
        if primary not in ("opus","astra"):
            return False
        path=_owner_path(conversation_id,True,folder)
        if not path:
            return False
        _save(path,1 if primary=="opus" else 2)
        return True
    except (ValueError,OSError):
        return False


def _begin_turn(conversation_id,folder,text,request,*,off=False,pin=False,active=False):
    """Retire the last grant unless this is a replay of its first invocation."""
    path=_turn_path(conversation_id,folder,pin)
    current=None
    if path and _checked(path,False):
        # After the first claim, also bind ordinary follow-ups so a late tool
        # event from the prior turn cannot claim the newly opened slot.
        pin=pin or active
        try:
            current=_current_turn(path,folder)
        except ValueError:
            # An old-format or damaged marker cannot authorize a new run.
            path.unlink()
    if current and not off:
        tag,identity,prompt=current
        if request!="-" and identity!="-":
            if request==identity:
                return
        elif prompt==_digest(tag,text):
            # Without a stable ID, preserve unfinished work. Once the
            # ledger is final, the user may legitimately repeat a prompt.
            data=_receipt(conversation_id,folder)
            if not data or data.get("status") in (None,"started"):
                return
    # Persist the old ID before removing its live marker. /roff has no
    # live marker of its own, so retire its ID in the same atomic write.
    retiring=[current[1]] if current and current[1]!="-" else []
    if off and request!="-":
        retiring.append(request)
    if retiring:
        key=_key({"conversationId":conversation_id})
        recent=_retired(folder,key)+retiring
        _save(_path(folder.parent/"chat-retired",key,True),"\n".join(recent[-_RETIRED_LIMIT:]))
    if current:
        if not off:
            confirmed=previous_primary(conversation_id,folder)
            if confirmed:
                remember_primary(conversation_id,confirmed,folder)
        path.unlink()
        claim=_claim_path(folder,current[0])
        if claim:
            claim.unlink(missing_ok=True)
    if pin:
        _new_turn(path,request,text)


def _message(text):
    return {"injectSteps":[{"systemMessage":{"systemMessage":text}}]}


def _deny(text):
    return {"decision":"deny","reason":text}


def _stop(text):
    return {"terminationBehavior":"terminate","injectSteps":[{"errorMessage":{"userMessage":text}}]}


def _target(payload):
    call = payload.get("toolCall")
    if not isinstance(call, dict):
        return None
    name, args = call.get("name"),call.get("args")
    if name in ("mcp_claude-relay_delegate","mcp_claude_relay_delegate"):
        return ("direct",args)
    if name != "call_mcp_tool" or not isinstance(args,dict):
        return None
    if args.get("ServerName") != "claude-relay" or args.get("ToolName") != "delegate":
        return None
    return ("Arguments",args.get("Arguments"))


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _arguments(target):
    field, original = target
    encoded = field == "Arguments" and isinstance(original,str)
    args = json.loads(original,object_pairs_hook=_unique) if encoded else original
    if not isinstance(args,dict):
        raise ValueError
    return args


def _restrictions(text,manual):
    blocked=routing.exclusions(text)
    if manual and manual[2] in ("A","B"):
        blocked=blocked.union({"A","B","GPT"}-{manual[2]})
    required=routing.required_owner(text[manual.end():] if manual else text)
    return blocked,required


def _participants(args,level,owner):
    """Include profiles probed by the bridge, even when only one job runs."""
    accounts=args.get("accounts","dual")
    if accounts in ("A","B"):
        return {accounts}
    if owner!="astra":
        return {"A","B"} | ({"GPT"} if "astra_task" in args else set())
    roles=team_plan(level)["roles"]
    jobs=args.get("jobs")
    if (level<3 and isinstance(jobs,list) and jobs
            and all(isinstance(j,dict) and roles.get(j.get("role"),{}).get("account")=="A" for j in jobs)):
        return {"GPT"}
    return {"GPT","B"}


def _route(target,level,conversation_id,text,folder,request,manual=None,*,model=None):
    """Change only routing for this one MCP tool. Nested objects are replaced whole."""
    field,original=target
    encoded=field=="Arguments" and isinstance(original,str)
    args=_arguments(target)
    if args.get("action") not in ("preview","check","run"):
        return {}
    blocked,required=_restrictions(text,manual)
    if args["action"]=="check" and blocked.intersection(_participants(args,level,None)):
        return _deny("The proposed account check includes an excluded profile.")
    changes={}
    if manual:
        if args["action"]!="run":
            return {}
        if manual[2] and args.get("accounts")!=manual[2]:
            return _deny("Team accounts conflict with the explicit command.")
        level=int(manual[1]) if manual[1] else args.get("level",DEFAULT_LEVEL)
        if type(level) is not int or level not in PROFILES:
            return _deny("Invalid team level.")
        if manual[1]:
            changes["level"]=level
            if "claude_effort" in args:
                changes["claude_effort"]=PROFILES[level][5]
    else:
        changes={"level":level,"claude_effort":PROFILES[level][5]}
    if args.get("panel") and level < 4:
        return _deny("The panel needs /r4 or /r5. No automatic escalation.")
    if args["action"]=="run":
        if args.get("panel"):
            family,_=relay_status.identify(model)
            if family not in ("neon","carbon"):
                return _deny("Cannot determine the lead model for a distinct Gemini reviewer.")
            changes["lead"]=family
        mixed=(args.get("accounts")=="dual" and args.get("opus","mixed")=="mixed" and not args.get("panel"))
        wants_routing=not manual or required=="astra" or args.get("primary")=="astra" or "astra_task" in args
        available=mixed and wants_routing and "GPT" not in blocked and routing.enabled()
        if required=="astra" and not available:
            return _deny("The requested Astra primary is unavailable or excluded. Do not substitute.")
        if available and not manual:
            preference=routing.recommend(text,previous_primary(conversation_id,folder))
            changes["primary"]=preference or args.get("primary","opus")
        elif mixed and (required or "GPT" in blocked and "primary" in args):
            # A locally authorized Opus-only request does not need a Codex login.
            changes["primary"]=required or "opus"
        owner=changes.get("primary",args.get("primary"))
        if owner not in (None,"astra","opus") or (owner=="astra" and not available):
            return _deny("Invalid or unavailable research primary.")
        if "astra_task" in args and (not available or owner!="opus" or level<3):
            return _deny("Unexpected independent task for this assignment.")
        if blocked and blocked.intersection(_participants(args,level,owner)):
            return _deny("The proposed accounts are excluded by this user request.")
        if "batch" in args:
            tag=_claim_turn(conversation_id,folder,dict(args,**changes),level,text,request,model)
            if not tag:
                return _deny("One unchanged batch per user turn. Check the previous result. Do not retry.")
            changes["turn_tag"]=tag
    if ("level" not in changes or type(args.get("level")) is int) and all(args.get(k)==v for k,v in changes.items()):
        return {}
    if field == "direct":
        return {"overwrite":changes}
    full = dict(args, **changes)
    return {"overwrite":{field:json.dumps(full,ensure_ascii=False,separators=(",",":")) if encoded else full}}


def handle(payload, folder=None):
    if not isinstance(payload,dict) or os.environ.get("AI_RELAY_BATCH"):
        return {}
    event = payload.get("hookEventName")
    if event not in ("PreInvocation","PreToolUse"):
        return {}
    # Only the first model invocation needs a reminder. No duplicate steps on tool loops.
    if event=="PreInvocation" and payload.get("invocationNum",0)!=0:
        return {}
    target = _target(payload) if event=="PreToolUse" else None
    if event=="PreToolUse" and target is None:
        return {}
    key = _key(payload)
    prompt = payload.get("lastUserInput")
    if not key:
        return {}
    text = prompt.lstrip() if isinstance(prompt,str) else ""
    # The launcher provides its own locked plan. Direct /claude-team is one turn only.
    manual=EXPLICIT_TEAM.match(text)
    match = PREFIX.match(text)
    choice = match.group(1) if match else None
    request=_request(payload)
    conversation_id=payload["conversationId"]
    try:
        folder = folder if folder is not None else _local_dir()
        # Check before creating files, changing levels (including /roff),
        # updating the display or accepting any tool proposal.
        if request!="-":
            if request in _retired(folder,key):
                return _deny(STALE) if target else _stop(STALE)
            current=_current_turn(_turn_path(conversation_id,folder),folder)
            if current and request==current[1] and current[2]!=_digest(current[0],text):
                return _deny(STALE) if target else _stop(STALE)
        path=_path(folder,key,bool(not target and choice))
        if choice=="off":
            if target:
                return _deny(OFF)
            _save(path,0)
            _begin_turn(conversation_id,folder,text,request,off=True)
            _indicator(payload,folder,0)
            owner=_owner_path(conversation_id,False,folder)
            if owner is not None and _checked(owner,False):
                owner.unlink()
            return _message(OFF)
        level=int(choice) if choice else _read(path)
        if target and not manual and (level==0 or choice and _read(path)==0):
            return _deny(OFF) if _arguments(target).get("action")=="run" else {}
        if not text:
            return {}
        if not target:
            # Bind explicit restrictions and host turn IDs before any proposals.
            blocked,required=_restrictions(text,manual)
            active=bool(manual or level)
            pin=bool(active and (blocked or request!="-" or required))
            _begin_turn(conversation_id,folder,text,request,pin=pin,active=active)
        if manual:
            if target:
                return _route(target,level,conversation_id,text,folder,request,manual,model=payload.get("modelName"))
            if manual[1]:
                chosen=int(manual[1])
                _indicator(payload,folder,chosen)
                return _message(relay_status.instruction(chosen,payload.get("modelName")))
            return {}
        if not level or not choice and text.startswith("/"):
            return {}
        only = bool(match and not text[match.end():].strip())
        if target:
            if only:
                return _deny("Settings only. No delegation on a level-only message.")
            return _route(target,level,conversation_id,text,folder,request,model=payload.get("modelName"))
        if choice:
            try:
                changed = _read(path)!=level
            except ValueError:
                changed = True
            if changed:
                _save(path,level)
        _indicator(payload,folder,level)
        notice=relay_status.instruction(level,payload.get("modelName"),only)
        if only:
            return _message(f"Relay /r{level}. "+notice)
        # Keep the reminder short and omit it on subsequent model calls in a turn.
        mode=" Codex inactive. Claude only."
        if {"GPT","A","B"}<=blocked or "GPT" in blocked and required=="astra":
            mode=" User restrictions prevent this delegation. Stop without using workers."
        elif "GPT" in blocked:
            mode=" Codex excluded. Claude only."
        elif routing.enabled():
            pref=routing.recommend(text,previous_primary(conversation_id,folder))
            mode=" "+routing.policy_prompt(level,pref,blind=True)
        elif required=="astra":
            mode=" Required Astra primary unavailable. Stop without delegating."
        if blocked.intersection(("A","B")):
            mode+=" Do not use Claude accounts "+", ".join(sorted(blocked-{"GPT"}))+"."
        return _message(
            f"Relay /r{level} level={level} claude_effort={PROFILES[level][5]}. "
            +notice+"Keep checks and account limits. Dual public/synthetic only."+mode)
    except (OSError,ValueError,TypeError,RecursionError):
        if target:
            return _deny(BAD_STATE)
        if choice:
            return _stop(BAD_STATE)
        return {}


def main():
    try:
        data = json.loads(sys.stdin.buffer.read(),object_pairs_hook=_unique)
        result = handle(data)
        print(json.dumps(result,ensure_ascii=True,separators=(",",":"),allow_nan=False))
    except (OSError,ValueError,TypeError,RecursionError):
        print("{}")


if __name__ == "__main__":
    main()
