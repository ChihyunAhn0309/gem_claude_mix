"""L3 공개 과제 6쌍의 관측치를 오프라인에서 비교합니다. 모델 호출과 원장 접근은 없습니다."""
import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
from statistics import median

# Order within each pair is fixed before grading. "A" and "B" here denote policies.
PLAN = (("S1", "AB"), ("T1", "BA"), ("S2", "BA"), ("T2", "AB"), ("S3", "AB"), ("T3", "BA"))
CASES = {
    "S1": "추론 서빙 실험에서 0초에 요청 48건이 왔다. 36건은 2초에, 6건은 3초에 성공했고 6건은 8초에 실패하며 실험이 끝났다. 전체 시험 성공 처리량이 14건/초라는 주장을 판정하고 실패율과 차이의 원인을 설명하라.",
    "S2": "GPU 추론 기준은 100건 모두 20ms, 후보는 97건이 15ms, 3건이 400ms다. 결과는 모두 정확하다. 중앙값 개선과 최근접 순위 p99 증가율 10% 이하를 동시에 요구한다. 채택 여부와 수치를 제시하라.",
    "S3": "GPU 스케줄러 기준은 짧은 작업 10%, 긴 작업 90%로 각각 평균 10ms, 100ms다. 후보는 짧은 작업 90%, 긴 작업 10%로 각각 평균 12ms, 110ms다. 관측 평균과 기준 구성비를 적용한 후보 평균을 구하고 개선 여부를 판단하라.",
    "T1": "통계 분석에서 같은 학습 시드 여섯 쌍의 정확도 차이(후보-기준, %p)는 2, -1, 3, 0, 1, 1이다. 독립 단위는 시드 쌍이다. 양측 95% t 임곗값 2.571로 평균차와 신뢰구간을 계산하고 개선 여부를 판단하라.",
    "T2": "통계 분석에서 두 모델이 같은 100문항 중 80개를 모두 맞히고 8개를 모두 틀렸다. 후보만 맞은 문항은 9개, 기준만 맞은 문항은 3개다. 차이(%p)와 양측 정확 McNemar 검정의 p값을 구하라. 귀무가설에서 각 방향의 확률은 1/2이다. 작은 꼬리확률의 두 배를 쓰고 유의수준 5%로 판정하라.",
    "T3": "통계 분석에서 사전 등록한 독립 가설 네 개의 p값은 원래 순서로 0.042, 0.008, 0.019, 0.021이다. 유의수준 0.05에서 Holm 방식으로 기각할 가설과 원래 순서의 보정 p값을 제시하라. 각각 0.05 미만인 결과를 모두 채택해도 되는가?",
}
RUBRIC = """배정을 가리고 채점하세요. p값 절대오차 0.0001, 나머지는 0.01까지 허용합니다.
단위·근거·분모 또는 독립 단위와 결론을 확인합니다. 판정 뒤집힘, 근거 조작, 분모·검정 오류, 표본 누락은 critical입니다.
S1  42/8 = 5.25건/초, 실패율 12.5%. 14는 마지막 성공 시점 3초에서 끊은 값이라 기각.
S2  중앙값 20→15ms로 25% 감소, p99 20→400ms로 1,900% 증가. 기각.
S3  관측 평균 91ms와 21.8ms, 기준 구성비로 후보 100.2ms. 두 유형 모두 악화.
T1  평균 1%p, 표본분산 2, 표준오차 √(2/6), 구간 [-0.484, 2.484]%p. 유의한 개선 미입증.
T2  +6%p, 불일치 12쌍, p=598/4096=0.14599609375. 기각하지 않음.
T3  두 번째 가설만 기각. 0.057, 0.032, 0.057, 0.057. 0.019 > 0.05/3에서 중지."""
GUIDE = """A는 Gemini와 Claude 두 계정, B는 시스템 Opus·통계 Astra를 주 담당으로 비교하는 구성입니다.
각 행마다 새 세션에서 동일 자료·버전·단계로 한 문제만 실행하고, 배정을 가려 채점하세요.
결과 outcome은 pass(통과), wrong(오답), critical(중대 오류), failed(미완료), 빈칸(미관측)입니다.
GPT route는 none(미호출), primary(A 계정 대체), peer(추가 검산), unknown(불명)입니다.
실패 원인 failure는 timeout, quota, refusal, auth, model, tool, other 중 고릅니다.
fix_min은 직접 수정한 분, wait_s는 대기 초입니다. 서비스별 model, role, effort에 실제 배정을 적으세요.
model은 미호출이면 -, 호출 후 모델 불명이면 ?, 확인 불가면 빈칸입니다. 토큰은 해당 턴 수치만 적습니다.
total은 서비스 보고값입니다. 합산하거나 추정하지 마세요. 결측은 비워 두고 개인정보와 답변은 넣지 마세요.
요약은 전체 6쌍 기준입니다. 시간은 둘 다 통과한 쌍의 A-B 중앙값입니다. 토큰은 실패를 포함한 관측치이며 구독 한도와 다릅니다."""
SERVICES = ("gemini", "claude_a", "claude_b", "gpt")
COUNTS = ("input", "cache_read", "cache_write", "output", "thinking", "total")
FIELDS = ["case", "arm", "level", "outcome", "route", "failure", "fix_min", "wait_s"] + [
    f"{s}_{k}" for s in SERVICES for k in ("model", "role", "effort", *COUNTS)]
OUTCOMES = ("pass", "wrong", "critical", "failed")
ROUTES = ("none", "primary", "peer", "unknown")
FAILURES = ("timeout", "quota", "refusal", "auth", "model", "tool", "other")


def template(path):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, FIELDS)
        writer.writeheader()
        for case, order in PLAN:
            for arm in order:
                writer.writerow(dict(case=case, arm=arm, level=3))


def parse(row):
    if None in row or None in row.values() or row["level"] != "3":
        raise ValueError("열 수 또는 단계 오류")
    outcome = row["outcome"]
    route = row["route"] or "unknown"
    if outcome not in ("", *OUTCOMES) or route not in ROUTES:
        raise ValueError("outcome 또는 route 오류")
    if row["arm"] == "A" and route in ("peer", "primary"):
        raise ValueError("A 구성에 GPT 참여")
    if row["failure"] and (row["failure"] not in FAILURES or outcome != "failed"):
        raise ValueError("failure 오류")
    if not outcome and any(row[k] for k in FIELDS[4:]):
        raise ValueError("관측치를 입력한 행에 outcome 누락")
    row["route"] = route
    for key in ("fix_min", "wait_s"):
        value = float(row[key]) if row[key] else None
        if value is not None and (not math.isfinite(value) or value < 0):
            raise ValueError("시간 오류")
        row[key] = value
    for service in SERVICES:
        prefix = service + "_"
        model = row[prefix+"model"]
        details = any(row[prefix+k] for k in ("role", "effort", *COUNTS))
        # A failed attempt may have stopped before planned workers were called.
        if model == "-" and details:
            raise ValueError("미호출 서비스에 관측치 입력")
        called = (model != "-") if model else (True if details else None)
        if service == "gpt":
            if called is True and (route == "none" or row["arm"] == "A"):
                raise ValueError("GPT 참여 기록 불일치")
            if route in ("peer", "primary") and called is False:
                raise ValueError("GPT 호출 누락")
            if route != "unknown":
                called = route != "none"
        if service == "claude_a" and route == "primary":
            if called is True:
                raise ValueError("GPT 주 담당과 Claude A 중복")
            called = False
        if outcome in OUTCOMES[:3] and (service in ("gemini", "claude_b") or
                                       (service == "claude_a" and route in ("peer", "none"))):
            if called is False:
                raise ValueError("완료된 L3 과제에 필수 서비스 누락")
        row[service] = called
        for key in COUNTS:
            value = row[prefix+key]
            if value and not (value.isascii() and value.isdecimal()):
                raise ValueError("토큰 오류")
            row[prefix+key] = int(value) if value else None
    return row


def usage(rows, service):
    calls = Counter(r[service] for r in rows)
    report = {"called": calls[True], "not_called": calls[False], "unknown": calls[None]}
    for key in COUNTS:
        values = [r[service+"_"+key] for r in rows if r[service+"_"+key] is not None]
        if values:
            report[key] = {"sum": sum(values), "n": len(values)}
    return report


def summarize(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != FIELDS:
            raise ValueError("양식 열 이름 오류")
        rows = list(reader)
    if [(r["case"], r["arm"]) for r in rows] != [(c, a) for c, order in PLAN for a in order]:
        raise ValueError("12개 행의 순서와 과제·구성을 유지하고 미관측 행은 빈칸으로 남기세요")
    data = {}
    for n, row in enumerate(rows, 2):
        try:
            data[row["case"], row["arm"]] = parse(row)
        except ValueError as exc:
            raise ValueError(f"CSV {n}행 입력 오류") from exc
    result = {"planned_pairs": len(PLAN), "scope": "L3 pilot, observed tokens only"}
    for arm in "AB":
        group = [data[c, arm] for c, _ in PLAN]
        outcomes = Counter(r["outcome"] for r in group)
        observed = [r for r in group if r["outcome"]]
        result[arm] = {
            "completed": sum(outcomes[k] for k in OUTCOMES[:3]), "missing": outcomes[""],
            **{k: outcomes[k] for k in OUTCOMES},
            "failures": dict(Counter(r["failure"] or "unknown" for r in group if r["outcome"] == "failed")),
            "routes": dict(Counter(r["route"] for r in observed)),
            "outcomes_by_route": {route: dict(Counter(r["outcome"] for r in observed if r["route"] == route))
                                  for route in ROUTES if any(r["route"] == route for r in observed)},
            "services": {s: usage(observed, s) for s in SERVICES}}
    pairs = [(data[c, "A"], data[c, "B"]) for c, _ in PLAN]
    seen = [(a, b) for a, b in pairs if a["outcome"] and b["outcome"]]
    valid = [(a, b) for a, b in seen if a["outcome"] == b["outcome"] == "pass"]
    result["pairs"] = {"observed": len(seen), "both_pass": len(valid),
                       "A_only_pass": sum(a["outcome"] == "pass" for a, _ in seen)-len(valid),
                       "B_only_pass": sum(b["outcome"] == "pass" for _, b in seen)-len(valid)}
    for key in ("fix_min", "wait_s"):
        deltas = [a[key]-b[key] for a, b in valid if a[key] is not None and b[key] is not None]
        result["A_minus_B_"+key] = {"n": len(deltas), "median": median(deltas) if deltas else None}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog=GUIDE, formatter_class=argparse.RawDescriptionHelpFormatter)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--template", type=Path, metavar="CSV", help="새 CSV 양식 만들기")
    action.add_argument("--cases", action="store_true", help="공개 문제만 보기")
    action.add_argument("--rubric", action="store_true", help="채점 기준만 보기")
    action.add_argument("csv", type=Path, nargs="?", help="작성한 CSV 요약")
    args = parser.parse_args(argv)
    try:
        if args.template:
            template(args.template)
            print(GUIDE)
        elif args.cases:
            for case, _ in PLAN:
                print(case, CASES[case])
        elif args.rubric:
            print(RUBRIC)
        else:
            print(json.dumps(summarize(args.csv), indent=2, allow_nan=False))
    except FileExistsError:
        parser.error("기존 파일은 덮어쓰지 않습니다.")
    except (OSError, UnicodeError, csv.Error):
        parser.error("UTF-8 CSV 파일을 확인하세요.")
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
