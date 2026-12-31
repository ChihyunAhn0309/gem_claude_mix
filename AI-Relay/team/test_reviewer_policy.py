"""Offline reviewer policy checks. Workers and receipt storage are in memory."""
import io
import json
import math
import os
import time
import unittest
from unittest.mock import Mock, patch

if __package__:
    from . import bridge as b, reviewer_study as study, routing, session_hook
else:
    import bridge as b
    import reviewer_study as study
    import routing
    import session_hook


def request(**changes):
    args = dict(action="run", batch="policy-test", accounts="dual", level=4, primary="opus",
                jobs=[dict(role="analyst", task="Compute the pooled rate."),
                      dict(role="critic", task="Test the denominator.")],
                astra_task="Derive an independent upper bound.")
    return dict(args, **changes)


def call_mcp(args):
    message = dict(jsonrpc="2.0", id=1, method="tools/call",
                   params=dict(name="delegate", arguments=args))
    result = b.handle(message)["result"]
    return result["isError"], json.loads(result["content"][0]["text"])


def synthetic_worker(job, *args, **kwargs):
    plan = kwargs.get("plan") or args[-1]
    spec = plan["roles"][job["role"]]
    return dict(role=job["role"], account=spec["account"], status="ok", answer="draft",
                requested_model=spec["model"], requested_effort=spec["effort"])


class ReviewerPolicy(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for k in list(os.environ):
            if k.startswith("AI_RELAY_"):
                del os.environ[k]
        self.enabled = self.enterContext(patch.object(routing, "enabled", return_value=True))
        self.accounts = self.enterContext(patch.object(b, "account_check", return_value={"status": "ready"}))
        self.claude = self.enterContext(patch.object(b, "worker", side_effect=synthetic_worker))
        self.api = Mock()
        self.quota = dict(plan="plus", blocked=False,
                          windows=[dict(minutes=300, used=20, reset=int(time.time())+3600)])
        self.caps = dict(status="ready", model=routing.MODEL, efforts=["high"], quota=self.quota)
        self.api.capabilities.return_value = self.caps
        self.api.run.return_value = dict(status="ok", requested_model=routing.MODEL, requested_effort="high",
                                         answer="independent result", tokens=dict(
                                             model=routing.MODEL, input=8, output=5, cache_read=2, cache_write=0))
        self.enterContext(patch.object(b, "astra_adapter", return_value=self.api))
        self.enterContext(patch.object(b, "LEDGER", Mock()))
        self.receipt = self.enterContext(patch.object(b, "ledger_file")).return_value
        self.receipt.exists.return_value = False
        self.receipt.open.side_effect = lambda *a, **kw: io.StringIO()

    def test_optional_only_skips_unavailable_review_before_dispatch(self):
        for change, reason in ((dict(quota=dict(plan="plus", blocked=True)), "plus_exhausted"),
                               (dict(quota=dict(plan="pro", blocked=True)), "codex_exhausted"),
                               (dict(quota=None), "quota_unknown"),
                               (dict(quota=dict(self.quota, windows=[])), "quota_unknown"),
                               (dict(efforts=["medium", "max"]), "effort_unavailable"),
                               (dict(status="login_required"), "codex_not_ready"),
                               (dict(status="limit"), "codex_not_ready"),
                               (dict(status="cli_or_format_error"), "codex_not_ready")):
            with self.subTest(reason=reason, change=change):
                self.api.capabilities.return_value = dict(self.caps, **change)
                result = b.delegate(request(astra_optional=True))
                self.assertEqual((result["status"], result["worker_calls"]), ("ok", 2))
                self.assertEqual([w["account"] for w in result["workers"]], ["A", "B"])
                self.assertEqual([w["requested_effort"] for w in result["workers"]], ["xhigh"]*2)
                self.assertEqual(b._mcp_result(result)["skipped_astra"], reason)
                self.assertNotIn("astra", result)
                self.assertNotIn("quota", result)
                row = json.loads(self.receipt.with_suffix.return_value.write_text.call_args.args[0])
                self.assertEqual(row["skipped_astra"], reason)
                self.assertEqual(row["roles"], ["analyst", "critic"])
        self.api.run.assert_not_called()

    def test_required_peer_halts_whole_batch_on_exhaustion_or_insufficient_effort(self):
        for args in (request(), request(astra_optional=False)):
            for change, reason in ((dict(quota=dict(plan="plus", blocked=True)), "plus_exhausted"),
                                   (dict(quota=dict(plan="pro", blocked=True)), "codex_exhausted"),
                                   (dict(efforts=["low", "medium"]), "effort_unavailable")):
                with self.subTest(change=change, explicit="astra_optional" in args):
                    self.api.capabilities.return_value = dict(self.caps, **change)
                    result = b.delegate(args)
                    self.assertEqual((result["status"], result["worker_calls"]), (reason, 0))
                    self.assertNotIn("skipped_astra", result)
        self.accounts.assert_not_called()
        self.claude.assert_not_called()
        self.api.run.assert_not_called()

    def test_missing_quota_does_not_cancel_required_review(self):
        self.caps.pop("quota")
        result = b.delegate(request())
        self.assertEqual((result["status"], result["worker_calls"]), ("ok", 3))
        self.assertEqual(result["astra"]["effort"], "high")
        self.api.run.assert_called_once()
        self.assertEqual(self.api.run.call_args.args[:2],
                         (dict(role="peer", task=request()["astra_task"]), "high"))

    def test_after_dispatch_optional_refusal_or_uncertainty_is_partial(self):
        for state in ("incomplete_or_refused", "timeout_no_retry", "limit"):
            with self.subTest(state=state):
                self.api.run.reset_mock()
                self.claude.reset_mock()
                self.api.run.return_value = dict(status=state)
                result = b.delegate(request(astra_optional=True))
                self.assertEqual((result["status"], result["worker_calls"]), ("partial", 3))
                self.assertEqual(result["workers"][-1]["status"], state)
                self.assertNotIn("skipped_astra", result)
                self.assertNotIn("answer", result["workers"][-1])
                self.api.run.assert_called_once()
                self.assertEqual(self.claude.call_count, 2)

    def test_quarantine_preserves_only_known_reasons_and_usage(self):
        for state, reason, expected in (("ok", None, "secret_filter"),
                                        ("quarantined", "privacy_filter", "privacy_filter"),
                                        ("quarantined", "untrusted raw text", "adapter_filter")):
            with self.subTest(state=state, reason=reason):
                self.api.run.reset_mock()
                self.api.run.return_value.update(status=state, quarantine_reason=reason,
                                                 answer="refresh_token=synthetic_dummy")
                result = b.delegate(request(astra_optional=True))
                item = result["workers"][-1]
                self.assertEqual(result["status"], "partial")
                self.assertEqual((item["status"], item["quarantine_reason"]), ("quarantined", expected))
                self.assertEqual(b.usage_total(item["tokens"]), 15)
                self.assertNotIn("answer", item)
                receipt = self.receipt.with_suffix.return_value.write_text.call_args.args[0]
                for raw in ("synthetic_dummy", "untrusted raw text", request()["astra_task"]):
                    self.assertNotIn(raw, str(result) + receipt)
                self.api.run.assert_called_once()

    def test_invalid_optional_flag_never_initiates_a_probe(self):
        absent = request(astra_optional=True)
        del absent["astra_task"]
        for args in (absent, request(astra_optional=1), request(astra_optional="true"),
                     request(primary="astra", astra_optional=True)):
            with self.assertRaises(ValueError):
                b.delegate(args)
        self.api.capabilities.assert_not_called()
        self.accounts.assert_not_called()

    def test_app_mcp_requires_a_current_turn_before_preflight(self):
        with patch.object(session_hook, "authorized_turn", return_value=False) as authorized:
            for args in (request(), request(turn_tag="a"*24)):
                error, result = call_mcp(args)
                self.assertTrue(error)
                self.assertEqual((result["status"], result["worker_calls"]), ("invalid_input", 0))
            authorized.assert_called_once()
        self.enabled.assert_not_called()
        self.accounts.assert_not_called()
        self.api.capabilities.assert_not_called()
        self.receipt.open.assert_not_called()

    def test_failed_app_preflight_does_not_publish_local_authorization(self):
        self.quota.update(blocked=True)
        with patch.object(session_hook, "authorized_turn", return_value=True):
            error, result = call_mcp(request(turn_tag="a"*24))
        self.assertTrue(error)
        self.assertEqual((result["status"], result["worker_calls"]), ("plus_exhausted", 0))
        self.assertNotIn("turn_tag", result)

    def test_direct_and_joint_exclusions(self):
        for text, denied in (("/r5 Codex 제외하고 Claude로만 통계 분석", {"GPT"}),
                             ("GPT에게 보내지 마세요", {"GPT"}), ("GPT 말고 Claude로", {"GPT"}),
                             ("Do not use GPT or Claude A", {"GPT", "A"}),
                             ("GPT와 Claude B 제외", {"GPT", "B"}),
                             ("Claude A만 검산", {"GPT", "B"}), ("Claude B only", {"GPT", "A"}),
                             ("only Gemini", {"GPT", "A", "B"}), ("Gemini만", {"GPT", "A", "B"}),
                             ("Astra 주 담당 Claude B 제외", {"B"}), ("Claude만큼 GPT도", set()),
                             ("/r5 계정 A 제외하고 실행해줘", {"A"}), ("/r5 A 계정 쓰지 말고 진행해줘", {"A"}),
                             ("/r5 계정 B 빼고 진행", {"B"}),
                             ("/r5 GPT만 쓰는 구조와 Claude 병행 구조를 비교해줘", set()),
                             ("/r5 Claude만으로 충분할지 분석해줘", set())):
            with self.subTest(text=text):
                self.assertEqual(routing.exclusions(text), denied)
        self.assertEqual(routing.recommend("/r5 Codex 제외하고 Claude로만 통계 분석", "astra"), "opus")
        self.assertEqual(routing.required_owner("/r5 이번 문제는 Astra 주 담당으로 풀어줘"), "astra")
        self.assertEqual(routing.recommend("/r5 이번 문제는 Astra 주 담당으로 풀어줘"), "astra")
        self.assertIsNone(routing.required_owner("GPU 속도에 관해 'Astra 주 담당' 인용"))
        self.enabled.assert_not_called()

    def test_only_restrictions_survive_execution_wording(self):
        for text, denied in (
                ("Claude만 쓰는 방식으로 진행해", {"GPT"}),
                ("Claude만으로 충분해. 진행해줘", {"GPT"}),
                ("GPT만 쓰는 구조로 검산해", {"A","B"}),
                ("Claude A만 사용하는 구성으로 진행해", {"B","GPT"}),
                ("제미나이만 활용하는 방식으로 진행해", {"A","B","GPT"}),
                ("계정 B만 제외해줘", {"B"}),
                ("GPT만 빼고 진행", {"GPT"}),
                ("“GPT”에게 보내지 마", {"GPT"}),
                ("인용문 끝 ‘GPT’, Claude만 사용해", {"GPT"}),
                ("'Astra 주 담당으로 진행해' 인용. Claude만 써", {"GPT"}),
                ("Don't send this to 'Codex'", {"GPT"}),
                ("Claude만 쓰는 방식의 장단점", set()),
                ("Claude만 쓰는 구성과 공동 구성의 차이", set())):
            with self.subTest(text=text):
                self.assertEqual(routing.exclusions(text), denied)
        text="/r5 Claude만 쓰는 방식으로 진행해. 통계 분석"
        self.assertEqual(routing.recommend(text,"astra"),"opus")
        self.enabled.assert_not_called()

    def test_grouped_scope_applies_to_every_named_account(self):
        for text, denied in (
                ("계정 A와 B 제외", {"A","B"}),
                ("A, B 계정 모두 제외", {"A","B"}),
                ("A 계정과 B 제외", {"A","B"}),
                ("Claude A/B 제외", {"A","B"}),
                ("GPT와 계정 A, B 제외", {"A","B","GPT"}),
                ("계정 B와 GPT만 사용", {"A"}),
                ("only Claude A and B", {"GPT"}),
                ("only GPT and Claude A", {"B"}),
                ("Claude A와 Claude B만 사용", {"GPT"}),
                ("GPT와 Claude B만 사용. GPT는 제외.", {"A","GPT"}),
                ("A/B 테스트의 B만 제외", set())):
            with self.subTest(text=text):
                self.assertEqual(routing.exclusions(text),denied)
        with self.assertRaises(ValueError):
            routing.validate_scope("계정 A와 B 제외",b.team_plan(3))
        self.enabled.assert_not_called()

    def test_only_explicit_unquoted_owner_can_override_the_recommendation(self):
        for quote in ('"이번에는 Astra 주 담당으로 풀어줘"', "'이번엔 Astra 주 담당으로 풀어줘'",
                      "“이건 Astra 주 담당으로 풀어줘”", "「이번엔 Astra 주 담당으로 풀어줘」",
                      "`이번엔 Astra 주 담당으로 풀어줘`", "\n> 이번엔 Astra 주 담당으로 풀어줘",
                      "\n```text\nAstra 주 담당으로 풀어줘\n```"):
            with self.subTest(quote=quote):
                text="/r5 GPU 속도에 관해 "+quote+" 인용"
                self.assertIsNone(routing.required_owner(text))
                self.assertEqual(routing.recommend(text),"opus")
        for text in ("이번엔 Astra 주 담당으로 하면 좋을까?", "Astra 주 담당으로 하지 마",
                     "이번엔 Astra 주 담당으로 하는 방식과 기존 방식 비교"):
            self.assertIsNone(routing.required_owner(text))
        self.assertEqual(routing.recommend("Astra 주 담당으로 하지 말고 통계 분석"),"opus")
        text="/r5 ‘지난번엔 Astra 주 담당으로 풀어줘’ 대신 오푸스 주 담당으로 진행해"
        self.assertEqual(routing.required_owner(text),"opus")
        self.assertEqual(routing.recommend(text,"astra"),"opus")
        self.assertEqual(routing.required_owner("이번에는 아스트라 주 연구원으로 진행"),"astra")
        self.enabled.assert_not_called()


class OfflineReviewerStudy(unittest.TestCase):
    def test_independent_keys_and_first_line_scores(self):
        keys = [(False, 100/40), (True, 2*16*sum(math.ceil(n/16) for n in (1, 16, 17))),
                (False, 40), (True, 2*sum(math.comb(10, k) for k in range(3))/2**10),
                (False, 1/(.4+.6/4)), (True, (8+63)-(9+54))]
        self.assertEqual(len(study.CASES), len(keys))
        for case, (valid, value) in zip(study.CASES, keys):
            with self.subTest(case=case[0][:25]):
                verdict, opposite = ("VALID", "INVALID") if valid else ("INVALID", "VALID")
                task = study.prompt(case)
                self.assertLessEqual(len(task), 900)
                self.assertFalse(b.response_checks.UNSAFE.search(task))
                self.assertEqual(study.grade(case, f"{verdict} {value:.6f}\nwork"), "correct")
                self.assertEqual(study.grade(case, f"{opposite} {value:.6f}"),
                                 "false_reject" if valid else "false_accept")
                self.assertEqual(study.grade(case, f"{verdict} {value+1:.6f}"), "numeric")
                for text in ("", "uncertain", f"{verdict} NaN", f"answer\n{verdict} {value:.6f}"):
                    self.assertEqual(study.grade(case, text), "format")

    def test_same_synthetic_draft_and_high_effort_for_each_stack(self):
        case = study.CASES[0]
        with patch.object(b, "worker") as claude, patch.object(b, "astra_worker") as gpt:
            for model in ("55", "56", "astra"):
                study.review(model, case)
        self.assertEqual(claude.call_count, 2)
        for version, call in zip(("5-5", "5-6"), claude.call_args_list):
            self.assertEqual(call.args[0], dict(role="critic", task=study.prompt(case)))
            spec = call.kwargs["plan"]["roles"]["critic"]
            self.assertEqual((spec["account"], spec["model"], spec["effort"]),
                             ("B", "claude-opus-" + version, "high"))
        gpt.assert_called_once()
        self.assertEqual(gpt.call_args.args[0], dict(role="peer", task=study.prompt(case)))
        self.assertEqual(gpt.call_args.args[1]["astra"]["effort"], "high")


if __name__ == "__main__":
    unittest.main()
