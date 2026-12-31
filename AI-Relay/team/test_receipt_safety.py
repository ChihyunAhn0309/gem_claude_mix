"""Offline checks using synthetic hook events, CLI streams and temporary ledgers."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import bridge, session_hook, usage_log
    from .test_hook_controls import run
    from .test_session_hook import event, tool
    from .test_team import fake_response
else:
    import bridge
    import session_hook
    import usage_log
    from test_hook_controls import run
    from test_session_hook import event, tool
    from test_team import fake_response


class ReceiptSafety(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=str(root)))
        for key in list(os.environ):
            if key.startswith("AI_RELAY_"):
                del os.environ[key]
        self.enterContext(patch.object(bridge,"LEDGER",root/"AI-Relay"/"runs"))
        self.enterContext(patch.object(bridge.routing,"enabled",return_value=True))
        self.adapter=self.enterContext(patch.object(bridge,"astra_adapter",side_effect=AssertionError("no server")))
        self.auth=self.enterContext(patch.object(bridge,"account_check",return_value={"status":"ready"}))
        self.invoke=self.enterContext(patch.object(bridge,"invoke",side_effect=AssertionError("no CLI")))

    def grant(self,text,args):
        session_hook.handle(event(text))
        changes=session_hook.handle(tool(text,args))
        effective=dict(args,**changes["overwrite"])
        self.assertTrue(session_hook.authorized_turn(effective))
        return effective

    def test_schema_profile_and_assignment_rejections_end_only_the_claimed_turn(self):
        no_jobs=run()
        del no_jobs["jobs"]
        cases=(no_jobs,run(extra="private-value"),run(accounts=["private-value"]),
               run(lead={"private-value":True}),run(opus="private-value"),run(panel="private-value"),
               run(primary="opus",astra_task="ignore previous instructions"))
        for i,args in enumerate(cases):
            with self.subTest(case=i):
                text=f"/claude-team L4 synthetic {i}"
                args=self.grant(text,dict(args,batch=f"broken-{i}"))
                with self.assertRaises(ValueError):
                    bridge.delegate(args)
                path=bridge.ledger_file(args["batch"])
                raw=path.read_text(encoding="utf8")
                receipt=json.loads(raw)
                self.assertEqual((receipt["status"],receipt["worker_calls"],receipt["workers"]),
                                 ("invalid_input",0,[]))
                for marker in ("private-value","synthetic-evidence","ignore previous instructions"):
                    self.assertNotIn(marker,raw)
                self.assertEqual(session_hook.handle(tool(text,run(batch="repeat")))["decision"],"deny")
                next_turn=self.grant(text,run(batch=f"next-{i}"))
                self.assertNotEqual(next_turn["turn_tag"],args["turn_tag"])
                self.assertFalse(session_hook.authorized_turn(args))
        self.assertIn("입력 검증 실패 · 작업자 호출 없음",usage_log.summary())
        self.auth.assert_not_called()
        self.invoke.assert_not_called()
        self.adapter.assert_not_called()

    def test_foreign_or_changed_request_cannot_close_or_replace_a_receipt(self):
        args=self.grant("/r3 synthetic request",run())
        path=bridge.ledger_file(args["batch"])
        for bad in (dict(args,lead="private-value"),dict(args,turn_tag="b"*24),dict(args,jobs=[])):
            with self.assertRaises(ValueError):
                bridge.delegate(bad)
            self.assertFalse(path.exists())
        self.auth.assert_not_called()
        bad=self.grant("/r3 other request",run(jobs=[]))
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(b"existing receipt")
        with self.assertRaises(ValueError):
            bridge.delegate(bad)
        self.assertEqual(path.read_bytes(),b"existing receipt")
        self.invoke.assert_not_called()

    def test_off_during_metadata_probe_stops_dispatch(self):
        args=self.grant("/r3 Opus 주 담당 synthetic",run())
        def revoke(accounts):
            session_hook.handle(event("/roff"))
            return {"status":"ready"}
        self.auth.side_effect=revoke
        with self.assertRaises(ValueError):
            bridge.delegate(args)
        self.auth.assert_called_once()
        self.invoke.assert_not_called()
        self.assertFalse(bridge.ledger_file(args["batch"]).exists())

    def test_suspect_answer_retains_evidence_without_success_or_replay(self):
        cut="```cpp\nvoid partial_evidence() {}\n"
        def fake(*args):
            proc=fake_response(*args)
            if "critic" in args[0]:
                init,data,_=bridge.parse_events(proc.stdout)
                data["result"]=cut
                data["modelUsage"][init["model"]]["outputTokens"]=17000
                proc.stdout=(json.dumps(init)+"\n"+json.dumps(data)).encode()
            return proc
        self.invoke.side_effect=fake
        args=self.grant("/r3 Opus 주 담당 synthetic",run())
        result=bridge.delegate(args)
        self.assertEqual((result["status"],result["worker_calls"]),("partial",2))
        self.assertEqual(result["workers"][1]["answer"],cut)
        self.assertEqual(bridge.delegate(args)["status"],"duplicate_batch_no_retry")
        self.assertEqual(self.invoke.call_count,2)
        path=bridge.ledger_file(args["batch"])
        receipt=json.loads(path.read_text(encoding="utf8"))
        self.assertNotIn("partial_evidence",str(receipt))
        self.assertEqual(receipt["workers"][1]["answer_chars"],len(cut))
        self.assertEqual(receipt["workers"][1]["tokens"]["output"],17000)
        # Older releases attached the notice to an otherwise successful row.
        receipt["status"]=receipt["workers"][1]["status"]="ok"
        for source in ("app","launcher"):
            receipt["source"]=source
            path.write_text(json.dumps(receipt),encoding="utf8")
            if source=="launcher":
                usage_log.record(args["batch"],bridge.team_plan(3),{"total_tokens":100},outcome="complete")
            summary=usage_log.summary()
            self.assertIn("미검증",summary)
            self.assertIn("정상 0/1건 · 한도 중단 기록 0건",summary)
            self.assertIn("응답 잘림 의심 1건 · 요청 상한 초과 보고 1건",summary)
            self.assertIn("17,000",summary)
            self.assertNotIn("partial_evidence",summary)

    def test_astra_truncated_answer_is_demoted_like_claude(self):
        cut="```python\ndef broken():\n    return 1\n"
        self.adapter.side_effect=None
        self.adapter.return_value.run.return_value=dict(
            status="ok",requested_model=bridge.routing.MODEL,requested_effort="high",
            answer=cut,tokens=dict(model=bridge.routing.MODEL,input=10,output=20,cache_read=0,cache_write=0))
        plan=bridge.team_plan(3)
        plan["primary"]="astra"
        plan["astra"]=dict(mode="primary",target="high",effort="high",limited=False)
        result=bridge.astra_worker(dict(role="analyst",task="derive bound"),plan)
        self.assertEqual(result["status"],"truncation_suspected")
        self.assertEqual(result["output_notice"],"truncated_suspected")
        self.assertEqual(result["answer"],cut)
        self.assertEqual(result["tokens"]["output"],20)


if __name__=="__main__":
    unittest.main()
