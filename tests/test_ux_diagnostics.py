import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from logs.report import write_diagnostics_report
from models.contracts import Completion
from tools.ux_diagnostics import SAVED, judge, replay, review_input, summarize, windows


class Reviewer:
    def __init__(self, *assessments):
        self.assessments = iter(assessments)
        self.calls = []

    async def complete_json(self, model_id, *, instructions, prompt, media, response_schema):
        self.calls.append((json.loads(prompt), [image.data for image in media]))
        return Completion(json.dumps(next(self.assessments)), model_id)


class DiagnosticsTest(unittest.IsolatedAsyncioTestCase):
    async def test_saved_replay_and_normal_control_use_the_same_blind_inputs(self):
        history = [
            {"step": 1, "action": {"type": "navigate", "url": "http://localhost/?scenario=issues"},
             "screenshot": "screenshots/start.png"},
            {"step": 2, "action": {"type": "click", "x": 200, "y": 50, "unexpected_dom_hint": "W01"},
             "screenshot": "screenshots/end.png"},
        ]
        assessment = {"kind": "missing_control", "target": "Saved navigation",
                      "observation": "The main navigation has no visible entry labeled 'Saved'.", "evidence_image": 1}
        reviewer = Reviewer({**assessment, "evidence_image": 3}, assessment, assessment)
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "screenshots").mkdir()
            (root / "screenshots/start.png").write_bytes(b"visible navigation")
            (root / "screenshots/end.png").write_bytes(b"last browser view")
            trials = []
            for variant, fault in (("issues", True), ("normal", False)):
                source = {
                    "variant": variant, "history": history, "issue_status": "encountered_unreported",
                    "opportunities": [{"issue": "W01", "fault": fault, "kind": "missing_control", "step": 1,
                                       "passive": True, "actual": "Saved entry check", "after": "screenshots/start.png"}],
                    "coverage": {"pages": ["/"]}, "task_check": {"passed": False}, "result": {"status": "stalled"},
                }
                row = await replay(reviewer, "local-model", SAVED.goal, source, root, arrival=True)
                trials.append({**row, "group": "saved", "folder": "."})
                self.assertEqual(row["review_confirmed"], fault)
                self.assertEqual(row["recovered"], fault)
                self.assertEqual(row["false_positive"], not fault)
                self.assertEqual(row["reviews"][0]["evidence"], "screenshots/start.png")
            self.assertEqual(trials[0]["reviews"][0]["attempts"], 2)
            self.assertEqual(reviewer.calls[0], reviewer.calls[1])
            self.assertEqual(reviewer.calls[1], reviewer.calls[2])
            prompt, media = reviewer.calls[1]
            self.assertEqual(prompt["visitor_goal"], SAVED.goal)
            self.assertEqual(prompt["images_in_order"], [{"image": 1, "step": 1}, {"image": 2, "step": 2}])
            self.assertEqual(media, [b"visible navigation", b"last browser view"])
            self.assertNotIn("scenario", json.dumps(prompt))
            self.assertNotIn("W01", json.dumps(prompt))
            self.assertNotIn("opportunities", prompt)
            summary = summarize(trials)
            self.assertEqual(summary["saved"]["recovered"], 1)
            self.assertEqual(summary["saved"]["false_positives"], 1)
            report = write_diagnostics_report(root, {
                "review_model": "local-model", "trials": trials, "summary": summary, "planned_runs": 2,
            }).read_text(encoding="utf-8")
            self.assertIn('src="screenshots/start.png"', report)
            self.assertIn("复盘引用", report)

    def test_click_review_uses_actual_before_frame_and_matches_after_evidence(self):
        history = [
            {"step": 1, "action": {"type": "navigate"}, "screenshot": "screenshots/initial.png"},
            {"step": 2, "action": {"type": "click", "x": 30, "y": 40}, "screenshot": "screenshots/after.png",
             "before_screenshot": "screenshots/refreshed.png"},
        ]
        window, = windows(history, arrival=False)
        self.assertEqual([frame["screenshot"] for frame in window.frames],
                         ["screenshots/refreshed.png", "screenshots/after.png"])
        self.assertEqual(json.loads(review_input("Find parking", history, window))["focus_step"], 2)
        opportunity = {"issue": "W05", "fault": True, "kind": "unexpected_result", "step": 2,
                       "after": "screenshots/after.png"}
        claim = {"kind": "unexpected_result", "target": "Parking tab",
                 "observation": "The click opened the What to bring panel.", "evidence_step": 2}
        review = {"mode": "click", "focus_step": 2, "status": "reviewed", "review": claim,
                  "evidence": "screenshots/after.png"}
        self.assertEqual(judge(review, [opportunity])["verdict"], "confirmed")
        review["review"] = {**claim, "evidence_step": 1}
        self.assertEqual(judge(review, [opportunity])["verdict"], "needs_review")

    async def test_idle_refresh_can_share_the_arrival_step_number(self):
        history = [
            {"step": 1, "action": {"type": "navigate"}, "screenshot": "start.png"},
            {"step": 1, "action": {"type": "observe"}, "screenshot": "refresh.png"},
        ]
        claim = {"kind": "missing_control", "target": "Saved navigation",
                 "observation": "No Saved entry is visible in the main navigation.", "evidence_image": 2}
        reviewer = Reviewer(claim)
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "start.png").write_bytes(b"initial view")
            (root / "refresh.png").write_bytes(b"refreshed view")
            source = {
                "variant": "issues", "history": history, "issue_status": "encountered_unreported",
                "opportunities": [{"issue": "W01", "fault": True, "kind": "missing_control", "step": 1,
                                   "passive": True, "after": "start.png"}],
                "coverage": {"pages": ["/"]}, "task_check": {"passed": False}, "result": {"status": "stalled"},
            }
            result = await replay(reviewer, "local-model", SAVED.goal, source, root, arrival=True)
            self.assertEqual(reviewer.calls[0][1], [b"initial view", b"refreshed view"])
            review, = result["reviews"]
            self.assertEqual(review["evidence"], "refresh.png")
            self.assertEqual(review["verdict"], "needs_review")
