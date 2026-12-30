"""Antigravity native hooks. No network access, transcript reads or prompt logging."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

if __package__:
    from . import routing
    from .levels import PROFILES, team_plan, PREVIOUS
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import routing
    from levels import PROFILES, team_plan, PREVIOUS


PREFIX = re.compile(r"^/r([1-5]|off)(?=\s|$)", re.ASCII)
EXPLICIT_TEAM = re.compile(r"^/claude-team(?=\s|$)")
BAD_STATE = "AI Relay cannot confirm this chat's level. Send /r1 through /r5 again or /roff."
OFF = ("AI Relay is OFF in this conversation. Cancel older /r defaults. No delegation on "
       "this command or subsequent messages unless the user explicitly requests it again.")
LABELS = {1:"Low",2:"Medium",3:"High",4:"XHigh",5:"Max"}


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
    if not re.fullmatch(rb"[1-5]", data):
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
            _save(path,level)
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


def _claim_turn(conversation_id,folder,batch,owner,level):
    """Allow one batch ID per active chat turn. Re-checks of the same tool call are idempotent."""
    if not isinstance(batch,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{3,64}",batch):
        return False
    path=_turn_path(conversation_id,folder,True)
    key=f"{batch} {owner or '-'} {level} ".encode("ascii")
    tag=os.urandom(12).hex()
    try:
        with path.open("xb") as out:
            out.write(key+tag.encode("ascii"))
        return tag
    except FileExistsError:
        if not _checked(path,False):
            return False
        with path.open("rb") as prev:
            raw=prev.read(112)
        if raw.startswith(key) and re.fullmatch(rb"[a-f0-9]{24}",raw[len(key):]):
            return raw[len(key):].decode("ascii")
        return False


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
        if not isinstance(w,dict) or w.get("status")!="ok" or w.get("tools_allowed") is not False:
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
        seen.add(account)
    return (("GPT" if owner=="astra" else "A") in seen and (level<3 or "B" in seen)
            and (not peer or "GPT" in seen))


def _confirmed_owner(conversation_id,folder):
    """A pre-tool hook cannot predict success. Read only the bounded local receipt on the next turn."""
    path=_turn_path(conversation_id,folder)
    if not path or not _checked(path,False):
        return None
    with path.open("rb") as stream:
        match=re.fullmatch(rb"([a-zA-Z0-9_-]{3,64}) (opus|astra) ([1-5]) ([a-f0-9]{24})",stream.read(112))
    if not match:
        return None
    batch,owner,level,tag=(v.decode("ascii") for v in match.groups())
    directory=path.parent.parent/"runs"
    receipt=directory/("batch-"+batch.lower()+".json")
    if not _checked(directory,True) or not _checked(receipt,False):
        return None
    with receipt.open("rb") as stream:
        data=json.loads(stream.read(65537),object_pairs_hook=_unique)
    if (isinstance(data,dict) and data.get("batch")==batch and data.get("source")=="app"
            and data.get("status")=="ok" and data.get("primary")==owner
            and data.get("level")==int(level) and data.get("accounts")=="dual"
            and data.get("turn_tag")==tag and data.get("opus")=="mixed" and data.get("panel") is False
            and _verified_workers(data,owner,int(level))):
        return owner
    return None


def previous_primary(conversation_id,folder=None):
    try:
        pending=_confirmed_owner(conversation_id,folder)
        if pending:
            return pending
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


def _message(text):
    return {"injectSteps":[{"systemMessage":{"systemMessage":text}}]}


def _deny(text):
    return {"decision":"deny","reason":text}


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


def _route(target, level, conversation_id=None, text="", folder=None):
    """Change only routing for this one MCP tool. Nested objects are replaced whole."""
    field, original = target
    encoded = field == "Arguments" and isinstance(original,str)
    args = json.loads(original,object_pairs_hook=_unique) if encoded else original
    if not isinstance(args,dict):
        raise ValueError
    if args.get("action") not in ("preview","check","run"):
        return {}
    if args.get("panel") and level < 4:
        return _deny("The panel needs /r4 or /r5. No automatic escalation.")
    effort = PROFILES[level][5]
    changes = {"level":level,"claude_effort":effort}
    owner=None
    if (conversation_id and args.get("action")=="run" and args.get("accounts")=="dual"
            and args.get("opus","mixed")=="mixed" and not args.get("panel") and routing.enabled()):
        preference=routing.recommend(text,previous_primary(conversation_id,folder))
        owner=preference or args.get("primary","opus")
        if owner not in ("astra","opus"):
            return _deny("Invalid research primary.")
        if (owner=="astra" or level<3) and "astra_task" in args:
            return _deny("Unexpected independent task for this assignment.")
        changes["primary"]=owner
    if conversation_id and args.get("action")=="run" and "batch" in args:
        tag=_claim_turn(conversation_id,folder,args["batch"],owner,level)
        if not tag:
            return _deny("One batch per user turn. Check the previous result. Do not retry.")
        if owner:
            changes["turn_tag"]=tag
    if type(args.get("level")) is int and all(args.get(k)==v for k,v in changes.items()):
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
    if not key or not isinstance(prompt,str):
        return {}
    text = prompt.lstrip()
    # The launcher provides its own locked plan. Direct /claude-team is one turn only.
    if not text or EXPLICIT_TEAM.match(text):
        return {}
    match = PREFIX.match(text)
    choice = match.group(1) if match else None
    if not choice and text.startswith("/"):
        return {}
    try:
        folder = folder if folder is not None else _local_dir()
        path = _path(folder,key,
                     bool(event=="PreInvocation" and choice and choice!="off"))
        if event=="PreInvocation":
            pending=_turn_path(payload["conversationId"],folder)
            if pending and _checked(pending,False):
                if choice!="off":
                    confirmed=previous_primary(payload["conversationId"],folder)
                    if confirmed:
                        remember_primary(payload["conversationId"],confirmed,folder)
                pending.unlink()
        if choice=="off":
            if target:
                return _deny(OFF)
            if path is not None and _checked(path,False):
                path.unlink()
                _indicator(payload,folder,0)
            owner=_owner_path(payload["conversationId"],False,folder)
            if owner is not None and _checked(owner,False):
                owner.unlink()
            return _message(OFF)
        level = int(choice) if choice else _read(path)
        if level is None:
            return {}
        only = bool(match and not text[match.end():].strip())
        if target:
            if only:
                return _deny("Settings only. No delegation on a level-only message.")
            return _route(target,level,payload["conversationId"],text,folder)
        if choice:
            try:
                changed = _read(path)!=level
            except ValueError:
                changed = True
            if changed:
                _save(path,level)
        _indicator(payload,folder,level)
        badge = f"[L{level} · {LABELS[level]}]"
        if only:
            return _message(f"AI Relay /r{level} selected for this chat. Reply only {badge}. No tools or delegation.")
        # Keep the reminder short and omit it on subsequent model calls in a turn.
        mode=" Codex inactive. Omit primary and astra_task; use Claude only."
        if routing.enabled():
            pref=routing.recommend(text,previous_primary(payload["conversationId"],folder))
            mode=" "+routing.policy_prompt(level,pref)
        return _message(
            f"Relay /r{level} level={level} claude_effort={PROFILES[level][5]}. "
            f"Start prose with {badge}. Omit for exact formats. Keep protocol, "
            "account limits and checks. Dual public/synthetic only."+mode)
    except (OSError,ValueError,TypeError,RecursionError):
        if target:
            return _deny(BAD_STATE)
        if choice:
            return {"terminationBehavior":"terminate","injectSteps":[{"errorMessage":{"userMessage":BAD_STATE}}]}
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
