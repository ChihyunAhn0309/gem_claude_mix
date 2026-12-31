"""Small local UI strings. Model names and worker text are never instructions here."""
import re

if __package__:
    from . import levels, routing
else:
    import levels
    import routing

POWER = {"low":"Low", "medium":"Medium", "high":"High", "xhigh":"Extra", "max":"Max"}
LABELS = {i: ("XHigh" if row[5]=="xhigh" else POWER[row[5]]) for i,row in levels.PROFILES.items()}
_MODELS = {levels.OPUS:"Opus 5.6", levels.PREVIOUS:"Opus 5.5",
           levels.SONNET:"Sonnet 5.6", routing.MODEL:"Astra"}
_ROLES = {"builder":"주 연구원", "optimizer":"주 연구원", "analyst":"주 연구원",
          "critic":"독립 검증", "tester":"독립 검증", "peer":"추가 검산", "replicator":"추가 검산"}
_MISSING = "미확인"
_MODEL = re.compile(r"gemini(?:[- ]4)?[- ](neon|carbon|helium|hydrogen)"
                    r"(?:(?:[- ](low|medium|high|xhigh|extra|max))|"
                    r" \((low|medium|high|xhigh|extra|max)\))?", re.ASCII | re.I)


def identify(raw):
    """Parse only a trusted host label or CLI model ID, never the question or a persisted plan."""
    m = _MODEL.fullmatch(raw.strip()) if isinstance(raw,str) and len(raw)<=64 else None
    if not m:
        return "unknown", "unknown"
    family=m[1].lower()
    power=(m[2] or m[3] or "unknown").lower()
    if power=="extra":
        power="xhigh"
    if power=="max" or family=="carbon" and power=="xhigh":
        power="unknown"
    return family, power


def normalized(raw):
    family,power=identify(raw)
    if family=="unknown":
        return "unknown"
    return "gemini-"+family+("-"+power if power!="unknown" else "")


def assess(level,raw):
    family,power=identify(raw)
    # Reuse the exact per-family CLI preset. Never equate two models' capabilities.
    target=levels.lead_effort(level,family) if family in ("neon","carbon") else None
    verdict="unknown"
    if target and power in POWER:
        ranks=levels.CLAUDE_EFFORTS
        verdict="match" if power==target else "low" if ranks.index(power)<ranks.index(target) else "high"
    return family,power,target,verdict


def indicator(level,raw):
    family,power,_,verdict=assess(level,raw)
    return f"{level} {family} {power} {verdict}"


def lead_label(raw):
    family,power=identify(raw)
    if family=="unknown":
        return "모델·강도 미확인"
    return f"Gemini {family.title()} "+POWER.get(power,"강도 미확인")


def heading(level,raw):
    family,power,target,verdict=assess(level,raw)
    title=f"[L{level} · {LABELS[level]}] 총괄 {lead_label(raw)}"
    if verdict=="match":
        cap=" (Carbon 상한)" if family=="carbon" and level>=4 else ""
        return title+" · ✓ 총괄 강도 일치"+cap
    if verdict=="unknown":
        return title+" · 강도 비교 불가"
    kind="부족" if verdict=="low" else "과다"
    return title+f" · ⚠ 강도 {kind} (권장 {POWER[target]})"


def instruction(level,raw,only=False):
    line=heading(level,raw)
    if only:
        return f"Reply only '{line}'. No tools or delegation."
    verdict=assess(level,raw)[3]
    warning=""
    if verdict in ("low","high"):
        line,alert=line.split(" · ⚠ ",1)
        warning=f"Show '⚠ {alert}' once before tools. Continue. "
    return (warning+f"Final header '{line}' + current relay_team if present. "
            "Omit for exact formats. ")


def _worker(row,level):
    if not isinstance(row,dict):
        return "참여 미확인"
    role=row.get("role")
    if not isinstance(role,str) or role not in _ROLES:
        return "역할 미확인"
    label=_ROLES[role]
    service=row.get("account")
    is_panel=role=="replicator"
    counts=row.get("tokens")
    model=row.get("requested_model")
    effort=row.get("requested_effort")
    if (row.get("status")!="ok" or row.get("tools_allowed") is not False
            or not isinstance(counts,dict) or not isinstance(model,str) or counts.get("model")!=model
            or not isinstance(effort,str) or effort not in POWER or row.get("output_notice") in
            ("truncated","truncated_suspected","reported_above_request_limit_and_truncated")):
        return label+" 미확인"
    if is_panel:
        family,power=identify(model)
        if (family not in ("neon","carbon") or power!=effort or
                type(counts.get("total")) is not int or counts["total"]<=0):
            return label+" 미확인"
        return label+" "+lead_label(model)
    counters=[counts.get(k) for k in ("input","output","cache_read","cache_write")]
    if any(type(n) is not int or n<0 for n in counters) or not sum(counters):
        return label+" 미확인"
    if service=="GPT":
        owner="opus" if role=="peer" else "astra"
        if (role not in levels.PRIMARY and role!="peer" or model!=routing.MODEL
                or effort!=routing.target(level,owner)):
            return label+" 미확인"
        return label+" Astra "+("XHigh" if effort=="xhigh" else POWER[effort])
    if (service not in ("A","B") or model not in (levels.OPUS,levels.PREVIOUS,levels.SONNET)
            or role=="peer"):
        return label+" 미확인"
    power="XHigh" if effort=="xhigh" else POWER[effort]
    return f"{label} {service} {_MODELS[model]} {power}(지정)"


def participants(data):
    """Summarize the current receipt before MCP counter compaction. Never expand a plan."""
    if not isinstance(data,dict):
        return "참여 미확인"
    level=data.get("level")
    workers=data.get("workers")
    if (type(level) is not int or level not in levels.PROFILES or not isinstance(workers,list)
            or len(workers)>3 or type(data.get("worker_calls")) is not int or len(workers)!=data["worker_calls"]):
        return "참여 미확인"
    if not workers:
        return "작업자 호출 없음"
    lines=[_worker(w,level) for w in workers]
    if data.get("panel") is True:
        lines.append(_worker(data.get("peer"),level))
    if data.get("skipped_astra") and not any(isinstance(w,dict) and w.get("account")=="GPT" for w in workers):
        lines.append("선택 검산 생략")
    if data.get("status")!="ok":
        lines.append("분업 미완료")
    return " · ".join(lines)
