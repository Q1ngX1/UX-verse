import json
import unittest
from dataclasses import asdict
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.async_api import async_playwright

from agent.engine import AgentConfig, run_agent
from agent.model import ModelReply
from browser.viewport import Viewport
from logs.report import write_discovery_report, write_report
from tools.explorer_benchmark import MockHandler
from tools.ux_discovery import TASKS, WaymarkInspection, aggregate, matches, score, seed_saved_hike, summarize


class ScriptedVisitor:
    def __init__(self, task, *, point=None, finding=None, answer=None):
        self.task = task
        self.point = point
        self.finding = finding
        self.answer = answer

    async def decide(self, request):
        assert request.task == self.task.goal and request.discover_issues
        if self.point and not request.history:
            x, y = self.point
            decision = {"type": "act", "reason": "Follow a visible control.", "expected_effect": "Open the relevant details.",
                        "action": {"type": "click", "x": x, "y": y}}
        else:
            decision = {"type": "stop", "reason": "Reached the end of this visit.",
                        "outcome": "completed" if self.answer else "gave_up", "answer": self.answer,
                        "finding": self.finding}
        return ModelReply(json.dumps(decision))


class DiscoveryTest(unittest.IsolatedAsyncioTestCase):
    def test_neighboring_navigation_claim_cannot_confirm_a_missing_saved_entry(self):
        opportunity = {"issue": "W01", "fault": True}
        unrelated = {"kind": "missing_control", "target": "Journal tab",
                     "observation": "The Journal tab is in the main navigation and did not help find saved hikes."}
        specific = {"kind": "missing_control", "target": "Saved navigation",
                    "observation": "The top navigation does not show Saved."}
        self.assertFalse(matches(unrelated, opportunity))
        self.assertTrue(matches(specific, opportunity))

    async def test_goal_only_runs_link_observations_and_verify_task_results(self):
        mock = Path(__file__).resolve().parents[1] / "mock"
        handler = partial(MockHandler, directory=mock)
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, TemporaryDirectory() as tmp:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                await self.check_discovery(f"http://127.0.0.1:{server.server_port}", Path(tmp))
            finally:
                server.shutdown()
                thread.join()

    async def check_discovery(self, origin, output):
        saved, seasonal, parking = TASKS
        missing_saved = {"kind": "missing_control", "target": "Saved navigation",
                         "observation": "The main navigation is missing Saved."}
        broken = {"kind": "broken_link", "target": "Seasonal access",
                  "observation": "The link opened a 404 error page."}
        out_of_scope = {"kind": "other", "target": "Route cards", "observation": "The route previews are difficult to compare."}
        fixtures = (
            (saved, "/", "normal", None, missing_saved, None, "false_positive"),
            (saved, "/?scenario=issues", "issues", None, missing_saved, None, "confirmed"),
            (saved, "/saved.html?scenario=issues", "issues", None, None, "Fern Creek Loop", "encountered_unreported"),
            (seasonal, "/guide.html", "normal", 'a.text-link:has-text("Check seasonal access")', None,
             "Check the route access notes.", "normal_checked"),
            (seasonal, "/guide.html?scenario=issues", "issues", 'a.text-link:has-text("Check seasonal access")', broken,
             None, "confirmed"),
            (seasonal, "/?scenario=issues", "issues", None, out_of_scope, None, "not_encountered"),
            (parking, "/route.html?id=fern-creek", "normal", '[data-tab="access"]', None,
             "Park beside the picnic area.", "normal_checked"),
            (parking, "/route.html?id=fern-creek&scenario=issues", "issues", '[data-tab="access"]', None,
             "Park beside the picnic area.", "encountered_unreported"),
        )
        viewport = Viewport(width=1280, height=1200)
        records = []
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            try:
                page = await browser.new_page(viewport=viewport.model_dump())
                for i, (task, path, variant, selector, finding, answer, expected) in enumerate(fixtures):
                    with self.subTest(task=task.name, outcome=expected):
                        target = origin + path
                        point = None
                        if selector is not None:
                            await page.goto(target)
                            box = await page.locator(selector).bounding_box()
                            point = (round(box["x"] + box["width"] / 2), round(box["y"] + box["height"] / 2))
                        folder = f"trial-{i}"
                        run_dir = output / folder
                        result = await run_agent(
                            AgentConfig(target=target, task=task.goal, viewport=viewport, assess_interactions=True,
                                        discover_issues=True),
                            ScriptedVisitor(task, point=point, finding=finding, answer=answer),
                            run_dir, inspect_action=WaymarkInspection(task).inspect,
                            initialize_page=partial(seed_saved_hike, origin=origin) if task is saved else None,
                        )
                        row = {**score(run_dir, task, asdict(result)), "task": task.name, "issue": task.issue,
                               "variant": variant, "folder": folder, "cohort": "generic", "persona": "generic",
                               "result": asdict(result)}
                        self.assertEqual(row["issue_status"], expected)
                        self.assertEqual(row["task_check"]["passed"], i in {2, 3, 6})
                        if finding:
                            for claim in row["claims"]:
                                self.assertTrue((run_dir / claim["after"]).is_file())
                                if selector:
                                    self.assertTrue((run_dir / claim["before"]).is_file())
                                    self.assertNotEqual(claim["before"], claim["after"])
                        write_report(run_dir, {"discovery": row})
                        records.append(row)
            finally:
                await browser.close()

        clone = {**records[1], "cohort": "personas", "persona": "casual"}
        findings = aggregate(records + [clone])
        merged = next(row for row in findings if row["issue"] == "W01" and row["status"] == "confirmed")
        self.assertEqual({item["role"] for item in merged["evidence"]}, {"generic", "casual"})
        self.assertIsNotNone(merged["normal_reference"])
        self.assertTrue(any(row["status"] == "needs_review" for row in findings))
        summary = summarize(records, ["generic"])
        self.assertEqual(summary["generic"]["encountered"], ["W01", "W05", "W06"])
        self.assertEqual(summary["generic"]["confirmed"], ["W01", "W06"])
        self.assertEqual(summary["generic"]["false_positive_runs"], 1)
        self.assertEqual(summary["generic"]["encountered_unreported"], 2)
        self.assertEqual(summary["generic"]["not_encountered"], 1)
        self.assertEqual(summary["generic"]["issue_outcomes"]["W06"], {
            "runs": 2, "confirmed": 1, "encountered_unreported": 0, "not_encountered": 1, "other": 0,
        })
        report = write_discovery_report(output, {
            "summary": summary, "runs": records, "findings": aggregate(records), "planned_runs": len(records),
            "model": "scripted", "max_steps": 12, "max_output_tokens": 1024,
        }).read_text(encoding="utf-8")
        self.assertIn("正常版参照截图", report)
        self.assertIn("待复核", report)
        self.assertIn("trial-4/report.html#action-", report)
