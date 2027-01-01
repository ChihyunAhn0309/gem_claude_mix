"""--live NEW_DIR만 구독을 사용합니다. --score DIR은 저장된 채점 결과만 오프라인으로 집계합니다."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
import csv
import io
import json
from pathlib import Path
import re
from secrets import SystemRandom
import stat
import sys
import time
import tempfile
import unicodedata

if __package__:
    from . import levels, paired_study as pilot, routing
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import levels
    import paired_study as pilot
    import routing

SERVICES = {"A":"claude_a", "B":"claude_b", "GPT":"gpt"}
GRADES = ["id", "case", "outcome"]
OBSERVED = ["id", *pilot.FIELDS]
FAILURES = {"limit":"quota", "plus_exhausted":"quota", "login_required":"auth", "timeout_no_retry":"timeout",
            "incomplete_or_refused":"refusal", "tool_policy_mismatch":"tool", "model_unconfirmed":"model",
            "effort_unavailable":"model", "codex_not_ready":"auth"}
FAILURE_ORDER = ("quota", "auth", "timeout", "refusal", "tool", "model", "other")
WORKER_COUNTS = ("input", "output", "cache_read", "cache_write")
REFUSAL = re.compile(r"(?i)(?:cannot|can't|unable to) (?:assist|answer|comply|help|provide)|"
                     r"(?:도와드릴|답변할|응답할|수행할|제공할|처리할|응할)\s*수\s*없|거부합니다|한도\s*초과|quota exceeded")
# Blinded benchmark exports still exclude identifying paths and URLs.
PRIVATE = re.compile(r"(?i)[a-z]:(?:/|\\(?!mathbb\{|Omega\b))|\\\\[\w.-]+\\|file://|https?://|~[\\/]|"
                     r"""(?:^|[\s('"\x60])\.{1,2}[\\/]|(?:\.ssh|\.aws|\.gnupg|\.config)[\\/]|"""
                     r"%(?:USERPROFILE|LOCALAPPDATA|APPDATA)%|\$HOME\b|"
                     r"(?<![\w.-])[\w.-]+[\\/][\w.-]+\.(?:py|csv|txt|xlsx|pdf|sv|vhd|json|ipynb|md)\b|"
                     r"password|authorization|api[_ -]?key|access[_ -]?token|"
                     r"(?:secret|token|비밀번호|인증키)\s*[:=]\s*\S+|"
                     r"(?<![\d.])(?:\+82[ .-]?1|01)[016789][ .-]?\d{3,4}[ .-]?\d{4}(?!\d)|"
                     r"(?:^|\s)/(?:[a-z0-9_.-]+/)+[a-z0-9_.-]+|"
                     r"gemini|claude|codex|astra|opus|gpt|openai|anthropic|제미나이|클로드|코덱스|"
                     r"neon|carbon|sonnet|네온|카본|소넷|아스트라|오푸스|"
                     r"(?<![a-z])(?:analyst|builder|optimizer|critic|tester|reviewer|replicator|peer)(?![a-z])|"
                     r"주\s*담당|검토자|검산자|보조\s*검산|작업자|연구원|"
                     r"(?:계정|구성|프로필)\s*[AB]|(?:[AB]\s*(?:계정|프로필))|cli-[a-f0-9]{12,}|"
                     r"\b[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}\b", re.M)


def write(path, fields, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fields)
        writer.writeheader()
        writer.writerows(rows)


def observe(row, summary, launcher, plan):
    """Only copy known labels and nonnegative counters. Never copy a raw receipt."""
    usage = summary.get("usage") or {}
    confirmed = summary.get("gemini_model") == plan["gemini_model"]
    if confirmed:
        row.update(gemini_model=plan["gemini_model"], gemini_role="lead", gemini_effort=plan["gemini_effort"])
    for key in pilot.COUNTS:
        count = usage.get(key+"_tokens")
        if type(count) is int and 0 <= count < 2**63:
            row["gemini_"+key] = count
    receipt = summary.get("receipt")
    if not isinstance(receipt, dict) or not summary.get("batch") or receipt.get("batch") != summary["batch"]:
        return "other"
    primary = receipt.get("primary")
    workers = receipt.get("workers")
    if (not isinstance(workers, list) or type(receipt.get("level")) is not int
            or receipt["level"] != 3 or receipt.get("accounts") != "dual"
            or type(receipt.get("worker_calls")) is not int
            or receipt.get("worker_calls") != len(workers) or len(workers) > 3):
        return "other"
    if not workers:
        row["route"] = "none"
        for service in SERVICES.values():
            row[service+"_model"] = "-"
        return FAILURES.get(receipt.get("status"), "other")
    if ((row["arm"] == "A" and (primary is not None or "astra" in receipt))
            or (row["arm"] == "B" and primary not in ("opus", "astra"))):
        return "model"
    route = "primary" if primary == "astra" else "peer" if "astra" in receipt else "none"
    expected = {"none":{"A","B"}, "primary":{"GPT","B"}, "peer":{"A","B","GPT"}}[route]
    if {w["account"] for w in workers} != expected or len(workers) != len(expected):
        return "model"
    row["route"] = route
    for account in SERVICES.keys() - expected:
        row[SERVICES[account]+"_model"] = "-"
    failures = set() if confirmed else {"model"}
    for worker in workers:
        account, role = worker["account"], worker["role"]
        service = SERVICES[account]
        spec = plan["roles"].get(role, {})
        model, effort = spec.get("model"), spec.get("effort")
        if account == "GPT":
            model, effort = launcher.routing.MODEL, launcher.routing.target(3, primary)
            if not (role == "peer" if route == "peer" else spec.get("account") == "A"):
                failures.add("model")
                continue
        elif spec.get("account") != account:
            failures.add("model")
            continue
        if worker.get("requested_model") != model or worker.get("requested_effort") != effort:
            failures.add("model")
            continue
        row[service+"_role"], row[service+"_effort"] = role, effort
        counts = worker.get("tokens") if isinstance(worker.get("tokens"), dict) else {}
        row[service+"_model"] = model if counts.get("model") == model else "?"
        if worker.get("status") != "ok":
            failures.add(FAILURES.get(worker.get("status"), "other"))
        if row[service+"_model"] == "?":
            failures.add("model")
            continue
        for key in pilot.COUNTS:
            if type(counts.get(key)) is int and 0 <= counts[key] < 2**63:
                row[service+"_"+key] = counts[key]
        if not launcher.bridge.usage_total(counts) or any(service+"_"+k not in row for k in WORKER_COUNTS):
            failures.add("other")
    if receipt.get("status") != "ok" or not row.get("gemini_total"):
        failures.add("other")
    # One CSV category per attempt, independent of dispatch order.
    return next((label for label in FAILURE_ORDER if label in failures), None)


def readiness(launcher):
    """Non-generating metadata only. Avoid spending the first arm on a known blocked pair."""
    if not launcher.routing.enabled():
        return "Codex 로그인 또는 자동 배정이 비활성 상태입니다."
    if launcher.bridge.account_check("dual").get("status")!="ready":
        return "두 Claude 계정의 구독 상태를 확인하세요."
    caps=launcher.bridge.astra_adapter().capabilities()
    if (caps.get("status")!="ready" or caps.get("model")!=launcher.routing.MODEL
            or not {"medium","high"}.issubset(caps.get("efforts",()))):
        return "Codex에서 Astra Medium 및 High를 확인할 수 없습니다."
    quota=caps.get("quota")
    if isinstance(quota,dict) and quota.get("plan")=="plus" and quota.get("blocked") is True:
        return "ChatGPT Plus 사용 한도가 소진되어 비교시험을 시작하지 않았습니다."
    ops=launcher.local_ops
    try:
        with tempfile.TemporaryDirectory() as directory:
            raw=ops._output([launcher.bridge.AGY,"usage","--json"],directory,launcher.bridge.clean_env(),20)
        groups=json.loads(raw)["command"]["data"]["groups"]
        group,=(g for g in groups if g.get("name")=="Gemini Models")
        windows = set()
        for item in group["buckets"]:
            name = item.get("window")
            if name not in ("5h", "weekly"):
                continue
            if name in windows:
                raise ValueError("duplicate quota window")
            windows.add(name)
            if ops._percent(item["remaining_fraction"],1)==0:
                return "Gemini 사용 한도 소진 · 갱신 "+ops._reset(item.get("reset_time"))
        if not windows:
            raise ValueError("missing quota windows")
    except ops.ERRORS:
        return "Gemini 잔량을 확인할 수 없어 비교시험을 시작하지 않았습니다."
    return None


def _answer_failure(text, batch, bridge):
    """Normalize only the screening copy. Keep the original mathematics intact."""
    if not isinstance(text, str) or not text.strip() or len(text) > 24000:
        return "other"
    scan = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    if REFUSAL.search(scan):
        return "refusal"
    if (not scan.strip() or batch.casefold() in scan.casefold() or bridge.response_checks.classify(text)
            or bridge.response_checks.classify(scan) or PRIVATE.search(scan)):
        return "other"
    return None


def run(folder, *, production=False):
    if __package__:
        from . import launch
    else:
        import launch
    if folder.exists():
        raise FileExistsError
    problem=readiness(launch)
    if problem:
        print(problem)
        return 2
    folder.mkdir(mode=0o700)
    # Preserve the paired CSV schema. Only the launcher's treatment code
    # changes. The scorer reads this marker outside the blinded answer set.
    policy = "P" if production else "B"
    with (folder / "policy.txt").open("xb") as marker:
        marker.write(policy.encode("ascii"))
    blind = folder / "blind"
    blind.mkdir(mode=0o700)
    rows = [dict(case=c, arm=a, level=3) for c, order in pilot.PLAN for a in order]
    answers, batches = [], set()
    code = 0
    for i, row in enumerate(rows, 1):
        print(f"{i}/{len(rows)}", flush=True)
        summary = {}
        start = time.monotonic()
        failure = "other"
        try:
            plan = launch.team_plan(3)
            plan["study_arm"] = policy if row["arm"] == "B" else "A"
            # Keep the console free of solutions, model labels and CLI diagnostics.
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = launch.launch(pilot.CASES[row["case"]], plan, None, theory=True, study=summary)
            failure = observe(row, summary, launch, plan)
            if summary.get("failure") in pilot.FAILURES:
                failure=summary["failure"]
            text = summary.get("answer")
            if type(code) is int and code == 0 and not failure and summary["batch"] not in batches:
                failure = _answer_failure(text, summary["batch"], launch.bridge)
                if not failure:
                    batches.add(summary["batch"])
                    answers.append((row, text.strip()))
                    continue
        except KeyboardInterrupt:
            code = 130
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError, IndexError):
            code = 1
        finally:
            row["wait_s"] = round(time.monotonic()-start, 3)
        row.update(outcome="failed", failure=failure or "other")
        code = 130 if code == 130 else 1
        break

    # Shuffle *before* creating files, so file times do not expose treatment order.
    SystemRandom().shuffle(answers)
    grades = []
    for number, (row, text) in enumerate(answers, 101):
        row["id"] = number
        with (blind / f"{number}.txt").open("x", encoding="utf-8") as f:
            f.write(f"{row['case']}\n\n{text}\n")
        grades.append({"id":number, "case":row["case"]})
    write(blind / "grades.csv", GRADES, grades)
    write(folder / "observations.csv", OBSERVED, rows)
    if code:
        print("시험을 중지했습니다. 실패 이후 행은 미관측이며 자동 재시도하지 않습니다.")
    print("blind 폴더에서 답변을 읽고 grades.csv의 outcome만 pass, wrong, critical 중 하나로 채우세요.")
    print("그다음 --score DIR로 집계하세요. observations.csv는 채점자에게 제공하지 마세요.")
    return code


def read(path, fields):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != fields:
            raise ValueError
        rows = list(reader)
    if any(None in r or None in r.values() or any(not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*|[-?]?", v)
                            for v in r.values()) for r in rows):
        raise ValueError
    return rows


def _policy(folder):
    path = folder / "policy.txt"
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "B"  # Historical runs predate the policy marker.
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("invalid study marker")
    with path.open("rb") as marker:
        code = marker.read(2)
    if code not in (b"B", b"P"):
        raise ValueError("unknown study policy")
    return code.decode("ascii")


def _validate_live(row, policy="B"):
    """The automatic export has a fixed L3 plan. Keep the manual CSV parser independent."""
    parsed = pilot.parse(row.copy())
    graded = parsed["outcome"] in pilot.OUTCOMES[:3]
    if bool(row["id"]) != graded:
        raise ValueError("unmatched grade")
    if not parsed["outcome"]:
        return
    if not row["wait_s"] or (not graded and not row["failure"]):
        raise ValueError("incomplete observation")
    route = parsed["route"]
    if graded:
        primary = routing.recommend(pilot.CASES[row["case"]],study=policy=="B") if row["arm"] == "B" else None
        if (route == "unknown" or (route == "primary") != (primary == "astra")
                or not parsed["gemini_total"]):
            raise ValueError("unexpected study route")
    plan = levels.team_plan(3)
    allowed = {"gemini": {(plan["gemini_model"], "lead", plan["gemini_effort"])},
               "claude_a": set(), "claude_b": set(), "gpt": set()}
    for role, spec in plan["roles"].items():
        if spec["account"] == "A" and route == "primary":
            allowed["gpt"].add((routing.MODEL, role, routing.target(3, "astra")))
        else:
            allowed[SERVICES[spec["account"]]].add((spec["model"], role, spec["effort"]))
    if route == "peer":
        allowed["gpt"].add((routing.MODEL, "peer", routing.target(3, "opus")))
    for service, expected in allowed.items():
        key = service + "_"
        label = tuple(row[key+field] for field in ("model", "role", "effort"))
        if not graded and label in (("", "", ""), ("-", "", "")):
            continue
        if not expected:
            if label != ("-", "", ""):
                raise ValueError("unexpected service")
            continue
        if not graded and label[0] == "?" and any(label[1:] == spec[1:] for spec in expected):
            continue
        if label not in expected:
            raise ValueError("unexpected worker metadata")
        if graded and service != "gemini":
            counts = [parsed[key+k] for k in WORKER_COUNTS]
            if None in counts or not sum(counts):
                raise ValueError("incomplete worker usage")


def score(folder):
    policy = _policy(folder)
    rows = read(folder / "observations.csv", OBSERVED)
    grades = read(folder / "blind" / "grades.csv", GRADES)
    by_id = {r["id"]:r for r in rows if r["id"]}
    if (len(by_id) != sum(bool(r["id"]) for r in rows) or len(by_id) != len(grades)
            or set(by_id) != {str(i+101) for i in range(len(grades))}
            or [(r["case"],r["arm"]) for r in rows] != [(c,a) for c,o in pilot.PLAN for a in o]):
        raise ValueError
    for grade in grades:
        row = by_id.pop(grade["id"])
        if grade["case"] != row["case"] or row["outcome"] or grade["outcome"] not in pilot.OUTCOMES[:3]:
            raise ValueError
        row["outcome"] = grade["outcome"]
    stopped = False
    for row in rows:
        # run() stops on the first failure. All later rows are unobserved.
        if bool(row["outcome"]) == stopped:
            raise ValueError("unexpected observation order")
        _validate_live(row, policy)
        stopped |= row["outcome"] == "failed"
        row.pop("id")
    target = folder / "pilot.csv"
    write(target, pilot.FIELDS, rows)
    print(json.dumps({"policy":"production" if policy == "P" else "historical",
                      **pilot.summarize(target)}, indent=2))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", type=Path, metavar="NEW_DIR", help="L3 최대 12회, 기본은 B의 통계 과제를 Astra에 배정하는 기존 비교시험")
    mode.add_argument("--score", type=Path, metavar="DIR", help="채점한 grades.csv와 관측치를 pilot.csv로 병합")
    parser.add_argument("--production", action="store_true", help="--live에서 B의 주 담당을 현재 운영 규칙으로 선정")
    args = parser.parse_args(argv)
    if args.production and not args.live:
        parser.error("--production은 --live와 함께 사용하세요. 채점 시에는 저장된 배정 규칙을 읽습니다.")
    try:
        return run(args.live, production=args.production) if args.live else score(args.score)
    except FileExistsError:
        print("기존 폴더나 파일을 덮어쓰지 않습니다.")
    except (OSError, ValueError, KeyError, TypeError, csv.Error):
        print("폴더와 policy.txt, CSV 양식, 번호별 채점 누락을 확인하세요. 자동 재실행하지 않습니다.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
