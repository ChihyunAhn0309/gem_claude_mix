"""Simulated Codex frames and current-turn MCP reports, without live accounts."""
from pathlib import Path
import json
import os
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import bridge as b, codex_peer as peer, test_codex_peer as protocol, session_hook as h
    from .test_session_hook import event, tool
    from .test_team import fake_response
else:
    import bridge as b
    import codex_peer as peer
    import test_codex_peer as protocol
    import session_hook as h
    from test_session_hook import event, tool
    from test_team import fake_response


class DeliveryEvidence(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=str(root)))
        for name in list(os.environ):
            if name.startswith("AI_RELAY_"):
                del os.environ[name]
        self.enterContext(patch.object(b,"LEDGER",root/"AI-Relay"/"runs"))
        self.enterContext(patch.object(b.routing,"enabled",return_value=True))
        self.enterContext(patch.object(b,"account_check",return_value={"status":"ready"}))
        self.claude=self.enterContext(patch.object(b,"invoke",side_effect=fake_response))
        self.enterContext(patch.object(b,"astra_adapter",return_value=peer))
        self.enterContext(patch.object(peer,"capabilities",return_value={
            "model":peer.MODEL,"status":"ready","efforts":["high"]}))

    def run_app(self,answer,mode):
        prompt="/r3 수치 해석"
        meta={"modelName":"gemini-4-carbon-high"}
        h.handle(dict(event(prompt),**meta))
        args=dict(action="run",level=3,accounts="dual",batch="simulated-delivery",
                  jobs=[dict(role="analyst",task="assess average"),
                        dict(role="critic",task="check denominator")])
        args.update(h.handle(dict(tool(prompt,args),**meta))["overwrite"])
        request=dict(id=1,method="tools/call",params=dict(name="delegate",arguments=args))
        frames=protocol.transcript()
        frames[-3]["params"]["item"]["text"]=answer
        if mode=="missing":
            del frames[-2]
        with protocol.TestPeer().fake(frames) as server:
            raw=b.handle(request)["result"]["content"][0]["text"]
            server.assert_called_once()
        self.claude.assert_called_once()
        result=json.loads(raw)
        log=b.ledger_file(args["batch"]).read_text("utf8")
        self.assertNotIn(answer,log)
        record=json.loads(log)
        self.assertEqual(record["lead"],"neon")
        with patch.dict(os.environ,AI_RELAY_COMPACT="0"):
            verbose=b._mcp_result(record)
        for packet in [result,verbose]:
            self.assertNotIn("lead",packet)
            self.assertNotIn("opus",packet)
            self.assertEqual(packet["observed_lead"],"gemini-carbon-high")
            self.assertEqual(packet["status"],"partial")
            self.assertIn("미확인",packet["relay_team"])
        self.assertEqual(record["lead"],"neon")
        self.assertEqual(record["worker_calls"],2)
        self.assertFalse(h._verified_workers(record,"astra",3))
        return next(w for w in result["workers"] if w["account"]=="GPT")

    def test_missing_usage_keeps_only_screened_body_and_no_success(self):
        text="Synthetic result 1701"
        row=self.run_app(text,"missing")
        self.assertEqual(row["status"],"usage_unconfirmed")
        self.assertIsNone(row["tokens"])
        self.assertEqual(row["answer"],text)

    def test_quarantined_reply_keeps_reason_even_without_usage(self):
        row=self.run_app("password=synthetic_credential","missing")
        self.assertEqual(row["status"],"quarantined")
        self.assertEqual(row["quarantine_reason"],"secret_filter")
        self.assertNotIn("answer",row)

    def test_partial_omits_default_lead_in_both_output_modes(self):
        row=self.run_app("~~~python\nprint('synthetic')","present")
        self.assertEqual(row["status"],"truncation_suspected")
        self.assertEqual(row["tokens"]["output"],73)

    def test_usage_exception_cannot_skip_content_or_model_checks(self):
        plan=b.team_plan(3)
        plan["astra"]={"effort":"high"}
        for changes,expected in [
                (dict(answer="secret=demo"),"quarantined"),
                (dict(requested_model="other"),"model_unconfirmed"),
                (dict(requested_effort="medium"),"model_unconfirmed"),
                (dict(tokens=dict(model="wrong")),"model_unconfirmed"),
                (dict(status="limit"),"limit")]:
            sample=dict(requested_model=peer.MODEL,requested_effort="high",
                        answer="synthetic result",tokens=None,status="usage_unconfirmed")
            sample.update(changes)
            with self.subTest(case=changes),patch.object(peer,"run",return_value=sample):
                result=b.astra_worker(dict(role="analyst",task="sum"),plan)
                self.assertEqual(result["status"],expected)
                self.assertNotIn("answer",result)


if __name__=="__main__":
    unittest.main()
