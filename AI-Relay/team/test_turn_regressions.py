"""Offline hook and app-receipt tests with isolated, synthetic chat state."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import bridge, session_hook as h
    from .test_hook_controls import run
    from .test_routing import fake_astra
    from .test_session_hook import event, tool, lazy, ONE, TWO
    from .test_team import fake_response
else:
    import bridge
    import session_hook as h
    from test_hook_controls import run
    from test_routing import fake_astra
    from test_session_hook import event, tool, lazy, ONE, TWO
    from test_team import fake_response


class TurnRegressions(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=str(self.root)))
        for key in list(os.environ):
            if key.startswith("AI_RELAY_"):
                del os.environ[key]
        self.enterContext(patch.object(bridge,"LEDGER",self.root/"AI-Relay"/"runs"))
        self.enterContext(patch.object(bridge,"ACCOUNT_DIRS",{"A":self.root,"B":self.root/"other"}))
        self.enabled=self.enterContext(patch.object(h.routing,"enabled",return_value=True))
        self.enterContext(patch.object(bridge,"account_check",return_value={"status":"ready"}))
        self.claude=self.enterContext(patch.object(bridge,"invoke",side_effect=fake_response))
        self.api=self.enterContext(patch.object(bridge,"astra_adapter")).return_value
        self.api.capabilities.return_value=dict(model=h.routing.MODEL,efforts=list(h.routing.EFFORTS),status="ready")
        self.api.run.side_effect=fake_astra

    def grant(self,text,ident,args):
        h.handle(dict(event(text),turnId=ident))
        proposal=h.handle(dict(tool(text,args),turnId=ident))
        effective=dict(args,**proposal["overwrite"])
        self.assertTrue(h.authorized_turn(effective))
        return effective

    def state(self):
        return {p.relative_to(self.root):p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def assert_stale(self,text,**identity):
        before=self.state()
        with patch.object(h,"_save",side_effect=AssertionError("stale write")), \
             patch.object(h,"_reserve",side_effect=AssertionError("stale reservation")), \
             patch.object(h,"_indicator",side_effect=AssertionError("stale display")):
            start=h.handle(dict(event(text),**identity))
            self.assertEqual(start.get("terminationBehavior"),"terminate")
            args=run(batch="late-batch")
            for call in (tool(text,args),tool(text,lazy(json.dumps(args)),"call_mcp_tool")):
                self.assertEqual(h.handle(dict(call,**identity)).get("decision"),"deny")
        self.assertEqual(self.state(),before)

    def test_finished_run_and_off_cannot_be_replayed_in_either_order(self):
        text="/r3 GPU"
        first=self.grant(text,2001,run())
        self.assertEqual(bridge.delegate(first)["status"],"ok")
        # The current turn remains idempotent even after its receipt is final.
        self.assertEqual(self.grant(text,2001,run()),first)
        self.assertEqual(h.handle(dict(tool(text,run(batch="extra")),turnId=2001))["decision"],"deny")
        h.handle(dict(event("/roff"),turnId=2002))
        self.assertFalse(h.authorized_turn(first))
        self.assert_stale(text,turnId=2001)
        self.assertEqual(h.handle(dict(event("계속"),turnId=2003)),{})
        second=self.grant(text,2004,run(batch="fresh"))
        self.assertNotEqual(first["turn_tag"],second["turn_tag"])
        self.assert_stale("/roff",turnId=2002)
        self.assert_stale("/r5 changed",turnId=2001)
        self.assertTrue(h.authorized_turn(second))
        self.assertEqual(self.claude.call_count,2)
        self.api.run.assert_not_called()

    def test_late_start_and_tool_only_events_cannot_replace_another_turn(self):
        for key in ("turnId","userMessageId","lastUserInputId"):
            with self.subTest(key=key):
                old={key:"private-id-"+key}
                text="/r3 private-question"
                h.handle(dict(event(text),**old))
                # Some hosts omit the identity on subsequent tool events.
                self.assertIn("turn_tag",h.handle(tool(text,run()))["overwrite"])
                h.handle(dict(event("/r4 next"),**{key:"current-"+key}))
                self.assert_stale(text,**old)
                self.assert_stale("/claude-team L2 dual",**old)
                self.assertIn("level=4",str(h.handle(event("continue"))))
                self.assertIn("level=3",str(h.handle(dict(event(text,TWO),**old))))
                h.handle(event("/roff"))
                self.assert_stale(text,**old)
        for path,raw in self.state().items():
            for private in (ONE,TWO,"private-id","private-question","synthetic-evidence"):
                self.assertNotIn(private,str(path))
                self.assertNotIn(private.encode(),raw)

    def test_identity_only_on_tool_is_bound_without_replacing_the_active_marker(self):
        text="/r3 Codex 제외"
        h.handle(event(text))
        args=run(batch="x"*64)
        call=tool(text,args)
        grant=h.handle(dict(call,turnId=123))["overwrite"]
        actual=dict(args,**grant)
        self.assertEqual(h.handle(call)["overwrite"],grant)
        self.assertEqual(h.handle(dict(call,turnId=321))["decision"],"deny")
        self.assert_stale("/r5 changed",turnId=123)
        self.assertTrue(h.authorized_turn(actual))
        self.assertEqual(h.observed_lead(grant["turn_tag"]),"gemini-neon-xhigh")
        h.handle(event("/roff"))
        self.assert_stale(text,turnId=123)

    def test_legacy_claims_keep_their_lead_and_reject_malformed_extensions(self):
        args=self.grant("/r3 GPU",10,run())
        tag=args["turn_tag"]
        path=self.root/"AI-Relay"/"chat-claims"/(tag+".level")
        original=path.read_bytes()
        self.assertEqual(len(original.split()),7)
        self.assertEqual(h.observed_lead(tag),"gemini-neon-xhigh")
        path.write_bytes(original.rsplit(b" ",1)[0])
        self.assertTrue(h.authorized_turn(args))
        self.assertEqual(h.observed_lead(tag),"unknown")
        path.write_bytes(original+b" bad")
        self.assertFalse(h.authorized_turn(args))

    def test_retired_ids_are_bounded_and_corruption_cannot_reopen_a_turn(self):
        count=h._RETIRED_LIMIT+4
        for n in range(count):
            h.handle(dict(event("/r3"),turnId=n))
        path,=(self.root/"AI-Relay"/"chat-retired").iterdir()
        self.assertLessEqual(path.stat().st_size,65*h._RETIRED_LIMIT)
        self.assert_stale("/r3",turnId=count-2)
        path.write_bytes(b"invalid")
        self.assert_stale("/r3",turnId=count-2)

    def test_omitted_primary_after_codex_exclusion_follows_successful_claude(self):
        for explicit in (False,True):
            with self.subTest(explicit=explicit):
                offset=10 if explicit else 0
                first=self.grant("/r3 수치 해석",offset,run(batch=f"stat-{offset}"))
                self.assertEqual(bridge.delegate(first)["primary"],"astra")
                self.assertEqual(h.previous_primary(ONE),"astra")
                self.enabled.reset_mock()
                self.api.reset_mock()
                args=run(batch=f"gpu-{offset}")
                if explicit:
                    args["primary"]="opus"
                middle=self.grant("새 주제 Codex 제외 GPU 분석",offset+1,args)
                self.assertEqual("primary" in middle,explicit)
                self.assertEqual((middle["accounts"],middle["claude_effort"]),("dual","high"))
                self.assertFalse(h.authorized_turn(dict(middle,accounts="A")))
                self.assertFalse(h.authorized_turn(dict(middle,claude_effort="low")))
                self.assertEqual(h.previous_primary(ONE),"astra")
                receipt=bridge.delegate(middle)
                self.assertEqual(receipt["status"],"ok")
                self.assertEqual({w["account"] for w in receipt["workers"]},{"A","B"})
                self.assertEqual(h.previous_primary(ONE),"opus")
                self.enabled.assert_not_called()
                self.api.capabilities.assert_not_called()
                self.api.run.assert_not_called()
                follow=self.grant("이어서",offset+2,run(batch=f"next-{offset}"))
                self.assertEqual(follow["primary"],"opus")
                self.assertIsNone(h.previous_primary(TWO))

    def test_manual_single_account_and_b_only_do_not_change_owner(self):
        self.assertTrue(h.remember_primary(ONE,"astra"))
        cases=(("/claude-team L3 dual","dual",run()["jobs"]),
               ("/r3 Codex 제외","A",run()["jobs"][:1]),
               ("/r1 Codex 제외","dual",run()["jobs"][1:]),
               ("/r2 Codex 제외","dual",run()["jobs"][1:]))
        for n,(text,accounts,jobs) in enumerate(cases):
            with self.subTest(text=text):
                args=self.grant(text,n,run(batch=f"scope-{n}",accounts=accounts,jobs=jobs))
                self.assertEqual(bridge.delegate(args)["status"],"ok")
                self.assertEqual(h.previous_primary(ONE),"astra")

    def test_unverified_implicit_primary_does_not_change_owner(self):
        self.assertTrue(h.remember_primary(ONE,"astra"))
        args=self.grant("/r3 Codex 제외",1,run())
        self.assertEqual(bridge.delegate(args)["status"],"ok")
        path=bridge.ledger_file(args["batch"])
        good=json.loads(path.read_bytes())
        for change in (dict(status="partial"),dict(opus="55"),dict(panel=True),dict(astra={}),
                       dict(workers=good["workers"][1:],worker_calls=1),
                       dict(workers=[dict(good["workers"][0],requested_effort="low"),good["workers"][1]])):
            with self.subTest(fields=list(change)):
                path.write_text(json.dumps(dict(good,**change)),encoding="utf8")
                self.assertEqual(h.previous_primary(ONE),"astra")


if __name__=="__main__":
    unittest.main()
