import json
import tempfile
import unittest
from pathlib import Path

from logs import RunEvents
from logs.report import write_report


class RunReportTest(unittest.TestCase):
    def test_report_correlates_evidence_and_preserves_benchmark_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "before.png").touch()
            (root / "after.png").touch()
            (root / "video.webm").touch()
            (root / "recording.json").write_text(json.dumps({
                "status": "complete", "videos": [{"page_id": "page", "path": "video.webm"}],
            }), encoding="utf-8")
            events = RunEvents()
            with (
                events.open_log(root / "agent.jsonl", source="agent") as agent,
                events.open_log(root / "actions.jsonl", source="browser") as browser,
                events.open_log(root / "inputs.jsonl", source="input") as inputs,
            ):
                inputs("video_page_opened", page_id="page")
                agent("run_started", config={"task": "<script>test</script>"}, environment={
                    "project": {"version": "0.1.0", "commit": "example-revision", "dirty": True},
                    "model": {"provider": "openrouter", "requested_id": "example-alias"},
                })
                agent("model_requested", call=1, decision_id="decision", observation_id="first",
                      observation={"observation_id": "first", "screenshot": "before.png"})
                agent("model_decision", call=1, decision_id="decision", action_id="click",
                      decision={"reason": "Open the menu."}, model_id="example")
                inputs("input_event", action_id="click", page_id="page", input={"type": "click", "x": 10, "y": 20})
                browser("action", action_id="click", decision_id="decision", before_observation_id="first",
                        status="ok", action={"type": "click"}, duration_ms=5,
                        observation={"observation_id": "second", "screenshot": "after.png"})
                agent("run_finished", status="completed", reason="Found it", model_calls=1, steps=1)

            path = write_report(root, {"passed": False, "answer_matches": False})
            html = path.read_text(encoding="utf-8")
            data = json.loads((root / "run-report.json").read_text(encoding="utf-8"))
            self.assertEqual([event["seq"] for event in data["events"]], list(range(1, 8)))
            self.assertEqual(data["statistics"]["action_counts"], {"click": 1})
            self.assertEqual(data["statistics"]["input_events"], 1)
            self.assertEqual(data["environment"]["model"]["logged_ids"], ["example"])
            self.assertEqual(data["environment"]["model"]["requested_id"], "example-alias")
            self.assertTrue(data["environment"]["project"]["dirty"])
            self.assertFalse(data["benchmark"]["passed"])
            for marker in ("未通过", 'data-video="0"', "before.png", "after.png", "Open the menu.", "(10, 20)",
                           "运行环境与版本", "example-revision", "example-alias", "含未提交变更"):
                self.assertIn(marker, html)
            self.assertIn("&lt;script&gt;test&lt;/script&gt;", html)
            self.assertNotIn("<script>test</script>", html)

    def test_unrecorded_run_can_still_be_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with RunEvents().open_log(root / "agent.jsonl", source="agent") as agent:
                agent("run_finished", status="browser_error", reason="Navigation failed")
            html = write_report(root).read_text(encoding="utf-8")
            self.assertIn("Navigation failed", html)
            self.assertIn("没有可用录像", html)
            self.assertNotIn("<video ", html)
