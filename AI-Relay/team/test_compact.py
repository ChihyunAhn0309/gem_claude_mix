"""Offline MCP payload tests. No model or account lookups."""

from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

if __package__:
    from . import bridge, gemini_peer, launch, continuity
    from .test_team import fake_response
else:
    import bridge
    import gemini_peer
    import launch
    import continuity
    from test_team import fake_response


BATCH = "cli-" + "a" * 32


def fixture(panel=True, level=5):
    plan = bridge.team_plan(level, panel=panel)
    record = dict(batch=BATCH, started="2026-12-31T00:00:00.000000+00:00", level=level,
                  accounts="dual", verification="not_verified", lead="neon", opus="mixed",
                  panel=panel, status="ok", roles=["analyst", "critic"], worker_calls=2, workers=[])
    for role in record["roles"]:
        spec = plan["roles"][role]
        record["workers"].append(dict(
            role=role, account=spec["account"], status="ok", input_chars=600,
            context_chars=320 if role == "analyst" else 0, seconds=12.34,
            tokens=dict(model=spec["model"], input=430, output=123, cache_read=180, cache_write=0),
            requested_model=spec["model"], requested_effort=spec["effort"],
            verification="not_verified", tools_allowed=False,
            answer=f'{role}  가상 답변\n"숫자와 공백을 유지"  123'))
    if panel:
        record["peer"] = dict(role="replicator", status="ok", seconds=11.25,
                              requested_model=plan["peer"], requested_effort="high",
                              tokens=dict(model=plan["peer"], total=615),
                              verification="not_verified", tools_allowed=False,
                              answer="검산 결과  1 + 1 = 2")
    return record


def mcp_text(args):
    result = bridge.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {"name": "delegate", "arguments": args}})["result"]
    return result["content"][0]["text"], result["isError"]


class CompactResponse(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, AI_RELAY_COMPACT="1", AI_RELAY_BATCH=BATCH))
        for key in bridge.OPTIONS:
            os.environ.pop("AI_RELAY_" + key.upper(), None)
        self.enterContext(patch.object(bridge, "invoke", side_effect=AssertionError("unexpected CLI")))

    def send(self, record):
        original = deepcopy(record)
        with patch.object(bridge, "delegate", return_value=record):
            args={"action": "run", "batch": record.get("batch")}
            if not os.environ.get("AI_RELAY_BATCH"):
                args["turn_tag"]="a"*24  # Delegate is mocked. Real tag verification is tested separately.
            text, error = mcp_text(args)
        self.assertEqual(record, original)
        parsed = json.loads(text)
        self.assertEqual(text, json.dumps(parsed, ensure_ascii=False, separators=(",", ":")))
        return parsed, error

    def test_compact_success_only_drops_known_telemetry(self):
        for level, panel in ((4, False), (4, True), (5, False), (5, True)):
            data = fixture(panel, level)
            data["future"] = {"roles": [1, 2], "seconds": 31}
            rows = data["workers"] + ([data["peer"]] if panel else [])
            for row in rows:
                row["future"] = "evidence"
                row["tokens"]["future"] = 123
            actual, error = self.send(data)
            self.assertFalse(error)
            expected = deepcopy(data)
            del expected["roles"], expected["started"]
            for row in expected["workers"] + ([expected["peer"]] if panel else []):
                row.pop("input_chars", None)
                row.pop("context_chars", None)
                del row["seconds"]
                row["tokens"] = {"model": row["requested_model"], "future": 123}
            self.assertEqual(actual, expected)

    def test_compaction_requires_opt_in_and_same_nonempty_batch(self):
        for flag, batch in ((None, BATCH), ("0", BATCH), ("true", BATCH), ("1", "other"),
                            ("1", None), ("1", "")):
            with self.subTest(flag=flag, batch=batch), patch.dict(os.environ):
                for key, value in (("AI_RELAY_COMPACT", flag), ("AI_RELAY_BATCH", batch)):
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
                data = fixture()
                self.assertEqual(self.send(data), (data, False))

    def test_partial_failures_and_non_run_responses_keep_diagnostics(self):
        for status in ("partial", "failed", "duplicate_batch_no_retry", "preview", "ready"):
            data = fixture()
            data["status"] = status
            self.assertEqual(self.send(data), (data, status in ("failed", "duplicate_batch_no_retry")))

    def test_launcher_can_still_read_full_local_evidence(self):
        data = fixture()
        jobs = [{"role": "analyst", "task": "Compute a sum"},
                {"role": "critic", "task": "Question the sample"}]
        args = dict(action="run", accounts="dual", batch=BATCH, panel=True, level=5,
                    jobs=jobs, peer_task="Independently check the units")
        by_role = {row["role"]: row for row in data["workers"]}
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(bridge, "LEDGER", Path(temp)), \
                patch.object(bridge, "account_check", return_value={"status": "ready"}), \
                patch.object(bridge, "worker", side_effect=lambda job, *_: by_role[job["role"]]), \
                patch.object(gemini_peer, "run_peer", return_value=data["peer"]):
            text, error = mcp_text(args)
            self.assertFalse(error)
            delivered = json.loads(text)
            disk = json.loads(bridge.ledger_file(BATCH).read_text(encoding="utf8"))
            self.assertIn("started", disk)
            self.assertEqual(disk["roles"], data["roles"])
            self.assertNotIn("started", delivered)
            for row, original in zip(disk["workers"] + [disk["peer"]],
                                     data["workers"] + [data["peer"]]):
                expected={k:v for k,v in original.items() if k!="answer"}
                if original["role"]!="replicator":
                    expected.update(max_output=64000,answer_chars=len(original["answer"]))
                self.assertEqual(row,expected)
            for worker in delivered["workers"]:
                self.assertNotIn("max_output",worker)
                self.assertNotIn("answer_chars",worker)
            self.assertEqual(delivered["peer"]["answer"], data["peer"]["answer"])
            self.assertEqual(delivered["peer"]["tokens"], {"model": data["peer"]["requested_model"]})


class BudgetAndResume(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder=root/"sample"
        self.folder.mkdir()
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=str(root)))
        for key in bridge.OPTIONS | {"batch","compact"}:
            os.environ.pop("AI_RELAY_"+key.upper(),None)
        self.enterContext(patch.object(bridge,"AGY",Path(__file__)))
        self.enterContext(patch.object(bridge,"LEDGER",root/"runs"))
        self.enterContext(patch.object(bridge,"account_check",return_value={"status":"ready"}))
        self.enterContext(patch.object(launch,"session_settings",return_value={}))
        self.enterContext(patch.object(launch.usage_log,"record",return_value={"status":"recorded"}))
        self.enterContext(patch("builtins.print"))
        self.plan=bridge.team_plan(3)
        self.cid=str(uuid.uuid4())

    def simulate(self,stop,reported):
        def worker(*args):
            proc=fake_response(*args)
            init,data,_=bridge.parse_events(proc.stdout)
            if "tester" in args[0]:
                data["stop_reason"]=stop
                data["modelUsage"][init["model"]]["outputTokens"]=reported
            proc.stdout=(json.dumps(init)+"\n"+json.dumps(data)).encode()
            return proc

        def lead(task,plan,folder,batch,settings,protected,**opts):
            self.batch=batch
            jobs=[dict(role="builder",task="derive a solution"),
                  dict(role="tester",task="derive an independent test")]
            with patch.dict(os.environ,AI_RELAY_BATCH=batch,AI_RELAY_COMPACT="1"):
                msg,_=mcp_text(dict(action="run",batch=batch,level=3,accounts="dual",jobs=jobs))
            self.response=json.loads(msg)
            return self.cid

        handle=continuity.begin(self.folder,self.plan,"fresh")
        self.addCleanup(handle.close)
        with patch.object(bridge,"invoke",side_effect=worker) as invoke, \
                patch.object(launch,"run_gemini",side_effect=lead) as run:
            code=launch.launch("question",self.plan,self.folder,thread=handle)
            self.assertEqual(invoke.call_count,2)
            run.assert_called_once()
        handle.close()
        return code,handle.committed

    def test_above_limit_preserves_evidence_and_continuity(self):
        self.assertEqual(self.simulate("end_turn",26431),(0,self.cid))
        reply=self.response["workers"][1]
        self.assertEqual(reply["answer"],"private output")
        self.assertEqual(reply["output_notice"],"reported_above_request_limit")
        self.assertNotIn("answer_chars",reply)
        disk=bridge.ledger_file(self.batch).read_text(encoding="utf8")
        self.assertNotIn("private output",disk)
        row=json.loads(disk)["workers"][1]
        self.assertEqual((row["tokens"]["output"],row["max_output"],row["answer_chars"]),
                         (26431,16000,len("private output")))
        resumed=continuity.begin(self.folder,self.plan,"resume")
        self.addCleanup(resumed.close)
        self.assertEqual(resumed.conversation,self.cid)

    def test_truncation_does_not_certify_or_retry(self):
        self.assertEqual(self.simulate("max_tokens",16000),(3,None))
        self.assertEqual(self.response["status"],"partial")
        self.assertNotIn("answer",self.response["workers"][1])

    def test_unconfirmed_usage_preserves_clean_answer_without_certification(self):
        self.assertEqual(self.simulate("end_turn",None),(3,None))
        self.assertEqual(self.response["status"],"partial")
        self.assertEqual(self.response["workers"][1]["status"],"usage_unconfirmed")
        self.assertIn("answer",self.response["workers"][1])


if __name__ == "__main__":
    unittest.main()
