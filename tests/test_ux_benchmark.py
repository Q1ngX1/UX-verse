import json
import unittest
from dataclasses import asdict
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from subprocess import check_output
from sys import executable
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.async_api import async_playwright

from agent.engine import AgentConfig, run_agent
from agent.model import ModelReply
from browser.viewport import Viewport
from logs import RunEvents, read_log
from logs.report import write_report, write_ux_benchmark_report
from models.contracts import ModelError
from tools.explorer_benchmark import MockHandler
from tools.ux_benchmark import CASES, CASES_BY_CODE, assessment_verdict, score, summarize


class InteractionModel:
    def __init__(self, point, expectation, outcome, observation=None, *, fail_after_click=False):
        self.point = point
        self.expectation = expectation
        self.outcome = outcome
        self.observation = observation
        self.fail_after_click = fail_after_click

    async def decide(self, request):
        if request.history:
            assert request.previous_click_screenshot == self.before_screenshot
            assert request.history[-1].expected_effect == self.expectation
            if self.fail_after_click:
                raise ModelError("The model failed after the click.")
            decision = {
                "type": "stop", "reason": "Observed the result.", "outcome": "completed",
            }
            if self.outcome is not None:
                decision["assessment"] = {"outcome": self.outcome, "observation": self.observation}
        elif self.point:
            self.before_screenshot = request.observation.screenshot_png
            decision = {
                "type": "act", "reason": "Activate the control.", "expected_effect": self.expectation,
                "action": {"type": "click", "x": self.point[0], "y": self.point[1]},
            }
        else:
            decision = {"type": "stop", "reason": "The control was never used.", "outcome": "gave_up"}
        return ModelReply(json.dumps(decision))


class UXBenchmarkTest(unittest.IsolatedAsyncioTestCase):
    async def test_paired_cases_and_report_evidence(self):
        mock = Path(__file__).resolve().parents[1] / "mock"
        handler = partial(MockHandler, directory=mock)
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, TemporaryDirectory() as temp:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                await self.check_cases(f"http://127.0.0.1:{server.server_port}", Path(temp))
            finally:
                server.shutdown()
                thread.join()

    async def check_cases(self, origin, output):
        viewport = Viewport(width=1280, height=1200)
        records = []
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            try:
                page = await browser.new_page(viewport=viewport.model_dump())
                for case in CASES:
                    for variant in ("normal", "issues"):
                        with self.subTest(case=case.code, variant=variant):
                            target = case.target(origin, variant)
                            await page.goto(target)
                            control = page.locator(case.selector).first
                            await control.wait_for()
                            box = await control.bounding_box()
                            point = (round(box["x"] + box["width"] / 2), round(box["y"] + box["height"] / 2))
                            outcome = "as_expected" if variant == "normal" else case.issue_outcome
                            observation = {
                                "W05": ("The Parking & access panel opened.", "It opened What to bring."),
                                "W03": ("The filter changed to All difficulties.", "The difficulty stayed Easy."),
                                "W02": ("It opened Fern Creek Loop details.", "It stayed in the route directory."),
                            }[case.code][variant == "issues"]
                            folder = f"{case.code}-{variant}"
                            root = output / folder
                            result = await run_agent(
                                AgentConfig(target=target, task=case.task, viewport=viewport, assess_interactions=True),
                                InteractionModel(point, case.expected_state, outcome, observation), root,
                                inspect_action=case.inspect, inspect_observation=case.inspect_observation,
                            )
                            trial = {
                                **score(root), "case": case.code, "folder": folder, "variant": variant,
                                "cohort": "generic", "persona": "generic", "repeat": 1, "result": asdict(result),
                            }
                            self.assertEqual(trial["verdict"], "passed" if variant == "normal" else "confirmed")
                            self.assertEqual(len(trial["checks"]), 1)
                            check = trial["checks"][0]
                            self.assertEqual(check["agent_expectation"], case.expected_state)
                            self.assertEqual(check["agent_assessment"]["outcome"], outcome)
                            self.assertTrue((root / check["before_screenshot"]).is_file())
                            self.assertTrue((root / check["after_screenshot"]).is_file())
                            self.assertNotEqual(check["before_screenshot"], check["after_screenshot"])
                            self.assertEqual(check["after_screenshot"], check["assessed_screenshot"])
                            agent = list(read_log(root / "agent.jsonl"))
                            before = next(row for row in agent if row.event == "interaction_expected")
                            after = next(row for row in agent if row.event == "interaction_assessed")
                            action = next(row for row in read_log(root / "actions.jsonl")
                                          if row.event == "action" and row.action_id == check["action_id"])
                            self.assertEqual(before.action_id, after.action_id)
                            self.assertLess(before.seq, action.seq)
                            self.assertLess(action.seq, after.seq)
                            report = write_report(root, {"ux": trial}).read_text(encoding="utf-8")
                            self.assertIn("UX 问题核验", report)
                            self.assertIn(f'#action-{action.action_id}', report)
                            self.assertIn(check["before_screenshot"], report)
                            self.assertIn(check["after_screenshot"], report)
                            records.append(trial)
                            if case.code == "W03" and variant == "normal":
                                missing = output / "missing-assessment"
                                failed = await run_agent(
                                    AgentConfig(target=target, task=case.task, viewport=viewport,
                                                assess_interactions=True),
                                    InteractionModel(point, case.expected_state, None, fail_after_click=True),
                                    missing, inspect_action=case.inspect,
                                )
                                self.assertEqual(failed.status, "model_error")
                                rescored = json.loads(check_output(
                                    [executable, "-m", "tools.ux_benchmark", "--rescore", str(missing)]
                                ))
                                self.assertEqual(rescored["checks"][0]["outcome"], "as_expected")
                                self.assertEqual(rescored["verdict"], "assessment_missing")
                                summary = summarize([{**trial, **rescored}], ("generic",))["generic"]
                                self.assertEqual(summary["normal_runs_checked"], 0)
                                self.assertEqual(summary["runs_with_missing_assessment"], 1)
                case = CASES[0]
                root = output / "not-triggered"
                await run_agent(
                    AgentConfig(target=case.target(origin, "issues"), task=case.task, viewport=viewport,
                                assess_interactions=True),
                    InteractionModel(None, None, None), root, inspect_action=case.inspect,
                )
                self.assertEqual(score(root), {"verdict": "not_triggered", "checks": [], "unverified_claims": []})
            finally:
                await browser.close()

        summary = summarize(records, ("generic",))
        self.assertEqual(summary["generic"]["valid_findings"], ["W02", "W03", "W05"])
        self.assertEqual(summary["generic"]["normal_runs_with_false_positives"], 0)
        self.assertEqual(summary["generic"]["issue_runs_triggered"], 3)
        index = write_ux_benchmark_report(output, {
            "summary": summary, "runs": records, "planned_runs": 6, "model": "scripted",
            "max_steps": 12,
        }).read_text(encoding="utf-8")
        self.assertIn("W05-issues/report.html", index)
        self.assertIn("W03-issues/report.html", index)
        self.assertIn("W02-issues/report.html", index)

    def test_summary_deduplicates_and_distinguishes_exposure_from_detection(self):
        shared = {"cohort": "personas", "variant": "issues", "case": "W05"}
        records = [
            {**shared, "verdict": "confirmed", "checks": [{"outcome": "unexpected_effect"}]},
            {**shared, "verdict": "confirmed", "checks": [{"outcome": "unexpected_effect"}]},
            {**shared, "case": "W03", "verdict": "missed", "checks": [{"outcome": "no_effect"}]},
            {**shared, "case": "W02", "verdict": "not_triggered", "checks": []},
            {**shared, "variant": "normal", "verdict": "false_positive",
             "checks": [{"outcome": "as_expected", "verdict": "false_positive"}]},
            {**shared, "cohort": "generic", "verdict": "missed", "checks": [{"outcome": "unexpected_effect"}]},
        ]
        report = summarize(records, ("generic", "personas"))
        self.assertEqual(report["personas"]["valid_findings"], ["W05"])
        self.assertEqual(report["personas"]["exposed_issues"], ["W03", "W05"])
        self.assertEqual(report["personas"]["issue_runs_confirmed"], 2)
        self.assertEqual(report["personas"]["issue_runs_triggered"], 3)
        self.assertEqual(report["personas"]["normal_runs_with_false_positives"], 1)
        self.assertEqual(report["personas"]["not_triggered"], 1)
        self.assertEqual(report["generic"]["valid_findings"], [])

    def test_repeated_activation_can_leave_an_incorrect_panel_unchanged(self):
        parking = CASES[0]
        self.assertEqual(parking.outcome("Route overview", "What to bring"), "unexpected_effect")
        self.assertEqual(parking.outcome("What to bring", "What to bring"), "no_effect")
        self.assertEqual(parking.outcome("Route overview", None), "uncertain")

    def test_matching_outcome_alone_does_not_confirm_the_finding(self):
        case = CASES_BY_CODE["W03"]
        for observation in ("The reservation confirmation did not open.", "The filter is no longer set to Easy."):
            self.assertEqual(assessment_verdict(case, "no_effect", {
                "outcome": "no_effect", "observation": observation,
            }), "missed")
        self.assertEqual(assessment_verdict(case, "no_effect", {
            "outcome": "no_effect", "observation": "The difficulty filter is still set to Easy.",
        }), "confirmed")
        self.assertEqual(assessment_verdict(case, "as_expected", {
            "outcome": "uncertain", "observation": "I cannot read the filter.",
        }), "unresolved")
        parking = CASES_BY_CODE["W05"]
        self.assertEqual(assessment_verdict(parking, "unexpected_effect", {
            "outcome": "unexpected_effect", "observation": "What to bring was replaced with Parking & access.",
        }), "missed")
        self.assertEqual(assessment_verdict(parking, "as_expected", {
            "outcome": "as_expected", "observation": "Clicking the Parking & access tab did nothing.",
        }), "unresolved")

    def test_refreshed_assessment_must_match_the_recorded_click_state(self):
        for refreshed_state, expected in (("Easy", "confirmed"), ("All difficulties", "assessment_missing")):
            with self.subTest(refreshed_state=refreshed_state), TemporaryDirectory() as directory:
                root = Path(directory)
                events = RunEvents()
                url = "http://127.0.0.1/routes.html"
                with (events.open_log(root / "actions.jsonl", source="browser") as browser,
                      events.open_log(root / "agent.jsonl", source="agent") as agent):
                    browser("action", action_id="click", step=2, status="ok", action={"type": "click"},
                            observation={"observation_id": "clicked", "url": url, "screenshot": "clicked.png"},
                            inspection={"code": "W03", "before": "Easy", "after": "Easy"})
                    browser("idle_observed", step=2,
                            observation={"observation_id": "refreshed", "url": url, "screenshot": "refreshed.png"},
                            inspection={"benchmark_state": refreshed_state})
                    agent("interaction_assessed", action_id="click", observation_id="refreshed",
                          assessment={"outcome": "no_effect", "observation": "The difficulty still shows Easy."})
                result = score(root)
                self.assertEqual(result["verdict"], expected)
                self.assertEqual(result["checks"][0]["assessed_screenshot"],
                                 "refreshed.png" if expected == "confirmed" else None)
