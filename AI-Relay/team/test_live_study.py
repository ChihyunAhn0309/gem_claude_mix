"""Only synthetic in-memory launcher results and temporary folders."""
from contextlib import redirect_stderr, redirect_stdout
import csv
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

if __package__:
    from . import live_study as study, launch
else:
    import live_study as study
    import launch


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "trial"
        self.console = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.object(launch.bridge, "invoke", side_effect=AssertionError))
        self.run_mock = self.enterContext(patch.object(launch, "launch", side_effect=self.fake))
        self.readiness = study.readiness
        self.preflight = self.enterContext(patch.object(study,"readiness",return_value=None))
        self.mutate = None

    def fake(self, task, plan, folder, *, theory, study):
        self.assertIsNone(folder)
        self.assertTrue(theory)
        self.assertEqual(plan, dict(launch.team_plan(3), study_arm=plan["study_arm"]))
        self.assertEqual(study, {})
        print("private diagnostic")
        n = self.run_mock.call_count
        batch = f"private-batch-{n}"
        rec = dict(batch=batch, accounts="dual", status="ok", level=3, workers=[])
        if plan["study_arm"] in ("B","P"):
            rec["primary"] = launch.routing.recommend(task,study=plan["study_arm"]=="B")
            if rec["primary"] == "astra" or n == 2:
                rec["astra"] = {"mode":"primary" if rec["primary"] == "astra" else "peer"}
        roles = ["analyst", "critic"] + (["peer"] if n == 2 else [])
        for role in roles:
            if role == "peer" or (role == "analyst" and rec.get("primary") == "astra"):
                spec = dict(account="GPT", model=launch.routing.MODEL, effort=launch.routing.target(3, rec["primary"]))
            else:
                spec = plan["roles"][role]
            counts = dict(model=spec["model"], input=20, output=30, cache_read=3, cache_write=0)
            rec["workers"].append(dict(account=spec["account"], role=role, status="ok", tokens=counts,
                                       requested_model=spec["model"], requested_effort=spec["effort"]))
        rec["worker_calls"] = len(rec["workers"])
        study.update(batch=batch, receipt=rec, gemini_model=plan["gemini_model"], answer="검산 결과 5.25",
                     usage={"total_tokens":150, "thinking_tokens":40, "input_tokens":80, "output_tokens":70})
        return self.mutate(study) if self.mutate else 0

    def test_no_spend_when_blocked(self):
        self.preflight.return_value="한도 소진"
        self.assertEqual(study.main(["--live",str(self.root)]),2)
        self.assertFalse(self.root.exists())
        self.run_mock.assert_not_called()

    def test_readiness_requires_an_unambiguous_quota_window(self):
        fake = Mock()
        fake.routing.enabled.return_value = True
        fake.bridge.account_check.return_value = {"status":"ready"}
        fake.bridge.astra_adapter.return_value.capabilities.return_value = {
            "status":"ready", "model":fake.routing.MODEL, "efforts":["medium","high"]}
        fake.local_ops.ERRORS = launch.local_ops.ERRORS
        fake.local_ops._percent = launch.local_ops._percent
        fake.local_ops._reset = launch.local_ops._reset
        window = {"window":"5h", "remaining_fraction":0.8}
        week = dict(window, window="weekly")
        for rows, ok in (([], False), ([dict(window, window="unused")], False),
                         ([window, window], False), ([window, week, week], False),
                         ([window, dict(week, remaining_fraction=True)], False),
                         ([window, dict(week, remaining_fraction=0)], False),
                         ([window], True), ([week], True), ([window, week], True)):
            with self.subTest(rows=rows):
                group = dict(name="Gemini Models", buckets=rows)
                fake.local_ops._output.return_value = json.dumps({"command":{"data":{"groups":[group]}}})
                self.assertEqual(self.readiness(fake) is None, ok)
        self.run_mock.assert_not_called()

    def test_preflight_stops_before_all_workers(self):
        def stop(summary):
            summary["receipt"].update(status="effort_unavailable", workers=[], worker_calls=0)
            return 3
        self.mutate = stop
        self.assertEqual(study.run(self.root), 1)
        self.assertEqual(study.score(self.root), 0)
        report = study.pilot.summarize(self.root / "pilot.csv")["A"]
        for key in ("claude_a", "claude_b", "gpt"):
            self.assertEqual(report["services"][key], {"called":0, "not_called":1, "unknown":0})

    def test_partial_worker_keeps_individually_confirmed_counts(self):
        def partial(summary):
            w = summary["receipt"]["workers"][0]
            w.update(status="usage_unconfirmed")
            del w["tokens"]["cache_write"]
            return 3
        self.mutate = partial
        self.assertEqual(study.run(self.root), 1)
        self.assertEqual(study.score(self.root), 0)
        result = study.pilot.summarize(self.root / "pilot.csv")["A"]
        worker = result["services"]["claude_a"]
        self.assertEqual(worker["output"], {"sum":30,"n":1})
        self.assertNotIn("cache_write", worker)
        self.assertEqual(result["failures"], {"other":1})

    def test_failure_priority_independent_of_dispatch_order(self):
        plan = dict(launch.team_plan(3), study_arm="A")
        summary = {}
        self.fake("가상 입력", plan, None, theory=True, study=summary)
        jobs = summary["receipt"]["workers"]
        jobs[0].update(status="limit", tokens=None)
        jobs[1].update(status="timeout_no_retry", tokens=None)
        for _ in range(2):
            self.assertEqual(study.observe(dict(arm="A"), summary, launch, plan), "quota")
            jobs.reverse()

    def test_live_requires_exact_opt_in_and_new_dir(self):
        for args in ([], ["--li", str(self.root)], ["--live"], ["--live", "a", "--score", "a"],
                     ["--production"], ["--score","a","--production"], ["--live","a","--prod"]):
            with self.assertRaises(SystemExit):
                study.main(args)
        self.root.mkdir()
        self.assertEqual(study.main(["--live", str(self.root)]), 2)
        self.run_mock.assert_not_called()

    def test_end_to_end_blind_and_offline(self):
        self.assertEqual(study.main(["--live", str(self.root)]), 0)
        self.assertEqual((self.root / "policy.txt").read_bytes(),b"B")
        self.assertEqual([(c.args[0], c.args[1]["study_arm"]) for c in self.run_mock.call_args_list],
                         [(study.pilot.CASES[q], arm) for q, order in study.pilot.PLAN for arm in order])
        self.assertNotIn("private", self.console.getvalue())
        self.assertNotIn("5.25", self.console.getvalue())
        blind = self.root / "blind"
        self.assertEqual(len(list(blind.glob("*.txt"))), 12)
        self.assertEqual(study.main(["--score", str(self.root)]), 2)
        self.assertFalse((self.root / "pilot.csv").exists())
        grades = study.read(blind / "grades.csv", study.GRADES)
        for grade in grades:
            answer = (blind / (grade["id"]+".txt")).read_text(encoding="utf-8")
            self.assertEqual(answer, grade["case"]+"\n\n검산 결과 5.25\n")
            grade["outcome"] = "critical" if grade["case"] == "T1" else "pass"
        with (blind / "grades.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, study.GRADES)
            w.writeheader()
            w.writerows(reversed(grades))
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(study.main(["--score", str(self.root)]), 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report["policy"],"historical")
        self.assertEqual(report["pairs"]["both_pass"], 5)
        self.assertEqual(report["A"]["routes"], {"none":6})
        self.assertEqual(report["B"]["routes"], {"peer":1, "primary":3, "none":2})
        self.assertEqual(report["B"]["services"]["gpt"]["input"], {"sum":80, "n":4})
        self.assertEqual(report["A"]["services"]["gemini"]["total"], {"sum":900, "n":6})
        self.assertEqual(study.main(["--score", str(self.root)]), 2)
        self.assertEqual(self.run_mock.call_count, 12)
        for f in self.root.rglob("*"):
            if f.is_file():
                self.assertNotIn("private", f.read_text(encoding="utf-8"))

    def test_production_uses_live_route_for_launch_and_offline_scoring(self):
        self.assertEqual(study.main(["--live",str(self.root),"--production"]),0)
        marker=self.root/"policy.txt"
        self.assertEqual(marker.read_bytes(),b"P")
        self.assertFalse((self.root/"blind"/"policy.txt").exists())
        self.assertEqual([(c.args[0],c.args[1]["study_arm"]) for c in self.run_mock.call_args_list],
                         [(study.pilot.CASES[q],"P" if a=="B" else "A") for q,o in study.pilot.PLAN for a in o])
        grades_path=self.root/"blind"/"grades.csv"
        grades=study.read(grades_path,study.GRADES)
        grades_path.unlink()
        study.write(grades_path,study.GRADES,[dict(g,outcome="pass") for g in grades])
        for invalid in (b"",b"x",b"P\n",b"PP",b"B"):
            with self.subTest(marker=invalid):
                marker.write_bytes(invalid)
                self.assertEqual(study.main(["--score",str(self.root)]),2)
                self.assertFalse((self.root/"pilot.csv").exists())
        marker.write_bytes(b"P")
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(study.main(["--score",str(self.root)]),0)
        result=json.loads(out.getvalue())
        self.assertEqual(result["policy"],"production")
        self.assertEqual(result["A"]["routes"],{"none":6})
        self.assertEqual(result["B"]["routes"],{"none":5,"peer":1})
        self.assertEqual(result["pairs"]["both_pass"],6)
        self.assertEqual(self.run_mock.call_count,12)
        self.preflight.assert_called_once()

    def test_missing_policy_marker_is_historical(self):
        self.mutate=lambda s: 1
        self.assertEqual(study.run(self.root),1)
        (self.root/"policy.txt").unlink()
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(study.main(["--score",str(self.root)]),0)
        self.assertEqual(json.loads(out.getvalue())["policy"],"historical")
        self.run_mock.assert_called_once()

    def test_launcher_binds_production_and_historical_routes_before_dispatch(self):
        self.enterContext(patch.object(launch.routing,"enabled",return_value=True))
        invoke=self.enterContext(patch.object(launch.focused,"invoke_theory",side_effect=RuntimeError("offline")))
        settings={"permissions":{"deny":[]}}
        for arm,primary in (("A",None),("B","astra"),("P","opus")):
            plan=dict(launch.team_plan(3),study_arm=arm)
            observed={}
            with self.assertRaisesRegex(RuntimeError,"offline"):
                launch.run_gemini(study.pilot.CASES["T1"],plan,None,"mock",settings,
                                  theory=True,observation=observed)
            self.assertEqual(invoke.call_args.args[2].get("AI_RELAY_PRIMARY"),primary)
            self.assertEqual(observed.get("route_requested"),primary)

    def test_no_ungraded_pass_or_untrusted_receipt_in_export(self):
        self.assertEqual(study.run(self.root), 0)
        rows = study.read(self.root / "observations.csv", study.OBSERVED)
        grades = study.read(self.root / "blind" / "grades.csv", study.GRADES)
        for grade in grades:
            grade["outcome"] = "pass"
        for field, value in (("claude_a_model","private"), ("gemini_model","changed"),
                             ("gemini_role","analyst"), ("claude_b_role","builder"),
                             ("claude_a_effort","low"), ("claude_b_input",""), ("route","unknown")):
            with self.subTest(field=field):
                changed = deepcopy(rows)
                changed[0][field] = value
                with patch.object(study, "read", side_effect=(changed, grades)):
                    self.assertEqual(study.main(["--score", str(self.root)]), 2)
                self.assertFalse((self.root / "pilot.csv").exists())
        for row in rows:
            row.update(id="", outcome="pass")
        with patch.object(study, "read", side_effect=(rows, [])):
            self.assertEqual(study.main(["--score", str(self.root)]), 2)
        self.assertFalse((self.root / "pilot.csv").exists())
        self.assertNotIn("private", self.console.getvalue())

    def test_blind_filter_preserves_math_and_rejects_identifiers(self):
        mapping=r"$f:\mathbb{R}\to\mathbb{R}$"
        self.assertIsNone(study._answer_failure(mapping,"batch-test",launch.bridge))
        self.assertEqual(study._answer_failure(mapping+r" C:\users\private","batch-test",launch.bridge),"other")
        formulas = ("42/8 = 5.25건/초, 6/48 = 12.5%. p99 20→400ms, 1,900% 증가. "
                    "critical t = 2.571, 1 ± 2.571√(2/6), 95% CI [−0.484, 2.484]%p. "
                    "p=598/4096=0.14599609375. 0.019 > 0.05/3.")
        self.mutate = lambda s: s.update(answer=formulas) or 0
        self.assertEqual(study.run(self.root), 0)
        for path in (self.root / "blind").glob("*.txt"):
            self.assertIn(formulas, path.read_text(encoding="utf8"))
        for i, text in enumerate(("주 담당 아스트라", "Neon + B reviewer", "analyst와 critic",
                                  "secret=example-secret", "010-0000-0000", "+82 10 0000 0000",
                                  "Ｎｅｏｎ", "코\u200b덱스", "사용자@domain.org")):
            with self.subTest(i=i):
                self.run_mock.reset_mock()
                self.mutate = lambda s: s.update(answer=text) or 0
                folder = self.root.with_name(f"blocked-{i}")
                self.assertEqual(study.run(folder), 1)
                self.assertEqual(self.run_mock.call_count, 1)
                self.assertFalse(list((folder / "blind").glob("*.txt")))
                self.assertNotIn(text, self.console.getvalue())

    def test_stop_without_untrusted_answers_or_retries(self):
        for n, change in enumerate(({"answer":"Bearer privatedata1234"}, {"answer":"C:\\users\\private"},
                                    {"answer":"Claude가 응답함"}, {"answer":"도와드릴 수 없습니다"},
                                    {"usage":{}}, {"receipt":None}, {"batch":"mismatch"},
                                    {"gemini_model":"changed"}, {})):
            with self.subTest(change=change):
                self.mutate = lambda s: s.update(change) or (0 if change else 3)
                folder = self.root.with_name(str(n))
                self.assertEqual(study.main(["--live", str(folder)]), 1)
                self.assertEqual(self.run_mock.call_count, n+1)
                self.assertFalse(list((folder / "blind").glob("*.txt")))
                self.assertEqual(study.main(["--score", str(folder)]), 0)
                report = study.pilot.summarize(folder / "pilot.csv")
                self.assertEqual(report["A"]["failed"], 1)
                self.assertEqual(report["B"]["missing"], 6)

    def test_interrupt_keeps_previous_work(self):
        def stop(_):
            if self.run_mock.call_count == 2:
                raise KeyboardInterrupt
            return 0
        self.mutate = stop
        self.assertEqual(study.main(["--live", str(self.root)]), 130)
        self.assertEqual(self.run_mock.call_count, 2)
        self.assertEqual(len(list((self.root / "blind").glob("*.txt"))), 1)
        rows = study.read(self.root / "observations.csv", study.OBSERVED)
        self.assertEqual(rows[1]["outcome"], "failed")
        self.assertFalse(rows[2]["outcome"])

    def test_quota_stops_and_keeps_confirmed_partial_counters(self):
        def quota(summary):
            summary.pop("gemini_model")
            summary["receipt"]["status"] = "partial"
            summary["receipt"]["workers"][0].update(status="limit", tokens=None)
            return 1
        self.mutate = quota
        self.assertEqual(study.main(["--live", str(self.root)]), 1)
        self.assertEqual(self.run_mock.call_count, 1)
        self.assertEqual(study.main(["--score", str(self.root)]), 0)
        result = study.pilot.summarize(self.root / "pilot.csv")["A"]
        self.assertEqual(result["failures"], {"quota":1})
        self.assertEqual(result["services"]["claude_b"]["output"]["sum"], 30)
        self.assertNotIn("output", result["services"]["claude_a"])


if __name__ == "__main__":
    unittest.main()
