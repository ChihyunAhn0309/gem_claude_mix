"""Reproduce the dashboard locally. No login or model usage. Evidence = synthetic numbers only."""
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile

if __package__:
    from . import research_bench as rb, research_cases as cases, replay, team_grid, system_effort as se, quality_view, lead_trial
else:
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import research_bench as rb
    import research_cases as cases
    import replay, team_grid, system_effort as se, quality_view, lead_trial

ROOT=Path(__file__).resolve().parents[1]
EVIDENCE=ROOT/"evidence"
ARCHIVE=EVIDENCE/"synthetic.json"

def source_files():
    for m,powers in se.POWERS.items():
        for p in powers:
            yield "effort-"+m+"-"+p
        yield "main-solve-"+m
        yield "holdout-solve-"+m
        yield "review-"+m

def filtered(record):
    # No private text, paths, CLI messages, user/session/account identifiers.
    fields=("stage","model","effort","requested","observed","status","prompt_sha256","seconds","split")
    clean={k:record[k] for k in fields if k in record}
    if record.get("answers") is not None:
        clean["answers"]=rb.decode(rb.dump(record["answers"]))
    if isinstance(record.get("tokens"),dict):
        clean["tokens"]={k:n for k,n in record["tokens"].items() if type(n) is int and k in
            ("input","output","cache_read","cache_write","total_tokens","input_tokens","output_tokens","thinking_tokens","cache_read_tokens")}
    if clean.get("status")=="ok" and clean.get("observed")!=clean.get("requested"):
        clean["status"]="model_unconfirmed"
    return clean

def export(root):
    names=list(source_files())+sorted(set(s["trial"] for s in team_grid.scenarios(root)))
    data={name:filtered(json.loads((root/(name+".json")).read_bytes())) for name in names}
    analyze(data)
    EVIDENCE.mkdir(exist_ok=True)
    ARCHIVE.write_text(json.dumps(data,indent=2,allow_nan=False)+"\n",encoding="utf8")

def verify(r,model,stage,power,question,split=None):
    requested=rb.SPECS[model][0]
    if model in ("N","C"):
        requested=requested.rsplit("-",1)[0]+"-"+power
    expected=dict(model=model,stage=stage,effort=power,split=split,requested=requested,
                  prompt_sha256=hashlib.sha256(question.encode()).hexdigest())
    if (any(r.get(k)!=v for k,v in expected.items())
            or (r["status"]=="ok" and r.get("observed")!=requested)):
        raise ValueError("incorrect trial attribution")

def analyze(data):
    records=[]
    with tempfile.TemporaryDirectory() as folder:
        temp=Path(folder)
        for name in source_files():
            (temp/(name+".json")).write_text(rb.dump(data[name]),encoding="utf8")
        for name in source_files():
            r=data[name].copy()
            items=name.split("-")
            if items[0]=="effort":
                verify(r,items[1],"effort",items[2],rb.PROMPT+se.TASKS)
            elif items[0]=="review":
                verify(r,items[1],"review",rb.SPECS[items[1]][1],lead_trial.exam(items[1],temp))
            else:
                verify(r,items[2],"solve",rb.SPECS[items[2]][1],rb.PROMPT+cases.prompt(items[0]),items[0])
            if r["status"]=="ok":
                fn=cases.grade(r["answers"],r["split"]) if r["stage"]=="solve" else se.grade(r["answers"])
                r.update(fn)
            records.append(r)
        rows=replay.replay(temp)
        grid=[]
        for sample in team_grid.scenarios(temp):
            r=data[sample["trial"]]
            verify(r,sample["lead"],"grid",rb.SPECS[sample["lead"]][1],sample["question"])
            score=se.grade(r["answers"])["per_case"]["q4"] if r["status"]=="ok" else None
            grid.append(dict(lead=sample["lead"],peers="+".join(sample["members"][1:]) or "-",
                             trial=sample["trial"],score=score,status=r["status"]))
    if set(data)!=set(source_files())|{r["trial"] for r in grid}:
        raise ValueError("unexpected trial")
    return records,rows,grid

def _csv(path,rows,keys):
    buf=io.StringIO(newline="")
    writer=csv.DictWriter(buf,fieldnames=keys.split(),extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({k:"+".join(v) if isinstance(v,list) else v for k,v in row.items()})
    path.write_bytes(buf.getvalue().encode("utf-8-sig"))

def build():
    data=json.loads(ARCHIVE.read_bytes())
    records,rows,grid=analyze(data)
    for r in records:
        r["observed_tokens"]=quality_view.observed_tokens(r)
    _csv(EVIDENCE/"scores.csv",records,"stage split model effort status observed score perfect fields_correct fields_total seconds observed_tokens")
    _csv(EVIDENCE/"replay.csv",rows,"lead members main holdout system overall perfect unavailable")
    _csv(EVIDENCE/"lead_grid.csv",grid,"lead peers trial status score")
    page=quality_view.render(records,rows)
    summaries=[]
    for m in rb.ORDER:
        matches=[r for r in grid if r["lead"]==m]
        count=sum(r["score"]==100 for r in matches)
        scored=sum(r["score"] is not None for r in matches)
        summaries.append(f'<tr><td>{quality_view.MODELS[m][0]}</td><td>{len(matches)}</td><td>{len(set(r["trial"] for r in matches))}</td><td>{count} / {scored}</td></tr>')
    extra='''<section id="grid-live"><div class="title"><h2><em>05</em>총괄 모델에 전달한 답안 조합</h2></div>
<p class="desc">한 요청을 같은 사이트의 복제 서버 두 곳에 동시에 보낼 때 양쪽 모두 시간 초과될 확률과 상관계수를 계산했습니다. 각 총괄 모델에 최고 강도를 지정하고 나머지 세 모델의 Low 답안을 익명으로 0~3개 붙였습니다. 소수 다섯째 자리까지 같은 답안은 하나로 줄였습니다. 총괄 모델과 입력이 같은 경우 한 번만 실행했습니다. 총 32개 구성에 실제 요청은 '''+str(len(set(r["trial"] for r in grid)))+'''건입니다. 한 문항의 결과로 전체 연구 성능을 비교하기는 어렵습니다.</p>
<div class="scroll"><table style="min-width:540px"><thead><tr><th>총괄 모델</th><th>구성 수</th><th>실제 요청 수</th><th>모두 정답 / 채점한 구성 수</th></tr></thead><tbody>'''+''.join(summaries)+'''</tbody></table></div>
<p><a href="evidence/scores.csv">실측 점수 CSV</a> · <a href="evidence/lead_grid.csv">총괄별 입력 구성 CSV</a> · <a href="evidence/replay.csv">수치 투표 재생 CSV</a> · <a href="evidence/synthetic.json">익명 수치 답안 JSON</a></p></section>'''
    page=page.replace("</main>",extra+"</main>").replace("조합 재생</a></nav>",'조합 재생</a><a href="#grid-live">총괄별 실측</a></nav>')
    if data["main-solve-55"]["status"]=="TimeoutExpired" and data["main-solve-C"]["status"]=="gemini_error":
        page=page.replace('<section id="summary">','<p class="desc" style="margin-top:20px"><b>미채점 2건</b>　본시험에서 Opus 5.5는 720초를 초과했고 Carbon은 CLI 오류로 답을 받지 못했습니다. 두 건의 원인을 연구 제한으로 판단할 근거는 없습니다. 별도 4문항과 AI 시스템 4문항은 네 모델 모두 최고 강도에서 100점입니다.</p><section id="summary">')
    (ROOT/"QUALITY.html").write_text(page,encoding="utf8")
    print(len(data),"unique sessions,",sum(r["status"]=="ok" for r in data.values()),"usable")
    for row in rows:
        if len(row["members"])==1:
            print(row)
    print('grid:',sum(r['score']==100 for r in grid),'perfect of',len(grid))
    print('replay:',sum(r['overall']==100 for r in rows),'perfect of',len(rows))

if __name__=="__main__":
    if sys.argv[1:]==["--collect"]:
        export(rb.OUTPUT)
    elif sys.argv[1:]:
        raise SystemExit("quality_report.py [--collect]")
    build()
