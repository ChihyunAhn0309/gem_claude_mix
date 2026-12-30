"""Register the local relay on a second machine. No downloads, logins or prompts to models."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shlex
import stat
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT/"team"))
import bridge
import shortcuts

# Each digest is for the original bytes of this particular skill, including EOLs.
OLDER_SKILLS = {
    "r2": {
        "4a405574dbbf6e9d98b68420920fb68404a12d86089163084417e94247249f8a",
        "11998c70b3e1e568ccb7d0c5503ad20f645e365a634cc759522e214a39ef97bb",
    },
    "r1": {
        "a855bc97ab82d4549cb35823bbc6944f43112cba57102275c60c6d9aaf81947d",
        "6612019f40f2b2779c86d4b2c187079bf997075f4dbfade9c44c8501ae31b7d1",
    },
    "claude-team": {
        "ea39394cf76ba0f98f15a6b3783afd15a2bd3aeb840ab7a05f3738934549ab6b",
        "c6d2f975ab1579c20bf7f23081b785c74a3dafc60ed5928b87bca598fc8ae493",
        "2c775777f1dfd24b00ada0a9470ba59acfaa1f5898a58d18ed6e35fd6b42367a",
        "375c940deb799f0d6cc0f5be11680500dcf336d245b9f3fba8dd9f6f09ae06fd",
    },
    "r3": {
        "f3940ffc32cc8b7b02df55808d75d91ab922c80e4c84c1b876a6712077e93816",
        "c088332c6c4f692529ea3a860dbf12db0a37029fdef5118ca2dfce172a1a01bb",
        "3842e5b5d059e8bd80218c80500583d3378bd1898c06eda2a9830d6556df1876",
        "f6ded598c5a4f555c9e084732a85e7ee3c9cf04e43f9dc023e97ba8a55cba513",
    },
    "r4": {
        "3eb34ef9491d1739ba0508f0651f2df77ebd7c248bb2b9ec783a82343fe27593",
        "1d9cf8f94f841e07027dae45dcb9ab578269454d3aac666d77d89d1ebc1eb025",
        "7e715984dc6c6e4924d04749c6390df1a42498af46e34924f0b385c3d9444f86",
        "30987d2a8a966c12ab7bcc9598b96c66e91c9512a9d9c17957c972de99dadbb2",
    },
    "r5": {
        "897b3da80c4526f027c98c54f8b010e846f7515a8bf25b41dacaec39bcbd0c6b",
        "184fb63c12a226ccfefa742240e8381ff70a7a1482102da01b006878ebc182d8",
        "66c22d85df6175eb0c5dc6e5a286cf739b94148c9bd0ee46f776e20fa6a534f3",
        "d3e0535dfc0808b6ac0e3a35f41edc0c819991dddde6c3bdc77f00cca9c0c50e",
    },
}
HOOK_NAME = "ai-relay-chat-level"


def _hook_command(python, script, *, windows):
    paths = (str(python), str(script))
    for raw in paths:
        path = PureWindowsPath(raw) if windows else PurePosixPath(raw)
        if not path.is_absolute() or ".." in path.parts or any(ord(c) < 32 for c in raw):
            raise ValueError("훅에는 안전한 절대 경로가 필요합니다.")
        if windows and (len(path.drive) != 2 or ":" in raw[2:] or any(c in raw for c in '"%&|<>^!')):
            raise ValueError("Windows 훅 명령에 사용할 수 없는 경로입니다.")
    if not windows:
        return shlex.join([paths[0], "-I", "-S", "-B", paths[1]])
    # cmd /c can strip the first and last quotes if the command begins with a
    # quote. Use the cmd @ prefix only when the executable itself needs quotes.
    exe, hook = (f'"{p}"' if any(c in p for c in " ()") else p for p in paths)
    prefix = "@" if exe.startswith('"') else ""
    return f"{prefix}{exe} -I -S -B {hook}"


def hook_config(python, script):
    command = _hook_command(python, script, windows=os.name == "nt")
    handler = {"type": "command", "command": command, "timeout": 5}
    return {"PreInvocation": [handler],
            "PreToolUse": [{"matcher": "call_mcp_tool|mcp_claude.relay_delegate",
                            "hooks": [handler.copy()]}]}


def _unique(items):
    fields = dict(items)
    if len(fields) != len(items):
        raise ValueError("설정 JSON 중복 키를 먼저 정리하세요.")
    return fields


def _check_path(path, *, directory=False):
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("설정 파일의 절대 경로를 확인하세요.")
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info,"st_file_attributes",0) & 0x400:
            raise ValueError("연결된 설정 폴더는 자동 등록할 수 없습니다.")
        if part != path or directory:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("설정 폴더 형식을 확인하세요.")
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("설정 파일 형식을 확인하세요.")


def _config(path):
    _check_path(path)
    raw = path.read_bytes() if path.exists() else None
    data = json.loads(raw,object_pairs_hook=_unique) if raw is not None else {}
    if not isinstance(data,dict):
        raise ValueError(f"{path.name} 형식을 확인하세요.")
    # Validate even unchanged settings. Python's decoder also accepts NaN/Inf.
    _encode(data)
    return raw, data


def _encode(data):
    return (json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+"\n").encode()


def _replace(path, old, new):
    _check_path(path)
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        temp = Path(f.name)
        f.write(new)
    try:
        _check_path(path)
        if (path.read_bytes() if path.exists() else None) != old:
            raise ValueError("동시에 설정이 변경돼 중지했습니다.")
        if old is None:
            os.link(temp, path)
        else:
            os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def register(home, root, python, state, apply):
    if root != home/"Documents"/"AI-Relay":
        raise ValueError("기본 경로인 사용자 홈의 Documents/AI-Relay에서 실행하세요. 보호 검사 명령이 이 폴더를 참조합니다.")
    target = home/".gemini"/"config"
    cfg = target/"mcp_config.json"
    hooks = target/"hooks.json"
    script = root/"team"/"session_hook.py"
    for source in (script, root/"team"/"bridge.py", root/"team"/"SKILL.md"):
        _check_path(source)
        if not source.is_file():
            raise ValueError(f"설치 파일 {source.name}을 찾을 수 없습니다.")
    _check_path(state,directory=True)
    skills = shortcuts.render((root/"team"/"SKILL.md").read_bytes())
    config_before, cfg_obj = _config(cfg)
    hooks_before, hooks_obj = _config(hooks)
    group = hook_config(python,script)
    if HOOK_NAME in hooks_obj and hooks_obj[HOOK_NAME] != group:
        raise ValueError(f"기존 {HOOK_NAME} 훅 설정이 달라 중지했습니다. 경로와 사용자 변경을 확인하세요.")
    if not isinstance(cfg_obj.setdefault("mcpServers",{}),dict):
        raise ValueError("mcp_config.json 형식을 확인하세요.")
    servers = cfg_obj["mcpServers"]
    entry = {"command":str(python), "args":["-I","-B",str(root/"team"/"bridge.py")],
             "disabled":False, "timeoutSeconds":1380}
    if "claude-relay" in servers and servers["claude-relay"] != entry:
        raise ValueError("기존 claude-relay 설정이 달라 중지했습니다. 기존 경로와 중복 설치 여부를 확인하세요.")
    changes = []
    for name, body in skills.items():
        path = target/"skills"/name/"SKILL.md"
        _check_path(path)
        before = path.read_bytes() if path.exists() else None
        if before == body:
            continue
        if before is not None and hashlib.sha256(before).hexdigest() not in OLDER_SKILLS.get(name, ()):
            raise ValueError(f"기존 /{name} 스킬이 달라 중지했습니다. 수정본을 먼저 확인하세요.")
        changes.append((path, before, body))
    needs_mcp = "claude-relay" not in servers
    needs_hooks = HOOK_NAME not in hooks_obj
    print("스킬", "등록 또는 갱신 필요" if changes else "일치", "· MCP", "등록 필요" if needs_mcp else "일치",
          "· 전역 대화 훅", "등록 필요" if needs_hooks else "일치")
    if needs_mcp:
        servers["claude-relay"] = entry
        changes.append((cfg,config_before,_encode(cfg_obj)))
    if needs_hooks:
        hooks_obj[HOOK_NAME] = group
        changes.append((hooks,hooks_before,_encode(hooks_obj)))
    if not apply:
        return
    state.mkdir(parents=True,exist_ok=True,mode=0o700)
    for change in changes:
        _replace(*change)
    print("등록 확인 완료. Antigravity를 새로 열고 로그인과 실행 여부를 별도로 확인하세요.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply",action="store_true",help="개인 스킬, 로컬 MCP 서버, 전역 대화 훅을 등록합니다.")
    args = parser.parse_args()
    if sys.version_info < (3,11):
        print("Python 3.11 이상이 필요합니다.")
        return 2
    try:
        available = True
        for name, path in (("Antigravity",bridge.AGY),("Claude Code",bridge.CLAUDE)):
            found = path.is_file() and os.access(path,os.X_OK)
            print(name, "확인" if found else "미설치 또는 실행 경로 확인 필요", path)
            available &= found
        if not available:
            return 2
        register(Path.home(),ROOT,sys.executable,bridge.LEDGER.parent.parent,args.apply)
        return 0
    except (OSError,UnicodeError,json.JSONDecodeError,RecursionError):
        print("기존 파일, 쓰기 권한, MCP와 훅 JSON을 확인하세요. 기존 로그인은 변경하지 않습니다.")
    except ValueError as exc:
        print(str(exc))
    return 2


if __name__=="__main__":
    raise SystemExit(main())
