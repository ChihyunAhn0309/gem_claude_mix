"""Offline Markdown and worker-receipt regression tests. All streams are synthetic."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import bridge, gemini_peer, launch, usage_log
    from .code_truncation import looks_truncated
    from .test_gemini_peer import events, stream
    from .test_team import fake_response, job
else:
    import bridge, gemini_peer, launch, usage_log
    from code_truncation import looks_truncated
    from test_gemini_peer import events, stream
    from test_team import fake_response, job


class Markdown(unittest.TestCase):
    def test_container_pairs(self):
        for opener, continuation in (
                ("", ""), ("   ", ""), ("- ", "  "), ("+  ", "   "), ("*\t", "\t"),
                ("1. ", "   "), ("23) ", "    "), ("   123456789. ", " " * 14),
                ("> ", "> "), (">>", "> > "), ("> - ", ">   "), ("1. > ", "   > "),
                ("- > 2) ", "  >    "), ("   >  + ", ">    "),
                ("- item\n  - ", "    "), ("1. outer\n   - item\n\n     > ", "     > "),
                ("2.\n   1. example\n      ", "      "), ("-    \n    ", "  ")):
            for fence in ("```", "~~~~"):
                with self.subTest(opener=opener, fence=fence):
                    code = opener + fence + "python\r\n" + continuation + "print(42)\r\n"
                    self.assertTrue(looks_truncated(code))
                    self.assertFalse(looks_truncated(code + continuation + fence))
                    self.assertFalse(looks_truncated(code + continuation + "   " + fence + fence[0] + " \t"))

    def test_wrong_marker_width_container_or_trailer_does_not_close(self):
        for closer in (">   ```", ">   ~~~~", ">   ```` other", ">   ```` text ````",
                       ">       ````", "> ````", "  ````", ">   - ````", ">   > ````"):
            with self.subTest(closer=closer):
                text = "> - ````md\n>   example\n" + closer
                self.assertTrue(looks_truncated(text))
                self.assertFalse(looks_truncated(text + "\n>   `````"))

    def test_literal_code_inline_and_prose(self):
        for text in (None, "", "```inline```", "- ```with ` inside", "> ```inline```",
                     "    ```python\n    x", "\t~~~", "    - ```", ">     ```", "-     ```",
                     "- text\n      ```", "1.```", "1234567890. ```", "+~~~", "a > ```",
                     "- item\nplain\n    ```", "````md\n- ```\n> ```\n````"):
            with self.subTest(text=text):
                self.assertFalse(looks_truncated(text))

    def test_multiple_sibling_and_nested_blocks(self):
        text = "- ```\n  x\n  ```\n  - ~~~\n    y\n    ~~~\n- > ```\n  > z\n  > ```"
        self.assertFalse(looks_truncated(text))
        self.assertTrue(looks_truncated(text + "\n\n~~~python"))

    def test_cut_signature_and_normal_function_inside_list_quote(self):
        code = "> - ```cpp\n>    {}\n>   ```"
        self.assertTrue(looks_truncated(code.format("p, uint8_t v) {")))
        self.assertFalse(looks_truncated(code.format("int f(int a, int b) {return a+b;}")))


class WorkerReceipts(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(root)))
        for key in list(os.environ):
            if key.startswith("AI_RELAY_"):
                del os.environ[key]
        self.enterContext(patch.object(bridge, "LEDGER", root / "AI-Relay" / "runs"))
        self.enterContext(patch.object(bridge, "AGY", Path(__file__)))
        self.enterContext(patch.object(bridge, "account_check", return_value={"status": "ready"}))
        self.adapter = self.enterContext(patch.object(bridge, "astra_adapter")).return_value
        self.enterContext(patch.object(launch, "session_settings",
                                       return_value={"permissions": {"ask": [], "deny": []}}))
        self.invoke = self.enterContext(patch.object(bridge, "invoke", side_effect=self.synthetic))
        self.claude_answer = "complete"
        self.gemini_answer = "> - ~~~python\n>   print(24680)\n"
        self.usage = {"total_tokens": 321}

    def synthetic(self, cmd, folder, env, timeout, *prompt):
        if prompt:
            proc = fake_response(cmd, folder, env, timeout, *prompt)
            init, data, _ = bridge.parse_events(proc.stdout)
            data["result"] = self.claude_answer
            proc.stdout = (json.dumps(init) + "\n" + json.dumps(data)).encode()
            return proc
        items = events(cmd[cmd.index("--model") + 1])
        items[-1]["result"].update(response=self.gemini_answer, usage=self.usage)
        return subprocess.CompletedProcess([], 0, stream(items), b"")

    def test_claude_and_astra_keep_only_safe_evidence(self):
        plan = bridge.team_plan(3)
        plan["astra"] = dict(mode="primary", target="high", effort="high", limited=False)
        cut = "- ```py\n  print(6)\n"
        for text, expected in ((cut, "truncation_suspected"), (cut + "  ```", "ok"),
                               (cut + "  password=demo", "quarantined")):
            self.claude_answer = text
            self.adapter.run.return_value = dict(
                status="ok", requested_model=bridge.routing.MODEL, requested_effort="high", answer=text,
                tokens=dict(model=bridge.routing.MODEL, input=10, output=20, cache_read=0, cache_write=0))
            for row in (bridge.worker(job("critic"), 3), bridge.astra_worker(job("analyst"), plan)):
                with self.subTest(provider=row["account"], status=expected):
                    self.assertEqual(row["status"], expected)
                    self.assertEqual(row["tokens"]["output"], 20)
                    self.assertEqual(row.get("answer"), None if expected == "quarantined" else text)
                    self.assertEqual("output_notice" in row, expected == "truncation_suspected")

    def panel(self, plan, batch):
        args = dict(action="run", accounts="dual", batch=batch, level=plan["level"], lead=plan["lead"],
                    panel=True, peer_task="Check units", jobs=[job("analyst"), job("critic", "Check sum")])
        self.invoke.reset_mock()
        result = bridge.delegate(args)
        self.assertEqual(bridge.delegate(args)["status"], "duplicate_batch_no_retry")
        self.assertEqual(self.invoke.call_count, 3)
        return bridge._mcp_result(result)

    def test_panel_both_models_with_and_without_closing_fence(self):
        cut = self.gemini_answer
        for level, lead in ((4, "carbon"), (5, "neon")):
            plan = bridge.team_plan(level, lead=lead, panel=True)
            for closed in (False, True):
                with self.subTest(lead=lead, closed=closed):
                    batch = f"panel-{level}-{closed}"
                    self.gemini_answer = cut + (">   ~~~" if closed else "")
                    result = self.panel(plan, batch)
                    self.assertEqual(result["status"], "ok" if closed else "partial")
                    self.assertEqual(result["peer"]["answer"], self.gemini_answer)
                    raw = bridge.ledger_file(batch).read_text(encoding="utf8")
                    self.assertNotIn("print(24680)", raw)
                    peer = json.loads(raw)["peer"]
                    self.assertEqual(peer["tokens"], {"model": plan["peer"], "total": 321})
                    self.assertEqual(peer["status"], "ok" if closed else "truncation_suspected")
                    if not closed:
                        self.assertEqual(peer["output_notice"], "truncated_suspected")
                        self.assertEqual(peer["answer_chars"], len(cut))
                        self.assertEqual(result["peer"]["tokens"]["total"], 321)
                    with redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(launch.report_workers(batch, level, plan=plan), closed)
                    self.assertEqual("잘렸을 가능성" in out.getvalue(), not closed)
                    self.assertIn("관측 토큰 321", out.getvalue())
        summary = usage_log.summary()
        self.assertIn("응답 잘림 의심 2건", summary)
        self.assertIn("합계 1,284", summary)

    def test_panel_quarantine_precedes_truncation_and_missing_usage(self):
        self.gemini_answer += ">   password=demo"
        with patch.object(gemini_peer, "looks_truncated", side_effect=AssertionError("unsafe answer")):
            for usage in (self.usage, None):
                self.usage = usage
                peer = gemini_peer.run_peer("Compute sum", gemini_peer.MODELS[0])
                self.assertEqual(peer["status"], "quarantined")
                self.assertEqual(peer["quarantine_reason"], "secret_filter")
                self.assertNotIn("answer", peer)
                self.assertNotIn("output_notice", peer)
                self.assertNotIn("demo", str(peer))

    def test_notice_alone_blocks_success_for_launcher_and_usage(self):
        batch = "launcher-panel"
        plan = bridge.team_plan(5, panel=True)
        with patch.dict(os.environ, AI_RELAY_BATCH=batch):
            self.panel(plan, batch)
        path = bridge.ledger_file(batch)
        record = json.loads(path.read_text(encoding="utf8"))
        record["status"] = record["peer"]["status"] = "ok"
        path.write_text(json.dumps(record), encoding="utf8")
        with redirect_stdout(io.StringIO()):
            self.assertFalse(launch.report_workers(batch, 5, plan=plan))
        usage_log.record(batch, plan, {"total_tokens": 50}, outcome="complete")
        summary = usage_log.summary()
        self.assertIn("미검증", summary)
        self.assertIn("응답 잘림 의심 1건", summary)
        self.assertIn("합계 321", summary)
        self.assertNotIn("print(24680)", summary)


if __name__ == "__main__":
    unittest.main()
