"""Offline launcher checks. Never use saved credentials, real CLI processes or ledgers."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

if __package__:
    from . import launch
else:
    import launch


class LauncherTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(launch.routing, "enabled", return_value=False))
        self.folder = Path(__file__).resolve().parent
        self.local = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.local)))
        self.args = ["3", "작업 원문", "--workspace", str(self.folder)]
        self.settings = self.enterContext(patch.object(launch, "SETTINGS"))
        self.settings.read_text.return_value = "{}"
        self.enterContext(patch.object(launch.bridge, "AGY", self.folder / "launch.py"))
        self.invoke = self.enterContext(patch.object(launch.bridge, "invoke"))
        self.ledger = self.enterContext(patch.object(launch.bridge, "ledger_file"))
        self.ledger.return_value.read_text.side_effect = FileNotFoundError
        self.invoke.return_value = subprocess.CompletedProcess([], 0, self.stream(), b"")

    @staticmethod
    def stream(model="gemini-4-neon-high", **result):
        events = [
            {"event": "init", "conversation_id": "mock",
             "init": {"model": model, "tools": ["call_mcp_tool"]}},
            {"event": "step_update", "step_update": {
                "conversation_id": "mock", "step_type": "tool", "state": "DONE",
                "tool_name": "call_mcp_tool",
                "tool_info": {"name": "call_mcp_tool", "parameters": {"name": "delegate"}}}},
            {"event": "result", "result": {
                "conversation_id": "mock", "status": "SUCCESS",
                "response": "모델의 답변", "usage": {"total_tokens": 2110}, **result}},
        ]
        return b"".join(json.dumps(event, ensure_ascii=False).encode() + b"\n" for event in events)

    @staticmethod
    def route_json(prompt):
        return json.loads(next(line for line in prompt.splitlines() if line.startswith('{"action":')))

    def call(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = launch.main(list(args))
        return code, out.getvalue()

    def stub_batch(self, level, accounts, roles, change=None, **options):
        plan = launch.team_plan(level, accounts, **options)
        self.invoke.return_value.stdout = self.stream(plan["gemini_model"])

        def read_record(batch):
            record = {"batch": batch, "level": level, "accounts": accounts, "status": "ok",
                      "lead": plan["lead"], "opus": plan["opus"], "panel": plan["panel"],
                      "roles": roles, "verification": "not_verified",
                      "worker_calls": len(roles), "workers": []}
            if plan["panel"]:
                peer = plan["peer"]
                record["peer"] = {
                    "role": "replicator", "status": "ok", "requested_model": peer,
                    "requested_effort": peer.rsplit("-", 1)[1], "seconds": 1.0,
                    "tools_allowed": False, "verification": "not_verified",
                    "tokens": {"model": peer, "total": 753}}
            for index, role in enumerate(roles):
                route = plan["roles"][role]
                record["workers"].append({
                    "role": role, "account": route["account"], "status": "ok", "tools_allowed": False,
                    "verification": "not_verified",
                    "requested_model": route["model"], "requested_effort": route["effort"],
                    "tokens": {"model": route["model"], "input": 400, "output": 100 + index,
                               "cache_read": 10, "cache_write": 20}})
            if change:
                change(record)
            path = MagicMock()
            path.read_text.return_value = json.dumps(record)
            return path
        self.ledger.side_effect = read_record

    def test_cli_exclusions_precede_dispatch_even_when_logged_in(self):
        self.stub_batch(3,"dual",("analyst","critic"))
        with patch.object(launch.routing,"enabled",return_value=True):
            for task,flags in (("Codex 제외하고 Claude로만 통계 분석",[]),("수학적 유도",["--no-codex"])):
                code,msg=self.call("3",task,"--workspace",str(self.folder),*flags)
                self.assertEqual(code,0,msg)
                cmd,_,env,*_=self.invoke.call_args.args
                self.assertNotIn("AI_RELAY_PRIMARY",env)
                self.assertNotIn("primary",self.route_json(cmd[cmd.index("-p")+1]))
            self.invoke.reset_mock()
            for task in ("Gemini만 사용", "Claude A 제외", "Claude B 제외", "Astra 주 담당. GPT 제외"):
                self.assertEqual(self.call("3",task)[0],2)
            self.assertEqual(self.call("3","Astra 주 담당 통계 분석","--no-codex")[0],2)
            self.invoke.assert_not_called()
        self.assertEqual(self.call("3","Astra 주 담당 통계 분석")[0],2)
        self.invoke.assert_not_called()

    def test_user_veto_prevents_automatic_scientific_route(self):
        for text in ("코덱스에게는 보내지 마", "Do not send to Codex.", "GPT로는 보내지 말고",
                     "GPT에겐 보내지 마", "Do not share this with GPT", "아스트라한테는 위임하지 마"):
            self.assertIn("GPT",launch.routing.exclusions("/r3 통계 분석. "+text),text)
        with patch.object(launch.local_ops,"_check",return_value=True), patch.object(
                launch.local_ops,"_codex_capabilities") as capabilities:
            self.assertEqual(self.call("3","/local check","--no-codex")[0],0)
            capabilities.assert_not_called()

    def test_tool_failure_overrides_success_and_blocks_adoption(self):
        self.stub_batch(3,"dual",("analyst","critic"))
        frames=self.stream(response="DO NOT FORWARD").splitlines()
        frames.insert(2,json.dumps({"event":"step_update","step_update":{
            "conversation_id":"mock","state":"ERROR","step_type":"run_command",
            "tool_name":"run_command","tool_info":{"error":"test failed"}}}).encode())
        self.invoke.return_value.stdout=b"\n".join(frames)+b"\n"
        with patch.object(launch.usage_log,"record",return_value={"status":"recorded"}) as log:
            code,msg=self.call(*self.args,"--research-id","unit-exp")
        self.assertEqual(code,1,msg)
        self.assertEqual(log.call_args.kwargs["outcome"],"failed")
        self.assertEqual(log.call_args.kwargs["failure"],"tool_failed")
        self.assertNotIn("DO NOT FORWARD",msg)
        state=launch.research_state.recover(self.folder,"unit-exp")
        self.assertEqual((state["revision"],state["delivery"],state["decision"]),(1,"failed","hold"))
        self.assertIsNone(state["verified"])

    def test_journal_has_no_implicit_adoption_on_success(self):
        self.stub_batch(3,"dual",("analyst","critic"))
        self.invoke.return_value.stdout=self.stream().replace(b'"mock"',b'"11111111-2222-4333-8444-555555555555"')
        code,msg=self.call(*self.args,"--research-id","exp-z","--new-thread")
        self.assertEqual(code,0,msg)
        self.assertIn("delivery=complete · decision=hold",msg)
        state=launch.research_state.recover(self.folder,"exp-z")
        self.assertEqual((state["revision"],state["verified"]),(1,None))
        self.assertEqual(state["pending"][0]["reasons"],["missing_manifest"])
        with patch.object(launch.research_state,"record",side_effect=launch.research_state.Invalid("revision_conflict")):
            self.assertEqual(self.call(*self.args,"--research-id","exp-z")[0],5)
        self.assertEqual(self.invoke.call_count,2)

    def test_routing_intent_and_fixed_study_are_distinct(self):
        r=launch.routing
        for prompt in ("표본분산의 불편성 보여줘","50개 표본의 신뢰구간 유도","Prove a confidence interval has 95 percent coverage"):
            self.assertEqual(r.recommend(prompt),"astra")
        self.assertEqual(r.recommend("신뢰구간 평가"),"opus")
        self.assertEqual(r.recommend("신뢰구간 평가",study=True),"astra")
        self.assertEqual(r.recommend("Astra 주 담당 신뢰구간 평가"),"astra")
        with patch.object(r,"enabled",return_value=True):
            r.validate_scope("Astra 주 담당 Claude A 제외",launch.team_plan(3))

    def test_preview_uses_shared_plan_only(self):
        for name, effort in (("1", "low"), ("표준", "medium"), ("L3", "high"),
                             ("4", "xhigh"), ("정밀", "xhigh"), ("L5","xhigh"), ("최우선", "xhigh")):
            with self.subTest(name=name):
                code, out = self.call(name, "작업 원문", "--preview", "--workspace", str(self.folder))
                self.assertEqual(code, 0)
                self.assertIn("gemini-4-neon-" + effort, out)
                self.assertIn(str(self.folder), out)
                self.assertNotIn("작업 원문", out)
        for text, level in (("요약", 1), ("작업 원문", 2), ("성능 회귀", 3)):
            self.assertIn(f"L{level} ", self.call("auto", text, "--preview")[1])
        code, out = self.call("4", "작업 원문", "--preview", "--panel", "--lead", "carbon",
                              "--opus", "55", "--claude-effort", "xhigh")
        self.assertEqual(code, 0)
        self.assertIn("Gemini 총괄  gemini-4-carbon-high", out)
        self.assertIn("추가 독립 검산  gemini-4-neon-xhigh", out)
        self.assertIn("claude-opus-5-5  xhigh", out)
        self.assertNotIn("claude-opus-5-6", out)
        self.assertNotIn("작업 원문", out)
        self.settings.read_text.assert_not_called()
        self.invoke.assert_not_called()
        self.ledger.assert_not_called()

    def test_menu_offline_and_options(self):
        for choice in ("0","5"):
            with patch("builtins.input",return_value=choice):
                self.assertEqual(self.call("--menu")[0],0)
        with patch("builtins.input",return_value="4"), patch.object(launch.local_ops,"main",return_value=0) as status:
            self.assertEqual(self.call("--menu")[0],0)
            status.assert_called_once_with(["--usage"])
        for number in ["1","2","3"]:
            user_input = [number,"",""] + ([] if number=="3" else [str(self.folder)]) + ["설정 확인"]
            with patch("builtins.input",side_effect=user_input):
                code, out = self.call("--menu")
                self.assertEqual(code,0)
                self.assertIn("로컬 배정",out)
        self.invoke.assert_not_called()

    def test_local_commands_bypass_threads_folders_and_model(self):
        for key in ("설정 확인", "배정 보기", "/local plan"):
            code, out = self.call("4", key, "--workspace", str(self.local/"absent"), "--resume-thread")
            self.assertEqual(code, 0)
            self.assertIn("로컬 배정", out)
        self.settings.read_text.assert_not_called()
        self.invoke.assert_not_called()
        self.assertFalse((self.local/"AI-Relay").exists())

    def test_real_thread_binding_with_stubbed_cli(self):
        self.stub_batch(3, "dual", ["analyst","critic"])
        cid = "11111111-2222-4333-8444-555555555555"
        self.invoke.return_value.stdout = self.stream().replace(b'"mock"', json.dumps(cid).encode())
        self.assertEqual(self.call(*self.args, "--new-thread")[0], 0)
        self.invoke.return_value.stdout = self.invoke.return_value.stdout.replace(b"2110",b"2410")
        status, out = self.call(*self.args, "--resume-thread")
        self.assertEqual(status, 0)
        self.assertIn("Gemini 관측 토큰  300",out)
        self.assertIn("합계 2,410",launch.usage_log.summary())
        first, second = self.invoke.call_args_list
        cmd = second.args[0]
        self.assertNotIn("--conversation",first.args[0])
        self.assertEqual(cmd[cmd.index("--conversation")+1],cid)
        self.assertNotIn("--continue",cmd)
        self.assertNotEqual(first.args[2]["AI_RELAY_BATCH"], second.args[2]["AI_RELAY_BATCH"])
        self.assertIn("이어가기",launch.usage_log.summary())
        self.invoke.return_value.stdout = self.stream()
        code, out = self.call(*self.args, "--resume-thread")
        self.assertNotEqual(code, 0)
        self.assertNotIn("모델의 답변",out)
        self.assertEqual(self.call(*self.args, "--resume-thread")[0], 2)
        self.assertEqual(self.invoke.call_count,3)

    def test_thread_rejects_missing_worker_before_commit(self):
        self.invoke.return_value.stdout = self.stream().replace(b'"mock"',b'"11111111-2222-4333-8444-555555555555"')
        self.assertEqual(self.call(*self.args, "--new-thread")[0],3)
        self.assertEqual(self.call(*self.args, "--resume-thread")[0],2)
        self.invoke.assert_called_once()

    def test_theory_has_shared_protocol_and_scoped_permissions(self):
        self.assertEqual(self.call(*self.args, "--theory")[0], 2)
        self.assertEqual(self.call("4","공개 문제","--theory","--protect","ref.json")[0], 2)
        self.invoke.assert_not_called()
        self.stub_batch(4,"dual",["analyst","critic"])
        self.settings.read_text.return_value = json.dumps(
            {"permissions":{"ask":["read_url(*)"],"deny":["mcp(other/*)"],"allow":["command(*)"]}})
        def inspect(cmd, folder, env, timeout):
            path = folder/".agents"/"agents"/(launch.focused.THEORY+".md")
            body = path.read_text(encoding="utf-8")
            self.assertIn("excludeDefaultComponents: true",body)
            protocol = (self.folder/"SKILL.md").read_text(encoding="utf-8").partition("\n---\n")[2]
            self.assertIn(protocol.partition("## Project operations")[0].strip(),body)
            self.assertIn(protocol.partition("## Report")[2].strip(),body)
            self.assertNotIn("guard_files.py",body)
            self.assertNotIn("guard_metrics.py",body)
            self.assertIn("no file operations",body)
            self.assertNotIn("공개 문제",body)
            frames = [json.loads(l) for l in self.stream("gemini-4-neon-xhigh").splitlines()]
            frames[0]["init"]["agent"] = launch.focused.THEORY
            frames[1]["step_update"]["tool_info"]["parameters"] = {
                "ServerName":"claude-relay","ToolName":"delegate",
                "Arguments":{"batch":env["AI_RELAY_BATCH"],"action":"run"}}
            self.invoke.return_value.stdout = b"\n".join(json.dumps(row).encode() for row in frames)
            return self.invoke.return_value
        self.invoke.side_effect = inspect
        code, out = self.call("4","공개 문제","--theory")
        self.assertEqual(code,0,out)
        self.invoke.assert_called_once()
        cmd, folder, env, timeout = self.invoke.call_args.args
        self.assertFalse(folder.exists())
        self.assertIn("독립 문제",launch.usage_log.summary())
        self.assertEqual(cmd[cmd.index("--agent")+1],launch.focused.THEORY)
        self.assertIn("--disable-slash-commands",cmd)
        self.assertNotIn("/claude-team",cmd[cmd.index("-p")+1])
        settings=json.loads(cmd[cmd.index("--settings")+1])
        self.assertFalse(settings["useG1Credits"])
        self.assertEqual(settings["permissions"]["allow"],[launch.TOOL])
        self.assertEqual(settings["permissions"]["ask"],["read_url(*)"])
        for item in ("command(*)","read_file(*)","write_file(*)","mcp(other/*)","read_url(*)"):
            self.assertIn(item, settings["permissions"]["deny"])

    def test_interactive(self):
        with patch("builtins.input", side_effect=["", "", f'"{self.folder}"', "테스트"]):
            code, out = self.call("--interactive", "--preview")
        self.assertEqual(code, 0)
        self.assertIn("L5 최우선", out)
        self.assertIn("claude-opus-5-6  max", out)
        self.assertIn("gemini-4-neon-xhigh", out)
        self.assertIn("claude-opus-5-6", out)
        self.assertIn("claude-opus-5-5", out)
        self.assertIn("dual (A Team + B Pro)", out)
        self.assertIn("공개 자료", out)
        self.assertIn("한 배치에 2명", out)
        with patch("builtins.input", side_effect=["3", "a", str(self.folder), "요청"]):
            code, out = self.call("--interactive", "--preview")
        self.assertEqual(code, 0)
        self.assertIn("A Team  ·  한 배치에 1명", out)
        with patch("builtins.input", side_effect=["3", str(self.folder), "요청"]):
            code, out = self.call("--interactive", "--accounts", "b", "--preview")
        self.assertEqual(code, 0)
        self.assertIn("B Pro  ·  한 배치에 1명", out)
        self.assertNotIn("A Team", out)
        self.invoke.assert_not_called()

    def test_high_levels_lock_effort_and_report_actual_workers(self):
        for level, effort in ((4,"xhigh"), (5,"max")):
            with self.subTest(level=level):
                self.stub_batch(level, "dual", ["analyst","critic"])
                code, out = self.call(f"L{level}", "연구")
                self.assertEqual(code, 0, out)
                cmd, _, env, _ = self.invoke.call_args.args
                self.assertEqual(env["AI_RELAY_LEVEL"],str(level))
                self.assertEqual(env["AI_RELAY_CLAUDE_EFFORT"],effort)
                self.assertEqual(cmd[cmd.index("--effort")+1],"xhigh")
                route = self.route_json(cmd[cmd.index("-p")+1])
                self.assertEqual((route["level"],route["claude_effort"]),(level,effort))
                self.assertEqual(out.count("  effort "+effort),2)

    def test_bad_arguments(self):
        for args in (["9", "작업"], ["1", ""], ["1", "api_key=xxxxxx"], ["1", "작업", "--accounts", "c"],
                     ["3", "작업", "--panel"], ["auto", "실험", "--panel"],
                     ["4", "작업", "--panel", "--accounts", "A"],
                     ["4", "작업", "--panel", "--accounts", "b"],
                     ["1", "작업", "--workspace", __file__]):
            self.assertEqual(self.call(*args)[0], 2)
        self.settings.read_text.assert_not_called()
        self.invoke.assert_not_called()

    def test_one_run_scoped_settings_and_batch(self):
        saved = {"permissions": {"deny": ["command(*)"], "ask": ["read_url(*)"], "allow": ["mcp(*)"]}}
        self.settings.read_text.return_value = json.dumps(saved)
        self.stub_batch(3, "dual", ["analyst", "critic"])
        with patch.dict(os.environ, GEMINI_API_KEY="test", ANTHROPIC_API_KEY="test",
                        AI_RELAY_LEVEL="4", AI_RELAY_BATCH="original", AI_RELAY_ACCOUNTS="B"):
            code, out = self.call(*self.args)
            self.assertEqual(os.environ["AI_RELAY_BATCH"], "original")
            self.assertEqual(os.environ["AI_RELAY_LEVEL"], "4")
            self.assertEqual(os.environ["AI_RELAY_ACCOUNTS"], "B")
        self.assertEqual(code, 0)
        self.assertIn("모델의 답변", out)
        self.assertIn("Gemini 세션 모델 확인  gemini-4-neon-high", out)
        self.assertIn("적용 수준 L3", out)
        self.assertIn("Gemini 관측 토큰  2,110", out)
        self.assertIn("Claude A 관측 토큰  530", out)
        self.assertIn("Claude B 관측 토큰  531", out)
        self.assertIn("A Team  ·  analyst  ok", out)
        self.assertIn("B Pro  ·  critic  ok", out)
        self.assertIn("별도 검증", out)
        self.invoke.assert_called_once()
        cmd, cwd, env, timeout = self.invoke.call_args.args
        self.assertEqual(cwd, self.folder)
        self.assertGreater(timeout, 300)
        self.assertEqual(cmd[cmd.index("--model")+1], "gemini-4-neon-high")
        self.assertEqual(cmd[cmd.index("--effort")+1], "high")
        self.assertEqual(cmd[cmd.index("--output-format")+1], "stream-json")
        self.assertIn("--no-server", cmd)
        self.assertNotIn("--dangerously-skip-permissions", cmd)
        self.assertNotIn("GEMINI_API_KEY", env)
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertEqual(env["AI_RELAY_LEVEL"], "3")
        self.assertEqual(env["AI_RELAY_ACCOUNTS"], "dual")
        self.assertEqual(env["AI_RELAY_LEAD"], "neon")
        self.assertEqual(env["AI_RELAY_OPUS"], "mixed")
        self.assertEqual(env["AI_RELAY_CLAUDE_EFFORT"], "high")
        self.assertEqual(env["AI_RELAY_PANEL"], "0")
        batch = env["AI_RELAY_BATCH"]
        self.assertRegex(batch, r"^cli-[0-9a-f]{32}$")
        self.ledger.assert_called_once_with(batch)
        prompt = cmd[cmd.index("-p")+1]
        self.assertTrue(prompt.startswith("/claude-team L3 "))
        self.assertEqual(prompt.count(batch), 1)
        self.assertEqual(env["AI_RELAY_COMPACT"], "1")
        self.assertEqual(self.route_json(prompt), {"action":"run", "batch":batch, "level":3,
                         "accounts":"dual", "lead":"neon", "opus":"mixed", "claude_effort":"high",
                         "panel":False})
        self.assertNotIn("peer_task", prompt)
        self.assertIn("A와 B 각 한 명씩", prompt)
        self.assertIn("context 필드를 생략", prompt)
        self.assertIn("900자", prompt)
        self.assertIn("A의 답", prompt)
        self.assertIn(self.args[1], prompt)
        settings = json.loads(cmd[cmd.index("--settings")+1])
        self.assertFalse(settings["useG1Credits"])
        self.assertEqual(settings["permissions"]["allow"], ["mcp(claude-relay/delegate)"])
        for key in ("ask", "deny"):
            self.assertEqual(settings["permissions"][key], saved["permissions"][key])
        self.settings.write_text.assert_not_called()

    def test_carbon_and_claude_overrides(self):
        for opus, effort, version in (("55", "xhigh", "5-5"), ("56", "low", "5-6")):
            with self.subTest(opus=opus):
                self.stub_batch(4, "dual", ["builder", "tester"], lead="carbon",
                                opus=opus, claude_effort=effort)
                code, out = self.call("4", "검사", "--lead", "carbon", "--opus", opus,
                                      "--claude-effort", effort)
                self.assertEqual(code, 0, out)
                cmd, _, env, _ = self.invoke.call_args.args
                self.assertEqual(cmd[cmd.index("--model")+1], "gemini-4-carbon-high")
                self.assertEqual(cmd[cmd.index("--effort")+1], "high")
                self.assertEqual(env["AI_RELAY_LEAD"], "carbon")
                self.assertEqual(env["AI_RELAY_OPUS"], opus)
                self.assertEqual(env["AI_RELAY_CLAUDE_EFFORT"], effort)
                self.assertEqual(env["AI_RELAY_PANEL"], "0")
                route = self.route_json(cmd[cmd.index("-p")+1])
                self.assertEqual((route["lead"],route["opus"],route["claude_effort"]),("carbon",opus,effort))
                self.assertEqual(out.count(f"요청 모델 claude-opus-{version}  effort {effort}"), 2)

    def test_panel_adds_one_distinct_reviewer_via_delegate_only(self):
        for lead, model, peer in (("neon", "gemini-4-neon-xhigh", "gemini-4-carbon-high"),
                                  ("carbon", "gemini-4-carbon-high", "gemini-4-neon-xhigh")):
            with self.subTest(lead=lead):
                self.invoke.reset_mock()
                level = 5 if lead == "neon" else 4
                self.stub_batch(level, "dual", ["analyst", "critic"], lead=lead, panel=True)
                code, out = self.call(str(level), "연구 검산", "--lead", lead, "--panel")
                self.assertEqual(code, 0, out)
                self.invoke.assert_called_once()
                cmd, _, env, _ = self.invoke.call_args.args
                self.assertEqual(cmd[cmd.index("--model")+1], model)
                self.assertEqual(env["AI_RELAY_PANEL"], "1")
                self.assertEqual(env["AI_RELAY_CLAUDE_EFFORT"], "max" if level == 5 else "xhigh")
                prompt = cmd[cmd.index("-p")+1]
                for expected in ("panel=true", "peer_task", "900자", "작업자 답", "공개"):
                    self.assertIn(expected, prompt)
                self.assertIn(f"Gemini 세션 모델 확인  {model}", out)
                self.assertIn(f"추가 검산 모델  {peer}", out)
                self.assertIn("관측 토큰 753", out)
                self.assertIn("별도 검증", out)

    def test_panel_requires_matching_peer_evidence(self):
        for name, mutate in (
                ("absent", lambda r: r.pop("peer")),
                ("missing metadata", lambda r: r.update(peer=None)),
                ("flag", lambda r: r.update(panel=False)),
                ("failed", lambda r: r["peer"].update(status="timeout_no_retry")),
                ("role", lambda r: r["peer"].update(role="critic")),
                ("tools", lambda r: r["peer"].update(tools_allowed=True)),
                ("effort", lambda r: r["peer"].update(requested_effort="low")),
                ("request", lambda r: r["peer"].update(requested_model="gemini-4-neon-xhigh")),
                ("observed", lambda r: r["peer"]["tokens"].update(model="gemini-4-neon-xhigh")),
                ("no usage", lambda r: r["peer"].update(tokens=None)),
                ("zero usage", lambda r: r["peer"]["tokens"].update(total=0)),
                ("invalid usage", lambda r: r["peer"]["tokens"].update(total=True))):
            with self.subTest(name=name):
                self.stub_batch(4, "dual", ["analyst", "critic"], mutate, panel=True)
                code, out = self.call("4", "검산", "--panel")
                self.assertEqual(code, 3, out)
                self.assertIn("미검증", out)
                self.assertNotIn("응답 기록을 확인했습니다", out)

    def test_mode_and_worker_counts(self):
        for mode, normalized, level, roles, expected in (
                ("a", "A", 3, ["critic"], 0), ("B", "B", 4, ["analyst"], 0),
                ("A", "A", 2, ["builder", "tester"], 3),
                ("b", "B", 1, ["tester", "optimizer"], 3),
                ("dUaL", "dual", 1, ["critic"], 0),
                ("dual", "dual", 1, ["analyst", "tester"], 3),
                ("DUAL", "dual", 2, ["builder"], 0),
                ("dual", "dual", 2, ["optimizer", "tester"], 0),
                ("dual", "dual", 3, ["builder"], 3),
                ("dual", "dual", 3, ["builder", "analyst"], 3),
                ("dual", "dual", 4, ["tester", "critic"], 3),
                ("dual", "dual", 4, ["tester", "optimizer"], 0)):
            with self.subTest(mode=mode, level=level, roles=roles):
                self.stub_batch(level, normalized, roles)
                code, out = self.call(str(level), "검사", "--accounts", mode)
                self.assertEqual(code, expected)
                cmd, _, env, _ = self.invoke.call_args.args
                prompt = cmd[cmd.index("-p")+1]
                self.assertEqual(env["AI_RELAY_ACCOUNTS"], normalized)
                self.assertEqual(self.route_json(prompt)["accounts"], normalized)
                if normalized != "dual":
                    self.assertIn("작업자 한 명", prompt)
                    self.assertNotIn("A의 답", prompt)
                    self.assertIn("Claude " + normalized + " 관측 토큰", out)

    def test_mismatched_proof_never_reports_team_success(self):
        for mutate in (
                lambda r: r.update(lead="carbon"),
                lambda r: r.pop("lead"),
                lambda r: r.update(opus="55"),
                lambda r: r.update(panel=True),
                lambda r: r.pop("panel"),
                lambda r: r.update(accounts="A"),
                lambda r: r.pop("accounts"),
                lambda r: r.update(level=4),
                lambda r: r.update(worker_calls=1),
                lambda r: r["workers"][0].pop("account"),
                lambda r: r["workers"][1].update(account="A"),
                lambda r: r["workers"][0].update(requested_effort="medium"),
                lambda r: r["workers"][0].update(tools_allowed=True),
                lambda r: r["workers"][0]["tokens"].update(model="unknown"),
                lambda r: r["workers"][0]["tokens"].update(output=None),
                lambda r: r["workers"][0]["tokens"].update(input=0,output=0,cache_read=0,cache_write=0),
                lambda r: r["workers"][1].update(status="limit", tokens=None),
                lambda r: [row.update(account=a) for row, a in zip(r["workers"], ("B", "A"))]):
            self.stub_batch(3, "dual", ["analyst", "critic"], mutate)
            code, out = self.call(*self.args)
            self.assertEqual(code, 3)
            self.assertIn("미검증", out)
            self.assertNotIn("응답 기록을 확인했습니다", out)

    def test_partial_reports_only_observed_usage(self):
        def failed(record):
            record.update(status="partial")
            record["workers"][1].update(status="limit", tokens=None)
        self.stub_batch(3, "dual", ["builder", "tester"], failed)
        code, out = self.call(*self.args)
        self.assertEqual(code, 3)
        self.assertIn("Claude A 관측 토큰  530", out)
        self.assertIn("B Pro  ·  tester  limit", out)
        self.assertIn("Claude B 관측 토큰  미확인", out)

    def test_bad_settings_never_launch(self):
        for payload in ["{", '[]', '{"modelProvider":"gemini"}', '{"permissions":{"deny":"invalid"}}']:
            self.settings.read_text.return_value = payload
            self.assertEqual(self.call(*self.args)[0], 2)
        self.invoke.assert_not_called()

    def test_missing_partial_or_mismatched_ledger(self):
        code, out = self.call(*self.args)
        self.assertEqual(code, 3)
        self.assertLess(out.index("위임 기록과 파일 보호 여부 확인 전"), out.index("모델의 답변"))
        self.assertLess(out.index("모델의 답변"), out.index("Claude 위임 미검증"))
        for level, state in [(3, "partial"), (2, "ok"), (None, "ok"), (3, "ok")]:
            def ledger_path(batch):
                path = MagicMock()
                path.read_text.return_value = json.dumps({
                    "batch": batch, "level": level, "status": state, "worker_calls": 1,
                    "workers": [{"role": "builder", "status": "ok"}]})
                return path
            self.ledger.side_effect = ledger_path
            code, out = self.call(*self.args)
            self.assertEqual(code, 3)
            self.assertIn("미검증", out)

    def test_permission_soft_denial(self):
        self.invoke.return_value.stderr = b"Permission denied. private debug data"
        code, out = self.call(*self.args)
        self.assertEqual(code, 1)
        self.assertIn("권한", out)
        self.assertNotIn("private debug data", out)
        self.assertNotIn("모델의 답변", out)
        self.invoke.assert_called_once()

    def test_bad_or_wrong_lead_stream_fails_even_with_valid_workers(self):
        self.stub_batch(3, "dual", ["analyst", "critic"])
        for name, raw in (
                ("legacy", b'{"status":"SUCCESS","response":"unconfirmed"}'),
                ("missing model", self.stream(None)),
                ("wrong lead", self.stream("gemini-4-carbon-high")),
                ("wrong effort", self.stream("gemini-4-neon-xhigh")),
                ("different session", self.stream(conversation_id="other")),
                ("truncated", self.stream().splitlines(keepends=True)[0]),
                ("two sessions", self.stream() + self.stream())):
            with self.subTest(name=name):
                self.invoke.reset_mock()
                self.invoke.return_value.stdout = raw
                code, out = self.call(*self.args)
                self.assertEqual(code, 1, out)
                self.assertNotIn("Gemini 세션 모델 확인", out)
                self.assertNotIn("모델의 답변", out)
                self.assertNotIn("unconfirmed", out)
                self.assertRegex(out,r"\[(?:invalid_stream|model_changed|missing_model)\]")
                self.invoke.assert_called_once()

    def test_cli_hard_failures_do_not_print_rejected_answers_or_retry(self):
        self.stub_batch(3, "dual", ["analyst", "critic"])
        for code, stderr, result, diagnostic in (
                (1, b"quota exhausted: private debug data", {}, "한도"),
                (0, b"", {"status": "ERROR", "error": "login required: private debug data"}, "로그인"),
                (0, b"", {"error": "private debug data"}, None),
                (0, b"", {"error": "permission denied: private debug data"}, "권한"),
                (0, b"", {"status": "ERROR"}, None),
                (0, b"", {"response": "   "}, None)):
            with self.subTest(result=result, code=code):
                self.invoke.reset_mock()
                self.invoke.return_value = subprocess.CompletedProcess([], code, self.stream(**result), stderr)
                exit_code, out = self.call(*self.args)
                self.assertEqual(exit_code, 1, out)
                if diagnostic:
                    self.assertIn(diagnostic, out)
                self.assertNotIn("private debug data", out)
                self.assertNotIn("모델의 답변", out)
                self.invoke.assert_called_once()

    def test_no_retry_after_error(self):
        for failure, expected in ((OSError(), 1), (subprocess.TimeoutExpired("agy", 1), 1),
                                  (KeyboardInterrupt(), 130)):
            with self.subTest(failure=failure):
                self.invoke.reset_mock()
                self.invoke.side_effect = failure
                code, out = self.call(*self.args)
                self.assertEqual(code, expected)
                self.assertIn("미검증", out)
                self.invoke.assert_called_once()

    def guard_fixture(self):
        folder = self.local / "연구 프로젝트"
        folder.mkdir()
        first = folder / "test private.py"
        second = folder / "검사 기준.txt"
        first.write_bytes(b"raise AssertionError('never execute a protected file')")
        second.write_bytes(b"private baseline")
        self.args = ["3", "검사", "--workspace", str(folder)]
        return first, second

    def test_protected_preview_does_not_touch_workspace_or_guard(self):
        with patch.object(launch.guard_files, "_run") as run, \
             patch.object(launch.guard_files, "_manifest") as manifest:
            code, out = self.call("3", "작업 원문", "--workspace", str(self.local / "absent"),
                                  "--protect", "not-read.py", "--preview")
        self.assertEqual(code, 0)
        self.assertIn("보호 계획", out)
        self.assertNotIn("not-read.py", out)
        self.assertNotIn("작업 원문", out)
        self.assertFalse(list(self.local.iterdir()))
        run.assert_not_called()
        manifest.assert_not_called()
        self.invoke.assert_not_called()

    def test_seal_rejects_unsafe_missing_or_duplicate_files_before_run(self):
        first, _ = self.guard_fixture()
        for flags in (["--protect", "../outside"], ["--protect", "private-missing"],
                      ["--protect", first.name, "--protect", first.name]):
            code, out = self.call(*self.args, *flags)
            self.assertEqual(code, 4)
            self.assertNotIn("private", out)
        self.invoke.assert_not_called()

    def test_sealed_files_verified_on_cli_failure_and_cancel(self):
        first, second = self.guard_fixture()
        args = [*self.args, "--protect", first.name, "--protect", second.name]
        cwd_before = Path.cwd()
        for error in (None, KeyboardInterrupt(), subprocess.TimeoutExpired("agy", 1), OSError()):
            first.write_bytes(b"old test")
            second.write_bytes(b"old baseline")
            def fake(cmd, cwd, env, timeout):
                batch = env["AI_RELAY_BATCH"]
                path = launch.guard_files._manifest(batch, False)
                self.assertTrue(path.is_file())
                self.assertEqual(json.loads(path.read_bytes())["batch"], batch)
                prompt = cmd[cmd.index("-p")+1]
                self.assertIn("다시 봉인(seal)하지 마라", prompt)
                self.assertIn("guard_files.py verify", prompt)
                self.assertIn(first.name, prompt)
                self.assertEqual(cwd, first.parent)
                first.write_bytes(b"edited test")
                second.unlink()
                if error:
                    raise error
                return self.invoke.return_value
            self.invoke.side_effect = fake
            code, out = self.call(*args)
            self.assertEqual(code, 4)
            self.assertIn("번호 [1]", out)
            self.assertIn("번호 [2]", out)
            self.assertNotIn(first.name, out)
            self.assertNotIn(second.name, out)
            self.assertEqual(first.read_bytes(), b"edited test")
            self.assertFalse(second.exists())
            self.assertEqual(Path.cwd(), cwd_before)

    def test_unchanged_does_not_upgrade_missing_team_evidence(self):
        first, _ = self.guard_fixture()
        code, out = self.call(*self.args, "--protect", first.name)
        self.assertEqual(code, 3)
        self.assertIn("최종 파일 내용 일치", out)
        self.assertIn("미검증", out)

    def test_replaced_or_missing_manifest_fails_closed(self):
        first, _ = self.guard_fixture()
        for remove in (False, True):
            def fake(cmd, cwd, env, timeout):
                path = launch.guard_files._manifest(env["AI_RELAY_BATCH"], False)
                if remove:
                    path.unlink()
                else:
                    path.write_bytes(path.read_bytes() + b"\n")
                return self.invoke.return_value
            self.invoke.side_effect = fake
            code, out = self.call(*self.args, "--protect", first.name)
            self.assertEqual(code, 4)
            self.assertIn("무결성 검사 실패", out)

    def test_detect_agent_created_seal(self):
        first, _ = self.guard_fixture()
        def fake(cmd, cwd, env, timeout):
            with contextlib.chdir(cwd):
                launch.guard_files._run(["seal", env["AI_RELAY_BATCH"], first.name])
            first.write_bytes(b"unexpected")
            return self.invoke.return_value
        self.invoke.side_effect = fake
        code, out = self.call(*self.args)
        self.assertEqual(code, 4)
        self.assertIn("번호 [1]", out)
        self.assertNotIn(first.name, out)

    def test_no_manifest_notice_only_for_high_levels(self):
        for level in range(1, 6):
            self.invoke.return_value.stdout = self.stream(launch.team_plan(level)["gemini_model"])
            code, out = self.call(str(level), *self.args[1:])
            self.assertEqual(code, 3)
            self.assertEqual("무결성 검사 미실시" in out, level >= 3)


if __name__ == "__main__":
    unittest.main()
