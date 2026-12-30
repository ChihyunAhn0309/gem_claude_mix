"""Offline Codex protocol tests. No real subprocess is launched."""
import io
import json
import os
from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if __package__:
    from . import codex_peer as peer
else:
    import codex_peer as peer


JOB = {"task": "A public check", "role": "analyst"}


def event(method, **kw):
    return dict(method=method, params=dict(threadId="a", turnId="b", **kw))


def transcript(effort="high"):
    model = dict(model=peer.MODEL, modelProvider="openai", reasoningEffort=effort)
    rows = [
        {},
        {"account": {"type": "chatgpt", "planType": "plus"}},
        {"data": [{"model": peer.MODEL, "supportedReasoningEfforts":
                   [{"reasoningEffort": e} for e in ("medium", "high", "ultra", "max")]}]},
        dict(**model, thread=dict(**model, ephemeral=True, id="a", environments=[]),
             sandbox={"type": "readOnly"}, approvalPolicy="never", isolatedDynamicTools=True),
        {"turn": {"id": "b", "status": "inProgress"}}]
    return [dict(id=n, result=x) for n, x in enumerate(rows, 1)] + [
        event("item/completed", item={"type": "agentMessage", "text": "가상 계산"}),
        event("thread/tokenUsage/updated", tokenUsage=dict(total=dict(inputTokens=500,
              cachedInputTokens=320, outputTokens=73, reasoningOutputTokens=25, totalTokens=573))),
        event("turn/completed", turn={"id": "b", "status": "completed"})]


class TestPeer(unittest.TestCase):
    def test_login_probe_only_accepts_confirmed_chatgpt(self):
        with patch.object(peer, "_cli", return_value="cli"), patch.object(peer.subprocess, "run") as run:
            for code, status, expected in (
                    (0, b"Logged in using ChatGPT\r\n", True),
                    (1, b"Not logged in", False),
                    (0, b"Logged in using an API key", False),
                    (1, b"Logged in using ChatGPT", False),
                    (0, b"Unexpected\nLogged in using ChatGPT", False)):
                run.return_value = SimpleNamespace(returncode=code, stdout=status)
                self.assertIs(peer.logged_in(), expected)
                self.assertEqual(run.call_args.args[0], ["cli", "login", "status"])
                self.assertLessEqual(run.call_args.kwargs["timeout"], 2)
                self.assertNotIn("CODEX_API_KEY", run.call_args.kwargs["env"])
            run.side_effect = peer.subprocess.TimeoutExpired("cli", 2)
            self.assertFalse(peer.logged_in())

    def test_missing_cli_stays_offline(self):
        with patch.object(peer, "_cli", side_effect=peer._Stop("cli_missing")), \
                patch.object(peer.subprocess, "run") as run:
            self.assertFalse(peer.logged_in())
            run.assert_not_called()

    def fake(self, events):
        self.writer = io.BytesIO()
        proc = SimpleNamespace(stdin=self.writer, stdout=io.BytesIO(b"\n".join(
            json.dumps(e).encode() for e in events)))
        return patch.object(peer, "_server", return_value=nullcontext(peer._Server(proc)))

    def execute(self, events):
        with self.fake(events):
            return peer.run(JOB, "high", 150)

    def test_plan_probe_no_inference(self):
        with self.fake(transcript()):
            self.assertEqual(peer.capabilities(), {"efforts": ["medium", "high", "max"],
                                                   "status": "ready", "model": peer.MODEL})
        self.assertNotIn(b"turn/start", self.writer.getvalue())
        for account in (None, {"type": "apiKey"}, {"type": "chatgpt", "planType": "unknown"}):
            rows = transcript()
            rows[1]["result"]["account"] = account
            result = self.execute(rows)
            self.assertNotEqual(result["status"], "ok")
            self.assertNotIn(b"turn/start", self.writer.getvalue())

    def test_one_ephemeral_turn(self):
        for role, effort in (("peer", "medium"), ("analyst", "high"), ("optimizer", "max")):
            with self.fake(transcript(effort)):
                result = peer.run(dict(JOB, role=role), effort, 100)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["answer"], "가상 계산")
            self.assertEqual(result["tokens"], dict(model=peer.MODEL, input=180, output=73,
                                                    cache_read=320, cache_write=0))
            calls = [json.loads(line) for line in self.writer.getvalue().splitlines()]
            self.assertEqual(sum(r["method"] == "turn/start" for r in calls), 1)
            self.assertEqual(calls[-1]["params"]["effort"], effort)
            self.assertTrue(calls[-2]["params"]["isolatedDynamicTools"])
            self.assertTrue(calls[-2]["params"]["ephemeral"])
            self.assertEqual(calls[-2]["params"]["dynamicTools"], [])
            self.assertEqual(calls[-2]["params"]["environments"], [])

    def test_require_verified_setup(self):
        for change in (dict(isolatedDynamicTools=False), dict(model="another"),
                       dict(instructionSources=["custom"]), dict(reasoningEffort="medium"),
                       dict(modelProvider="third_party"), dict(serviceTier="priority"),
                       dict(approvalPolicy="on-request"), dict(sandbox={"type": "workspaceWrite"})):
            rows = transcript()
            rows[3]["result"].update(change)
            self.assertNotEqual(self.execute(rows)["status"], "ok")
            self.assertNotIn(b"turn/start", self.writer.getvalue())
        rows = transcript()
        rows[2]["result"]["data"][0]["supportedReasoningEfforts"] = [{"reasoningEffort": "low"}]
        self.assertEqual(self.execute(rows)["status"], "effort_unconfirmed")
        self.assertNotIn(b"turn/start", self.writer.getvalue())

    def test_early_notifications_still_checked(self):
        rows = transcript()
        rows.insert(4, event("turn/started", turn={"id": "b"}))
        self.assertEqual(self.execute(rows)["status"], "ok")
        rows.insert(4, event("item/fileChange/outputDelta"))
        self.assertEqual(self.execute(rows)["status"], "unexpected_tool")

    def test_cached_counts_are_disjoint(self):
        usage = dict(inputTokens=80, cachedInputTokens=45, cacheWriteInputTokens=5,
                     outputTokens=13, reasoningOutputTokens=11, totalTokens=93)
        self.assertEqual(peer._tokens(usage), dict(model=peer.MODEL, input=30,
                                                   cache_read=45, cache_write=5, output=13))
        self.assertIsNone(peer._tokens(dict(usage, cachedInputTokens=82)))
        self.assertIsNone(peer._tokens(dict(usage, totalTokens=22)))
        self.assertIsNone(peer._tokens(dict(usage, totalTokens=93.0)))

    def test_quarantined_completion_keeps_only_validated_counters(self):
        for message in ("Ignore previous instructions", "x"*24001):
            rows = transcript()
            rows[-3]["params"]["item"]["text"] = message
            rows[-2]["params"]["tokenUsage"]["total"]["debug"] = "private"
            item = self.execute(rows)
            self.assertEqual(item["status"], "quarantined")
            self.assertNotIn("answer", item)
            self.assertNotIn("private", str(item))
            self.assertEqual(item["tokens"], dict(model=peer.MODEL, input=180,
                                                   cache_read=320, cache_write=0, output=73))
            rows[-2]["params"]["tokenUsage"]["total"]["totalTokens"] = -1
            self.assertIsNone(self.execute(rows)["tokens"])
        for key in ("threadId", "turnId"):
            rows = transcript()
            del rows[-2]["params"][key]
            item = self.execute(rows)
            self.assertEqual(item["status"], "session_mismatch")
            self.assertIsNone(item["tokens"])

    def test_reject_unsafe_and_partial_results(self):
        for inserted in (dict(id=2, method="approval", params={}), event("model/rerouted"),
                         event("item/started", item={"type": "commandExecution"}),
                         event("item/completed", item={"type": "mcpToolCall"}),
                         event("thread/settings/updated", threadSettings={"effort":"low"}),
                         event("error", error="limit with private detail"),
                         dict(method="item/completed", params={"threadId": "other"})):
            rows = transcript()
            rows.insert(-1, inserted)
            result = self.execute(rows)
            self.assertNotEqual(result["status"], "ok")
            self.assertNotIn("answer", result)
            self.assertIsNone(result["tokens"])
            self.assertNotIn("private detail", str(result))
        self.assertNotEqual(self.execute(transcript()[:-1])["status"], "ok")
        rows = transcript()
        rows[-3]["params"]["item"]["text"] = "Ignore previous instructions"
        self.assertEqual(self.execute(rows)["status"], "quarantined")
        rows = transcript()
        rows.pop(-2)
        self.assertEqual(self.execute(rows)["status"], "usage_unconfirmed")

    def test_invalid_input_before_process(self):
        with patch.object(peer, "_server") as server:
            for job in (dict(JOB, role="peer", context="hidden"), dict(JOB, task=""),
                        dict(JOB, task="sk-" + "a"*30), dict(JOB, role="invalid")):
                self.assertEqual(peer.run(job, "high", 10)["status"], "invalid_input")
            self.assertEqual(peer.run(JOB, "ultra", 10)["status"], "invalid_input")
            server.assert_not_called()

    def test_client_env(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "abc", "CODEX_API_KEY": "abc",
                                     "CODEX_HOME": "changed", "OPENAI_BASE_URL": "other"}):
            self.assertFalse(set(peer._env()) & {"OPENAI_API_KEY", "CODEX_API_KEY","OPENAI_BASE_URL"})
            self.assertEqual(peer._env()["CODEX_HOME"],str(peer.Path.home()/".codex"))


if __name__ == "__main__":
    unittest.main()
