"""Register the local relay on a second machine. No downloads, logins or prompts to models."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shlex
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT/"team"))
import bridge
import shortcuts

# Each digest is for the original bytes of this particular skill, including EOLs.
OLDER_SKILLS = {
    "r2": {
        "86ab54e0ec4ac17a735c430d3afc13284023df2ac97502c73d4ff178cda5b96c",
        "7f3197cf88369d45c421ab2a5efd928ca7c1e5fe4f98bc353c0db1c24c2dcf32",
        "561a032ca42d5d20ced762483a6347f2643e67b2b9510ae0c2eeb27ad65bc87d",
        "b1cc2ba831c2c624740898306c2cfd49ce838abc973bc98ab4bf248eed3ce3f8",
        "daabdb23878acae27bcbebe01f494158654a27a5cef2b3238c5a6223ccbf15c2",
        "2390d7b50d37530951b5b2a79b0ecd80d329acbc95118f19bb9e76eb997b884c",
        "4a405574dbbf6e9d98b68420920fb68404a12d86089163084417e94247249f8a",
        "11998c70b3e1e568ccb7d0c5503ad20f645e365a634cc759522e214a39ef97bb",
    },
    "r1": {
        "7f2369e1929f65c86a2a79e4929de6eac583d21d5944e5e561cabf499721c8b2",
        "a65b20caf10d3c4acd10d64761bb5c9701149bb8f0cfc83167dcf0402c1fdfb4",
        "66c406622c37aa577cf1ff1be3cb2335bfde2997cd8b9fd6eebd8f4e2789dc66",
        "c65f0dfc2ff5f20af70d46179c7ee81c4c247e8ab3150ed26db410fa80fa3585",
        "5063a702faf4fad5745feb4a1a6fc8a6ba1f4d92267110027101cb4476dfd29d",
        "cc6bce835cdd198822b4cbad9fd3ae8588818c5d81fa9b947ef938f112063eab",
        "a855bc97ab82d4549cb35823bbc6944f43112cba57102275c60c6d9aaf81947d",
        "6612019f40f2b2779c86d4b2c187079bf997075f4dbfade9c44c8501ae31b7d1",
    },
    "claude-team": {
        "58560ce6ac69eb18d0eb1e1781c3a47bf3a43e8725f25a3a3a240832e12f36d8",
        "26e04007e4d13911d3b3e61ae39914d43383de59ef12a31528a08e2b54d62250",
        "e9bc7126ac7218c1d7cb76dc256b8b6e7e617f8d8568204de48d645d37293283",
        "29286b9304545a112ad4b9ec5db1ae251ed2d748f83e4ca475779a0c0ad0213c",
        "b5f5302445db1d2200c19cf277fbb6048a40b3efec653066cd88b4aa856dbfe2",
        "7bd2ec902b38f3eefb9a9b681e6be823a33d7c5443374c5e706d5a48de253768",
        "ea39394cf76ba0f98f15a6b3783afd15a2bd3aeb840ab7a05f3738934549ab6b",
        "c6d2f975ab1579c20bf7f23081b785c74a3dafc60ed5928b87bca598fc8ae493",
        "2c775777f1dfd24b00ada0a9470ba59acfaa1f5898a58d18ed6e35fd6b42367a",
        "375c940deb799f0d6cc0f5be11680500dcf336d245b9f3fba8dd9f6f09ae06fd",
    },
    "r3": {
        "ae58f0dc46e364d09ca9a71bc0a0a73d9af93cf649d0dfa3ab3ff3ce2e65bde2",
        "b960e51ebcb0145bac5e33744f1f71a7030d6afcc468607371bafb5c8f3a91d5",
        "cb58f42f503f846769fa5f515d797711deee5baafc777ae181b7f31471e2f89e",
        "639d19e020a13afc00f5b8bc22b906af349df38d36123c90b11b3ea4eb64618f",
        "11e9d788d8b7805f4bd5a8d35ff98433cd6bae41a23763a5542632ed360bd050",
        "fac77b5c0161c00f3d88da73e21f2a733156dd8180ea196d45a06b2eb28ef194",
        "f3940ffc32cc8b7b02df55808d75d91ab922c80e4c84c1b876a6712077e93816",
        "c088332c6c4f692529ea3a860dbf12db0a37029fdef5118ca2dfce172a1a01bb",
        "3842e5b5d059e8bd80218c80500583d3378bd1898c06eda2a9830d6556df1876",
        "f6ded598c5a4f555c9e084732a85e7ee3c9cf04e43f9dc023e97ba8a55cba513",
    },
    "r4": {
        "0c6d39d6e5e33198ff98efb5a406e11ee879884b3ea58d2883887d66ac736d35",
        "bf4d3574789a30d9eefc7572e70074231e3827d5672d90513edb5258095b7153",
        "0bd5f2a69861aa76a50bdc1259cc469976ded2468f7260f5652134b00f589a77",
        "f4e9aeeb321f3404337c733b6f1cb663715ee1af9e44c2a76239c7e468f26cb7",
        "cb5f8e392e77e179b0e5c788a9d90911a7681a4404e852e88b62e8794505f25a",
        "b87eac90dfd819db769276f9e70ee47be6580ce44db442c2b2b9f34e31773f49",
        "3eb34ef9491d1739ba0508f0651f2df77ebd7c248bb2b9ec783a82343fe27593",
        "1d9cf8f94f841e07027dae45dcb9ab578269454d3aac666d77d89d1ebc1eb025",
        "7e715984dc6c6e4924d04749c6390df1a42498af46e34924f0b385c3d9444f86",
        "30987d2a8a966c12ab7bcc9598b96c66e91c9512a9d9c17957c972de99dadbb2",
    },
    "r5": {
        "fe861f5b151bc724e840670953c52f58b7429dcc71f30f67ad2123c3b7c1b183",
        "59d1b88a24f5bdb7849cddace4331dc16e8750c980efdacff6d0f608b70923fd",
        "38d07c96a92a0be6516f0aa98ef429a55e14de021cf5c64e2e77d6c5b7b2682d",
        "e04976ba04a5caee267de9fa7c0d84f769ec607d652c1993ff44f40c75b5c379",
        "846b86ac60f924bd792b333601aac155640a360a10d5b766a220feac865904bb",
        "c5ea8d68c8a93d391be2912952bba4f2c223a913072d04e6f64502e1a2e2c41c",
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
    # A newly created settings file can still be empty. Keep its exact old
    # bytes for _replace, which distinguishes an existing file from no file.
    if raw is None or not raw.removeprefix(b"\xef\xbb\xbf").strip(b" \t\r\n"):
        return raw, {}
    try:
        data = json.loads(raw,object_pairs_hook=_unique)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
        raise ValueError(f"{path.name} JSON을 읽을 수 없어 원본을 유지했습니다. 내용을 확인하세요.") from exc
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


def _codex_disabled(home):
    try:
        (home/".gemini/config/ai-relay-astra.off").lstat()
    except FileNotFoundError:
        return False
    except OSError:
        pass
    return True


def register_codex(home, root, *, apply, login=False, headless=False):
    """Explicit health check and optional login only. Runtime checks account availability."""
    if root != home/"Documents"/"AI-Relay" or (login and not apply):
        raise ValueError("Codex 등록 경로 또는 로그인 옵션을 확인하세요.")
    if _codex_disabled(home):
        raise ValueError("ai-relay-astra.off 설정으로 Codex가 꺼져 있습니다. 설정과 로그인은 그대로 유지합니다.")
    script = root/"team/codex_peer.py"
    _check_path(script)
    if not script.is_file():
        raise ValueError("Codex를 지원하는 Relay를 먼저 설치하세요.")
    cmd = [sys.executable, "-I", "-B", str(script)]

    def check():
        proc = subprocess.run([*cmd, "check"], cwd=root, capture_output=True, timeout=60)
        info = json.loads(proc.stdout)
        if not isinstance(info, dict) or (info.get("status") == "ready" and proc.returncode):
            raise ValueError("Codex CLI 상태를 확인하지 못했습니다.")
        return info

    info = check()
    if login and info.get("status") == "login_required":
        print("Codex · ChatGPT 구독 계정으로 로그인하세요.", flush=True)
        flags = ["--device-auth"] if headless else []
        subprocess.run([*cmd, "login", *flags], cwd=root, check=True)
        info = check()
    if info.get("status") == "cli_missing":
        raise ValueError("Codex CLI를 먼저 설치하세요. https://developers.openai.com/codex/cli/")
    if info.get("status") == "login_required":
        raise ValueError("codex login으로 ChatGPT 계정에 로그인하면 다음 연구부터 자동으로 참여합니다.")
    efforts = info.get("efforts")
    if (info.get("status") != "ready" or info.get("model") != "gpt-6.3-astra"
            or not isinstance(efforts, list)
            or not any(e in efforts for e in ("low", "medium", "high", "xhigh", "max"))):
        raise ValueError("Codex의 ChatGPT 구독 인증과 GPT-6.3 Astra 지원 여부를 확인하세요.")
    print("Codex ready · ChatGPT 로그인 및 GPT-6.3 Astra 지원 확인")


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
    if _codex_disabled(home):
        print("ai-relay-astra.off 설정으로 Codex를 제외하고 Gemini와 Claude만 사용합니다.")
    else:
        print("Codex CLI에서 ChatGPT로 로그인하고 Astra 사용이 가능하면 공개·가상 dual 과제에 자동 참여합니다."
              " 미설치·미로그인 시 Gemini와 Claude만 사용합니다. 끄려면 ~/.gemini/config/ai-relay-astra.off 파일을 만드세요.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply",action="store_true",help="개인 스킬, 로컬 MCP 서버, 전역 대화 훅을 등록합니다.")
    parser.add_argument("--with-codex",action="store_true",help="선택 사항으로 기존 ChatGPT 로그인과 Astra 지원을 검사합니다.")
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
        if args.with_codex:
            register_codex(Path.home(), ROOT, apply=args.apply)
        return 0
    except (OSError,UnicodeError,json.JSONDecodeError,RecursionError,subprocess.SubprocessError):
        print("기존 파일, 쓰기 권한, MCP와 훅 JSON을 확인하세요. 기존 로그인은 변경하지 않습니다.")
    except ValueError as exc:
        print(str(exc))
    return 2


if __name__=="__main__":
    raise SystemExit(main())
