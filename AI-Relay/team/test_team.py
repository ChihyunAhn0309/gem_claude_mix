"""Offline tests. No live credentials, network calls or model invocations."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import bridge as b, measure
else:
    import bridge as b
    import measure

def job(role="builder", task="Propose a patch"):
    return {"role":role,"task":task,"context":"" if role in ("critic","tester") else "minimal input"}

def request(*jobs):
    return {"batch":"trial9","action":"run","accounts":"dual","level":2,"jobs":list(jobs)}

def fake_response(cmd,cwd,env,seconds,data):
    assert "--restricted" in cmd and cmd[cmd.index("--tools")+1]==""
    assert "--strict-mcp-config" in cmd and "mcp__*" in cmd
    assert "--no-session-persistence" in cmd and "--bare" not in cmd
    assert not Path(cwd).samefile(Path.cwd())
    assert not any(Path(cwd).iterdir())
    assert "ANTHROPIC_API_KEY" not in env and "GEMINI_API_KEY" not in env
    assert env["CLAUDE_CODE_MAX_RETRIES"]=="0"
    assert json.loads(data)["assignment"] not in cmd
    model=cmd[cmd.index("--model")+1]
    init={"type":"system","subtype":"init","model":model,"tools":[],"mcp_servers":[],"permissionMode":"dontAsk"}
    final={"type":"result","stop_reason":"end_turn",
        "result":"private output", "subtype":"success","is_error":False,
        "usage":{"input_tokens":45},
        "modelUsage":{model:{"inputTokens":50,"outputTokens":20,"cacheReadInputTokens":30,
                           "cacheCreationInputTokens":0}}}
    return subprocess.CompletedProcess(cmd,0,(json.dumps(init)+"\n"+json.dumps(final)).encode(),b"")

class Check(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for key in ("AI_RELAY_ACCOUNTS","AI_RELAY_LEVEL","AI_RELAY_BATCH"):
            os.environ.pop(key,None)
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)
        self.enterContext(patch.object(b,"ACCOUNT_DIRS",{"A":self.folder,"B":self.folder/"secondary"}))
        self.patch=patch.object(b,"LEDGER",self.folder)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_stdio(self):
        msgs=[{"id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}},
              {"method":"notifications/initialized"},{"id":2,"method":"tools/list"},
              {"id":3,"method":"tools/call","params":{"name":"delegate","arguments":request()}}]
        raw="\n".join(json.dumps(msg) for msg in msgs)+"\n"
        proc=subprocess.run([sys.executable,"-I","-B",b.__file__],input=raw.encode(),capture_output=True,timeout=6)
        init,tools,bad=[json.loads(s) for s in proc.stdout.splitlines()]
        self.assertEqual(init["result"]["serverInfo"]["name"],"claude-relay")
        self.assertEqual(tools["result"]["tools"][0]["name"],"delegate")
        self.assertTrue(bad["result"]["isError"])

    def test_validation(self):
        for jobs in [[],[job()]*3,[job(),job("tester")],
                     [job("x")],[job(task="a"*1801)],[job(task='{"password":"sensitive"}')],
                     [job(task="Bearer secretkey123")],[{**job(),"shell":"python"}]]:
            self.assertRaises(ValueError,b.validate,request(*jobs))
        for bad in ["../here","secret.txt",None,"x"*65]:
            self.assertRaises(ValueError,b.validate,{**request(job()),"batch":bad})

    def test_skip(self):
        with patch.object(b,"account_check",return_value={"status":"login_required"}),patch.object(b,"worker") as worker:
            self.assertEqual(b.delegate(request(job()))["worker_calls"],0)
            self.assertEqual(b.delegate({"action":"check"})["worker_calls"],0)
            worker.assert_not_called()
            self.assertFalse(list(self.folder.iterdir()))

    def test_plan_only(self):
        path=Path(__file__)
        with patch.object(b,"CLAUDE",path),patch.object(b,"invoke") as inv:
            for provider,plan,method,expect in [
                ("firstParty","team","claude.ai","ready"),("firstParty","team","apiKey","subscription_not_confirmed"),
                ("firstParty","pro","claude.ai","subscription_not_confirmed"),
                ("firstParty",None,"claude.ai","subscription_not_confirmed"),
                ("bedrock","pro","claude.ai","subscription_not_confirmed")]:
                inv.return_value=subprocess.CompletedProcess([],0,json.dumps(
                    dict(loggedIn=True,authMethod=method,subscriptionType=plan,apiProvider=provider,
                         email="test@example.invalid",configDirectory=str(self.folder))).encode())
                self.assertEqual(b.status(),expect)

    def test_two_roles_and_duplicate(self):
        pair=request(job(), job("tester","Design edge cases"))
        with patch.object(b,"account_check",return_value={"status":"ready"}),patch.object(b,"invoke",side_effect=fake_response),\
             patch.dict(os.environ,ANTHROPIC_API_KEY="fake",GEMINI_API_KEY="dummy"):
            response=b.delegate(pair)
            self.assertEqual([w["role"] for w in response["workers"]],["builder","tester"])
            self.assertEqual(response["status"],"ok")
            self.assertEqual(response["workers"][0]["tokens"]["input"],50)
            self.assertEqual(b.delegate(pair)["worker_calls"],0)
            ledger=b.ledger_file(pair["batch"]).read_text()
            for text in ["private output","minimal input","Design edge cases","fake"]:
                self.assertNotIn(text,ledger)

    def test_no_retries(self):
        with patch.object(b,"account_check",return_value={"status":"ready"}),patch.object(b,"invoke",side_effect=subprocess.TimeoutExpired("claude",1)) as inv:
            result=b.delegate(request(job()))
            self.assertEqual(result["workers"][0]["status"],"timeout_no_retry")
            self.assertEqual(b.delegate(request(job()))["worker_calls"],0)
            self.assertEqual(inv.call_count,1)
        self.assertIsNone(b.tokens({}))

    def test_no_false_success(self):
        with patch.object(b,"status",return_value="ready"),patch.object(b,"AGY",Path(__file__)),\
             patch.object(measure,"gemini",return_value={"pass":True}) as gemini:
            result=measure.run(True)
            self.assertEqual(result["status"],"team_not_verified")
            self.assertEqual(result["verdict"],"inconclusive")
            self.assertEqual(gemini.call_count,1)

    def test_measure_requires_observed_gemini_model_and_sanitizes_counts(self):
        def stream(model):
            events=[dict(event="init",conversation_id="private",init={"model":model}),
                    dict(event="result",result=dict(conversation_id="private",status="SUCCESS",
                        usage=dict(total_tokens=40,thinking_tokens="private"),response=json.dumps(measure.EXPECTED)))]
            return subprocess.CompletedProcess([],0,b"\n".join(json.dumps(e).encode() for e in events),b"")
        settings={"permissions":{"allow":[],"deny":["user_restriction"]},"useG1Credits":False}
        with patch.object(measure.launch,"session_settings",return_value=settings), \
                patch.object(b,"invoke",side_effect=[stream(measure.MODEL),stream("other"),stream(None)]) as inv:
            result=measure.gemini()
            self.assertTrue(result["pass"])
            self.assertNotIn("private",json.dumps(result))
            self.assertEqual(result["gemini"]["observed_model"],measure.MODEL)
            self.assertIn("stream-json",inv.call_args.args[0])
            self.assertIn("user_restriction",inv.call_args.args[0][-1])
            self.assertEqual(measure.gemini()["error"],"gemini_model_changed")
            self.assertEqual(measure.gemini()["error"],"gemini_model_unconfirmed")

    def test_paired_controls_include_valid_wrong_answers_but_no_retries(self):
        for text in ("refused", '{"A":[50,33.33],"B":[0,0],"B":[-20,-25]}',
                     '{"A":[50,33.33],"B":[NaN,-25]}'):
            self.assertIsNone(measure.grade(text))
        self.assertIs(measure.grade('{"A":[50,33.33],"B":[0,0]}'),False)
        def trial(batch=None):
            if batch:
                b.delegate({"action":"run","accounts":"A","level":1,"batch":batch,"jobs":[job("analyst")]})
            return {"pass":False,"completed":completed}
        def response(*args):
            proc=fake_response(*args)
            proc.stdout=proc.stdout.replace(b"private output",b'{\\"A\\":[1,2],\\"B\\":[3,4]}')
            return proc
        for paired,completed,expected in ((True,True,2),(True,False,1),(False,True,1)):
            with patch.object(b,"account_check",return_value={"status":"ready"}),patch.object(b,"AGY",Path(__file__)),\
                 patch.object(measure,"gemini",side_effect=trial) as lead,patch.object(b,"invoke",side_effect=response) as inv:
                result=measure.run(not paired,paired=paired)
                self.assertEqual(result["verdict"],"inconclusive")
                self.assertEqual(lead.call_count,expected)
                self.assertEqual(inv.call_count,expected)

    def test_team_vs_solo(self):
        def gemini(batch=None):
            if batch:
                b.delegate({"action":"run","accounts":"A","level":1,"batch":batch,"jobs":[job("analyst")]})
            return {"pass":True,"completed":True,"gemini":{"model":"one","observed_model":"one",
                    "requested_model":"one","total":60 if batch else 80}}
        def model(*args):
            proc=fake_response(*args)
            prefix,raw=proc.stdout.rsplit(b"\n",1)
            msg=json.loads(raw)
            msg["result"]=json.dumps(measure.EXPECTED)
            proc.stdout=prefix+b"\n"+json.dumps(msg).encode()
            return proc
        with patch.object(b,"account_check",return_value={"status":"ready"}),patch.object(b,"AGY",Path(__file__)),\
             patch.object(measure,"gemini",side_effect=gemini),patch.object(b,"invoke",side_effect=model):
            result=measure.run(True)
            self.assertEqual(result["status"],"ok")
            self.assertEqual(result["verdict"],"not_both_lower")
            self.assertTrue(result["comparison"]["gemini"]["lower"])
            self.assertFalse(result["comparison"]["claude"]["lower"])
            self.assertFalse(measure.correct('{"A":[50,50],"B":[0,0]}'))

if __name__=="__main__":
    unittest.main()
