"""No real logins or network. Test identity routing and failure boundaries."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import bridge as b, levels
    from .test_team import job, request, fake_response
else:
    import bridge as b
    import levels
    from test_team import job, request, fake_response


class AccountTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for key in b.OPTIONS | {"batch"}:
            os.environ.pop("AI_RELAY_"+key.upper(),None)
        temp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        dirs={"A":temp/"team","B":temp/"pro"}
        for d in dirs.values():
            d.mkdir()
        self.enterContext(patch.object(b,"CLAUDE",Path(__file__)))
        self.enterContext(patch.object(b,"ACCOUNT_DIRS",dirs))
        self.enterContext(patch.object(b,"LEDGER",temp/"ledger"))
        self.auth={
            k:dict(loggedIn=True,authMethod="claude.ai",apiProvider="firstParty",
                   configDirectory=str(d),subscriptionType="team" if k=="A" else "pro",
                   email=k+"@example.invalid",orgId="fake-org-"+k)
            for k,d in dirs.items()}
        self.calls=[]
        self.auth_calls=[]
        self.enterContext(patch.object(b,"invoke",side_effect=self.invoke))
        self.dual=dict(request(job("analyst","Check a claim"),job("critic","Challenge an assumption")),level=3)

    def invoke(self,cmd,cwd,env,timeout,data=None):
        active="B" if env.get("CLAUDE_CONFIG_DIR")==str(b.ACCOUNT_DIRS["B"]) else "A"
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN",env)
        if active=="A":
            self.assertNotIn("CLAUDE_CONFIG_DIR",env)
        if "auth" in cmd:
            self.assertIn("--restricted",cmd)
            self.auth_calls.append(active)
            return subprocess.CompletedProcess(cmd,0,json.dumps(self.auth[active]).encode(),b"")
        self.calls.append((active,cmd[cmd.index("--agent")+1]))
        return fake_response(cmd,cwd,env,timeout,data)

    def test_separate_contexts_and_alias_only_log(self):
        with patch.dict(os.environ,CLAUDE_CONFIG_DIR="wrong",ANTHROPIC_AUTH_TOKEN="never"):
            result=b.delegate(self.dual)
            self.assertEqual(os.environ["CLAUDE_CONFIG_DIR"],"wrong")
        self.assertEqual(result["status"],"ok")
        self.assertCountEqual(self.calls,[("A","analyst"),("B","critic")])
        self.assertEqual([w["context_chars"] for w in result["workers"]],[13,0])
        raw=b.ledger_file("trial9").read_text()+json.dumps(b.delegate({"action":"check"}))
        for field in ("example.invalid","fake-org","never","Challenge an assumption","private output",
                      "configDirectory","authorization"):
            self.assertNotIn(field,raw)
        self.assertEqual(b.delegate(self.dual)["status"],"duplicate_batch_no_retry")
        self.assertEqual(len(self.calls),2)

    def test_duplicate_identity_and_misconfiguration(self):
        for changes,expected in [
                ({"email":" A@EXAMPLE.INVALID "},"duplicate_account"),
                ({"email":None},"identity_unconfirmed"),
                ({"configDirectory":str(b.ACCOUNT_DIRS["A"])},"profile_mismatch"),
                ({"authMethod":"apiKey"},"subscription_not_confirmed"),
                ({"subscriptionType":"team"},"subscription_not_confirmed"),
                ({"loggedIn":False},"login_required")]:
            with self.subTest(expected=expected),patch.dict(self.auth["B"],changes):
                check=b.delegate(self.dual)
                self.assertEqual(check["status"],expected)
                self.assertEqual(check["worker_calls"],0)
        self.assertFalse(self.calls)
        self.assertFalse(b.LEDGER.exists())

    def test_only_selected_profile_is_used(self):
        for key,role in [("A","critic"),("B","analyst")]:
            self.auth_calls.clear()
            self.calls.clear()
            req=dict(request(job(role)),accounts=key,batch="solo-"+key,level=4)
            self.assertEqual(b.delegate(req)["status"],"ok")
            self.assertEqual(self.auth_calls,[key])
            self.assertEqual(self.calls,[(key,role)])

    def test_mode_lock_no_cross_routing(self):
        with patch.dict(os.environ,AI_RELAY_ACCOUNTS="B"):
            for mode in ("A","dual","../profile",None):
                self.assertRaises(ValueError,b.delegate,dict(self.dual,accounts=mode))
            one=request(job())
            del one["accounts"]
            self.assertEqual(b.validate(one)["accounts"],"B")
        self.assertRaises(ValueError,b.validate,one)
        self.assertFalse(self.calls)

    def test_reject_bad_disclosures_or_pairing(self):
        for req in (dict(self.dual,accounts="B"),dict(self.dual,accounts="A"),
                    dict(request(job()),level=3),request(job(),job("analyst","review")),
                    request(job("tester"),job("critic","find a problem")),
                    request(job(task="me@example.invalid")),request(job(task=r"C:\Data\log.txt username=demo")),
                    request(dict(job("tester"),context="unpublished measurements")),
                    request(dict(job(),account="B")),request(job("critic","z"*901))):
            self.assertRaises(ValueError,b.delegate,req)
        self.assertFalse(self.auth_calls)

    def test_limit_is_never_rerouted(self):
        real=self.invoke
        def mixed(cmd,cwd,env,timeout,data=None):
            response=real(cmd,cwd,env,timeout,data)
            if "critic" in cmd:
                response.returncode=1
                response.stdout=response.stdout.replace(b"private output",b"usage limit")
            return response
        with patch.object(b,"invoke",side_effect=mixed):
            result=b.delegate(self.dual)
            self.assertEqual(result["status"],"partial")
            self.assertEqual([w["status"] for w in result["workers"]],["ok","limit"])
            self.assertNotIn("answer",result["workers"][1])
            self.assertEqual(b.delegate(self.dual)["worker_calls"],0)
        self.assertCountEqual(self.calls,[("A","analyst"),("B","critic")])

    def test_research_mode(self):
        for signal in ["연구","실험","재현","가설","통계","문헌","optimization","ablation","research"]:
            self.assertEqual(levels.auto_level("간단히 "+"x"*750+signal),3)
        for level in (4,5):
            self.assertEqual(levels.team_plan(level,"A")["max_workers"],1)
            self.assertEqual(levels.team_plan(level,"dual")["min_workers"],2)
            for scope in ("A","B"):
                self.assertRaises(ValueError,levels.team_plan,level,scope,panel=True)
        self.assertRaises(ValueError,levels.team_plan,2,"C")

    def test_panel_guards_and_single_batch(self):
        if __package__:
            from . import gemini_peer as gp
        else:
            import gemini_peer as gp
        req=dict(self.dual,panel=True,level=4,peer_task="Propose an independent bound")
        for fields in ({"accounts":"A"},{"level":3},{"panel":False},{"peer_task":"a"*901},
                       {"peer_task":"me@example.com"},{"peer_task":"Check a claim"},{"peer_task":""}):
            self.assertRaises(ValueError,b.validate,dict(req,**fields))
        peer=dict(status="ok",answer="untrusted third response",role="replicator",verification="not_verified")
        for level, effort in ((4,"xhigh"),(5,"max")):
            batch=dict(req,level=level,batch=f"panel-{level}")
            with patch.object(gp,"run_peer",return_value=peer) as reviewer:
                out=b.delegate(batch)
                self.assertEqual(out["status"],"ok")
                self.assertEqual([w["requested_effort"] for w in out["workers"]],[effort]*2)
                self.assertEqual(out["peer"]["answer"],peer["answer"])
                self.assertEqual(b.delegate(batch)["worker_calls"],0)
                reviewer.assert_called_once_with(req["peer_task"],"gemini-4-carbon-high")
                record=b.ledger_file(batch["batch"]).read_text()
                self.assertNotIn("third response",record)
                self.assertNotIn("independent bound",record)
        with patch.object(gp,"run_peer",return_value={"status":"timeout_no_retry"}):
            self.assertEqual(b.delegate(dict(req,batch="other"))["status"],"partial")

    def test_fixed_implementations(self):
        for opus,expected in (("56",[levels.OPUS]*2),("55",[levels.PREVIOUS]*2),
                              ("mixed",[levels.OPUS,levels.PREVIOUS])):
            out=b.delegate(dict(self.dual,batch="job-"+opus,opus=opus,level=5))
            self.assertEqual([w["tokens"]["model"] for w in out["workers"]],expected)
            self.assertEqual([w["requested_effort"] for w in out["workers"]],["max","max"])
        with patch.dict(os.environ,AI_RELAY_OPUS="56",AI_RELAY_LEAD="carbon",AI_RELAY_CLAUDE_EFFORT="xhigh"):
            self.assertRaises(ValueError,b.validate,dict(self.dual,opus="55"))
            self.assertRaises(ValueError,b.validate,dict(self.dual,lead="neon"))
            self.assertRaises(ValueError,b.validate,dict(self.dual,claude_effort="max"))
            out=b.delegate(dict(self.dual,batch="opt",level=5))
            self.assertEqual([w["requested_effort"] for w in out["workers"]],["xhigh","xhigh"])
            self.assertEqual(out["lead"],"carbon")


if __name__=="__main__":
    unittest.main()
