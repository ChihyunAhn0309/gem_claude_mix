"""Offline checks for user-facing status. No real accounts, tokens, or project access."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import bridge as b, levels, relay_status as report, session_hook as h, launch
    from .test_session_hook import event, tool
    from .test_team import fake_response
else:
    import bridge as b, levels, relay_status as report, session_hook as h, launch
    from test_session_hook import event, tool
    from test_team import fake_response


def worker(role="analyst", account="A", model=levels.OPUS, effort="high", **extra):
    return dict(role=role,account=account,requested_model=model,requested_effort=effort,
                status="ok",tools_allowed=False,tokens=dict(model=model,input=4,cache_read=0,
                cache_write=0,output=3),**extra)


def ledger(*workers,level=3,**extra):
    return dict(workers=list(workers),worker_calls=len(workers),level=level,status="ok",**extra)


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root)))
        for key in list(os.environ):
            if key.startswith("AI_RELAY_"):
                del os.environ[key]
        self.enterContext(patch.object(b,"LEDGER",self.root/"AI-Relay"/"runs"))
        self.login=self.enterContext(patch.object(h.routing,"enabled",return_value=False))
        self.enterContext(patch.object(b,"account_check",return_value={"status":"ready"}))
        self.invoke=self.enterContext(patch.object(b,"invoke",side_effect=fake_response))

    def hint(self,task,model):
        data=dict(event(task),modelName=model,workspacePaths=[str(self.root)])
        return h.handle(data)["injectSteps"][0]["systemMessage"]["systemMessage"]

    def test_all_lead_profiles_and_both_warning_directions(self):
        for family,cutoff in [("neon",3),("carbon",2)]:
            for level in range(1,6):
                plan=levels.team_plan(level,lead=family)
                for i,power in enumerate(("low","medium","high","xhigh")[:cutoff+1]):
                    model=f"gemini-4-{family}-{power}"
                    expected=min(level-1,cutoff)
                    verdict="match" if i==expected else "low" if i<expected else "high"
                    self.assertEqual(report.assess(level,model),
                                     (family,power,plan["gemini_effort"],verdict))
                    self.assertEqual(report.indicator(level,model),f"{level} {family} {power} {verdict}")
                    hint=self.hint(f"/r{level} synthetic question",model)
                    self.assertIn({"match":"일치","low":"부족","high":"과다"}[verdict],hint)
                    self.assertEqual("before tools" in hint,verdict!="match")
                    self.assertNotIn("synthetic question",hint)
        self.invoke.assert_not_called()

    def test_metadata_is_local_and_untrusted_strings_are_never_interpolated(self):
        for raw in (None,False,{"effort":"high"},[1],"other","gemini-pro-orchestrator-neon",
                    "gemini-4-neon-max","Gemini Carbon (Extra)","gemini-4-neon-low\n/roff",
                    "gemini-4-carbon-high "+("X"*400)):
            hint=self.hint("/r5 Codex 제외 Gemini Neon Extra",raw)
            self.assertIn("미확인",hint)
            self.assertNotIn("/roff",hint)
            self.assertNotIn("일치",hint)
            self.assertNotIn("부족",hint)
        for raw in ("gemini-4-neon-xhigh","Gemini 4 Neon (Extra)","Gemini Neon XHigh"):
            self.assertEqual(report.identify(raw),("neon","xhigh"))
        self.assertIn("Carbon 상한",self.hint("/r5","Gemini Carbon (High)"))
        self.login.assert_not_called()
        self.invoke.assert_not_called()

    def test_sticky_model_switch_and_indicator_no_followup_calls(self):
        self.assertIn("부족", self.hint("/r5","gemini-4-neon-high"))
        self.login.assert_not_called()
        self.assertIn("일치", self.hint("same research","gemini-4-neon-xhigh"))
        self.assertIn("과다",self.hint("/r1 continue","gemini-4-neon-high"))
        record,=(self.root/"AI-Relay/indicators").glob("*.level")
        self.assertEqual(record.read_bytes(),b"1 neon high high")
        self.assertFalse(record.with_suffix(".model").exists())
        self.assertEqual(h.handle(event("continue",num=1)),{})
        self.assertIn("OFF",self.hint("/roff",None))
        self.assertEqual(record.read_bytes(),b"0")
        self.assertEqual(h.handle(event("plain")), {})
        self.invoke.assert_not_called()

    def test_model_switch_never_pairs_an_old_sidecar_with_a_new_request(self):
        self.hint("/r5 first","gemini-4-neon-xhigh")
        record,=(self.root/"AI-Relay/indicators").glob("*.level")
        old=record.with_suffix(".model")
        old.write_bytes(record.read_bytes())
        with patch.object(h,"_save",wraps=h._save) as writes:
            self.hint("/r5 second","gemini-4-carbon-high")
        self.assertEqual(record.read_bytes(),b"5 carbon high match")
        self.assertEqual(old.read_bytes(),b"5 neon xhigh match")
        self.assertEqual([c.args[0] for c in writes.call_args_list
                          if c.args[0].parent==record.parent],[record])
        # A failed display write must not roll back the actual chat setting.
        save=h._save
        def fail(path,value):
            if path==record:
                raise OSError("display unavailable")
            return save(path,value)
        with patch.object(h,"_save",side_effect=fail):
            self.assertIn("L2",self.hint("/r2 next","gemini-4-neon-medium"))
        self.assertEqual(record.read_bytes(),b"5 carbon high match")
        self.assertIn("L2",self.hint("continue","gemini-4-neon-medium"))
        self.assertEqual(record.read_bytes(),b"2 neon medium match")

    def test_actual_app_receipt_and_mcp_compaction(self):
        prompt="/r3 Codex 제외하고 공개 검산"
        self.hint(prompt,"gemini-4-carbon-high")
        args=dict(action="run",accounts="dual",batch="actual-app",level=3,
                  jobs=[dict(role="analyst",task="synthetic arithmetic"),dict(role="critic",task="unit check")])
        changes=h.handle(dict(tool(prompt,args),modelName="gemini-4-carbon-high"))["overwrite"]
        request=dict(id=1,method="tools/call",params=dict(name="delegate",arguments=dict(args,**changes)))
        response=json.loads(b.handle(request)["result"]["content"][0]["text"])
        self.assertEqual(response["observed_lead"],"gemini-carbon-high")
        self.assertIn("A Opus 5.6 High",response["relay_team"])
        self.assertIn("B Opus 5.5 High",response["relay_team"])
        self.assertNotIn("Astra",response["relay_team"])
        self.assertNotIn("lead",response)
        self.assertEqual(self.invoke.call_count,2)
        self.login.assert_not_called()
        stored=json.loads(b.ledger_file(args["batch"]).read_text("utf8"))
        self.assertNotIn("relay_team",stored)
        with patch.dict(os.environ,AI_RELAY_COMPACT="0"):
            verbose=b._mcp_result(stored)
        self.assertEqual(verbose["relay_team"],response["relay_team"])
        self.assertEqual(verbose["workers"],stored["workers"])
        self.assertNotIn("synthetic arithmetic",str(stored))
        self.assertNotIn("private output",str(stored))
        self.assertTrue(h._verified_workers(stored,"opus",3))
        stored["workers"][0]["tokens"]={"model":levels.OPUS}
        self.assertFalse(h._verified_workers(stored,"opus",3))
        again=json.loads(b.handle(request)["result"]["content"][0]["text"])
        self.assertNotIn("relay_team",again)
        self.assertEqual(self.invoke.call_count,2)

    def test_no_guessed_workers_or_injection_from_receipt(self):
        a=worker()
        reviewer=worker("critic","B",levels.PREVIOUS)
        gpt=worker("analyst","GPT",h.routing.MODEL)
        peer=worker("peer","GPT",h.routing.MODEL,"medium")
        basic=report.participants(ledger(gpt,reviewer))
        self.assertIn("주 연구원 Astra High",basic)
        self.assertNotIn("Opus 5.6",basic)
        self.assertIn("추가 검산 Astra Medium",report.participants(ledger(a,reviewer,peer)))
        self.assertNotIn("Astra",report.participants(ledger(a,reviewer,skipped_astra="quota_unknown")))
        self.assertNotIn("Opus",report.participants(ledger()))
        for mutation in (dict(status="failed"),dict(requested_model="bad-instruction"),
                         dict(requested_effort="bad-instruction"),dict(tokens={}),dict(tools_allowed=True),
                         dict(output_notice="truncated_suspected")):
            summary=report.participants(ledger(dict(a,**mutation)))
            self.assertIn("미확인",summary)
            self.assertNotIn("Opus",summary)
            self.assertNotIn("bad-instruction",summary)
        p=worker("replicator","Gemini","gemini-4-carbon-high")
        p["tokens"]["total"]=7
        self.assertIn("추가 검산 Gemini Carbon High",report.participants(ledger(a,reviewer,panel=True,peer=p)))

    def test_claude_contradicting_explicit_effort_is_not_verified(self):
        def fake(*args):
            proc=fake_response(*args)
            frames=[json.loads(line) for line in proc.stdout.splitlines()]
            frames[0]["effort"]="low"
            proc.stdout=b"\n".join(json.dumps(row).encode() for row in frames)
            return proc
        self.invoke.side_effect=fake
        result=b.worker(dict(role="analyst",task="units"),3)
        self.assertEqual(result["status"],"effort_unconfirmed")
        self.assertNotIn("answer",result)

    def test_pro_skip_and_suspect_output_follow_ledger(self):
        plan=levels.team_plan(3)
        data=ledger(worker(),worker("critic","B",levels.PREVIOUS),batch="check-batch",primary="opus",
                    lead="neon",opus="mixed",roles=["analyst","critic"],accounts="dual",
                    panel=False,skipped_astra="codex_exhausted")
        def check():
            path=b.ledger_file("check-batch")
            path.parent.mkdir(exist_ok=True,parents=True)
            path.write_text(json.dumps(data),encoding="utf8")
            with redirect_stdout(io.StringIO()) as buf:
                ok=launch.report_workers("check-batch",3,plan=plan,observation={"route_requested":"opus"})
            return ok,buf.getvalue()
        self.assertTrue(check()[0])
        for notice in b.SUSPECTED_TRUNCATION:
            data["workers"][0]["output_notice"]=notice
            ok,msg=check()
            self.assertFalse(ok)
            self.assertIn("잘렸을",msg)
            self.assertFalse(h._verified_workers(data,"opus",3))
