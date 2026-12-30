"""Launcher to MCP ledger, with isolated storage and simulated CLI responses only."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import uuid

if __package__:
    from . import launch, test_launch, test_team
else:
    import launch
    import test_launch
    import test_team


class AstraLauncher(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root)))
        self.enterContext(patch.object(launch.routing, "enabled", return_value=True))
        self.enterContext(patch.object(launch, "session_settings", return_value={
            "permissions":{"allow":[launch.TOOL], "deny":[], "ask":[]}, "useG1Credits":False}))
        bridge = launch.bridge
        self.enterContext(patch.object(bridge, "LEDGER", self.root / "runs"))
        self.enterContext(patch.object(bridge, "AGY", Path(__file__)))
        self.enterContext(patch.object(bridge, "account_check", return_value={"status":"ready"}))
        self.invoke = self.enterContext(patch.object(bridge, "invoke", side_effect=self.fake))
        self.adapter = self.enterContext(patch.object(bridge, "astra_adapter")).return_value
        self.adapter.capabilities.return_value = dict(status="ready", model=launch.routing.MODEL,
                                                      efforts=list(launch.routing.EFFORTS))
        self.adapter.run.side_effect = self.gpt
        self.cid = str(uuid.uuid4())
        self.choice = "astra"
        self.l3_helper = True
        self.mutate = None

    @staticmethod
    def gpt(job, effort, timeout):
        model = launch.routing.MODEL
        return dict(status="ok", requested_model=model, requested_effort=effort, answer="42",
                    tokens=dict(model=model, input=90, output=10, cache_read=0, cache_write=0))

    def fake(self, cmd, folder, env, seconds, *data):
        if cmd[0] != launch.bridge.AGY:
            return test_team.fake_response(cmd, folder, env, seconds, *data)
        self.route = env["AI_RELAY_PRIMARY"]
        prompt = cmd[cmd.index("-p")+1]
        args = test_launch.LauncherTest.route_json(prompt)
        if self.route == "auto":
            self.assertNotIn("primary", args)
            self.assertIn("primary=astra", prompt)
            args["primary"] = self.choice
        else:
            self.assertEqual(args["primary"], self.route)
        level = args["level"]
        args["jobs"] = [dict(role="analyst",task="solve independently")]
        if level >= 2:
            args["jobs"].append(dict(role="critic",task="find a counterexample"))
        if args["primary"] == "opus" and level >= 3 and self.l3_helper:
            args["astra_task"] = "independent replication"
        with patch.dict(os.environ, env):
            response = launch.bridge.delegate(args)
        self.assertIn(response["status"], ("ok","effort_unavailable"))
        path = launch.bridge.ledger_file(args["batch"])
        if self.mutate:
            record = json.loads(path.read_text(encoding="utf8"))
            self.mutate(record)
            path.write_text(json.dumps(record), encoding="utf8")
        model = cmd[cmd.index("--model")+1]
        messages = test_launch.LauncherTest.stream(model).replace(b'"mock"', json.dumps(self.cid).encode())
        if "--agent" in cmd:
            self.assertIn("primary", prompt)
            events = [json.loads(line) for line in messages.splitlines()]
            events[0]["init"]["agent"] = launch.focused.THEORY
            events[1]["step_update"]["tool_info"]["parameters"] = {
                "ServerName":"claude-relay", "ToolName":"delegate", "Arguments":args}
            messages = b"\n".join(json.dumps(event).encode() for event in events)
        return subprocess.CompletedProcess(cmd, 0, messages, b"")

    def call(self, level, task, *options, code=0):
        args = [str(level), task, *options]
        if "--theory" not in args:
            args.extend(["--workspace", str(self.root)])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            result = launch.main(args)
        self.assertEqual(result, code, out.getvalue())
        return out.getvalue()

    def test_preview_is_offline(self):
        self.assertIn("Astra 보조 검산 필요시 medium", self.call(3, "GPU", "--preview"))
        preview = self.call(3, "수치해석", "--preview")
        self.assertIn("gpt-6.3-astra high", preview)
        self.assertIn("claude-opus-5-5", preview)
        self.assertNotIn("claude-opus-5-6", preview)
        self.assertNotIn("Astra", self.call(4, "수치해석", "--preview", "--panel"))
        self.invoke.assert_not_called()
        self.adapter.capabilities.assert_not_called()

    def test_both_routes_all_levels(self):
        for task, primary, efforts in (
                ("GPU inference", "opus", (None, None, "medium", "high", "max")),
                ("수치 적분", "astra", ("low", "medium", "high", "xhigh", "max"))):
            for level, effort in enumerate(efforts, 1):
                self.adapter.reset_mock()
                out = self.call(level, task)
                self.assertEqual(self.route, primary)
                if effort:
                    self.assertIn("gpt-6.3-astra  effort " + effort, out)
                    self.assertEqual(self.adapter.run.call_count, 1)
                    self.assertEqual(self.adapter.run.call_args.args[1], effort)
                else:
                    self.adapter.run.assert_not_called()
        self.l3_helper = False
        for level in (3,4,5):
            self.assertNotIn("Codex 관측 토큰", self.call(level, "GPU"))

    def test_theory_auto_and_limited_effort(self):
        self.adapter.capabilities.return_value["efforts"] = ["medium"]
        out = self.call(5, "가상 과제", "--theory",code=3)
        self.assertEqual(self.route, "auto")
        self.assertIn("Astra 목표 max 미지원",out)
        self.adapter.run.assert_not_called()
        self.assertIsNone(launch.session_hook.previous_primary(self.cid))

    def test_auto_resume_keeps_verified_level_after_preflight_error(self):
        self.call("auto", "GPU 최적화 실험", "--new-thread")
        with patch.object(launch.bridge,"AGY",self.root/"absent"):
            self.call("auto","이어서","--resume-thread",code=1)
        self.assertIn("L3 심층", self.call("auto","이어서","--resume-thread"))

    def test_verified_owner_persists_and_new_topic_switches(self):
        self.call(3, "일반 문제", "--new-thread")
        self.assertEqual(self.route, "auto")
        self.assertEqual(launch.session_hook.previous_primary(self.cid), "astra")
        self.call(3, "계속 GPU 비교", "--resume-thread")
        self.assertEqual(self.route, "astra")
        self.call(3, "새 연구 GPU 비교", "--resume-thread")
        self.assertEqual(self.route, "opus")
        self.assertEqual(launch.session_hook.previous_primary(self.cid), "opus")

    def test_forged_ledger_does_not_commit(self):
        for mutate in (lambda r: r.pop("primary"), lambda r: r.update(primary="opus"),
                       lambda r: r.pop("astra"), lambda r: r["astra"].update(mode="peer"),
                       lambda r: r["astra"].update(target="low"), lambda r: r["astra"].update(limited=True),
                       lambda r: r["workers"][0].update(account="A"),
                       lambda r: r["workers"][0].update(requested_effort="medium"),
                       lambda r: r["workers"][0]["tokens"].update(model="unconfirmed"),
                       lambda r: r["workers"][0].update(tools_allowed=True),
                       lambda r: r["workers"][1].update(requested_model="claude-opus-5-6")):
            self.mutate = mutate
            self.call(3, "통계 분석", "--new-thread", code=3)
            self.assertIsNone(launch.session_hook.previous_primary(self.cid))
        self.mutate = lambda r: r.pop("astra")
        self.call(5, "GPU", code=3)


if __name__ == "__main__":
    unittest.main()
