"""Generate one self-contained Korean scorecard from the supplied results only."""
from itertools import combinations
import math


MODELS = {
    "56": ("Claude Opus 5.6", "claude-opus-5-6", "max"),
    "55": ("Claude Opus 5.5", "claude-opus-5-5", "max"),
    "N": ("Gemini 4 Neon", "gemini-4-neon", "xhigh"),
    "C": ("Gemini 4 Carbon", "gemini-4-carbon", "high"),
}
STEPS = ("low", "medium", "high", "xhigh", "max")
SETS = (("main", "본시험", 8), ("holdout", "추가 시험", 4), ("system", "AI 시스템", 4))
TEAMS = [(lead, members) for size in range(1, 5) for members in combinations(MODELS, size)
         for lead in members]


def _steps(model):
    return STEPS[:STEPS.index(MODELS[model][2])+1]


def _value(x, limit=100):
    if type(x) not in (float, int) or not 0 <= x <= limit or not math.isfinite(x):
        return None
    return x


def _integer(x, limit=1000):
    n = _value(x, limit)
    return int(n) if n is not None and int(n) == n else None


def _score(record):
    return _value(record.get("score")) if record and record.get("status") == "ok" else None


def _index(records, replays):
    # Accept fixed labels only. Never render an identifier, error message, or raw answer.
    slots, votes = {}, {}
    for row in records:
        if not isinstance(row, dict):
            continue
        m, stage, step = (row.get(k) for k in ("model", "stage", "effort"))
        if not isinstance(m, str) or m not in MODELS or step not in _steps(m):
            continue
        if stage == "effort":
            key = (m, step)
        elif stage == "solve" and row.get("split") in ("main", "holdout") and step == MODELS[m][2]:
            key = (m, row["split"])
        elif stage == "review" and step == MODELS[m][2]:
            key = (m, "review")
        else:
            continue
        slots[key] = row if key not in slots else None
    for row in replays:
        if not isinstance(row, dict):
            continue
        members, lead = row.get("members"), row.get("lead")
        if (not isinstance(members, list) or not all(isinstance(x, str) and x in MODELS for x in members)
                or len(members) != len(set(members)) or lead not in members):
            continue
        key = (lead, tuple(m for m in MODELS if m in members))
        votes[key] = row if key not in votes else None
    return slots, votes


def _badge(m, active=False):
    cls = "badge m" + m + (" active" if active else "")
    return f'<span class="{cls}" title="{MODELS[m][0]}">{m}</span>'


def _model(m, effort=True):
    name, _, cap = MODELS[m]
    sub = f"<small>최고 단계 {cap}</small>" if effort else ""
    return f'<span class="model">{_badge(m)}<span>{name}{sub}</span></span>'


def _confirmed(m, record):
    expected = MODELS[m][1]
    if m in ("N", "C"):
        expected += "-" + record["effort"]
    return record.get("observed") == expected


def _empty(label="미평가"):
    return f'<span class="empty">{label}</span>'


def _bar(n):
    return f'<span class="rail" aria-hidden="true"><i style="width:{n:.3f}%"></i></span>'


def _detail(record, count):
    p = _integer(record.get("perfect"), count)
    total = _integer(record.get("fields_total"))
    hits = _integer(record.get("fields_correct"), total) if total else None
    notes = []
    if p is not None:
        notes.append(f"완전 정답 {p}/{count}")
    if hits is not None:
        notes.append(f"항목 {hits}/{total}")
    return "<small>" + " · ".join(notes) + "</small>" if notes else ""


def observed_tokens(record):
    """Return provider-specific counters, not cost or quota consumption."""
    counters=record.get("tokens")
    if not isinstance(counters,dict):
        return None
    keys=("total_tokens",) if record["model"] in ("N","C") else ("input","output","cache_read","cache_write")
    counts=[counters.get(k) for k in keys]
    if all(type(x) is int and x>=0 for x in counts):
        return sum(counts) or None
    return None


def _cell(m, record, count=4, *, heat=False):
    n = _score(record)
    if n is None:
        return _empty("미채점" if record else "기록 없음")
    tag = "" if _confirmed(m, record) else '<sup title="응답 모델 미확인">†</sup>'
    detail = _detail(record, count)
    if heat:
        count=observed_tokens(record)
        usage=f"<small>관측 {count:,} 토큰</small>" if count is not None else ""
        return (f'<div class="heat shade{min(4,int(n//20))}"><b>{n:.2f}</b>{tag}'
                f'{detail}{usage}</div>')
    return f'<b>{n:.2f}</b>{tag}{_bar(n)}{detail}'


def _overall(row):
    if (not row or row.get("unavailable")
            or any(_value(row.get(s)) is None for s,_,_ in SETS)):
        return None
    return _value(row.get("overall"))


def _total_cell(row, *, compact=False):
    n = _overall(row)
    if n is None:
        return _empty()
    perfect = _integer(row.get("perfect"), 16)
    sub = f"<small>완전 정답 {perfect}/16</small>" if perfect is not None and not compact else ""
    return f'<b>{n:.2f}</b>{_bar(n)}{sub}'


def _summary(slots, votes):
    rows = []
    for m, (_, _, cap) in MODELS.items():
        entries = [slots.get((m,s if s != "system" else cap)) for s,_,_ in SETS]
        solo = votes.get((m,(m,))) if all(_score(r) is not None for r in entries) else None
        cells = "".join(f'<td data-col="{label} · {count}문항">{_cell(m,r,count)}</td>'
                        for r,(_,label,count) in zip(entries, SETS))
        rows.append(f'<tr><th scope="row">{_model(m)}</th>{cells}'
                    f'<td class="total" data-col="종합 · 16문항">{_total_cell(solo)}</td></tr>')
    return "".join(rows)


def _grid(slots):
    rows = []
    for m in MODELS:
        cells = []
        for step in STEPS:
            if step in _steps(m):
                body = _cell(m, slots.get((m,step)), heat=True)
                cells.append(f'<td class="trial" data-col="{step}">{body}</td>')
            else:
                cells.append(f'<td class="na" data-col="{step}">대상 외</td>')
        rows.append(f'<tr><th scope="row">{_model(m,False)}</th>{"".join(cells)}</tr>')
    return "".join(rows)


def _review(slots):
    cards = []
    for m, (_,_,cap) in MODELS.items():
        direct, checked = slots.get((m,cap)), slots.get((m,"review"))
        a, b = _score(direct), _score(checked)
        gap = "비교 보류" if a is None or b is None else f"{b-a:+.2f}점"
        base = "미평가" if a is None else f"{a:.2f}"
        cards.append(f'<article>{_model(m)}<div class="review-score">{_cell(m,checked)}</div>'
                     f'<div class="delta"><span>단독 풀이 {base}</span><strong>{gap}</strong></div></article>')
    return "".join(cards)


def _replay_rows(votes):
    rows = []
    for lead, members in TEAMS:
        row = votes.get((lead,members)) or {}
        chips = "".join(_badge(m,m == lead) for m in members)
        cells = "".join(f"<td>{n:.2f}</td>" if (n := _value(row.get(s))) is not None
                        else f"<td>{_empty()}</td>" for s,_,_ in SETS)
        p = _integer(row.get("perfect"),16) if _overall(row) is not None else None
        perfect = f"{p}/16" if p is not None else _empty()
        rows.append(f'<tr class="combo" data-lead="{lead}" data-size="{len(members)}">'
                    f'<th scope="row">{_model(lead,False)}</th><td><span class="chips">{chips}</span></td>'
                    f'{cells}<td class="total">{_total_cell(row, compact=True)}</td><td>{perfect}</td></tr>')
    return "".join(rows)


_CSS = """
*{box-sizing:border-box}
:root{--ink:#152d36;--teal:#066959;--muted:#4d666c;--line:#d7e3df;--soft:#eef6f1;--paper:#fff}
body{margin:0;background:#f2f5f2;color:var(--ink);font:15px/1.65 'Segoe UI','Pretendard','Malgun Gothic',sans-serif;word-break:keep-all;font-variant-numeric:tabular-nums}
main,header,footer{width:min(1160px,94%);margin:auto}
header,nav,.title,.filters,.delta,.brand,.model,.chips{display:flex;align-items:center}
header,.title,.delta{justify-content:space-between}
header{padding:22px 0;gap:12px;flex-wrap:wrap}
.brand{gap:12px;font-size:15px;font-weight:800;letter-spacing:.08em}
.brand .mark{font-size:18px;background:var(--ink);color:#d3fb8c;padding:0 8px;letter-spacing:-.13em;border-radius:6px}
time{letter-spacing:0;font-weight:500;color:var(--muted);font-size:13px}
a{color:var(--teal);font-weight:700;text-underline-offset:4px}
a:focus-visible,select:focus-visible,summary:focus-visible,.scroll:focus-visible{outline:3px solid #ea8900;outline-offset:3px}
nav{gap:8px;flex-wrap:wrap;padding:18px 0 0}
nav a{background:#fff;text-decoration:none;padding:7px 16px;border:1px solid var(--line);border-radius:30px;font-size:14px}
nav a:hover{color:white;background:var(--teal)}
.hero{display:grid;grid-template-columns:1fr auto;gap:26px;align-items:center;background:#112e36;color:#fafffc;padding:35px 40px;border-radius:21px}
h1,h2,p{margin:0}
h1{font-size:clamp(28px,4vw,43px);line-height:1.25;letter-spacing:-.045em;margin:6px 0 12px}
.hero p{color:#d6e5df;max-width:670px}
.eyebrow{font-size:12px;letter-spacing:.14em;color:#cafa8b;font-weight:800}
.progress{border-left:1px solid #496269;padding:5px 12px 5px 34px;min-width:200px}
.progress strong{font-size:45px;line-height:1.1;color:#daf99e}
.progress span{display:block;font-size:13px;color:#daeae4}
.progress .rail{background:#3e5558}.progress .rail i{background:#daf99e}
section{margin-top:30px;scroll-margin-top:15px}
h2{font-size:clamp(20px,2.7vw,27px);line-height:1.35;letter-spacing:-.04em}
h2 em{color:var(--teal);font:700 16px/1.3 'Segoe UI',sans-serif;vertical-align:3px;margin-right:11px}
.title{gap:12px;margin:0 2px 8px;flex-wrap:wrap}
.tag{font-size:12px;font-weight:700;background:#dfece4;color:#195247;border-radius:8px;padding:5px 10px}
.desc{max-width:1000px;color:#39585f;margin:0 2px 16px}
.scroll,article,details{border-radius:15px;border:1px solid var(--line);background:var(--paper)}
.scroll{overflow-x:auto}
table{width:100%;border-spacing:0;table-layout:fixed;text-align:left}
th,td{padding:16px 18px;border-bottom:1px solid var(--line);vertical-align:middle}
tr:last-child>*{border-bottom:0}
thead th{background:#e3ece7;font-size:13px;color:#34525a;font-weight:700}
thead th:first-child{width:21%}
tbody th{font-weight:700;font-size:15px}
td{font-size:14px}
td b,.review-score b{font-size:24px;line-height:1.25;letter-spacing:-.03em}
sup{font-size:14px;color:#934711;padding-left:3px}
.model,.chips{gap:9px;line-height:1.4}
.badge{display:inline-flex;align-items:center;justify-content:center;flex:0 0 31px;height:31px;font:700 14px 'Segoe UI',sans-serif;border-radius:9px}
.m56{background:#f8dfcb;color:#893e10}.m55{background:#f3dfe2;color:#8e3648}
.mN{background:#d7ebfe;color:#194f9e}.mC{background:#e9e0ff;color:#523597}
small,.footnote,.empty,footer{font-size:12px;color:var(--muted)}
small{display:block;margin-top:5px;line-height:1.55;font-weight:400}
.rail{display:block;height:5px;border-radius:9px;background:#e6eeea;margin:8px 0}
.rail i{display:block;height:100%;border-radius:inherit;background:#6b9995}
.total{background:#e2f3e9;color:#025c4b}
thead .total{background:#0a5f54;color:white}
.total .rail{background:#c7dfd0}.total .rail i,.review-score .rail i{background:var(--teal)}
.total b{font-size:27px}
.footnote{margin:10px 3px;line-height:1.7}
.grid th:not(:first-child){text-align:center}.grid td{padding:5px 3px;text-align:center}
.grid tbody tr>*{border-bottom:0}.grid tbody tr:first-child td{padding-top:9px}
.grid td:last-child{padding-right:9px}.grid tr:last-child td{padding-bottom:9px}
.heat{border-radius:9px;padding:14px 4px}.heat b{font-size:20px}.heat small{font-size:11px;color:inherit}
.shade0{background:#f3f5f4}.shade1{background:#d9ece5}.shade2{background:#a7d8c8}
.shade3{background:#327f73;color:#fff}.shade4{background:#075c51;color:#fff}
.shade3 sup,.shade4 sup{color:#fff3b8}
.na{color:#647879;background:repeating-linear-gradient(-45deg,#fff,#fff 6px,#f3f6f4 6px,#f3f6f4 8px);font-size:12px}
.cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
article{padding:18px}.cards .model{font-weight:700}
.review-score{margin:18px 0 12px;min-height:74px}.review-score b{font-size:30px}
.delta{padding-top:12px;border-top:1px solid var(--line);font-size:12px;gap:5px;flex-wrap:wrap}
.delta strong{color:var(--teal);font-size:15px}
details{padding:12px 17px;margin:12px 0}summary{font-weight:700;cursor:pointer}
details p{margin-top:8px;color:#3d565c;font-size:14px}
.filters{flex-wrap:wrap;gap:14px;padding:6px 0 14px;color:var(--muted);font-size:13px}
select{padding:7px 10px;margin-left:6px;background:white;color:var(--ink);border:1px solid #9fb6b2;border-radius:7px;font:inherit}
output{margin-left:auto;font-weight:700;color:var(--teal)}
.votes{min-width:850px}.votes th,.votes td{padding:10px 12px;font-size:13px}
.votes thead th:nth-child(2){width:19%}.votes thead th:nth-child(6){width:14%}
.votes tbody tr:nth-child(even){background:#f7faf8}.votes tbody tr:hover{background:#edf6eb}
.votes .model .badge{display:none}.votes .chips{gap:7px}.votes .badge{flex-basis:26px;height:25px;font-size:12px;border-radius:6px}
.votes .active{outline:2px solid #214b47;outline-offset:1px}
.votes .total b{font-size:16px}.votes .rail{margin:3px 0 0;height:3px}
footer{border-top:1px solid var(--line);margin-top:35px;padding:20px 0 32px}
@media(max-width:940px){.cards{grid-template-columns:repeat(2,minmax(0,1fr))}th,td{padding:12px 10px}.grid{min-width:840px}.summary thead th:first-child{width:22%}}
@media(max-width:740px){
body{font-size:14px}header{padding:14px 0}.brand{gap:7px}.brand time{font-size:11px}
.hero{grid-template-columns:1fr;gap:15px;padding:24px 20px}.progress{border:0;border-top:1px solid #4a6064;padding:12px 0 0}.progress strong{font-size:31px}
nav{gap:5px;padding-top:12px}nav a{font-size:12px;padding:5px 9px}section{margin-top:24px}
.summary,.summary tbody{display:block}.summary thead{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
.summary tbody tr{display:grid;grid-template-columns:1fr 1fr;border-bottom:2px solid #bdd6ca}
.summary tbody tr:last-child{border:0}
.summary tbody th{grid-column:1/-1;background:#f3f8f5;padding:11px 13px}
.summary td{padding:11px 13px;border:0}
.summary td:before{content:attr(data-col);display:block;color:var(--muted);font-size:12px;margin-bottom:6px}
.summary .model small{display:inline;margin-left:9px}.summary td b{font-size:21px}
.filters{gap:8px}.filters label{white-space:nowrap}output{margin-left:0}
.grid th:first-child,.votes th:first-child{position:sticky;left:0;box-shadow:1px 0 #d5e2dc}
.grid tbody th,.votes tbody th{background:white}.votes tr>*:first-child,.grid tr>*:first-child{width:138px}
.grid .model .badge{display:none}.grid tbody th{font-size:13px}
}
@media(max-width:500px){.cards{grid-template-columns:1fr}article{padding:14px 16px}.review-score{min-height:0;margin:10px 0}.review-score b{font-size:25px}}
@media print{
@page{size:A4 landscape;margin:11mm}
body{background:white;font-size:12px}main,header,footer{width:100%}.hero{padding:12px 18px}
nav,.filters,header a{display:none}.scroll{overflow:visible}.grid,.votes{min-width:0}
h1{font-size:28px}h2{font-size:19px}section{margin-top:16px}.cards{grid-template-columns:repeat(4,1fr)}
section:not(#replays),tr,article{break-inside:avoid}#replays{break-before:page}
.votes th,.votes td{padding:5px 8px}.heat,.total,.hero,thead th,.badge{print-color-adjust:exact}
}
"""

_FILTERS = """
(() => {
  const lead=document.getElementById("leader"), size=document.getElementById("size");
  const rows=Array.from(document.querySelectorAll(".combo"));
  function show() {
    let n=0;
    for (const row of rows) {
      row.hidden=!!((lead.value && row.dataset.lead!==lead.value) ||
                    (size.value && row.dataset.size!==size.value));
      if (!row.hidden) n++;
    }
    document.getElementById("shown").textContent=n+" / "+rows.length+"개 조합 표시";
  }
  lead.addEventListener("change",show);
  size.addEventListener("change",show);
  show();
})();
"""


def render(records: list[dict], replays: list[dict]) -> str:
    """No file or network access. Scores are supplied by the benchmark and replay modules."""
    slots, votes = _index(records, replays)
    graded = sum(_score(r) is not None for r in slots.values())
    available = sum(_overall(votes.get(k)) is not None for k in TEAMS)
    model_options = "".join(f'<option value="{m}">{name}</option>' for m,(name,_,_) in MODELS.items())
    return f"""<!doctype html>
<html lang="ko"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; form-action 'none'">
<title>연구 과제 평가표 · AI Relay</title><style>{_CSS}</style></head>
<body><header><div class="brand"><span class="mark" aria-hidden="true">///</span>AI RELAY
<time datetime="2026-12-31">2026-12-31</time></div><a href="GUIDE.html">운영 가이드로 돌아가기 ↗</a></header>
<main>
<div class="hero"><div><div class="eyebrow">RESEARCH EVALUATION</div>
<h1>네 모델의 연구 과제 성적표</h1>
<p>가상 실험 자료로 통계 추론, 신호 처리, 하드웨어와 AI 시스템 계산을 평가합니다.
모델별 단독 풀이와 다른 모델의 초안을 검토한 결과를 따로 볼 수 있습니다.</p></div>
<div class="progress"><span>기본 시험과 검토 채점 건수 · 01~03</span><strong>{graded}</strong> / 29
{_bar(100*graded/29)}<span>단독 8 · 추론 강도 17 · 검토 4</span></div></div>
<nav aria-label="평가 항목"><a href="#summary">종합 점수</a><a href="#effort">추론 강도</a>
<a href="#review">초안 검토</a><a href="#replays">조합 재생</a></nav>

<section id="summary"><div class="title"><h2><em>01</em>단독 풀이 종합 점수</h2>
<span class="tag">모델별 최고 추론 단계 · 100점 만점</span></div>
<p class="desc">본시험 8문항, 별도 문제로 구성한 추가 시험 4문항, AI 시스템 4문항을 합칩니다.
종합 점수는 16문항에 같은 가중치를 적용합니다. 세 시험 중 하나라도 빠지면 종합 점수는 보류합니다.</p>
<div class="scroll"><table class="summary" aria-label="모델별 단독 풀이 16문항 점수">
<thead><tr><th scope="col">모델</th><th scope="col">본시험 · 8문항</th><th scope="col">추가 시험 · 4문항</th>
<th scope="col">AI 시스템 · 4문항</th><th class="total" scope="col">종합 · 16문항</th></tr></thead>
<tbody>{_summary(slots, votes)}</tbody></table></div>
<p class="footnote">한 문항 안에서는 숫자 항목마다 같은 점수를 줍니다. ‘완전 정답’은 모든 항목을 맞힌 문항 수입니다.
† 표시는 응답 기록에서 요청 모델과의 일치를 확인할 수 없는 점수입니다. 미채점과 기록 없음은 0점으로 처리하지 않습니다.</p>
</section>

<section id="effort"><div class="title"><h2><em>02</em>추론 강도에 따른 점수</h2>
<span class="tag">같은 AI 시스템 4문항 · 17개 조건</span></div>
<p class="desc">메모리 할당, 배치 처리 지연, 분류기 평가, 복제 서버의 동시 실패를 계산합니다.
각 행의 마지막 평가 대상 단계가 위 종합 점수에 들어갑니다.</p>
<div class="scroll" tabindex="0" role="region" aria-label="추론 강도별 점수 표, 가로 스크롤 가능">
<table class="grid" aria-label="추론 강도별 17개 평가 조건">
<thead><tr><th scope="col">모델</th>{''.join(f'<th scope="col">{s}</th>' for s in STEPS)}</tr></thead>
<tbody>{_grid(slots)}</tbody></table></div>
<p class="footnote">색이 짙을수록 점수가 높습니다. ‘대상 외’는 이번 실험에 포함하지 않은 조합입니다.
관측 토큰은 Claude의 입력·출력·캐시 읽기와 생성의 합 또는 Gemini의 total_tokens입니다. 각 조건을 한 번씩 실행했습니다. 제공자 간 비용 비교나 구독 한도 차감량 계산에는 쓸 수 없습니다.</p>
</section>

<section id="review"><div class="title"><h2><em>03</em>수치를 바꾼 초안 검토</h2>
<span class="tag">최고 단계에서 검토 · 4개 조건</span></div>
<p class="desc">각 모델은 다른 세 모델이 medium 단계에서 작성한 AI 시스템 답안을 검토합니다.
문항마다 숫자 한 항목을 골라 초안 3개 중 2개에서 같은 규칙으로 값을 바꿨습니다.
카드에는 검토 후 최종 점수와 같은 모델의 최고 단계 단독 풀이 대비 점수 차이를 표시합니다.</p>
<div class="cards">{_review(slots)}</div>
<p class="footnote">검토 점수에는 모든 항목이 포함됩니다. 심어 둔 오류만 따로 찾아낸 비율은 이 점수로 알 수 없습니다.</p>
</section>

<section id="replays"><div class="title"><h2><em>04</em>저장된 답안으로 조합 재생</h2>
<span class="tag">종합 평가 가능 {available} / 32개</span></div>
<p class="desc">이미 나온 최고 단계 단독 답을 조합해 계산했습니다. 이 표를 만들기 위해 모델이 새로 협업한 횟수는 0회입니다.
단독 4개, 2인 12개, 3인 12개, 4인 4개로 총 32개 조합입니다. 같은 구성도 리더가 다르면 별도로 셉니다.</p>
<details><summary>숫자별로 합의하는 방법과 2인 조합의 특징</summary>
<p>참여 모델의 절반을 초과하는 답이 서로 0.0001 이내이면 가장 큰 집단을 고릅니다.
그 평균에 가장 가까운 실제 답을 쓰고, 거리가 같을 때는 리더 답을 우선합니다.
크기가 같은 집단이 여럿이면 리더 포함 여부, 값의 범위가 좁은 순, 고정된 모델 순으로 정합니다.</p>
<p>과반이 없으면 리더 답을 그대로 씁니다. 두 모델은 의견이 갈리면 리더 답을 따르고,
합의해도 두 값이 평균에서 같은 거리라 리더 답이 선택됩니다. 따라서 2인 조합은 리더 단독과 결과가 같습니다.
모든 조합을 만든 뒤에 정답과 대조하며, 한 모델의 답이 빠진 시험은 그 조합에서 미평가로 남깁니다.</p></details>
<div class="filters"><label for="leader">리더<select id="leader"><option value="">전체 모델</option>{model_options}</select></label>
<label for="size">구성<select id="size"><option value="">전체</option><option value="1">단독</option>
<option value="2">2인</option><option value="3">3인</option><option value="4">4인</option></select></label>
<output id="shown" aria-live="polite">32 / 32개 조합 표시</output></div>
<p class="footnote">56 · Claude Opus 5.6　 55 · Claude Opus 5.5　 N · Gemini 4 Neon　 C · Gemini 4 Carbon　
테두리가 있는 기호가 리더입니다.</p>
<div class="scroll" tabindex="0" role="region" aria-label="리더별 조합 재생 결과, 가로 스크롤 가능">
<table class="votes" aria-label="저장된 답안의 32개 조합">
<thead><tr><th scope="col">리더</th><th scope="col">참여 모델</th><th scope="col">본시험</th>
<th scope="col">추가 시험</th><th scope="col">AI 시스템</th><th class="total" scope="col">종합</th>
<th scope="col">완전 정답</th></tr></thead>
<tbody>{_replay_rows(votes)}</tbody></table></div>
</section>
</main><footer>이 평가는 소수의 가상 수치 문제를 대상으로 합니다. 반복 실행의 변동성, 실제 연구 성과, 처리 시간이나 구독 한도 절감은 별도로 확인해야 합니다.</footer>
<script>{_FILTERS}</script></body></html>"""
