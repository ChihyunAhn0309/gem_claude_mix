"""Offline tests. No real account checks, agy runs, settings or ledger reads."""
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch

if __package__:
    from . import dual_test as trial
else:
    import dual_test as trial


class DualTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"gemini_model": "gemini-4-neon-medium", "gemini_effort": "medium",
                     "roles": {r: {"account": a, "model": "claude-sonnet-5-6", "effort": "medium"}
                               for r, a in [("analyst", "A"), ("critic", "B")]}}
        self.enterContext(patch.object(trial, "team_plan", return_value=self.plan))
        self.enterContext(patch.object(trial.uuid, "uuid4", return_value=Mock(hex="private-batch")))
        self.enterContext(patch.object(trial.launch, "session_settings", return_value={
            "permissions": {"allow": ["command(*)"], "deny": ["mcp(other/*)"], "ask": []}}))
        self.bridge = self.enterContext(patch.object(trial, "bridge"))
        self.bridge.clean_env.return_value = {}
        self.bridge.AGY.is_file.return_value = True
        self.bridge.delegate.return_value = {"status": "ready"}
        self.ledger = self.bridge.ledger_file.return_value
        self.ledger.exists.return_value = False
        self.record = {"batch": "dualtest-private-batch", "accounts": "dual", "status": "ok",
                       "level": 2, "worker_calls": 2, "roles": ["analyst", "critic"], "workers": []}
        for role, spec in self.plan["roles"].items():
            self.record["workers"].append({
                "role": role, "account": spec["account"], "status": "ok",
                "requested_model": spec["model"], "requested_effort": spec["effort"],
                "context_chars": 0, "tools_allowed": False, "unused": "private-name",
                "tokens": dict(model=spec["model"], input=12, output=7, cache_read=20, cache_write=0)})
        self.ledger.read_text.side_effect = lambda **kw: json.dumps(self.record)
        self.response = {"status": "SUCCESS", "session": "private-session",
                         "usage": {"total_tokens": 999, "extra": "private-field"},
                         "response": '{"A":[50,33.33],"B":[-20,-25],"all_faster":false,"status":"pass"}'}
        self.bridge.invoke.side_effect = self.fake_gy

    def fake_gy(self, cmd, folder, env, timeout):
        self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual(cmd[cmd.index("--output-format")+1], "stream-json")
        payload = json.loads(cmd[cmd.index("-p")+1].splitlines()[1])
        args = {"ServerName":"claude-relay", "ToolName":"delegate", "Arguments":payload}
        step = {"tool_name":"call_mcp_tool", "state":"DONE", "tool_info":{"parameters":args}}
        events = [
            {"event":"init", "conversation_id":"private", "init":{"model":trial.MODEL}},
            {"event":"step_update", "step_update":step},
            {"event":"result", "result":dict(self.response, conversation_id="private")},
        ]
        raw = b"\n".join(json.dumps(row).encode() for row in events)
        return subprocess.CompletedProcess(cmd, 0, raw, b"private-stderr")

    def test_reject_gemini_change_and_unverified_stream(self):
        for change in ({"model":"other"}, {"error":"private"}):
            with patch.dict(self.response, change):
                self.assertFalse(trial.run()["pass"])
        self.bridge.invoke.side_effect = None
        self.bridge.invoke.return_value = subprocess.CompletedProcess([], 0, json.dumps(self.response).encode(), b"")
        result = trial.run()
        self.assertIsNone(result["gemini"]["observed_model"])
        self.assertFalse(result["pass"])

    def test_offline_by_default_and_live_opt_in(self):
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(trial.main([]), 0)
            self.assertEqual(trial.main(["--other"]), 2)
        self.bridge.delegate.assert_not_called()
        self.bridge.invoke.assert_not_called()
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(trial.main(["--live"]), 0)
        self.assertNotIn("private", output.getvalue())
        report = json.loads(output.getvalue())
        self.assertTrue(report["pass"])
        self.assertEqual(report["gemini"]["observed_model"], trial.MODEL)
        self.assertEqual(report["gemini"]["total_tokens"], 999)
        self.assertEqual([x["tokens"]["total"] for x in report["workers"]], [39, 39])
        self.bridge.delegate.assert_called_once_with({"action": "check", "level": 2, "accounts": "dual"})
        self.bridge.invoke.assert_called_once()
        args, folder, env, _ = self.bridge.invoke.call_args.args
        self.assertFalse(Path(folder).exists())
        self.assertEqual(env, {"AI_RELAY_LEVEL": "2", "AI_RELAY_ACCOUNTS": "dual",
                               "AI_RELAY_BATCH": self.record["batch"]})
        self.assertIn("--no-server", args)
        self.assertEqual(args[args.index("--model") + 1], "gemini-4-neon-medium")
        self.assertEqual(args[args.index("--effort") + 1], "medium")
        settings = json.loads(args[args.index("--settings") + 1])
        self.assertIs(settings["useG1Credits"], False)
        self.assertEqual(settings["permissions"]["allow"], ["mcp(claude-relay/delegate)"])
        for rule in ("mcp(other/*)", "command(*)", "read_file(*)", "write_file(*)",
                     "read_url(*)", "execute_url(*)", "download_url(*)"):
            self.assertIn(rule, settings["permissions"]["deny"])
        request = json.loads(args[args.index("-p") + 1].splitlines()[1])
        self.assertEqual(request["batch"], env["AI_RELAY_BATCH"])
        self.assertEqual(request["accounts"], "dual")
        self.assertEqual([j["role"] for j in request["jobs"]], ["analyst", "critic"])
        self.assertTrue(all(set(job) == {"task", "role"} for job in request["jobs"]))

    def test_unready_or_existing_batch_never_invokes(self):
        self.bridge.delegate.return_value = {"status": "private-failure"}
        self.assertEqual(trial.run()["status"], "dual_accounts_not_ready")
        self.bridge.delegate.return_value = {"status": "ready"}
        self.ledger.exists.return_value = True
        self.assertEqual(trial.run()["status"], "batch_collision")
        self.bridge.invoke.assert_not_called()

    def test_reject_wrong_answers_claim_non_boolean_or_leaked_text(self):
        for value in (dict(all_faster=True), dict(all_faster=0), dict(status="fail"),
                      dict(A=[33.33, 50]), dict(B=[20, 25]), dict(extra="private-text")):
            self.response["response"] = json.dumps({**trial.EXPECTED, **value})
            result = trial.run()
            self.assertFalse(result["pass"])
            self.assertNotIn("private", json.dumps(result))
        self.assertFalse(trial.correct('{"A":[0,0],' + json.dumps(trial.EXPECTED)[1:]))

    def test_matching_ledger_and_two_distinct_roles_required(self):
        for change in (dict(batch="another"), dict(level=3), dict(status="partial"),
                       dict(accounts="single"), dict(worker_calls=1), dict(workers=[]),
                       dict(roles=["critic", "critic"])):
            with patch.dict(self.record, change):
                self.assertFalse(trial.run()["pass"])
        self.ledger.read_text.side_effect = FileNotFoundError("private")
        self.assertFalse(trial.run()["delegation_verified"])

    def test_reject_worker_mismatch(self):
        worker = self.record["workers"][1]
        for change in (dict(account="A"), dict(status="quarantined"), dict(role="analyst"),
                       dict(requested_model="other"), dict(requested_effort="high"),
                       dict(context_chars=1), dict(tools_allowed=True),
                       dict(tokens=dict(worker["tokens"], model="other"))):
            with patch.dict(worker, change):
                self.assertFalse(trial.run()["delegation_verified"])
        with patch.dict(worker["tokens"], input=True):
            self.assertFalse(trial.run()["pass"])
        self.response["usage"] = {}
        self.assertFalse(trial.run()["usage_observed"])

    def test_timeout_has_no_retry_and_no_raw_logs(self):
        self.bridge.invoke.side_effect = subprocess.TimeoutExpired("private", 1)
        result = trial.run()
        self.assertTrue(result["delegation_verified"])
        self.assertFalse(result["pass"])
        self.assertNotIn("private", json.dumps(result))
        self.bridge.invoke.assert_called_once()


if __name__ == "__main__":
    unittest.main()
