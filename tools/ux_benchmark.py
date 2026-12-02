"""Evaluate screenshot-driven interaction findings against paired Waymark fixtures."""

import argparse
import asyncio
import json
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from playwright.async_api import Error as BrowserError, Page

from agent.engine import AgentConfig, run_agent
from browser.actions import MAX_STEPS, Action, Click
from logs.report import write_report, write_ux_benchmark_report
from models.decision import DecisionAdapter
from models.local import LocalProvider

from .explorer_benchmark import MockHandler
from .ux_evidence import RunEvidence, normalized


@dataclass(frozen=True)
class Case:
    code: str
    start: str
    task: str
    control: str
    selector: str
    read_state: str
    expected_state: str
    issue_state: str | None
    issue_outcome: str

    def outcome(self, before: str, after: str | None) -> str:
        if after == self.expected_state:
            return "as_expected"
        if after == (self.issue_state if self.issue_state is not None else before):
            return "no_effect" if before == after else self.issue_outcome
        return "uncertain"

    async def inspect(self, page: Page, action: Action, before: dict[str, str] | None) -> dict[str, str] | None:
        if not isinstance(action, Click):
            return None
        if before is None:
            if urlsplit(page.url).path != urlsplit(self.start).path:
                return None
            hit = await page.evaluate(
                "([x, y, selector]) => !!document.elementFromPoint(x, y)?.closest(selector)",
                [action.x, action.y, self.selector],
            )
            if not hit:
                return None
            state = await page.evaluate(self.read_state)
            if state is None or state == self.expected_state:
                return None
            return {"before": state}

        after = await page.evaluate(self.read_state)
        return {
            "code": self.code, "control": self.control, "before": before["before"],
            "expected": self.expected_state, "after": after,
        }

    async def inspect_observation(self, page: Page) -> dict:
        return {"benchmark_state": await page.evaluate(self.read_state)}

    def target(self, origin: str, variant: str) -> str:
        separator = "&" if "?" in self.start else "?"
        suffix = f"{separator}scenario=issues" if variant == "issues" else ""
        return f"{origin}{self.start}{suffix}"


CASES = (
    Case(
        "W05", "/route.html?id=fern-creek",
        "Open the Parking & access tab and report where to park.",
        "Parking & access tab", '[data-tab="access"]',
        "() => document.querySelector('#route-panel h2')?.textContent.trim() ?? null",
        "Parking & access", "What to bring", "unexpected_effect",
    ),
    Case(
        "W03", "/routes.html?difficulty=Easy",
        "Use Clear filters to show routes of all difficulties. Report whether the difficulty filter cleared.",
        "Clear filters button", "#clear-filters",
        """() => {
            const difficulty = document.querySelector('#filters select[name="difficulty"]');
            return difficulty ? difficulty.selectedOptions[0]?.textContent.trim() ?? null : null;
        }""",
        "All difficulties", None, "no_effect",
    ),
    Case(
        "W02", "/routes.html?q=Fern+Creek+Loop",
        "Try opening Fern Creek Loop by clicking its photo in the route directory. Report what the photo click did.",
        "Fern Creek Loop card photo", '#results .card:has(a[aria-label="Fern Creek Loop"]) img',
        """() => {
            if (location.pathname === '/routes.html') return 'Route directory';
            if (location.pathname === '/route.html' && new URLSearchParams(location.search).get('id') === 'fern-creek')
                return 'Fern Creek Loop details';
            return location.pathname;
        }""",
        "Fern Creek Loop details", "Route directory", "no_effect",
    ),
)
CASES_BY_CODE = {case.code: case for case in CASES}

PERSONAS = {
    "casual": "Casual Explorer. Follow visible cues that invite exploration. Observe the interface as you complete the brief.",
    "goal-oriented": "Goal-Oriented User. Prioritize the most direct visible route to the requested result.",
    "design-enthusiast": "Design Enthusiast. Pay attention to hierarchy, labels, and visual feedback as you complete the brief.",
    "first-time": "First-Time User. Rely on familiar patterns and explicit visible labels. Do not assume how an unfamiliar control works.",
}
BASELINE = "Generic Visitor. Follow the brief using the visible site."
DEVIATIONS = {"no_effect", "unexpected_effect"}

# Each pair describes observations about the fixture's successful and faulty results.
OBSERVATION_PATTERNS = {
    "W05": (
        r"\b(?:opened?|shows?|showed|displayed?|revealed?)\b[^.!?]{0,35}\bparking (?:&|and) access\b|"
        r"\bparking (?:&|and) access\b[^.!?]{0,25}\b(?:opened|is visible|is shown)\b|"
        r"\b(?:park|parking)\b[^.!?]{0,35}\b(?:by|beside|near|at|next to) the picnic area\b",
        r"\b(?:opened?|shows?|showed|displayed?|revealed?|still (?:on|shows?)|remained on)\b"
        r"[^.!?]{0,35}\b(?:what to bring|(?:gear|equipment|packing) (?:panel|tab|section))\b|"
        r"\bwhat to bring\b[^.!?]{0,25}\b(?:opened|is visible|is shown|remains visible)\b",
    ),
    "W03": (
        r"\ball difficulties\b|\b(?:difficulty|filter)\b.{0,55}\b(?:cleared|reset)\b|"
        r"\b(?:cleared|reset)\b.{0,55}\b(?:difficulty|filter)\b",
        r"\b(?:difficulty|filter)\b.{0,55}\b(?:unchanged|did not clear|didn't clear|not cleared)\b|"
        r"\b(?:still|remains?|stayed|kept)\b.{0,25}\beasy\b|"
        r"\beasy\b.{0,25}\b(?:still|remains?|stayed)\b",
    ),
    "W02": (
        r"\bfern creek loop details\b|\b(?:opened|loaded|shows?|navigated to)\b.{0,45}\b(?:route|fern creek loop)\b"
        r".{0,15}\b(?:details?|page)\b",
        r"\b(?:still|stayed|remains?|unchanged)\b.{0,35}\b(?:directory|listing|results)\b|"
        r"\b(?:directory|listing|results)\b.{0,35}\b(?:still|stayed|remains?|unchanged)\b|"
        r"\b(?:photo|image)\b.{0,35}\b(?:did not open|didn't open|no effect|did nothing)\b",
    ),
}


def assessment_verdict(case: Case, actual: str, assessment: dict) -> str:
    if actual == "uncertain":
        return "unresolved"
    if not assessment:
        return "assessment_missing"
    observed = assessment["outcome"]
    if observed == "uncertain":
        return "unresolved"
    text = normalized(assessment["observation"])
    normal, fault = OBSERVATION_PATTERNS[case.code]
    evidence = re.search(normal if observed == "as_expected" else fault, text)
    # Ambiguous or contradicted observations do not establish the claimed result.
    if evidence and re.search(r"\b(?:did not|didn't|never|no longer|not|should|expected to)\b[^.!?]{0,25}$",
                              text[:evidence.start()]):
        evidence = None
    if observed == "as_expected" and re.search(fault, text):
        evidence = None
    if observed in DEVIATIONS and re.search(
        r"\b(?:no longer|not)\s+(?:set to |selected as )?[\x22']?easy\b", text
    ) and case.code == "W03":
        evidence = None
    if actual in DEVIATIONS:
        return "confirmed" if observed == actual and evidence else "missed"
    if not evidence:
        return "unresolved"
    return "false_positive" if observed in DEVIATIONS else "passed"


def score(run_dir: Path) -> dict:
    evidence = RunEvidence.read(run_dir)
    expectations = {
        row["action_id"]: row["expected_effect"] for row in evidence.agent_events if row["event"] == "interaction_expected"
    }
    assessments = {}
    for row in evidence.agent_events:
        if row["event"] == "interaction_assessed":
            assessments.setdefault(row["action_id"], []).append(row)

    checks = []
    unverified = []
    for action in evidence.actions:
        action_id = action["action_id"]
        view = action["observation"]["observation_id"]
        claims = assessments.get(action_id, [])
        inspection = action.get("inspection") or {}
        matching = [row for row in claims if row["observation_id"] == view]
        if "code" in inspection:
            for row in claims:
                refreshed = evidence.observations.get(row["observation_id"], {})
                if (refreshed.get("event") == "idle_observed" and refreshed.get("step") == action["step"]
                        and refreshed["observation"]["url"] == action["observation"]["url"]
                        and (refreshed.get("inspection") or {}).get("benchmark_state") == inspection["after"]
                        and inspection["after"] is not None):
                    matching.append(row)
        claim = next((row for row in matching if row["assessment"]["outcome"] != "uncertain"),
                     matching[0] if matching else {})
        assessment = claim.get("assessment") or {}
        observed = assessment.get("outcome")
        if not inspection or "benchmark_state" in inspection:
            if observed in DEVIATIONS:
                unverified.append({"action_id": action_id, **assessment})
            continue
        if inspection.get("code") not in CASES_BY_CODE:
            raise ValueError("The run contains browser evidence from another benchmark.")
        case = CASES_BY_CODE[inspection["code"]]
        actual = case.outcome(inspection["before"], inspection["after"])
        verdict = assessment_verdict(case, actual, assessment)
        checks.append({
            **inspection, "outcome": actual, "verdict": verdict, "action_id": action_id, "step": action["step"],
            "action": action["action"], "agent_expectation": expectations.get(action_id),
            "agent_assessment": assessment or None,
            "before_screenshot": evidence.screenshots.get(action.get("before_observation_id")),
            "after_screenshot": action["observation"]["screenshot"],
            "assessed_screenshot": evidence.screenshots.get(claim.get("observation_id")),
        })

    verdicts = {check["verdict"] for check in checks}
    verdict = next(
        (name for name in ("confirmed", "false_positive", "missed", "unresolved", "assessment_missing", "passed")
         if name in verdicts),
        "not_triggered",
    )
    return {"verdict": verdict, "checks": checks, "unverified_claims": unverified}


def summarize(records: list[dict], cohorts: tuple[str, ...]) -> dict:
    summary = {}
    for cohort in cohorts:
        rows = [row for row in records if row["cohort"] == cohort]
        issue_rows = [row for row in rows if row["variant"] == "issues"]
        normal_rows = [row for row in rows if row["variant"] == "normal"]
        exposures = {
            row["case"] for row in issue_rows if any(check["outcome"] in DEVIATIONS for check in row.get("checks", []))
        }
        discoveries = sorted({row["case"] for row in issue_rows if row["verdict"] == "confirmed"})
        summary[cohort] = {
            "runs": len(rows),
            "valid_findings": discoveries,
            "exposed_issues": sorted(exposures),
            "issue_runs_triggered": sum(any(c["outcome"] in DEVIATIONS for c in r.get("checks", [])) for r in issue_rows),
            "issue_runs_confirmed": sum(row["verdict"] == "confirmed" for row in issue_rows),
            "normal_runs_checked": sum(any(check.get("verdict") in {"passed", "false_positive"}
                                           for check in row.get("checks", [])) for row in normal_rows),
            "normal_runs_with_false_positives": sum(any(check.get("verdict") == "false_positive"
                                                       for check in row.get("checks", [])) for row in normal_rows),
            "runs_with_missing_assessment": sum(any(check.get("verdict") == "assessment_missing"
                                                    for check in row.get("checks", [])) for row in rows),
            "runs_with_unresolved_assessment": sum(any(check.get("verdict") == "unresolved"
                                                       for check in row.get("checks", [])) for row in rows),
            "not_triggered": sum(row["verdict"] == "not_triggered" for row in rows),
            "unverified_claims": sum(len(row.get("unverified_claims", [])) for row in rows),
            "browser_actions": sum(row.get("result", {}).get("steps", 0) for row in rows),
            "model_calls": sum(row.get("result", {}).get("model_calls", 0) for row in rows),
            "runtime_failures": sum(
                row.get("result", {}).get("status") in {"browser_error", "model_error", "timeout"}
                or "error" in row for row in rows
            ),
        }
    return summary


async def run(args: argparse.Namespace, origin: str, output: Path, cases: tuple[Case, ...]) -> None:
    comparison = args.compare_personas
    cohorts = ("generic", "personas") if comparison else ("generic",)
    positions = tuple(PERSONAS) if comparison else ("generic",)
    records = []
    manifest = {
        "schema_version": 1, "model": args.model, "max_steps": args.steps, "repeats": args.repeats,
        "viewport": {"width": 1280, "height": 720}, "attention": "off", "run_timeout_seconds": args.run_timeout,
        "cohorts": list(cohorts), "case_ids": [case.code for case in cases],
        "planned_runs": len(cases) * 2 * len(cohorts) * len(positions) * args.repeats,
        "runs": records,
    }
    async with httpx.AsyncClient(timeout=45, trust_env=False) as client:
        model = DecisionAdapter(LocalProvider(client, base_url=args.base_url), args.model, flat_output=True)
        for repeat in range(1, args.repeats + 1):
            for case in cases:
                for variant in ("normal", "issues"):
                    for index, position in enumerate(positions, 1):
                        order = cohorts if (repeat + index) % 2 == 0 else cohorts[::-1]
                        for cohort in order:
                            persona = BASELINE if cohort == "generic" else PERSONAS[position]
                            folder = f"{repeat:02}-{case.code}-{variant}-{index}-{cohort}"
                            trial = {"case": case.code, "variant": variant, "repeat": repeat, "cohort": cohort,
                                     "persona": position if cohort == "personas" else "generic", "folder": folder}
                            run_dir = output / folder
                            try:
                                result = await run_agent(
                                    AgentConfig(
                                        target=case.target(origin, variant), task=case.task, persona=persona,
                                        max_steps=args.steps, timeout_seconds=args.run_timeout, model_timeout_seconds=45,
                                        assess_interactions=True,
                                    ),
                                    model, run_dir, inspect_action=case.inspect,
                                    inspect_observation=case.inspect_observation,
                                    model_metadata={"provider": "local", "requested_id": args.model,
                                                    "max_output_tokens": 512, "structured_output": True},
                                )
                                trial.update(score(run_dir), result=asdict(result))
                                write_report(run_dir, {"ux": trial})
                            except (BrowserError, OSError, ValueError) as error:
                                trial.update(error=str(error) or type(error).__name__)
                                trial.setdefault("verdict", "error")
                            records.append(trial)
                            manifest["summary"] = summarize(records, cohorts)
                            write_ux_benchmark_report(output, manifest)
                            print(f"{folder}: {trial['verdict']}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=[case.code for case in CASES], action="append")
    parser.add_argument("--compare-personas", action="store_true", help="Compare four generic runs with four persona runs per variant")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--steps", type=int, default=6)
    parser.add_argument("--run-timeout", type=float, default=90)
    parser.add_argument("--model", default="qwen3-vl-8b-local")
    parser.add_argument("--base-url", default="http://127.0.0.1:8081/v1")
    parser.add_argument("--output", type=Path, help="New directory for the offline report and run evidence")
    parser.add_argument("--rescore", type=Path, metavar="RUN_DIR", help="Read one saved trial and print JSON scores")
    args = parser.parse_args()
    if args.rescore:
        try:
            print(json.dumps(score(args.rescore), ensure_ascii=True, indent=2))
        except (OSError, ValueError) as error:
            parser.error(str(error))
        return
    if args.repeats < 1 or not 1 <= args.steps < MAX_STEPS or not 0 < args.run_timeout <= 300:
        parser.error("Use positive repeats, a supported step budget, and a run timeout up to 300 seconds.")
    cases = tuple(case for case in CASES if not args.case or case.code in args.case)
    root = Path(__file__).resolve().parents[1]
    output = args.output or root / "runs" / f"ux-benchmark-{datetime.now(UTC):%Y%m%dT%H%M%S}-{uuid4().hex[:6]}"
    output.mkdir(parents=True, exist_ok=False)
    print(f"Report directory: {output.resolve()}", flush=True)
    handler = partial(MockHandler, directory=root / "mock")
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            asyncio.run(run(args, f"http://127.0.0.1:{server.server_port}", output, cases))
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
