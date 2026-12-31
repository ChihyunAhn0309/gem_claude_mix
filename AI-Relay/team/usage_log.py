"""Offline Gemini lead usage by batch. Difference cumulative agy counters before recording."""
import argparse
from collections import Counter, defaultdict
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
SOURCES = {"launcher": "실행기", "app": "앱", "test": "시험", "unknown": "출처 미확인"}
WORKER_COUNTERS = ("input", "output", "cache_read", "cache_write")
READ_ERRORS = (OSError, KeyError, ValueError, TypeError, AttributeError, RecursionError, OverflowError)
STATUSES = {"ok": "정상", "failed": "실패", "partial": "부분 실패", "started": "종료 미확인",
            "effort_unavailable": "사전 중단", "codex_not_ready": "사전 중단", "plus_exhausted": "사전 중단",
            "codex_exhausted":"사전 중단", "account_unavailable":"사전 중단", "invalid_input":"사전 중단"}


FAILURE_CODES=frozenset(("missing_model","model_changed","tool_scope","invalid_stream","tool_failed",
                         "permission","cli_exit","missing_completion","cli_error","timeout","quota","auth"))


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
            or row.get("study_arm") not in (None,"A","B","P")
            or row.get("accounts", "unknown") not in ACCOUNTS
            or row.get("opus", "unknown") not in OPUS
            or row.get("outcome", "unknown") not in OUTCOMES
            or "failure" in row and row["failure"] not in FAILURE_CODES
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
           theory: bool = False, outcome: str = "unknown", failure=None) -> dict:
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
        if isinstance(failure,str) and failure in FAILURE_CODES:
            row["failure"]=failure
        if plan.get("study_arm"):
            row["study_arm"]=plan["study_arm"]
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


def _ledgers(now):
    """Index by canonical batch, never a prompt, working directory or timestamp."""
    root = bridge.LEDGER
    found = {}
    invalid = 0
    if _linked(root.parent) or _linked(root):
        return found, 0, ["작업자 기록 경로를 확인할 수 없습니다."]
    for path in root.glob("batch-*.json"):
        try:
            data = _read(path)
            if (not isinstance(data, dict) or bridge.ledger_file(data["batch"]) != path
                    or not isinstance(data.get("status", ""), str)
                    or data.get("source", "unknown") not in SOURCES):
                raise ValueError
            stamp = dt.datetime.fromisoformat(data["started"]) if "started" in data else None
            if stamp is not None and (stamp.tzinfo is None or stamp > now):
                raise ValueError
            found[data["batch"].lower()] = (stamp, data)
        except READ_ERRORS:
            invalid += 1
    return found, invalid, []


def _matches(row, data):
    """Accept optional dimensions missing from older ledgers. Never join conflicting runs."""
    if data.get("source", "launcher") != "launcher":
        return False
    expected = {"level": row["level"], "lead": row["gemini_model"].split("-")[2],
                "panel": row["panel"], "accounts": row.get("accounts", "unknown"),
                "opus": row.get("opus", "unknown")}
    return all(type(data[k]) is type(v) and data[k] == v
               for k, v in expected.items() if k in data and v != "unknown")


def _peer(data):
    """A verified panel counter remains observable even when another worker fails."""
    try:
        expected = {"neon": "gemini-4-carbon-high", "carbon": "gemini-4-neon-xhigh"}[data["lead"]]
        peer = data["peer"]
        if (data["panel"] is True and type(data["level"]) is int and data["level"] in (4, 5)
                and peer["requested_model"] == expected and peer["tokens"]["model"] == expected
                and peer["role"] == "replicator" and peer["tools_allowed"] is False):
            return _number(peer["tokens"]["total"])
    except READ_ERRORS:
        pass
    return None


def _panel_sample(data):
    peer = data.get("peer")
    peer = peer if isinstance(peer, dict) else {}
    notice = peer.get("output_notice")
    suspected = notice in bridge.SUSPECTED_TRUNCATION or peer.get("status") == "truncation_suspected"
    return dict(total=_peer(data), suspected=suspected, stopped=notice == "truncated")


def _panel_stats(samples):
    text = _stats([s["total"] for s in samples])
    suspected = sum(s["suspected"] for s in samples)
    stopped = sum(s["stopped"] for s in samples)
    if suspected:
        text += f" · 응답 잘림 의심 {suspected}건"
    if stopped:
        text += f" · 한도 중단 기록 {stopped}건"
    return text


def _stats(values):
    known = [v for v in values if v is not None]
    if not known:
        return f"관측 0/{len(values)}건 · 미확인"
    median = statistics.median(known)
    formatted = f"{median:,.1f}".removesuffix(".0")
    return f"관측 {len(known)}/{len(values)}건 · 합계 {sum(known):,} · 중앙값 {formatted}"


def _parts(items, fields):
    """Compact sums with per-counter coverage if missing, including explicit zeroes."""
    parts = []
    for name, label in fields:
        values = [row[name] for row in items if row.get(name) is not None]
        total = f"{sum(values):,}" if values else "미확인"
        if 0 < len(values) < len(items):
            total += f" ({len(values)}/{len(items)}건)"
        parts.append(f"{label} {total}")
    return " · ".join(parts)


def _workers(data):
    """Validate before grouping. A model, role or status from disk is never free-form output."""
    workers = data.get("workers")
    if workers == [] and _number(data.get("worker_calls")) == 0 and data.get("status") in (
            "effort_unavailable", "codex_not_ready", "plus_exhausted", "codex_exhausted", "account_unavailable",
            "invalid_input"):
        return []
    if workers is None and data.get("status") == "started":
        return []
    if not isinstance(workers, list) or not 1 <= len(workers) <= 3:
        raise ValueError
    if "worker_calls" in data and _number(data["worker_calls"]) != len(workers):
        raise ValueError
    rows = []
    seen = set()
    for w in workers:
        account, role, effort = w["account"], w["role"], w["requested_effort"]
        if account in seen or effort not in EFFORTS:
            raise ValueError
        seen.add(account)
        counts = {} if w.get("tokens") is None else w["tokens"]
        if not isinstance(counts, dict):
            raise ValueError
        model = counts.get("model")
        if account == "GPT":
            if (role not in ("analyst", "builder", "optimizer", "peer")
                    or w.get("requested_model") != bridge.routing.MODEL
                    or (counts and model != bridge.routing.MODEL)):
                raise ValueError
            model = bridge.routing.MODEL
        elif account not in ("A", "B") or role not in bridge.ROLES:
            raise ValueError
        elif model not in ("claude-opus-5-6", "claude-opus-5-5", "claude-sonnet-5-6"):
            model = None
        values = {name: _number(counts.get(name)) for name in WORKER_COUNTERS}
        total = None if None in values.values() else sum(values.values())
        notice = w.get("output_notice")
        suspected = notice in bridge.SUSPECTED_TRUNCATION or w.get("status") == "truncation_suspected"
        stopped = notice == "truncated"
        rows.append(dict(account=account, role=role, effort=effort, model=model or "모델 미확인",
                         limit=_number(w.get("max_output")), chars=_number(w.get("answer_chars")),
                         ok=w.get("status") == "ok" and not (stopped or suspected),
                         stopped=stopped, suspected=suspected,
                         over=notice in ("reported_above_request_limit","reported_above_request_limit_and_truncated"),
                         total=total, **values))
    return rows


def _assignment(data, workers):
    """Use dispatched jobs, including unsuccessful ones, instead of Claude plan labels."""
    if not workers:
        if data.get("status") == "codex_exhausted":
            return "Codex 잔량 소진 · 작업자 호출 없음"
        if data.get("status") == "account_unavailable":
            return "Claude 준비 실패 · 작업자 호출 없음"
        if data.get("status") == "invalid_input":
            return "입력 검증 실패 · 작업자 호출 없음"
        if data.get("status") == "plus_exhausted":
            return "ChatGPT Plus 잔량 소진 · 작업자 호출 없음"
        if data.get("status") == "codex_not_ready":
            return "Codex 준비 실패 · 작업자 호출 없음"
        if data.get("status") == "effort_unavailable":
            spec = data.get("astra")
            target = spec.get("target") if isinstance(spec, dict) else None
            label = f"목표 {target}" if target in EFFORTS else "목표 미확인"
            return f"Codex 강도 미지원 · {label} · 작업자 호출 없음"
        if data.get("status") == "started":
            return "작업자 종료 미확인"
        return "배정 미확인"
    gpt = next((w for w in workers if w["account"] == "GPT"), None)
    lead = next((w for w in workers if w["role"] in ("analyst", "builder", "optimizer")), None)
    label = "검토만" if lead is None else ("주 담당 Astra" if lead is gpt else "주 담당 Claude " + lead["account"])
    if not gpt:
        if "skipped_astra" in data:
            reason=data["skipped_astra"]
            if not isinstance(reason,str) or reason not in bridge.SKIP_REASONS:
                return label + " · 검산 생략 사유 미확인"
            return label + f" · 선택 검산 생략 ({reason})"
        return label + (" · GPT 기록 누락" if "astra" in data or data.get("primary") == "astra" else "")
    mode = "peer" if gpt["role"] == "peer" else "primary"
    label += (" · GPT 보조 검산 " if mode == "peer" else " · GPT 주 연구 ") + gpt["effort"]
    spec = data.get("astra")
    if not isinstance(spec, dict):
        return label + " (목표 미기록)"
    target = spec.get("target")
    if (spec.get("mode") != mode or target not in EFFORTS or spec.get("effort") != gpt["effort"]
            or EFFORTS.index(gpt["effort"]) > EFFORTS.index(target)
            or spec.get("limited") is not (target != gpt["effort"])):
        return label + " (강도 기록 불일치)"
    return label + (f" (목표 {target} · 제한)" if spec["limited"] else " (목표 일치)")


def _worker_lines(workers):
    groups = defaultdict(list)
    for w in workers:
        groups[w["account"], w["role"], w["effort"], w["model"], w["limit"]].append(w)
    lines = []
    codex_header = False
    for (account, role, effort, model, limit), items in sorted(groups.items(), key=lambda x: (*x[0][:-1], x[0][-1] or 0)):
        status = f"정상 {sum(w['ok'] for w in items)}/{len(items)}건"
        if account == "GPT":
            if not codex_header:
                lines.append("    Codex · GPT-6.3 Astra")
                codex_header = True
            job = "보조 검산" if role == "peer" else "주 연구"
            lines.append(f"    {job} · {role} · {effort} · {status}")
            suspected = sum(w["suspected"] for w in items)
            if suspected:
                lines.append(f"      응답 잘림 의심 {suspected}건")
        else:
            cap = f"{limit:,}" if limit is not None else "미기록"
            stops = sum(w["stopped"] for w in items)
            suspected = sum(w["suspected"] for w in items)
            over = sum(w["over"] for w in items)
            lines.append(f"    Claude {account} · {role} · {effort} · 요청 상한 {cap} · {status}"
                         f" · 한도 중단 기록 {stops}건 · {model}")
            if suspected or over:
                lines.append(f"      응답 잘림 의심 {suspected}건 · 요청 상한 초과 보고 {over}건")
        parts = _parts(items, (("input", "입력(캐시 제외)"), ("cache_read", "캐시 읽기"),
                               ("cache_write", "캐시 쓰기")))
        lines.append("      전체  " + _stats([w["total"] for w in items]) + " · " + parts)
        output = "      출력 토큰  " + _stats([w["output"] for w in items])
        if any(w["chars"] is not None for w in items):
            output += " · 전달 글자  " + _stats([w["chars"] for w in items])
        lines.append(output)
    return lines


def summary(days=7, *, now=None):
    now = now or dt.datetime.now(UTC)
    root = _root()
    if _linked(root.parent) or _linked(root):
        raise OSError("unsafe usage directory")
    ledgers, bad_ledgers, warnings = _ledgers(now)
    groups = defaultdict(list)
    account_totals = defaultdict(list)
    daily = defaultdict(list)
    recent = []
    peers = []
    invalid = linked = 0
    window = dt.timedelta(days=days)
    for path in root.glob("batch-*.json"):
        batch = path.stem[6:]
        if not re.fullmatch(bridge.BATCH, batch) or batch != batch.lower():
            continue
        try:
            row = _read(path)
            stamp = _validate(row)
            if stamp > now:
                raise ValueError("future date")
        except READ_ERRORS:
            invalid += 1
            continue
        # Pop before the period filter. Both halves of a linked run use the lead timestamp.
        data = {}
        if batch in ledgers and _matches(row, ledgers[batch][1]):
            _, data = ledgers.pop(batch)
        if days and now - stamp > window:
            continue
        workers = []
        route = "배정 미확인"
        if data:
            try:
                workers = _workers(data)
                route = _assignment(data, workers)
                for worker in workers:
                    account_totals[worker["account"]].append(worker["total"])
                linked += 1
            except READ_ERRORS:
                bad_ledgers += 1
        if row.get("study_arm"):
            route="비교시험 "+row["study_arm"]+" · "+route
        lead = row["usage"]["total_tokens"]
        peer = _panel_sample(data) if row["panel"] else None
        if row["panel"]:
            peers.append(peer)
        outcome = row.get("outcome", "unknown")
        if outcome == "complete" and (any(w["suspected"] or w["stopped"] for w in workers)
                                      or peer and (peer["suspected"] or peer["stopped"])):
            outcome = "unverified"
        mode = (row["level"], row["gemini_model"], row["resumed"], row.get("theory", False), row["panel"],
                row["analyst"] or "?", row["critic"] or "?", row.get("accounts", "unknown"),
                row.get("opus", "unknown"), outcome, route)
        groups[mode].append((row["usage"], peer, workers))
        daily[stamp.astimezone().date()].append(lead)
        if now - stamp <= dt.timedelta(hours=5):
            recent.append(lead)
    period = f"최근 {days}일" if days else "전체 기간"
    lines = [f"AI Relay  |  {period} · 실행기 기록 시각 기준"]
    if not groups:
        lines.append("해당 기간에 기록된 실행이 없습니다.")
    else:
        totals = [v for values in daily.values() for v in values]
        lines.append(f"실행기 {len(totals)}건 · 작업자 원장 연결 {linked}건 · 미연결 {len(totals)-linked}건")
        lines.append("기간 전체 총괄  " + _stats(totals))
        if peers:
            lines.append("기간 전체 추가 검산  " + _panel_stats(peers))
        for account, values in sorted(account_totals.items()):
            name = "Codex" if account == "GPT" else f"Claude {account}"
            lines.append(f"기간 전체 {name}  " + _stats(values))
        if recent:
            lines.append(f"최근 5시간 총괄  {_stats(recent)}")
        lines.append("\n일별 총괄 · 현지 시각")
        for date in sorted(daily):
            lines.append(f"  {date}  {_stats(daily[date])}")
        lines.append("\n실행기 · 같은 배치의 Gemini와 작업자별 관측 토큰")
        for mode, samples in sorted(groups.items()):
            level, model, resumed, theory, panel, analysis, review, accounts, opus, outcome, route = mode
            label = model.removeprefix("gemini-4-")
            kind = "독립 문제" if theory else ("이어가기" if resumed else "새 대화")
            account_label = "계정 미확인" if accounts == "unknown" else accounts
            opus_label = {"56":"5.6", "55":"5.5", "mixed":"혼합 설정", "unknown":"미확인"}[opus]
            panel_label = "추가 검산 요청" if panel else "기본"
            lines.append(f"  L{level} · {label} · {kind} · {panel_label} · {OUTCOMES[outcome]} · {route}")
            lines.append(f"    계획  {account_label} · Opus {opus_label} · Claude {analysis}/{review}")
            leads = [s[0] for s in samples]
            lines.append("    Gemini 총괄  " + _stats([v["total_tokens"] for v in leads]))
            if any(v[k] is not None for v in leads for k in COUNTERS[1:]):
                lines.append("      " + _parts(leads, (("input_tokens", "입력"), ("output_tokens", "출력"),
                                                      ("thinking_tokens", "사고"), ("cache_read_tokens", "캐시 읽기"))))
            else:
                lines.append("      세부 토큰 미확인")
            if panel:
                name = "Carbon" if label.startswith("neon") else "Neon"
                lines.append(f"    {name} 검산  {_panel_stats([s[1] for s in samples])}")
            lines.extend(_worker_lines(w for _, _, jobs in samples for w in jobs))
    if invalid:
        lines.append(f"읽을 수 없는 기록 {invalid}건을 제외했습니다.")

    # App and trial batches have no launcher usage file. Do not blend them with linked turns.
    separate = defaultdict(list)
    for stamp, data in ledgers.values():
        if stamp is None:
            bad_ledgers += 1
            continue
        if days and now - stamp > window:
            continue
        try:
            workers = _workers(data)
        except READ_ERRORS:
            bad_ledgers += 1
            continue
        separate[data.get("source", "unknown")].append((data, workers))
    for source, samples in sorted(separate.items()):
        lines.append(f"\n{SOURCES[source]} · 총괄 미연결 {len(samples)}건 · 원장 시작 시각 기준")
        routes = Counter()
        panel_samples = []
        for data, workers in samples:
            status = STATUSES.get(data.get("status"), "상태 미확인")
            peer = _panel_sample(data) if data.get("panel") is True else None
            if peer:
                panel_samples.append(peer)
            if data.get("status") == "ok" and (any(w["suspected"] or w["stopped"] for w in workers)
                                                or peer and (peer["suspected"] or peer["stopped"])):
                status = "미검증"
            routes[_assignment(data, workers), status] += 1
        for (route, status), n in sorted(routes.items()):
            lines.append(f"  {route} · {status} {n}건")
        if panel_samples:
            lines.append("    Gemini 추가 검산  " + _panel_stats(panel_samples))
        lines.extend(_worker_lines(w for _, jobs in samples for w in jobs))
    if bad_ledgers:
        lines.append(f"확인할 수 없는 Codex 또는 Claude 배치 {bad_ledgers}건 제외")
    lines.extend(warnings)
    if groups or separate:
        lines.extend(["", "실패·중단도 관측된 값은 포함합니다. 미확인 값은 합계와 중앙값에서 제외합니다.",
                      "Gemini 총계에 사고·캐시를 더하지 않습니다. 작업자 전체는 입력·출력·캐시 읽기·쓰기 합계입니다.",
                      "전달 글자 수와 토큰은 단위가 다릅니다. 구독 한도 차감량은 별도로 확인하세요."])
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
