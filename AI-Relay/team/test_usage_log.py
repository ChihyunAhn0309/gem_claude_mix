"""No model calls or user records. All data goes to a temporary directory."""
import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import usage_log as log
else:
    import usage_log as log


class UsageLog(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = temp / "AI-Relay" / "usage"
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(temp)))
        self.enterContext(patch.object(log.bridge, "LEDGER", self.root.parent / "runs"))
        self.enterContext(patch.object(log.bridge, "invoke", side_effect=AssertionError("no CLI")))
        self.plan = dict(gemini_model="gemini-4-neon-xhigh", level=4, panel=False, claude_effort="xhigh")

    def ledger(self, batch, workers, **fields):
        log.bridge.LEDGER.mkdir(parents=True, exist_ok=True)
        data = dict(batch=batch, started=dt.datetime.now(log.UTC).isoformat(), source="launcher",
                    level=4, panel=False, lead="neon", accounts="dual", opus="mixed",
                    workers=workers, worker_calls=len(workers), status="ok")
        data.update(fields)
        log.bridge.ledger_file(batch).write_text(json.dumps(data), encoding="utf8")

    @staticmethod
    def worker(account, role, *, effort="xhigh", status="ok", output=44):
        model = {"A":"claude-opus-5-6", "B":"claude-opus-5-5", "GPT":"gpt-6.3-astra"}[account]
        return dict(account=account, role=role, status=status, requested_model=model,
                    requested_effort=effort, answer="private", tokens=dict(model=model,
                    input=11, output=output, cache_read=22, cache_write=33))

    def test_join_by_route_keeps_failures_and_excludes_trial_and_app(self):
        for batch, count in (("paired-one", 613), ("paired-two", 903), ("solo-usage", 82)):
            log.record(batch, self.plan, {"total_tokens":count}, outcome="failed")
        self.ledger("PAIRED-one", [self.worker("GPT", "analyst", effort="medium", status="quarantined"),
                                   self.worker("B", "critic")], primary="astra", status="partial",
                    astra=dict(mode="primary", target="xhigh", effort="medium", limited=True))
        self.ledger("paired-two", [self.worker("A", "analyst"), self.worker("B", "critic"),
                                   self.worker("GPT", "peer", effort="high")], primary="opus",
                    astra=dict(mode="peer", target="high", effort="high", limited=False))
        self.ledger("trial-one", [self.worker("A", "analyst", output=7321)], source="test")
        self.ledger("app-one", [self.worker("A", "analyst", output=8765)], source="app")
        text = log.summary()
        self.assertIn("실행기 3건 · 작업자 원장 연결 2건 · 미연결 1건", text)
        launcher, rest = text.split("앱 · 총괄 미연결 1건")
        app, trial = rest.split("시험 · 총괄 미연결 1건")
        self.assertIn("실패 · 주 담당 Astra · GPT 주 연구 medium (목표 xhigh · 제한)", launcher)
        self.assertIn("주 담당 Claude A · GPT 보조 검산 high (목표 일치)", launcher)
        self.assertIn("주 연구 · analyst · medium · 정상 0/1건", launcher)
        self.assertIn("Gemini 총괄  관측 1/1건 · 합계 613", launcher)
        self.assertIn("Gemini 총괄  관측 1/1건 · 합계 903", launcher)
        self.assertIn("기간 전체 Claude A  관측 1/1건 · 합계 110", launcher)
        self.assertIn("기간 전체 Claude B  관측 2/2건 · 합계 220", launcher)
        self.assertIn("기간 전체 Codex  관측 2/2건 · 합계 220", launcher)
        self.assertEqual(launcher.count("전체  관측 1/1건 · 합계 110"), 5)
        self.assertEqual(launcher.count("입력(캐시 제외) 11 · 캐시 읽기 22 · 캐시 쓰기 33"), 5)
        self.assertNotIn("8,765", launcher)
        self.assertIn("8,765", app)
        self.assertNotIn("7,321", app + launcher)
        self.assertIn("7,321", trial)
        for marker in ("paired-one", "trial-one", "app-one", "private"):
            self.assertNotIn(marker, text)

    def test_same_id_wrong_source_or_plan_stays_separate(self):
        for batch, settings in (("sameid", {"source":"test"}), ("wronglevel", {"level":3}),
                                ("wrongacct", {"accounts":"A"}), ("wrongopus", {"opus":"56"})):
            log.record(batch, dict(self.plan, accounts="dual", opus="mixed"), {"total_tokens":50})
            self.ledger(batch, [self.worker("A", "builder")], **settings)
        text = log.summary()
        self.assertIn("원장 연결 0건 · 미연결 4건", text)
        self.assertIn("실행기 · 총괄 미연결 3건", text)
        self.assertIn("시험 · 총괄 미연결 1건", text)
        self.assertNotIn("주 담당", text.split("실행기 · 총괄 미연결")[0])

    def test_linked_uses_completion_time_in_both_directions(self):
        log.record("midnight", self.plan, {"total_tokens":533})
        now = dt.datetime.now(log.UTC)
        self.ledger("midnight", [self.worker("A", "optimizer", output=2233)],
                    started=(now-dt.timedelta(days=7, minutes=1)).isoformat())
        self.assertIn("합계 2,233", log.summary(7, now=now))
        self.assertNotIn("2,233", log.summary(7, now=now+dt.timedelta(days=8)))

    def test_preflight_does_not_report_a_model_call(self):
        for n, available in enumerate(("medium", None)):
            batch = f"no-effort-{n}"
            log.record(batch, self.plan, {"total_tokens":55}, outcome="unverified")
            self.ledger(batch, [], status="effort_unavailable", primary="astra",
                        astra=dict(mode="primary", target="xhigh", effort=available, limited=True))
        self.ledger("no-codex", [], source="app", status="codex_not_ready", primary="astra")
        text = log.summary()
        self.assertIn("원장 연결 2건", text)
        self.assertIn("Codex 강도 미지원 · 목표 xhigh · 작업자 호출 없음", text)
        self.assertIn("Codex 준비 실패 · 작업자 호출 없음", text)
        self.assertNotIn("medium", text)
        self.assertNotIn("주 담당 Astra", text)
        self.assertNotIn("정상 0", text)

    def test_untrusted_source_metadata_and_numeric_fields(self):
        gpt = self.worker("GPT", "analyst")
        for n, fields in enumerate((dict(source="private"), dict(status=[]), dict(worker_calls=True))):
            self.ledger(f"bad-ledger-{n}", [gpt], **fields)
        self.ledger("bad-write", [dict(gpt, tokens=dict(gpt["tokens"], cache_write=True))])
        self.ledger("bad-claude", [dict(self.worker("A", "builder"), tokens={"cache_read":-5})])
        self.ledger("bad-target", [gpt], astra={"target":"private"})
        text = log.summary()
        self.assertIn("강도 기록 불일치", text)
        self.assertIn("배치 5건 제외", text)
        self.assertNotIn("private", text)

    def test_worker_summary_includes_chat_without_disclosing_private_data(self):
        current=dt.datetime.now(log.UTC)
        log.bridge.LEDGER.mkdir(parents=True)
        base=dict(account="B",role="tester",requested_effort="high",status="ok",
                  tokens={"output":123},answer="private text")
        def save(batch,worker,days=0):
            stamp=(current-dt.timedelta(days=days)).isoformat()
            log.bridge.ledger_file(batch).write_text(json.dumps(dict(
                batch=batch,started=stamp,workers=[worker])),encoding="utf8")
        save("before",base)
        save("chatone",dict(base,max_output=16000,answer_chars=41))
        save("chattwo",dict(base,max_output=16000,answer_chars=0,output_notice="truncated",
                            status="incomplete_or_refused",tokens={"output":16000}))
        save("old",dict(base,role="critic"),days=10)
        save("invalid",dict(base,role="private role"))
        save("bad",dict(base,tokens={"output":True}))
        text=log.summary(now=current)
        self.assertIn("B · tester · high · 요청 상한 미기록",text)
        self.assertIn("상한 16,000 · 정상 1/2건 · 한도 중단 기록 1건",text)
        self.assertIn("합계 16,123",text)
        self.assertIn("전달 글자  관측 2/2건 · 합계 41",text)
        self.assertIn("Claude 배치 2건 제외",text)
        self.assertNotIn("private",text)
        self.assertNotIn("critic",text)
        self.assertNotIn("chatone",text)
        self.assertIn("critic",log.summary(days=0,now=current))

    def test_codex_main_and_helper_have_separate_readouts(self):
        log.bridge.LEDGER.mkdir(parents=True)
        now=dt.datetime.now(log.UTC)
        def save(batch,workers,primary):
            log.bridge.ledger_file(batch).write_text(json.dumps({
                "batch":batch,"started":now.isoformat(),"primary":primary,"workers":workers}),encoding="utf8")
        b=dict(account="B",role="critic",requested_effort="high",status="ok",tokens={"output":31})
        a=dict(b,account="A",role="analyst",tokens={"output":45})
        g=dict(account="GPT",role="analyst",requested_effort="high",status="ok",
               requested_model="gpt-6.3-astra",answer="private",
               tokens={"model":"gpt-6.3-astra","input":471,"output":1234,"cache_read":97})
        peer=dict(g,role="peer",requested_effort="medium",tokens=dict(g["tokens"],output=92))
        save("first",[a,b,peer],"opus")
        save("second",[b,g],"astra")
        save("third",[dict(g,tokens=None,status="limit"),b],"astra")
        text=log.summary(now=now)
        claude,gpt=text.split("Codex · GPT-6.3 Astra")
        self.assertIn("합계 93",claude)
        self.assertIn("합계 45",claude)
        self.assertNotIn("1,234",claude)
        self.assertIn("주 연구 · analyst · high · 정상 1/2건",gpt)
        self.assertIn("보조 검산 · peer · medium · 정상 1/1건",gpt)
        self.assertIn("입력(캐시 제외) 471 (1/2건)",gpt)
        self.assertIn("캐시 읽기 97 (1/2건)",gpt)
        self.assertIn("캐시 쓰기 미확인",gpt)
        self.assertIn("전체  관측 0/2건 · 미확인",gpt)
        self.assertIn("출력 토큰  관측 1/2건 · 합계 1,234",gpt)
        self.assertIn("출력 토큰  관측 1/1건 · 합계 92",gpt)
        self.assertNotIn("private",text)
        self.assertNotIn("배치 1건 제외",text)

    def test_bad_codex_labels_and_counters_not_displayed(self):
        log.bridge.LEDGER.mkdir(parents=True)
        now=dt.datetime.now(log.UTC)
        g=dict(account="GPT",role="peer",requested_effort="medium",status="ok",
               requested_model="gpt-6.3-astra",tokens={"model":"gpt-6.3-astra","output":65432})
        for i,workers in enumerate((
                [g,g],[dict(g,role="private")],[dict(g,requested_effort="private")],
                [dict(g,requested_model="private")],[dict(g,tokens=dict(g["tokens"],input=-1))],
                [dict(g,tokens=dict(g["tokens"],model="private"))])):
            batch=f"bad{i}"
            log.bridge.ledger_file(batch).write_text(json.dumps({
                "batch":batch,"started":now.isoformat(),"workers":workers}),encoding="utf8")
        text=log.summary(now=now)
        self.assertIn("배치 6건 제외",text)
        self.assertNotIn("private",text)
        self.assertNotIn("65,432",text)

    def test_live_shape_resumed_process_is_cumulative(self):
        start = dict(total_tokens=37486,input_tokens=30081,output_tokens=7405,
                     thinking_tokens=7073,cache_read_tokens=24344)
        end = dict(total_tokens=47086,input_tokens=37005,output_tokens=10081,
                   thinking_tokens=9417,cache_read_tokens=89027)
        self.assertEqual(log.turn_usage(start),start)
        delta = log.turn_usage(end,resumed=True,previous=start)
        self.assertEqual(delta,dict(total_tokens=9600,input_tokens=6924,output_tokens=2676,
                                    thinking_tokens=2344,cache_read_tokens=64683))
        self.assertEqual(start["total_tokens"]+delta["total_tokens"],end["total_tokens"])
        self.assertEqual(log.turn_usage(end,resumed=True,previous={"total_tokens":37486})["output_tokens"],None)
        for previous in (None,end,dict(start,total_tokens=52000),dict(start,input_tokens=False)):
            self.assertIsNone(log.turn_usage(end,resumed=True,previous=previous))

    def test_only_whitelisted_counters_and_no_overwrite(self):
        usage = dict(total_tokens=282, input_tokens=278, output_tokens=4,
                     thinking_tokens=2, cache_read_tokens=30214, text="sensitive",
                     conversation_id="private-id", debug=["private"])
        plan = dict(self.plan, conversation_id="private-id", task="sensitive", workspace="private")
        result = log.record("123-ABC", plan, usage, resumed=True)
        self.assertEqual(result["status"], "recorded")
        file = self.root / "batch-123-abc.json"
        raw = file.read_bytes()
        saved = json.loads(raw)
        self.assertTrue(saved["resumed"])
        self.assertEqual(saved["usage"], {k: usage[k] for k in log.COUNTERS})
        self.assertEqual(log.record("123-abc", plan, {})["status"], "duplicate")
        self.assertEqual(file.read_bytes(), raw)
        out = log.summary()
        self.assertIn("이어가기", out)
        self.assertIn("합계 282", out)
        self.assertIn("입력 278 · 출력 4 · 사고 2 · 캐시 읽기 30,214", out)
        self.assertNotIn("합계 30,214", out)
        self.assertNotIn("30,496", out)
        for value in ("private", "sensitive", "conversation_id", "workspace", str(self.root)):
            self.assertNotIn(value, out + raw.decode())

    def test_reject_invalid_input(self):
        for value in ("..", "../other", None, True, "foo/x", "x"*65, "가나다"):
            self.assertEqual(log.record(value, self.plan, {})["status"], "invalid_input")
        for value in (-1, True, 3.0, "3", [], {"text":"foo"}, 2**64):
            self.assertEqual(log.record("abc", self.plan, {"cache_read_tokens":value})["status"],
                             "invalid_input")
        self.assertEqual(log.record("abc", self.plan, [])["status"], "invalid_input")
        for patch_plan in (dict(level=True), dict(gemini_model="private data"),
                           dict(panel=1), dict(claude_effort="invalid")):
            result = log.record("abc", dict(self.plan, **patch_plan), {})
            self.assertEqual(result["status"], "invalid_input")
        self.assertFalse(self.root.exists())

    def test_partial_missing_and_zero_are_distinct(self):
        log.record("empty", self.plan, None)
        log.record("partial", self.plan, {"input_tokens":25,"output_tokens":15})
        log.record("explicit", self.plan, {"total_tokens":0})
        self.assertIn("관측 1/3건 · 합계 0 · 중앙값 0", log.summary())
        self.assertIsNone(json.loads((self.root / "batch-partial.json").read_bytes())["usage"]["total_tokens"])

    def test_independent_groups_and_peer_matching(self):
        plan = dict(self.plan, panel=True, roles={"analyst":{"effort":"max"}})
        log.record("verify", plan, {"total_tokens":500})
        log.record("other", plan, {"total_tokens":601})
        log.record("base", self.plan, {"total_tokens":700}, resumed=True)
        log.record("third", self.plan, {"total_tokens":800})
        peer_model = "gemini-4-carbon-high"
        ledger = {"panel":True, "level":4, "lead":"neon","batch":"verify",
                  "peer":{"requested_model":peer_model,"role":"replicator","tools_allowed":False,
                          "tokens":{"model":peer_model,"total":50}},
                  "workers":[{"tokens":{"input":9876543}}]}
        log.bridge.LEDGER.mkdir()
        for name in ("verify","other"):
            log.bridge.ledger_file(name).write_text(json.dumps(ledger), encoding="utf-8")
        text = log.summary()
        self.assertIn("합계 1,101 · 중앙값 550.5", text)
        self.assertIn("검산  관측 1/2건 · 합계 50", text)
        self.assertIn("Claude max/xhigh", text)
        self.assertEqual(text.count("  L4"), 3)
        self.assertNotIn("9,876,543", text)
        ledger["peer"]["tokens"]["model"] = "gemini-4-neon-xhigh"
        log.bridge.ledger_file("verify").write_text(json.dumps(ledger), encoding="utf-8")
        self.assertIn("검산  관측 0/2건 · 미확인", log.summary())

    def test_cli_period_and_corrupt_data(self):
        self.assertIn("실행이 없습니다", log.summary())
        self.assertFalse(self.root.exists())
        log.record("trial", self.plan, {"total_tokens":3500})
        (self.root / "batch-corrupt.json").write_bytes(b"private-data")
        later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=8)
        self.assertIn("실행이 없습니다", log.summary(now=later))
        self.assertIn("합계 3,500", log.summary(days=0, now=later))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(log.main(["--days","0"]),0)
        self.assertIn("읽을 수 없는 기록 1건", output.getvalue())
        self.assertNotIn("private-data", output.getvalue())

    def test_write_failure(self):
        with patch.object(Path, "open", side_effect=PermissionError()):
            self.assertEqual(log.record("trial", self.plan, {})["status"], "storage_error")

    def test_group_by_account_opus_and_outcome_with_unknown_usage(self):
        plan = dict(self.plan, accounts="dual", opus="mixed")
        for i, (accounts, opus, outcome, total) in enumerate([
                ("dual", "mixed", "complete", 10),
                ("A", "mixed", "complete", 20),
                ("dual", "56", "complete", 30),
                ("dual", "mixed", "unverified", 40),
                ("dual", "mixed", "failed", 50),
                ("dual", "mixed", "interrupted", None),
                ("dual", "mixed", "interrupted", 0)]):
            result = log.record(f"trial-{i}", dict(plan, accounts=accounts, opus=opus),
                                None if total is None else {"total_tokens":total}, outcome=outcome)
            self.assertEqual(result["status"], "recorded")
        text = log.summary()
        self.assertEqual(text.count("  L4"), 6)
        self.assertIn("기간 전체 총괄  관측 6/7건 · 합계 150 · 중앙값 25", text)
        self.assertIn("관측 1/2건 · 합계 0 · 중앙값 0", text)
        for label in ("완료", "미검증", "실패", "중단", "A · Opus 혼합 설정", "dual · Opus 5.6"):
            self.assertIn(label, text)

    def test_older_records_and_rejected_labels(self):
        for option in ({"accounts":"private"}, {"opus":"private"}):
            self.assertEqual(log.record("bad", dict(self.plan, **option), {})["status"], "invalid_input")
        for outcome in ([], "private", None):
            self.assertEqual(log.record("bad", self.plan, {}, outcome=outcome)["status"], "invalid_input")
        log.record("legacy", self.plan, {"total_tokens":19})
        file = self.root / "batch-legacy.json"
        saved = json.loads(file.read_bytes())
        for field in ("accounts", "opus", "outcome"):
            self.assertEqual(saved.pop(field), "unknown")
        file.write_text(json.dumps(saved), encoding="utf-8")
        text = log.summary()
        self.assertIn("결과 미확인", text)
        self.assertIn("계정 미확인 · Opus 미확인", text)
        self.assertIn("합계 19", text)

    def test_failed_lead_still_counts_observed_peer_cost(self):
        plan = dict(self.plan, panel=True, accounts="dual", opus="mixed")
        log.record("trial", plan, None, outcome="failed")
        log.record("other", plan, None, outcome="interrupted")
        model = "gemini-4-carbon-high"
        ledger = {"batch":"trial", "level":4, "lead":"neon", "panel":True,
                  "peer":{"requested_model":model, "role":"replicator","tools_allowed":False,
                          "tokens":{"model":model,"total":321}}}
        log.bridge.LEDGER.mkdir()
        log.bridge.ledger_file("trial").write_text(json.dumps(ledger), encoding="utf-8")
        text = log.summary()
        self.assertIn("기간 전체 총괄  관측 0/2건 · 미확인", text)
        self.assertIn("기간 전체 추가 검산  관측 1/2건 · 합계 321", text)


if __name__ == "__main__":
    unittest.main()
