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
    from .levels import PROFILES
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import routing
    from levels import PROFILES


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

def previous_primary(conversation_id,folder=None):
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
    if (conversation_id and args.get("action")=="run" and args.get("accounts")=="dual"
            and args.get("opus","mixed")=="mixed" and not args.get("panel") and routing.enabled()):
        preference=routing.recommend(text,previous_primary(conversation_id,folder))
        owner=preference or args.get("primary","opus")
        if owner not in ("astra","opus"):
            return _deny("Invalid research primary.")
        if (owner=="astra" or level<3) and "astra_task" in args:
            return _deny("Unexpected independent task for this assignment.")
        if owner=="opus" and level>=4 and not args.get("astra_task"):
            return _deny("Missing independent Astra assignment. No duplicate batch.")
        changes["primary"]=owner
        remember_primary(conversation_id,owner,folder)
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
