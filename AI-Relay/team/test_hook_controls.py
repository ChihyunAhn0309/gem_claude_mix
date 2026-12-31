"""Offline, synthetic requests for the hook/bridge authorization boundary."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import bridge, session_hook as h
    from .test_session_hook import event, tool, lazy, ONE, TWO
else:
    import bridge
    import session_hook as h
    from test_session_hook import event, tool, lazy, ONE, TWO


def run(**kwargs):
    args=dict(action="run",accounts="dual",level=3,batch="synthetic",
              jobs=[dict(role="analyst",task="sum",context="synthetic-evidence"),
                    dict(role="critic",task="units")])
    return dict(args,**kwargs)


class TurnControls(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=str(self.root)))
        for key in list(os.environ):
            if key.startswith("AI_RELAY_"):
                del os.environ[key]
        self.login=self.enterContext(patch.object(h.routing,"enabled",return_value=True))

    def permit(self,text,args,**identity):
        result=h.handle(dict(tool(text,args),**identity))
        self.assertNotIn("decision",result)
        effective=dict(args,**result["overwrite"])
        self.assertTrue(h.authorized_turn(effective))
        return effective

    def reject(self,call):
        self.assertEqual(h.handle(call).get("decision"),"deny")

    def test_off_before_activation_manual_once_and_explicit_reactivation(self):
        h.handle(event("/roff"))
        for message in ("일반 발화","/effort low",None,""):
            h.handle(event(message))
            self.reject(tool(message,run()))
            self.reject(tool(message,lazy(json.dumps(run())),"call_mcp_tool"))
        self.assertEqual(h.handle(tool("일반 발화",run(),"run_command")),{})
        self.assertEqual(h.handle(tool("일반 발화",run(),chat=TWO)),{})
        text="/claude-team L2 검산"
        self.assertIn("[L2 · Medium]",str(h.handle(event(text))))
        actual=self.permit(text,run(level=2))
        self.assertEqual(actual["level"],2)
        self.assertNotIn("primary",actual)
        h.handle(event("계속"))
        self.assertFalse(h.authorized_turn(actual))
        self.reject(tool("계속",run()))
        h.handle(event("/r4 새 작업"))
        self.assertEqual(self.permit("/r4 새 작업",run())["level"],4)

    def test_exclusion_wins_over_science_and_nested_primary_with_or_without_login(self):
        text="/r5 Codex 제외하고 Claude로만 통계 분석"
        for online in (True,False):
            self.login.return_value=online
            h.handle(event(text))
            self.reject(tool(text,run(primary="opus",astra_task="replicate")))
            args=run(primary="astra")
            for encoded in (True,False):
                wrapped=lazy(json.dumps(args) if encoded else args)
                update=h.handle(tool(text,wrapped,"call_mcp_tool"))["overwrite"]["Arguments"]
                actual=json.loads(update) if encoded else update
                self.assertEqual((actual["primary"],actual["level"]),("opus",5))
                self.assertNotIn("astra_task",actual)
                self.assertTrue(h.authorized_turn(actual))
            self.assertEqual(self.permit(text,run(primary="opus")),actual)
            self.assertEqual(bridge.validate(actual)["primary"],"opus")
            with self.assertRaises(ValueError):
                bridge.validate(dict(actual,astra_task="replicate"))
            h.handle(event("/roff"))
            self.assertFalse(h.authorized_turn(actual))
            with self.assertRaises(ValueError):
                bridge.validate(actual)
        self.login.assert_not_called()

    def test_terminal_login_failure_permits_new_turn_without_replay(self):
        text="/r3 Codex 제외하고 검산"
        h.handle(event(text))
        args=self.permit(text,run())
        with patch.object(bridge,"LEDGER",self.root/"AI-Relay"/"runs"), patch.object(
                bridge,"account_check",return_value=dict(status="login_required")),patch.object(bridge,"worker") as call:
            result=bridge.delegate(args)
            self.assertEqual((result["status"],result["worker_calls"]),("account_unavailable",0))
            self.assertNotIn("turn_tag",result)
            self.assertEqual(bridge.delegate(args)["status"],"duplicate_batch_no_retry")
            call.assert_not_called()
            h.handle(event(text))
            self.assertNotEqual(self.permit(text,run(batch="recovered"))["turn_tag"],args["turn_tag"])
            self.assertFalse(h.authorized_turn(args))

    def test_manual_single_account_does_not_change_the_saved_level_or_launcher(self):
        h.handle(event("/r5"))
        for scope in ("A","B"):
            text=f"/claude-team L3 {scope} 검토"
            h.handle(event(text))
            self.reject(tool(text,run()))
            self.reject(tool(text,{"action":"check","accounts":"dual"}))
            one=run(accounts=scope,level=4,claude_effort="xhigh",jobs=run()["jobs"][:1])
            actual=self.permit(text,one)
            self.assertEqual(bridge.validate(actual)["accounts"],scope)
            self.assertEqual((actual["level"],actual["claude_effort"]),(3,"high"))
            self.assertEqual(actual["jobs"],one["jobs"])
            self.assertNotIn("primary",actual)
            self.assertIn("level=5",str(h.handle(event("이어서"))))
        with patch.dict(os.environ,AI_RELAY_BATCH="fixed"):
            for prompt in ("/claude-team L3 A","/claude-team L3 Gemini only"):
                self.assertEqual(h.handle(event(prompt)),{})
                self.assertEqual(h.handle(tool(prompt,run())),{})

    def test_exclusions_apply_to_manual_calls_and_cannot_be_dropped_mid_turn(self):
        text="/claude-team L3 Claude A만 검토"
        h.handle(event(text))
        self.reject(tool(text,run()))
        self.reject(tool(text,lazy(json.dumps(run(accounts="B"))),"call_mcp_tool"))
        self.reject(tool("/claude-team L3 검토",run()))
        allowed=run(accounts="A",jobs=run()["jobs"][:1])
        self.assertNotIn("primary",self.permit(text,allowed))
        h.handle(event("/r3 Gemini만 설명"))
        for accounts in ("A","B","dual"):
            self.reject(tool("/r3 Gemini만 설명",run(accounts=accounts)))
        self.reject(tool("설명",run()))

    def test_exclusions_are_checked_against_the_actual_workers(self):
        text="/r3 Astra 주 담당 Claude A 제외"
        h.handle(event(text))
        self.assertEqual(self.permit(text,run())["primary"],"astra")
        text="/r3 Astra 주 담당 Claude B 제외"
        h.handle(event(text))
        self.reject(tool(text,run()))
        text="/r1 Astra 주 담당 Claude 제외"
        h.handle(event(text))
        args=run(jobs=run()["jobs"][:1])
        self.assertEqual(self.permit(text,args)["primary"],"astra")

    def test_required_astra_never_degrades_to_claude(self):
        text="/r3 Astra 주 담당 통계 분석"
        self.login.return_value=False
        h.handle(event(text))
        self.reject(tool(text,run(primary="opus")))
        self.login.return_value=True
        self.reject(tool(text,run(accounts="B")))
        self.reject(tool(text,run(opus="55")))
        self.reject(tool(text,run(panel=True)))
        self.assertEqual(self.permit(text,run())["primary"],"astra")

    def test_same_turn_first_event_replay_and_changed_payload(self):
        text="/r3 Codex 제외하고 Claude로만 통계 분석"
        h.handle(event(text))
        args=run(primary="opus")
        first=self.permit(text,args)
        h.handle(event(text))
        self.assertEqual(self.permit(text,args),first)
        self.reject(tool(text,dict(args,batch="second")))
        altered=deepcopy(args)
        altered["jobs"][0]["context"]="changed"
        self.reject(tool(text,altered))
        self.assertTrue(h.authorized_turn(first))
        for delta in ({"accounts":"A"},{"level":5},{"panel":True},{"batch":"second"},
                      {"primary":"astra"},{"astra_task":"added"},{"jobs":altered["jobs"]},
                      {"turn_tag":"a"*24},{"turn_tag":"../private"},{"claude_effort":"low"}):
            self.assertFalse(h.authorized_turn(dict(first,**delta)))
        self.assertFalse(h.authorized_turn(args))
        h.handle(event("다른 질문"))
        self.assertFalse(h.authorized_turn(first))
        self.reject(tool(text,args))
        self.permit("다른 질문",dict(args,batch="second"))

    def test_stable_id_blocks_replay_but_distinguishes_identical_turns(self):
        text="/r3 private-question"
        for field in ("turnId","userMessageId","lastUserInputId"):
            ident={field:"private-turn-1"}
            h.handle(dict(event(text),**ident))
            first=self.permit(text,run(),**ident)
            h.handle(dict(event(text),**ident))
            self.reject(dict(tool(text,run(batch="another")),**ident))
            h.handle(dict(event(text),**{field:"private-turn-2"}))
            self.assertFalse(h.authorized_turn(first))
            self.reject(dict(tool(text,run()),**ident))
            self.permit(text,run(batch="another"),**{field:"private-turn-2"})
            for path in self.root.rglob("*"):
                if path.is_file():
                    for value in ("private-question","private-turn","synthetic-evidence",ONE):
                        self.assertNotIn(value.encode(),path.read_bytes())
            h.handle(event("/roff"))

    def test_no_stable_id_identical_prompt_after_terminal_receipt_is_a_new_turn(self):
        text="/r3 반복 문제"
        h.handle(event(text))
        args=self.permit(text,run())
        receipt=self.root/"AI-Relay"/"runs"/"batch-synthetic.json"
        receipt.parent.mkdir()
        data={k:args[k] for k in ("batch","level","primary","turn_tag")}
        for status in ("started","failed"):
            receipt.write_text(json.dumps(dict(data,source="app",status=status)),encoding="utf8")
            h.handle(event(text))
            if status=="started":
                self.reject(tool(text,run(batch="new")))
        self.assertFalse(h.authorized_turn(args))
        self.permit(text,run(batch="new"))

    def test_validation_rejection_closes_claim_for_identical_next_turn(self):
        text="/r3 반복 검증 문제"
        self.login.return_value=False
        h.handle(event(text))
        bad_jobs=[dict(role="analyst",task="sum"),dict(role="critic",task="x"*950)]
        args=self.permit(text,run(batch="badbat",jobs=bad_jobs))
        with patch.object(bridge,"LEDGER",self.root/"AI-Relay"/"runs"):
            msg=dict(jsonrpc="2.0",id=1,method="tools/call",
                     params=dict(name="delegate",arguments=args))
            res=bridge.handle(msg)["result"]
            self.assertTrue(res["isError"])
            payload=json.loads(res["content"][0]["text"])
            self.assertEqual((payload["status"],payload["worker_calls"]),("invalid_input",0))
            # Same turn still blocks a retry before a new user turn arrives.
            self.reject(tool(text,run(batch="retry1")))
            # Next turn with identical prompt text (no turnId) cleanly unlocks.
            h.handle(event(text))
            self.assertFalse(h.authorized_turn(args))
            next_args=self.permit(text,run(batch="fixed2"))
            self.assertNotEqual(next_args["turn_tag"],args["turn_tag"])

    def test_corrupt_or_missing_claim_and_foreign_tag_fail_closed(self):
        text="/r3 검토"
        h.handle(event(text))
        first=self.permit(text,run())
        h.handle(event(text,TWO))
        self.reject(tool(text,first,chat=TWO))
        path=self.root/"AI-Relay"/"chat-claims"/(first["turn_tag"]+".level")
        path.write_bytes(b"bad")
        self.assertFalse(h.authorized_turn(first))
        self.reject(tool(text,first))
        path.unlink()
        self.assertFalse(h.authorized_turn(first))

    def test_concurrent_level_change_invalidates_automatic_grant(self):
        text="/r3 검토"
        h.handle(event(text))
        first=self.permit(text,run())
        path,=(self.root/"AI-Relay"/"chat-levels").iterdir()
        path.write_bytes(b"0")
        self.assertFalse(h.authorized_turn(first))


if __name__=="__main__":
    unittest.main()
