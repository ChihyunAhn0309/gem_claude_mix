"""Offline Gemini lead usage by batch. Difference cumulative agy counters before recording."""
import argparse
from collections import defaultdict
import datetime as dt
import json
import os
from pathlib import Path
import re
import stat
import statistics
import sys

if __package__:
    from . import bridge
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import bridge


COUNTERS = ("total_tokens", "input_tokens", "output_tokens", "thinking_tokens", "cache_read_tokens")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
ACCOUNTS = ("dual", "A", "B", "unknown")
OPUS = ("mixed", "56", "55", "unknown")
OUTCOMES = {"complete": "완료", "unverified": "미검증", "failed": "실패",
            "interrupted": "중단", "unknown": "결과 미확인"}
MODELS = {f"gemini-4-{m}-{e}" for m, n in (("neon", 4), ("carbon", 3)) for e in EFFORTS[:n]}
UTC = dt.timezone.utc


def _root():
    return Path(os.environ.get("LOCALAPPDATA", Path.home()/".local/state")) / "AI-Relay" / "usage"


def _linked(path):
    return path.is_symlink() or (path.exists() and
        getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _number(value):
    if value is not None and (type(value) is not int or not 0 <= value < 2**63):
        raise ValueError("invalid counter")
    return value


def _validate(row):
    if (not isinstance(row, dict) or type(row["level"]) is not int or not 1 <= row["level"] <= 6
            or row["gemini_model"] not in MODELS or type(row["resumed"]) is not bool
            or type(row.get("theory", False)) is not bool
            or row.get("accounts", "unknown") not in ACCOUNTS
            or row.get("opus", "unknown") not in OPUS
            or row.get("outcome", "unknown") not in OUTCOMES
            or type(row["panel"]) is not bool or not isinstance(row["usage"], dict)
            or any(v is not None and v not in EFFORTS for v in (row["analyst"], row["critic"]))):
        raise ValueError("invalid dimensions")
    for key in COUNTERS:
        _number(row["usage"][key])
    stamp = dt.datetime.fromisoformat(row["time_utc"])
    if stamp.tzinfo is None:
        raise ValueError("missing timezone")
    return stamp


def turn_usage(current, *, resumed=False, previous=None):
    """agy 1.6.6 reports conversation totals even in a fresh --conversation process.
    Missing or reset counters do not establish a zero-cost turn.
    """
    if not isinstance(current,dict) or (resumed and not isinstance(previous,dict)):
        return None
    try:
        result = {}
        for name in COUNTERS:
            end = _number(current.get(name))
            start = _number(previous.get(name)) if resumed else 0
            if end is None or start is None:
                result[name] = None
            elif end < start:
                return None
            else:
                result[name] = end - start
        if resumed and result["total_tokens"] == 0:
            return None
        return result
    except ValueError:
        return None


def record(batch: str, plan: dict, usage: dict | None, *, resumed: bool = False,
           theory: bool = False, outcome: str = "unknown") -> dict:
    """Store only per-turn counters. Use turn_usage() on raw CLI results first."""
    try:
        if (not isinstance(batch, str) or not re.fullmatch(bridge.BATCH, batch)
                or not isinstance(plan, dict) or (usage is not None and not isinstance(usage, dict))):
            return {"status": "invalid_input"}
        roles = plan.get("roles", {})
        row = {"time_utc": dt.datetime.now(UTC).isoformat(), "level": plan["level"],
               "gemini_model": plan["gemini_model"], "panel": plan.get("panel", False),
               "accounts": plan.get("accounts", "unknown"), "opus": plan.get("opus", "unknown"),
               "outcome": outcome,
               "resumed": resumed, "theory": theory, "usage": {k: (usage or {}).get(k) for k in COUNTERS}}
        for role in ("analyst", "critic"):
            row[role] = roles.get(role, {}).get("effort", plan.get("claude_effort"))
        _validate(row)
    except (AttributeError, KeyError, TypeError, ValueError):
        return {"status": "invalid_input"}
    try:
        root = _root()
        if _linked(root.parent) or _linked(root):
            return {"status": "storage_error"}
        root.mkdir(parents=True, exist_ok=True)
        with (root / ("batch-" + batch.lower() + ".json")).open("x", encoding="utf-8") as f:
            json.dump(row, f, separators=(",", ":"))
            f.write("\n")
    except FileExistsError:
        return {"status": "duplicate"}
    except OSError:
        return {"status": "storage_error"}
    return {"status": "recorded", "usage": row["usage"]}


def _read(path):
    if _linked(path) or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("unreadable record")
    return json.loads(path.read_bytes())


def _peer(batch, row):
    """A missing or inconclusive panel entry stays unknown, including on partial runs."""
    lead = row["gemini_model"].split("-")[2]
    expected = "gemini-4-carbon-high" if lead == "neon" else "gemini-4-neon-xhigh"
    try:
        ledger = _read(bridge.ledger_file(batch))
        peer = ledger["peer"]
        if (ledger["batch"].lower() == batch and ledger["panel"] is True
                and ledger["level"] == row["level"] and ledger["lead"] == lead
                and peer["requested_model"] == expected and peer["tokens"]["model"] == expected
                and peer["role"] == "replicator" and peer["tools_allowed"] is False):
            return _number(peer["tokens"]["total"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        pass
    return None


def _stats(values):
    known = [v for v in values if v is not None]
    if not known:
        return f"관측 0/{len(values)}건 · 미확인"
    median = statistics.median(known)
    formatted = f"{median:,.1f}".removesuffix(".0")
    return f"관측 {len(known)}/{len(values)}건 · 합계 {sum(known):,} · 중앙값 {formatted}"


def _worker_lines(days, now):
    """Read one ledger per batch, including chat MCP calls. Display only known labels."""
    root=bridge.LEDGER
    if _linked(root.parent) or _linked(root):
        return ["작업자 기록 경로를 확인할 수 없습니다."]
    groups=defaultdict(list)
    codex=defaultdict(list)
    invalid=0
    for file in root.glob("batch-*.json"):
        try:
            data=_read(file)
            if (not isinstance(data,dict) or not isinstance(data.get("batch"),str)
                    or bridge.ledger_file(data["batch"])!=file):
                raise ValueError
            when=dt.datetime.fromisoformat(data["started"])
            if when.tzinfo is None or when>now:
                raise ValueError
            if days and now-when>dt.timedelta(days=days):
                continue
            workers=data.get("workers")
            if not isinstance(workers,list) or not 1<=len(workers)<=3:
                raise ValueError
            rows=[]
            gpt=None
            for w in workers:
                account,role,effort=w["account"],w["role"],w["requested_effort"]
                if effort not in EFFORTS:
                    raise ValueError
                counts=w.get("tokens") or {}
                output=_number(counts.get("output"))
                if account=="GPT":
                    model="gpt-6.3-astra"
                    if (gpt is not None or role not in ("analyst","builder","optimizer","peer")
                            or w.get("requested_model")!=model or (counts and counts.get("model")!=model)):
                        raise ValueError
                    gpt=((role,effort),(_number(counts.get("input")),_number(counts.get("cache_read")),
                                        output,w.get("status")=="ok"))
                    continue
                if account not in ("A","B") or role not in bridge.ROLES or len(rows)>=2:
                    raise ValueError
                chars=_number(w.get("answer_chars"))
                limit=_number(w.get("max_output"))
                rows.append(((account,role,effort,limit),
                            (output,chars,w.get("output_notice")=="truncated",w.get("status")=="ok")))
            for key,row in rows:
                groups[key].append(row)
            if gpt:
                codex[gpt[0]].append(gpt[1])
        except (OSError,KeyError,ValueError,TypeError,AttributeError,RecursionError,OverflowError):
            invalid+=1
    lines=[]
    if groups:
        lines.extend(["", "Claude 작업자별 출력 · 앱과 실행기 위임 합산 · 같은 기간, 배치 시작 시각 기준"])
    for (account,role,effort,limit),items in sorted(groups.items(),key=lambda x: (*x[0][:3], x[0][3] or 0)):
        outputs,chars,stops,ok=zip(*items)
        label=f"{limit:,}" if limit is not None else "미기록"
        lines.append(f"  {account} · {role} · {effort} · 요청 상한 {label} · 정상 {sum(ok)}/{len(items)}건"
                     f" · 한도 중단 기록 {sum(stops)}건")
        lines.append("    출력 토큰  "+_stats(outputs))
        if any(v is not None for v in chars):
            lines.append("    전달 글자  "+_stats(chars))
    if groups:
        lines.append("출력 토큰과 전달 글자 수는 단위가 다릅니다. 이전 기록에는 상한·전달 길이·중단 사유가 없을 수 있습니다.")
    if codex:
        lines.extend(["", "Codex · GPT-6.3 Astra · 역할과 요청 강도별 관측 토큰 · 배치 시작 시각 기준"])
        for (role,effort),items in sorted(codex.items()):
            inputs,cached,outputs,ok=zip(*items)
            assignment="보조 검산" if role=="peer" else "주 연구"
            lines.append(f"  {assignment} · {role} · {effort} · 정상 {sum(ok)}/{len(items)}건")
            lines.append("    입력(캐시 제외)  "+_stats(inputs))
            lines.append("    캐시 읽기  "+_stats(cached))
            lines.append("    출력 토큰  "+_stats(outputs))
    if invalid:
        lines.append(f"확인할 수 없는 Codex 또는 Claude 배치 {invalid}건 제외")
    return lines


def summary(days=7, *, now=None):
    now = now or dt.datetime.now(UTC)
    root = _root()
    if _linked(root.parent) or _linked(root):
        raise OSError("unsafe usage directory")
    groups = defaultdict(list)
    daily = defaultdict(list)
    recent = []
    peers = []
    invalid = 0
    for path in root.glob("batch-*.json"):
        batch = path.stem[6:]
        if not re.fullmatch(bridge.BATCH, batch) or batch != batch.lower():
            continue
        try:
            row = _read(path)
            stamp = _validate(row)
            if stamp > now:
                raise ValueError("future date")
        except (OSError, KeyError, ValueError, TypeError, RecursionError, OverflowError):
            invalid += 1
            continue
        if days and now - stamp > dt.timedelta(days=days):
            continue
        lead = row["usage"]["total_tokens"]
        peer = _peer(batch, row) if row["panel"] else None
        if row["panel"]:
            peers.append(peer)
        mode = (row["level"], row["gemini_model"], row["resumed"], row.get("theory",False), row["panel"],
                row["analyst"] or "?", row["critic"] or "?", row.get("accounts", "unknown"),
                row.get("opus", "unknown"), row.get("outcome", "unknown"))
        groups[mode].append((lead, peer))
        daily[stamp.astimezone().date()].append(lead)
        if now - stamp <= dt.timedelta(hours=5):
            recent.append(lead)
    period = f"최근 {days}일" if days else "전체 기간"
    lines = [f"AI Relay  |  Gemini 관측 토큰  |  {period} · 기록 시각 기준"]
    if not groups:
        lines.append("해당 기간에 기록된 실행이 없습니다.")
    else:
        lines.append("기간 전체 총괄  " + _stats([v for values in daily.values() for v in values]))
        if peers:
            lines.append("기간 전체 추가 검산  " + _stats(peers))
        if recent:
            lines.append(f"최근 5시간 총괄  {_stats(recent)}")
        lines.append("\n일별 총괄 · 현지 시각")
        for date in sorted(daily):
            lines.append(f"  {date}  {_stats(daily[date])}")
        lines.append("\n실행 설정과 결과별 · Claude 강도는 분석/검토 계획값이며 실제 배정은 아래 작업자 기록을 확인하세요.")
        for mode, samples in sorted(groups.items()):
            level, model, resumed, theory, panel, analysis, review, accounts, opus, outcome = mode
            label = model.removeprefix("gemini-4-")
            kind = "독립 문제" if theory else ("이어가기" if resumed else "새 대화")
            account_label = "계정 미확인" if accounts == "unknown" else accounts
            opus_label = {"56":"5.6", "55":"5.5", "mixed":"혼합 설정", "unknown":"미확인"}[opus]
            panel_label = "추가 검산 요청" if panel else "기본"
            lines.append(f"  L{level} · {label} · {kind} · {panel_label} · {OUTCOMES[outcome]}")
            lines.append(f"    {account_label} · Opus {opus_label} · Claude {analysis}/{review}")
            lines.append(f"    총괄  {_stats([s[0] for s in samples])}")
            if panel:
                name = "Carbon" if label.startswith("neon") else "Neon"
                lines.append(f"    {name} 검산  {_stats([s[1] for s in samples])}")
        lines.extend(["", "총괄과 추가 검산은 따로 집계합니다. 실패·중단을 포함해 관측한 값만 합계와 중앙값에 반영합니다.",
                      "이 실행기가 기록한 수치만 포함합니다. 구독 한도와 갱신 시각은 agy usage에서 확인하세요."])
    if invalid:
        lines.append(f"읽을 수 없는 기록 {invalid}건을 제외했습니다.")
    lines.extend(_worker_lines(days,now))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="저장된 Gemini 사용량과 Claude·Codex 역할별 토큰을 오프라인으로 확인합니다.")
    parser.add_argument("--days", type=int, default=7, help="최근 일수, 0은 전체 기간")
    args = parser.parse_args(argv)
    if not 0 <= args.days <= 36500:
        parser.error("기간은 0~36500일 사이로 입력하세요.")
    try:
        print(summary(args.days))
    except OSError:
        print("사용량 기록 폴더를 읽을 수 없습니다.")
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
