"""Exact local control requests. Never pass user text to a subprocess."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

if __package__:
    from . import bridge
    from .levels import DEFAULT_LEVEL, PROFILES, team_plan
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import bridge
    from levels import DEFAULT_LEVEL, PROFILES, team_plan


# /usage is a built-in, non-generating command on this verified release only.
# Do not try a prompt or an alternate command when it cannot be confirmed.
CLAUDE_VERSION = "2.1.358"
COMMANDS = {
    "plan": ("설정 확인", "설정 보기", "배정 확인", "배정 보기", "모델 배정 확인"),
    "check": ("연결 점검", "연결 확인", "로그인 확인", "로그인 점검", "로그인 상태 확인"),
    "usage": ("잔량 확인", "사용량 확인", "한도 확인", "남은 한도 확인", "잔여량 확인"),
}
ALIASES = {s: op for op, names in COMMANDS.items() for name in names
           for s in (name, name.replace(" ", ""))}
ALIASES.update({s + ending: op for s, op in ALIASES.items() if s.endswith(("확인", "점검"))
                for ending in ("해줘", "해 줘", "해주세요", "해 주세요")})
LOCAL = {"plan": "plan", "check": "check", "login": "check", "usage": "usage", "quota": "usage"}
ERRORS = (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError,
          RuntimeError, subprocess.SubprocessError)


def _operation(task):
    if not isinstance(task, str):
        return None
    text = re.sub(r"[ \t]+", " ", task.strip()).casefold()
    if text.startswith("/local "):
        text = text[len("/local "):]
        return LOCAL.get(text) or ALIASES.get(text)
    return ALIASES.get(text)


def _check(mode):
    selected = ("A", "B") if mode == "dual" else (mode,)
    report = bridge.account_check(mode)
    ok = report["status"] == "ready"
    for account in selected:
        profile = report["profiles"][account]
        if profile["status"] == "ready" and profile.get("plan") in bridge.ACCOUNT_PLANS[account]:
            print(f"Claude {account}  ·  {profile['plan'].title()} 로그인 확인")
        else:
            print(f"Claude {account}  ·  구독 로그인 미확인")
            ok = False
    if mode == "dual" and report.get("distinct") is not True:
        print("두 계정이 서로 다른지 확인하지 못했습니다.")
        ok = False
    return selected if ok else ()


def _codex_capabilities():
    if __package__:
        from . import codex_peer
    else:
        import codex_peer
    return codex_peer.capabilities()


def _codex_status(*, usage=False):
    """The optional subscription must not break Claude-only checks or expose CLI text."""
    supported = []
    quota = None
    try:
        info = _codex_capabilities()
        available = info.get("efforts")
        if (info.get("status") == "ready" and info.get("model") == "gpt-6.3-astra"
                and isinstance(available, (list, tuple))):
            supported = [e for e in ("low", "medium", "high", "xhigh", "max") if e in available]
            if supported:
                quota = info.get("quota")
    except ERRORS + (ImportError,):
        pass
    label = "  " + ", ".join(supported) if supported else " 미확인"
    print("Codex 선택 기능  ·  GPT-6.3 Astra 사용 가능 강도" + label)
    if usage:
        try:
            name = {"plus": "Codex (ChatGPT Plus)", "pro": "Codex (ChatGPT Pro 계열)"}[quota["plan"]]
            _windows(quota["windows"], name)
        except ERRORS:
            print("Codex  ·  잔량 미확인")


def _output(command, folder, env, timeout):
    proc = bridge.invoke(command, folder, env, timeout)
    if proc.returncode or not proc.stdout:
        raise ValueError("command unavailable")
    return proc.stdout.decode("utf-8-sig").strip()


def _percent(value, scale):
    if type(value) not in (float, int) or not 0 <= value <= scale:
        raise ValueError("invalid quota")
    return 100 * value if scale == 1 else 100 - value


def _reset(value, *, unix=False):
    if value is None:
        return "시각 미제공"
    if unix:
        if type(value) is not int or value <= 0:
            raise ValueError("invalid reset time")
        at = datetime.fromtimestamp(value, timezone.utc)
    else:
        at = datetime.fromisoformat(value)
    if at.tzinfo is None:
        raise ValueError("missing zone")
    return at.astimezone().strftime("%m-%d %H:%M")


def _windows(rows, provider):
    """Only print known counters and parsed dates, never raw CLI fields."""
    gemini = provider == "Gemini"
    codex = provider.startswith("Codex ")
    if gemini:
        key, fraction, reset = "window", "remaining_fraction", "reset_time"
        wanted = {"5h": "5시간", "weekly": "주간"}
    elif codex:
        key, fraction, reset = "minutes", "used", "reset"
        wanted = {300: "5시간", 10080: "주간"}
    else:
        key, fraction, reset = "kind", "percent", "resets_at"
        wanted = {"session": "5시간", "weekly_all": "주간"}
    results = {}
    for item in rows:
        name = item.get(key)
        if name not in wanted or (codex and type(name) is not int):
            continue
        if name in results:
            raise ValueError("ambiguous quota")
        left = _percent(item[fraction], 1 if gemini else 100)
        stamp = _reset(item.get(reset), unix=codex)
        amount = "0.01% 미만" if 0 < left < 0.005 else f"약 {left:.2f}%"
        results[name] = f"{wanted[name]} 잔여 {amount}  ·  갱신 {stamp}"
    if not results:
        raise ValueError("missing quota")
    for name, label in wanted.items():
        print(f"{provider}  ·  " + results.get(name, label + " 미제공"))


def _gemini(folder):
    raw = _output([bridge.AGY, "usage", "--json"], folder, bridge.clean_env(), 20)
    groups = json.loads(raw)["command"]["data"]["groups"]
    group, = (g for g in groups if g.get("name") == "Gemini Models")
    _windows(group["buckets"], "Gemini")


def _claude(folder, account):
    env = bridge.account_env(account)
    version = _output([bridge.CLAUDE, "--version"], folder, env, 10)
    if version not in (CLAUDE_VERSION, CLAUDE_VERSION + " (Claude Code)"):
        print(f"Claude {account}  ·  이 버전에서는 자동 잔량 조회를 지원하지 않습니다.")
        return False
    cmd = [bridge.CLAUDE, "-p", "/usage", "--safe-mode", "--restricted", "--no-chrome",
           "--output-format", "stream-json", "--verbose", "--no-session-persistence",
           "--tools", "", "--permission-mode", "dontAsk", "--strict-mcp-config"]
    stream = _output(cmd, folder, env, 24)
    events = [json.loads(line) for line in stream.splitlines() if line.strip()]
    result, = (e for e in events if e.get("type") == "result")
    if (result.get("modelUsage") != {} or result.get("is_error")
            or result.get("subtype", "success") != "success"
            or re.search(r"last[- ]known", str(result.get("result", "")), re.I)):
        raise ValueError("usage not confirmed")
    report, = (e["usage_report"] for e in events if e.get("type") == "assistant" and e.get("usage_report"))
    _windows(report["rate_limits"]["limits"], "Claude " + account)
    return True


def _usage(selected):
    print("구독 잔량을 조회합니다. 갱신 시각은 이 PC의 시간대 기준입니다.")
    ok = bool(selected)
    with tempfile.TemporaryDirectory(prefix="relay-usage-") as folder:
        try:
            _gemini(folder)
        except ERRORS:
            print("Gemini  ·  잔량 미확인")
            ok = False
        for account in selected:
            try:
                if not _claude(folder, account):
                    ok = False
            except ERRORS:
                print(f"Claude {account}  ·  잔량 미확인")
                ok = False
    return ok


def _run(op, plan):
    try:
        if op in ("plan", "default", "full"):
            if __package__:
                from . import launch
            else:
                import launch
            print("로컬 배정 미리보기 · 작업을 실행하지 않습니다.")
            launch.show_plan(plan, "해당 없음")
            if op == "plan":
                return 0
        print("Claude 로그인 점검 · Gemini 로그인과 Claude 모델 접근 권한은 검사하지 않습니다.")
        selected = _check(plan["accounts"])
        if plan["accounts"] == "dual" and not plan.get("no_codex"):
            _codex_status(usage=op in ("full", "usage"))
        if op in ("full", "usage"):
            return 0 if _usage(selected) else 1
        return 0 if selected else 1
    except KeyboardInterrupt:
        print("점검을 중단했습니다.")
        return 130
    except ERRORS:
        print("로컬 점검을 완료하지 못했습니다. CLI 설치와 로그인 상태를 확인하세요.")
        return 1


def route(task, plan):
    """Return None only for a non-control task, including compound requests."""
    op = _operation(task)
    return None if op is None else _run(op, plan)


def main(argv=None):
    parser = argparse.ArgumentParser(description="모델 호출 없이 배정, Claude 로그인, dual의 Codex 지원 강도를 확인합니다.",
                                     allow_abbrev=False)
    parser.add_argument("--accounts", choices=("dual", "A", "B"), default="dual",
                        type=lambda s: "dual" if s.casefold() == "dual" else s.upper())
    parser.add_argument("--level", type=int, choices=tuple(PROFILES), default=DEFAULT_LEVEL,
                        help="1 간단, 2 표준, 3 심층, 4 정밀, 5 최우선 (기본)")
    parser.add_argument("--usage", action="store_true", help="Gemini와 선택한 Claude, dual의 Codex 구독 잔량도 조회")
    args = parser.parse_args(argv)
    return _run("full" if args.usage else "default", team_plan(args.level, args.accounts))


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
