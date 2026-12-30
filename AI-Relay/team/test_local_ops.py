"""Offline local controls. Every CLI and identity lookup is mocked."""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

if __package__:
    from . import bridge, local_ops as ops
else:
    import bridge
    import local_ops as ops


class LocalChecks(unittest.TestCase):
    def setUp(self):
        self.plan = ops.team_plan(ops.DEFAULT_LEVEL)
        self.enterContext(patch.object(bridge.routing, "enabled", return_value=False))
        self.check = self.enterContext(patch.object(bridge, "account_check"))
        self.codex = self.enterContext(patch.object(ops, "_codex_capabilities", return_value={
            "status":"ready", "model":"gpt-6.3-astra", "efforts":["high","medium","private","max"]}))
        self.invoke = self.enterContext(patch.object(bridge, "invoke", side_effect=self.fake))
        self.enterContext(patch.object(bridge, "interactive_login", side_effect=AssertionError))
        self.enterContext(patch.object(bridge, "delegate", side_effect=AssertionError))
        self.enterContext(patch.dict(os.environ, CLAUDE_CONFIG_DIR="private-dir",
                                     GEMINI_API_KEY="private-key", ANTHROPIC_API_KEY="private-key"))
        self.check.return_value = {
            "status": "ready", "distinct": True, "email": "private@example.invalid",
            "profiles": {"A": {"status": "ready", "plan": "team"},
                         "B": {"status": "ready", "plan": "pro"}}}
        self.version = "2.1.358 (Claude Code)"
        reset = "2026-12-31T09:12:00Z"
        self.groups = [{"name": "private group", "buckets": []},
                       {"name": "Gemini Models", "buckets": [
                           {"window": "5h", "remaining_fraction": 0.7688154, "reset_time": reset},
                           {"window": "weekly", "remaining_fraction": 0, "reset_time": reset}]}]
        self.limits = [{"kind": "session", "percent": 3, "resets_at": reset},
                       {"kind": "weekly_all", "percent": 100, "resets_at": reset},
                       {"kind": "private", "percent": 14}]
        self.events = [{"type": "system", "subtype": "init"},
                       {"type": "assistant", "usage_report": {"rate_limits": {"limits": self.limits}}},
                       {"type": "result", "subtype": "success", "is_error": False,
                        "modelUsage": {}, "result": "private diagnostic"}]

    def fake(self, cmd, cwd, env, timeout):
        self.assertTrue(Path(cwd).is_dir())
        self.assertNotIn("private-dir", env.values())
        self.assertNotIn("private-key", env.values())
        if cmd[0] == bridge.AGY:
            self.assertEqual(cmd, [bridge.AGY, "usage", "--json"])
            self.assertNotIn("CLAUDE_CONFIG_DIR", env)
            body = json.dumps({"command": {"data": {"groups": self.groups}}})
        elif cmd == [bridge.CLAUDE, "--version"]:
            body = self.version
        else:
            self.assertEqual(cmd[:3], [bridge.CLAUDE, "-p", "/usage"])
            self.assertEqual(cmd[cmd.index("--tools")+1], "")
            self.assertEqual(cmd[cmd.index("--output-format")+1], "stream-json")
            self.assertEqual(cmd[cmd.index("--permission-mode")+1], "dontAsk")
            for flag in ("--safe-mode", "--restricted", "--strict-mcp-config", "--no-chrome",
                         "--no-session-persistence", "--verbose"):
                self.assertIn(flag, cmd)
            body = "\n".join(json.dumps(event) for event in self.events)
        return subprocess.CompletedProcess(cmd, 0, body.encode(), b"private diagnostic")

    def run_local(self, task=None, *args, mode="dual"):
        with redirect_stdout(io.StringIO()) as out:
            code = ops.route(task, ops.team_plan(ops.DEFAULT_LEVEL, mode)) if task else ops.main(list(args))
        text = out.getvalue()
        self.assertNotIn("private", text)
        self.assertNotIn("example.invalid", text)
        return code, text

    def test_whole_request_only(self):
        for task in ("설정 확인 후 연구 진행", "배정 확인\n추가 작업", "사용량 확인해 주고 최적화",
                     "연결 점검 파일을 만들어", "한도 추정", "로그인", "/local usage --all",
                     "/local", "/usage", "check", "/claude-team 설정 확인"):
            self.assertEqual(self.run_local(task), (None, ""))
        self.check.assert_not_called()
        self.invoke.assert_not_called()

    def test_plan_never_checks_login_or_usage(self):
        for task in ("설정 확인", "배정확인", "/local plan", "/local 설정 확인", "설정 확인해 주세요"):
            code, out = self.run_local(task)
            self.assertEqual(code, 0)
            self.assertIn("L5 최우선", out)
            self.assertIn(self.plan["gemini_model"], out)
            self.assertIn("claude-opus-5-5", out)
            self.assertNotIn(str(Path.home()), out)
        self.check.assert_not_called()
        self.invoke.assert_not_called()
        self.codex.assert_not_called()

    def test_codex_optional_only_for_dual_checks(self):
        self.run_local("/local check", mode="B")
        self.run_local("잔량 확인", mode="A")
        self.codex.assert_not_called()
        for code, out in (self.run_local("연결 점검"), self.run_local(None, "--usage"), self.run_local("잔량 확인")):
            self.assertEqual(code, 0)
            self.assertIn("GPT-6.3 Astra 사용 가능 강도  medium, high, max", out)
        self.assertEqual(self.codex.call_count, 3)

    def test_codex_quota_both_entrypoints_use_one_probe_and_local_time(self):
        quota = dict(plan="plus", blocked=True, private="private", windows=[
            dict(minutes=10080, used=47, reset=None), dict(minutes=300, used=100, reset=1800000000)])
        self.codex.return_value.update(quota=quota)
        at = ops.datetime.fromtimestamp(1800000000).strftime("%m-%d %H:%M")
        for task, args in ((None, ["--usage"]), ("/local usage", []), ("사용량 확인", [])):
            self.codex.reset_mock()
            code, text = self.run_local(task, *args)
            self.assertEqual(code, 0)
            self.codex.assert_called_once_with()
            self.assertIn("Codex (ChatGPT Plus)  ·  5시간 잔여 약 0.00%  ·  갱신 " + at, text)
            self.assertIn("Codex (ChatGPT Plus)  ·  주간 잔여 약 53.00%  ·  갱신 시각 미제공", text)
            self.assertNotIn("1800000000", text)
        quota.update(plan="pro", blocked=False, windows=quota["windows"][:1])
        code, text = self.run_local("/local usage")
        self.assertEqual(code, 0)
        self.assertIn("Codex (ChatGPT Pro 계열)  ·  5시간 미제공", text)
        self.assertIn("Codex (ChatGPT Pro 계열)  ·  주간 잔여 약 53.00%", text)
        self.assertNotIn("ChatGPT Plus", text)
        self.assertNotIn("잔여", self.run_local("/local check")[1])

    def test_bad_codex_quota_never_blocks_other_usage(self):
        window = dict(minutes=300, used=22, reset=1800000000)
        quota = dict(plan="plus", windows=[window], blocked=False)
        for raw in (None, {}, dict(quota, plan="private"), dict(quota, windows=[window,window]),
                    dict(quota, windows=[dict(window, used=True)]), dict(quota, windows=[dict(window, reset="private")]),
                    dict(quota, windows=[dict(window, used=150)]), dict(quota, windows=[dict(window, minutes=660)])):
            self.codex.return_value.update(quota=raw)
            code, text = self.run_local("/local usage")
            self.assertEqual(code, 0)
            self.assertIn("Codex  ·  잔량 미확인", text)
            self.assertIn("GPT-6.3 Astra 사용 가능 강도  medium, high, max", text)
            self.assertIn("Gemini  ·  5시간 잔여", text)
            self.assertNotIn("78.00%", text)
        self.codex.return_value.update(quota=dict(quota, windows=[dict(window, used=99.999)]))
        self.assertIn("5시간 잔여 0.01% 미만", self.run_local("잔량 확인")[1])

    def test_unavailable_codex_does_not_break_claude(self):
        self.codex.side_effect = [OSError("private"), ImportError("private"),
                                  {"status":"private"}, {"status":"ready", "model":"private", "efforts":["max"]}]
        for _ in range(4):
            code, text = self.run_local("/local check")
            self.assertEqual(code, 0)
            self.assertIn("GPT-6.3 Astra 사용 가능 강도 미확인", text)
            self.assertNotIn("max", text)
        self.invoke.assert_not_called()

    def test_check_no_prompt_or_usage(self):
        for task in ("연결 점검", "로그인 확인", "/local check", "연결 확인", "로그인 확인해 줘"):
            code, out = self.run_local(task, mode="A")
            self.assertEqual(code, 0)
            self.check.assert_called_with("A")
            self.assertIn("Claude A", out)
            self.assertNotIn("Claude B", out)
            self.assertNotIn("L5", out)
        self.invoke.assert_not_called()

    def test_default_includes_plan_login_and_no_usage(self):
        code, text = self.run_local(None, "--accounts", "b", "--level", "3")
        self.assertEqual(code, 0)
        self.check.assert_called_once_with("B")
        self.assertIn("L3", text)
        self.assertIn("Claude B", text)
        self.invoke.assert_not_called()

    def test_local_level_choices(self):
        for level, label, effort in ((4, "정밀", "xhigh"), (5, "최우선", "max")):
            code, text = self.run_local(None, "--level", str(level))
            self.assertEqual(code, 0)
            self.assertIn(f"L{level} {label}", text)
            self.assertIn("gemini-4-neon-xhigh", text)
            self.assertIn("claude-opus-5-6  " + effort, text)
            self.assertIn("claude-opus-5-5  " + effort, text)
        self.invoke.assert_not_called()

    def test_usage_only_uses_exact_builtins_isolates_profiles(self):
        for task in ("사용량 확인", "잔량 확인", "/local USAGE", "/local quota", "사용량 확인해줘"):
            self.invoke.reset_mock()
            code, text = self.run_local(task)
            self.assertEqual(code, 0, text)
            self.assertIn("Gemini  ·  5시간 잔여 약 76.88%", text)
            self.assertIn("Claude A  ·  5시간 잔여 약 97.00%", text)
            self.assertIn("Claude B  ·  주간 잔여 약 0.00%", text)
            self.assertEqual(self.invoke.call_count, 5)
            profiles = [call.args[2].get("CLAUDE_CONFIG_DIR")
                        for call in self.invoke.call_args_list if call.args[0][0] == bridge.CLAUDE]
            self.assertEqual(profiles, [None, None] + [str(bridge.ACCOUNT_DIRS["B"])] * 2)
            for call in self.invoke.call_args_list:
                self.assertFalse(Path(call.args[1]).exists())
        self.assertEqual(os.environ["CLAUDE_CONFIG_DIR"], "private-dir")

    def test_optional_usage_only_selected_profile(self):
        code, text = self.run_local(None, "--usage", "--accounts", "B")
        self.assertEqual(code, 0)
        self.check.assert_called_once_with("B")
        self.assertEqual(self.invoke.call_count, 3)
        self.assertIn("L5 최우선", text)
        self.assertNotIn("Claude A", text)

    def test_unknown_version_does_not_send_slash_command(self):
        for version in ("2.1.359 (Claude Code)", "private 2.1.358 (Claude Code)", "2.1.358-dev"):
            self.version = version
            self.invoke.reset_mock()
            code, out = self.run_local("잔량 확인", mode="B")
            self.assertEqual(code, 1)
            self.assertIn("버전", out)
            self.assertEqual(self.invoke.call_count, 2)
            for call in self.invoke.call_args_list:
                self.assertNotIn("-p", call.args[0])

    def test_unconfirmed_profiles_cannot_request_claude_usage(self):
        self.check.return_value.update(status="duplicate_account", distinct=False)
        code, out = self.run_local("사용량 확인")
        self.assertEqual(code, 1)
        self.assertIn("서로 다른지", out)
        self.invoke.assert_called_once()
        self.assertEqual(self.invoke.call_args.args[0][0], bridge.AGY)

    def test_invalid_results_rejected_without_fallback(self):
        for bad in ({"is_error": True}, {"subtype": "error"}, {"modelUsage": {"model": {}}},
                    {"modelUsage": None}, {"result": "last-known private values"}):
            self.invoke.reset_mock()
            with patch.dict(self.events[-1], bad):
                code, out = self.run_local("잔량 확인", mode="A")
            self.assertEqual(code, 1)
            self.assertIn("Claude A  ·  잔량 미확인", out)
            self.assertNotIn("97.00%", out)
            self.assertEqual(self.invoke.call_count, 3)

    def test_bad_percentages_never_printed(self):
        for bad in (True, -1, 101, "private", float("nan")):
            self.groups[1]["buckets"][0]["remaining_fraction"] = bad
            self.limits[0]["percent"] = bad
            code, text = self.run_local("사용량 확인")
            self.assertEqual(code, 1)
            self.assertEqual(text.count("잔량 미확인"), 4)
            self.assertNotIn("%", text)

    def test_no_fallback_or_diagnostics_on_failure(self):
        for failure in (OSError("private"), subprocess.TimeoutExpired("private", 1),
                        subprocess.CompletedProcess([], 2, b"private", b"private"),
                        subprocess.CompletedProcess([], 0, b"private", b"private")):
            self.invoke.reset_mock()
            self.invoke.side_effect = failure if isinstance(failure, Exception) else None
            self.invoke.return_value = failure
            self.assertEqual(self.run_local("사용량 확인", mode="B")[0], 1)
            self.assertEqual(self.invoke.call_count, 2)
        self.check.side_effect = KeyboardInterrupt()
        self.assertEqual(self.run_local("연결 점검")[0], 130)


if __name__ == "__main__":
    unittest.main()
