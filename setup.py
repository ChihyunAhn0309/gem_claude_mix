"""Deploy AI Relay for the current user. No model prompts or project data."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile, BadZipFile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from command_paths import install_commands, _wrapper

# The portable four-file release used a ZIP. GitHub exposes its individual sources.
DIGEST = "1c2eedea381ccf2348eddf5ff0d3da41f337d133ae4e1aa01e8ee1965663900d"
ARCHIVE = ROOT / "AI-Relay.zip"
# 310a513 may have deployed the entire tree before registration encountered
# an empty settings file. Keep its installer digest alongside the b091d5b files.
PREVIOUS_INSTALLER_SHA256 = "fed04ed87123d039c473c77980c31f4b624a8adee3b24ee6cfedd8983f8d7b40"


# Pin only files changed since b091d5b. Do not replace local edits.
PREVIOUS_FILES = {
    "AI-Relay/ANTIGRAVITY.md": "1102979fd31428a9d064481c14d7968bfcc57ef10827784393fd1b15a26c6d55",
    "AI-Relay/GUIDE.html": "30b263336013e155e323074cacecfc579bde59d7ce885d7982e9d2121111d08d",
    "AI-Relay/install_relay.py": "d31fe8c8866cfd4864aefead3ff153717145598c6ce5d3524d0f264eaed6489f",
    "AI-Relay/team/SKILL.md": "58560ce6ac69eb18d0eb1e1781c3a47bf3a43e8725f25a3a3a240832e12f36d8",
    "AI-Relay/team/bridge.py": "9bbed74b19dfb67e07684a114e0c145dafe8fa35ad0730ee616b9616ff54822f",
    "AI-Relay/team/codex_peer.py": "8d58ee9f28f852c59928427036a94a3592b872d272b343f610dc0cc11a629812",
    "AI-Relay/team/gemini_peer.py": "d2c4d59e12d1f22b70001d761cb61959a9ca053a20f79937ec074c4697b5fa78",
    "AI-Relay/team/launch.py": "9992c5a228802bf3bf2082eb0e71a9f532c6cb3b1000102f0709c179f5b4d8a6",
    "AI-Relay/team/live_study.py": "122a0313ca1324b3712c1f1d5eb417e23eaff11b27b8252033f68fcdebdc119c",
    "AI-Relay/team/response_checks.py": "7f51ce50511a839508503a6dde3c6b7e91a87a7c1fa14e8663299810a49d5de0",
    "AI-Relay/team/test_accounts.py": "195e5cc64f183979fc48c25645a88589de445363d1e57e72c07382b90d25b154",
    "AI-Relay/team/test_gemini_peer.py": "e1d9ad9e5394d1503226a2897e4e6c9f2fd7a240a97589edf94cf67464854351",
    "AI-Relay/team/test_response_checks.py": "73a35a628f3bd20a83ccbc6048070984efd1076bccbde2822d31c20d549c75e7",
    "AI-Relay/team/test_routing.py": "a2fa7c4cbd5ce03c1589f169bfaddf5302de7772e778777aae1808ad0760b17c",
    "AI-Relay/team/thread_runner.py": "e4b4494cfb2ecdb2f55d579f1c41115d6ef74176242beee973a8a753c70e7d21",
}


def source_archive():
    if ARCHIVE.exists():
        data = ARCHIVE.read_bytes()
        if hashlib.sha256(data).hexdigest() != DIGEST:
            raise ValueError("AI-Relay.zip 검사 실패. 원래 배포본을 다시 확인하세요.")
        return ZipFile(io.BytesIO(data))
    # Only ship the listed files, even from a working tree with local research or credentials.
    data = io.BytesIO()
    seen = set()
    with ZipFile(data, "w") as payload:
        for line in (ROOT / "SHA256SUMS").read_text("utf8").splitlines():
            digest, name = line.split("  ", 1)
            if (not name.startswith("AI-Relay/") or "\\" in name or ":" in name or
                    any(n in ("", ".", "..") for n in name.split("/")) or name.casefold() in seen):
                raise ValueError("잘못된 배포 목록입니다.")
            seen.add(name.casefold())
            path = ROOT / name
            if not regular_path(path, directory=False) or not path.resolve().is_relative_to(ROOT):
                raise ValueError(f"배포 경로를 확인하세요. {name}")
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError(f"배포 파일이 변경됐습니다. {name}")
            payload.writestr(name, raw)
    if "ai-relay/install_relay.py" not in seen or "ai-relay/team/bridge.py" not in seen:
        raise ValueError("필수 파일 누락")
    return ZipFile(data)


def regular_path(path, *, directory):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or (not directory and info.st_nlink != 1)):
        raise ValueError(f"연결된 경로나 예상과 다른 파일 형식을 확인하세요. {path}")
    return True


def replace_known_files(dest, upgrades):
    """Stage replacements and roll back completed writes on an interrupted upgrade."""
    def unchanged(path, expected):
        for parent in path.parents:
            if not regular_path(parent, directory=True):
                return False
            if parent == dest:
                break
        return regular_path(path, directory=False) and path.read_bytes() == expected

    with tempfile.TemporaryDirectory(dir=dest, prefix=".relay-update-") as work:
        pending = []
        for index, (path, old, new) in enumerate(upgrades):
            if not unchanged(path, old):
                raise ValueError("배포 파일이 설치 중 변경돼 중지했습니다.")
            before = Path(work) / f"{index}.old"
            after = Path(work) / f"{index}.new"
            before.write_bytes(old)
            after.write_bytes(new)
            if os.name != "nt":
                mode = path.stat().st_mode & 0o777
                before.chmod(mode)
                after.chmod(mode)
            pending.append((path, old, new, before, after))
        applied = []
        try:
            for path, old, new, before, after in pending:
                if not unchanged(path, old):
                    raise ValueError("배포 파일이 설치 중 변경돼 중지했습니다.")
                os.replace(after, path)
                applied.append((path, new, before))
        except (OSError, ValueError, KeyboardInterrupt):
            for path, new, before in reversed(applied):
                if unchanged(path, new):
                    os.replace(before, path)
            raise


def deploy(archive, dest):
    # Check the whole installation before touching even a known older file.
    if regular_path(dest, directory=True):
        upgrades = []
        for entry in archive.infolist():
            path = dest.parent / entry.filename
            for parent in path.parents:
                if parent == dest:
                    break
                regular_path(parent, directory=True)
            installed = path.read_bytes() if regular_path(path, directory=False) else None
            expected = archive.read(entry)
            if installed == expected:
                continue
            if installed is not None:
                digest = hashlib.sha256(installed).hexdigest()
                if (digest == PREVIOUS_FILES.get(entry.filename)
                        or (entry.filename == "AI-Relay/install_relay.py" and digest == PREVIOUS_INSTALLER_SHA256)):
                    upgrades.append((path, installed, expected))
                    continue
            raise ValueError(f"기존 설치본과 달라 덮어쓰지 않았습니다. {path}")
        if upgrades:
            replace_known_files(dest, upgrades)
            print(f"확인된 이전 배포 파일 {len(upgrades)}개를 갱신했습니다.")
            return
        print("기존 배포 파일이 모두 일치합니다. 등록 상태를 다시 확인합니다.")
        return
    dest.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".relay-stage-") as stage:
        archive.extractall(stage)
        # On Windows a just-extracted file can briefly be held open.
        for delay in (0, 0.05, 0.15, 0.35, 0.75):
            if delay:
                time.sleep(delay)
            if regular_path(dest, directory=True):
                raise ValueError("설치 중 대상 폴더가 생겨 중지했습니다.")
            try:
                (Path(stage) / "AI-Relay").rename(dest)
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) not in (5, 32) or delay == 0.75:
                    raise
    print("압축 해제 완료", dest)


def native_paths():
    home = Path.home()
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        claude = [home / ".local/bin/claude.exe"]
        agy = [home / ".gemini/bin/agy.exe", local / "agy/bin/agy.exe"]
    else:
        roots = [home / ".local/bin", Path("/usr/local/bin"), Path("/usr/bin")]
        claude = [p / "claude" for p in roots]
        agy = [p / "agy" for p in (roots[0], home / ".gemini/bin", *roots[1:])]
    return tuple(next((p for p in paths if p.is_file() and os.access(p, os.X_OK)), None)
                 for paths in (claude, agy))


def _settings(path):
    # Read-only bootstrap probe. The installed registration module performs
    # full validation including duplicate keys before any settings are merged.
    if not regular_path(path, directory=False):
        return {}
    raw = path.read_bytes()
    if not raw.removeprefix(b"\xef\xbb\xbf").strip(b" \t\r\n"):
        return {}
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
        raise ValueError(f"{path.name} JSON을 읽을 수 없어 원본을 유지했습니다. 내용을 확인하세요.") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} 형식을 확인하세요.")
    return data


def registered_python(home):
    # Linux can report /bin/python3 and /usr/bin/python3 on consecutive SSH
    # sessions. Keep the registered spelling only for an identical directory
    # and executable, never a different virtual environment or version.
    current = Path(sys.executable)
    config = home / ".gemini/config/mcp_config.json"
    if os.name != "nt":
        servers = _settings(config).get("mcpServers")
        entry = servers.get("claude-relay") if isinstance(servers, dict) else None
        if isinstance(entry, dict) and isinstance(entry.get("command"), str):
            old = Path(entry["command"])
            if (old.is_absolute() and ".." not in old.parts and old.name == current.name
                    and old.is_file() and current.parent.samefile(old.parent)
                    and current.samefile(old)):
                return str(old)
    return sys.executable


def check_registration(home, dest, registration):
    config = home / ".gemini/config"
    hook = _settings(config / "hooks.json").get(registration.HOOK_NAME)
    servers = _settings(config / "mcp_config.json").get("mcpServers")
    entry = servers.get("claude-relay") if isinstance(servers, dict) else None
    skills = registration.shortcuts.render((dest / "team/SKILL.md").read_bytes())
    if (not hook or not entry or any((config / "skills" / n / "SKILL.md").read_bytes() != body
                                     for n, body in skills.items())):
        raise ValueError("설치된 스킬과 연결 설정을 확인하세요. --apply로 다시 등록할 수 있습니다.")
    wrapper = home / ".local/bin" / ("claude-2.cmd" if os.name == "nt" else "claude-2")
    if (not regular_path(wrapper, directory=False) or not os.access(wrapper, os.X_OK)
            or wrapper.read_bytes() != _wrapper(registration.bridge.CLAUDE, wrapper.parent)):
        raise ValueError("claude-2 명령을 확인하세요.")
    print("스킬 7개, MCP, 훅 및 claude-2 등록 확인")


def download_cli(index):
    # Fixed vendor endpoints. Do not accept a script URL from a project or account.
    url = ("https://claude.ai/install", "https://antigravity.google/cli/install")[index]
    print("공식 CLI 설치", url, flush=True)
    with tempfile.TemporaryDirectory(prefix="relay-cli-") as tmp:
        if os.name == "nt":
            ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            cmd = [str(ps), "-NoProfile", "-Command",
                   "$ErrorActionPreference='Stop'; & ([scriptblock]::Create((Invoke-RestMethod '"
                   + url + ".ps1')))"]
        else:
            script = Path(tmp) / "vendor-install.sh"
            subprocess.run(["curl", "--proto", "=https", "--proto-redir", "=https", "-fsSL",
                            url + ".sh", "-o", str(script)], cwd=tmp, check=True)
            cmd = ["bash", str(script)]
        subprocess.run(cmd, cwd=tmp, check=True)


def verify_accounts(bridge, login, headless):
    with tempfile.TemporaryDirectory(prefix="relay-signin-") as folder:
        def signed_in():
            proc = subprocess.run([str(bridge.AGY), "login", "--status"], cwd=folder,
                                  env=bridge.clean_env(), stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=30)
            if proc.returncode not in (0, 1):
                raise ValueError("agy login --status 확인 실패")
            return proc.returncode == 0

        gemini = signed_in()
        if login and not gemini:
            print("1/3  Antigravity · Gemini 계정으로 로그인하세요.", flush=True)
            args = [str(bridge.AGY), "login"]
            if headless:
                args.append("--no-browser")
            subprocess.run(args, cwd=folder, env=bridge.clean_env(), check=True)
            gemini = signed_in()
            if not gemini:
                raise ValueError("Antigravity 로그인 미완료")
        if login:
            for account, label in (("A", "2/3  claude · Team"), ("B", "3/3  claude-2 · 개인 Pro/Max/Ultra")):
                status = bridge.status(account)
                if status == "login_required":
                    print(label, "브라우저에서 올바른 계정을 선택하세요.", flush=True)
                    if bridge.interactive_login(account):
                        raise ValueError(f"{label} 로그인 미완료. 다른 프로필로 전환하지 않았습니다.")
                elif status != "ready":
                    raise ValueError(f"{label} 상태 {status}. 기존 프로필과 플랜을 확인하세요.")
        result = bridge.account_check("dual")
        print("Antigravity", "ready" if gemini else "login_required")
        for alias, slot in (("claude", "A"), ("claude-2", "B")):
            print(alias, result["profiles"][slot]["status"])
        print("dual", result["status"], "distinct", result["distinct"])
        if result["status"] == "duplicate_account":
            print("두 계정이 같습니다. claude-2 auth login 에서 별도의 개인 계정을 선택하세요.")
        return 0 if gemini and result["status"] == "ready" and result["distinct"] is True else 3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--apply", action="store_true", help="도구와 개인 명령을 설치")
    actions.add_argument("--commands-only", action="store_true", help="기존 Relay는 유지하고 claude-2만 설정")
    actions.add_argument("--check", action="store_true", help="설치 경로와 로그인 상태 점검")
    parser.add_argument("--install-cli", action="store_true", help="빠진 Claude Code와 Antigravity CLI를 설치")
    parser.add_argument("--login", action="store_true", help="빠진 로그인만 대화식으로 연결")
    parser.add_argument("--with-codex", action="store_true",
                        help="선택 사항으로 Codex의 ChatGPT 로그인을 검사합니다. --login을 함께 쓰면 미로그인 시 로그인합니다.")
    parser.add_argument("--no-path", action="store_true", help="PATH와 셸 설정 유지")
    parser.add_argument("--no-browser", action="store_true", help="agy 로그인 URL 출력 및 Codex 기기 인증")
    args = parser.parse_args()
    if (args.login or args.install_cli) and not args.apply:
        parser.error("--login, --install-cli는 --apply와 함께 사용하세요.")
    if args.with_codex and not (args.apply or args.check):
        parser.error("--with-codex는 --apply 또는 --check와 함께 사용하세요.")
    if sys.version_info < (3, 11):
        print("Python 3.11 이상이 필요합니다.")
        return 2
    home = Path.home()
    dest = home / "Documents/AI-Relay"
    try:
        with source_archive() as archive:
            if archive.testzip() is not None:
                raise ValueError("배포 파일 검사 실패")
            print(f"SHA-256 검사 통과 · {len(archive.infolist())}개 파일", dest)
            if not (args.apply or args.commands_only or args.check):
                print("점검만 완료했습니다. 설치하려면 --apply를 추가하세요.")
                return 0
            if os.environ.get("CLAUDE_CONFIG_DIR"):
                raise ValueError("기본 claude가 다른 프로필을 가리킵니다. CLAUDE_CONFIG_DIR을 해제한 셸에서 다시 실행하세요.")
            if any(os.environ.get(k) for k in ("ANTHROPIC_API_KEY","ANTHROPIC_AUTH_TOKEN","CLAUDE_CODE_OAUTH_TOKEN")):
                raise ValueError("기존 Claude 인증 환경변수가 있습니다. 구독 로그인 전용 셸에서 다시 실행하세요.")
            if args.apply:
                for folder in reversed(dest.parents):
                    regular_path(folder, directory=True)
                deploy(archive, dest)
        if args.install_cli:
            for idx in (0, 1):
                if native_paths()[idx] is None:
                    download_cli(idx)
        claude, agy = native_paths()
        if not claude or (not args.commands_only and not agy):
            raise ValueError("네이티브 CLI 경로를 확인하거나 --apply --install-cli로 설치하세요.")
        selected = shutil.which("claude")
        if selected and not os.path.samefile(selected, claude):
            raise ValueError("PATH의 claude와 Relay가 선택한 CLI가 다릅니다. 중복 설치 경로를 확인하세요.")
        if not args.commands_only:
            if args.check and not (dest / "install_relay.py").is_file():
                raise ValueError("먼저 --apply로 설치하세요.")
            sys.path.insert(0, str(dest))
            import install_relay as registration
            if args.with_codex and not hasattr(registration, "register_codex"):
                raise ValueError("Codex를 지원하는 Relay를 먼저 설치하세요.")
            bridge = registration.bridge
            if (bridge.CLAUDE, bridge.AGY) != (claude, agy):
                raise ValueError("계정 명령과 MCP의 CLI 경로가 다릅니다.")
            registration._check_path(home / ".gemini/config/mcp_config.json")
            python = registered_python(home)
            try:
                registration.register(home, dest, python, bridge.LEDGER.parent.parent, False)
            except json.JSONDecodeError as exc:
                # --check can still be using 310a513 on disk before the first
                # --apply. It must not upgrade files just to report the issue.
                raise ValueError("MCP 또는 훅 JSON을 확인하세요. 빈 설정 파일은 --apply로 등록할 수 있습니다.") from exc
            if args.check:
                check_registration(home, dest, registration)
                if args.with_codex:
                    registration.register_codex(home, dest, apply=False)
                return verify_accounts(bridge, False, False)
        path = install_commands(home, claude, agy, update_path=not args.no_path)
        print("계정 A", claude, "\n계정 B", path)
        if args.commands_only:
            return 0
        registration.register(home, dest, python, bridge.LEDGER.parent.parent, True)
        print("새 터미널에서 claude, claude-2, agy를 사용할 수 있습니다.")
        remote = args.no_browser or any(os.environ.get(k) for k in ("SSH_CONNECTION","SSH_TTY","SSH_CLIENT"))
        if args.login:
            status = verify_accounts(bridge, True, remote)
            if status:
                return status
        if args.with_codex:
            registration.register_codex(home, dest, apply=True, login=args.login, headless=remote)
        return 0
    except (OSError, ValueError, BadZipFile, subprocess.SubprocessError, RuntimeError) as exc:
        print("설정 중지", exc)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
