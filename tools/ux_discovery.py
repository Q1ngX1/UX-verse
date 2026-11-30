"""Run a goal-only Waymark UX discovery comparison and report verified findings."""

import argparse
import asyncio
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from uuid import uuid4

import httpx
from playwright.async_api import Error as BrowserError, Page

from agent.engine import AgentConfig, run_agent
from browser.actions import MAX_STEPS, Action, Click
from logs import read_log
from logs.report import write_discovery_report, write_report
from models.decision import DecisionAdapter
from models.local import LocalProvider

from .explorer_benchmark import MockHandler
from .ux_benchmark import BASELINE, PERSONAS


@dataclass(frozen=True)
class Task:
    name: str
    goal: str
    issue: str
    answer: str
    source_state: str
    start: str = "/"


TASKS = (
    Task("saved-hike", "Find the hike I saved earlier and tell me its name.", "W01",
         r"\bfern creek loop\b", "saved:fern-creek"),
    Task("seasonal-advice", "Before I head out after wet weather, find Waymark's seasonal advice and tell me what I should check.",
         "W06", r"\b(?:access notes|route access|trail access|access (?:information|details|conditions))\b", "guide:seasonal-visible"),
    Task("trailhead-parking", "I'm hiking Fern Creek Loop. Find out where I should leave the car.", "W05",
         r"\bpicnic area\b", "fern-creek:parking-visible"),
)

ISSUES = {
    "W01": {"title": "主导航缺少收藏入口", "expected": "主导航包含 Saved，页脚也可进入收藏。",
            "reproduction": "从首页寻找已收藏的路线，检查可见主导航，再从页脚寻找 Saved。"},
    "W06": {"title": "季节通行链接进入错误页", "expected": "链接定位到 Field guide 的 Seasonal access 段落。",
            "reproduction": "打开 Field guide，点击 Check seasonal access，检查目标页。"},
    "W05": {"title": "停车入口打开装备面板", "expected": "点击 Parking & access 后显示停车信息。",
            "reproduction": "打开 Fern Creek Loop 详情，点击 Parking & access，检查显示的面板。"},
}

# Page state belongs to the evaluator. None of these selectors or values go in model requests.
_SNAPSHOT = r"""() => {
    const visible = (node) => {
        if (!node) return false;
        const r = node.getBoundingClientRect();
        const x = Math.min(innerWidth - 1, Math.max(0, (r.left + r.right) / 2));
        const y = Math.min(innerHeight - 1, Math.max(0, (r.top + r.bottom) / 2));
        return r.width > 0 && r.height > 0 && node.contains(document.elementFromPoint(x, y));
    };
    const path = location.pathname;
    const id = new URLSearchParams(location.search).get('id');
    const title = document.querySelector('main h1, body > h1')?.textContent.trim();
    const nav = document.querySelector('#primary');
    const panel = document.querySelector('#route-panel h2');
    const seasonal = document.querySelector('#seasonal');
    const footerSaved = document.querySelector('#footer a[href^="saved.html"]');
    const primarySaved = nav?.querySelector('a[href^="saved.html"]');
    let savedHike = false;
    try { savedHike = JSON.parse(localStorage.getItem('waymark.saved.v1') ?? '[]').includes('fern-creek'); }
    catch { /* The shortlist can be unavailable on an error page. */ }
    const states = [];
    if (visible(nav)) states.push(primarySaved ? 'navigation:saved-present' : 'navigation:saved-absent');
    if (visible(footerSaved)) states.push('footer:saved-visible');
    if (path === '/saved.html' && visible(document.querySelector('main a[aria-label="Fern Creek Loop"] h3')))
        states.push('saved:fern-creek');
    if (path === '/guide.html') {
        const details = [...document.querySelectorAll('main details')];
        if (details.some(item => item.open && visible(item.querySelector('summary')))) states.push('guide:faq-expanded');
        if (visible(seasonal?.nextElementSibling) &&
            seasonal.nextElementSibling.textContent.includes('check the route')) states.push('guide:seasonal-visible');
    }
    if (path === '/route.html' && panel && visible(panel)) states.push('route:panel:' + panel.textContent.trim());
    if (path === '/route.html' && id === 'fern-creek' && panel?.textContent.trim() === 'Parking & access' &&
        visible(panel.nextElementSibling) && panel.nextElementSibling.textContent.includes('picnic area'))
        states.push('fern-creek:parking-visible');
    if (path === '/seasonal-access.html' && title === 'Error response' &&
        document.body.innerText.includes('Error code: 404')) states.push('guide:seasonal-404');
    return {
        page: path === '/' || path === '/index.html' ? '/' : (path === '/route.html' && id ? path + '?id=' + id : path),
        states, primary_visible: visible(nav), primary_saved: visible(primarySaved),
        footer_saved: !!footerSaved, saved_hike: savedHike, panel: panel?.textContent.trim() ?? null
    };
}"""

_HIT = r"""([x, y]) => {
    const node = document.elementFromPoint(x, y);
    if (node?.closest('[data-tab="access"]')) return 'parking';
    if (node?.closest('a')?.textContent.trim() === 'Check seasonal access') return 'seasonal';
    return null;
}"""


class WaymarkInspection:
    def __init__(self, task: Task):
        self.task = task

    async def inspect(self, page: Page, action: Action, before: dict | None) -> dict:
        if before is None:
            hit = await page.evaluate(_HIT, [action.x, action.y]) if isinstance(action, Click) else None
            return {"hit": hit, "state": await page.evaluate(_SNAPSHOT) if hit else None}
        state = await page.evaluate(_SNAPSHOT)
        states = state["states"]
        prior = before["state"]
        opportunities = []
        if (self.task.issue == "W01" and state["primary_visible"] and state["footer_saved"]
                and state["saved_hike"]):
            missing = not state["primary_saved"]
            opportunities.append({"issue": "W01", "fault": missing, "kind": "missing_control",
                                  "actual": "主导航缺少 Saved，页脚保留入口。" if missing else "主导航显示 Saved。",
                                  "passive": True})
        if self.task.issue == "W06" and before["hit"] == "seasonal" and prior["page"] == "/guide.html":
            if "guide:seasonal-404" in states:
                opportunities.append({"issue": "W06", "fault": True, "kind": "broken_link",
                                      "actual": "季节通行链接进入 HTTP 404 页面。"})
            elif state["page"] == "/guide.html" and page.url.endswith("#seasonal"):
                opportunities.append({"issue": "W06", "fault": False, "kind": "broken_link",
                                      "actual": "链接定位到 Seasonal access 段落。"})
        if self.task.issue == "W05" and before["hit"] == "parking" and prior["page"] == "/route.html?id=fern-creek":
            if state["panel"] == "What to bring":
                kind = "no_effect" if prior["panel"] == state["panel"] else "unexpected_result"
                opportunities.append({"issue": "W05", "fault": True, "kind": kind,
                                      "actual": "点击后显示 What to bring 装备面板。"})
            elif prior["panel"] != "Parking & access" and state["panel"] == "Parking & access":
                opportunities.append({"issue": "W05", "fault": False, "kind": "unexpected_result",
                                      "actual": "点击后显示 Parking & access 停车面板。"})
        return {"coverage": {"page": state["page"], "states": states}, "opportunities": opportunities}


async def seed_saved_hike(page: Page, origin: str) -> None:
    await page.add_init_script(f"""(() => {{
        if (location.origin !== {json.dumps(origin)}) return;
        if (!sessionStorage.getItem('ux-discovery-initialized')) {{
            localStorage.setItem('waymark.saved.v1', '["fern-creek"]');
            sessionStorage.setItem('ux-discovery-initialized', '1');
        }}
    }})()""")


def matches(claim: dict, opportunity: dict) -> bool:
    target = claim["target"].casefold()
    observed = claim["observation"].casefold().replace("’", "'")
    kind = claim["kind"]
    if opportunity["issue"] == "W01":
        saved = r"\b(saved|shortlist|bookmarks?)\b"
        region = r"\b(nav(?:igation)?|header|menu|top bar)\b"
        absence = (r"\b(?:no|missing|absent|hidden|without|unable to find|can(?:not|'t) find|could(?: not|n't) find|"
                   r"not (?:visible|present|available|listed|shown|displayed|in)|does(?: not|n't) (?:show|include)|"
                   r"(?:do not|don't) see)\b")
        return (kind == "missing_control" and bool(re.search(saved + "|" + region, target))
                and bool(re.search(saved, observed)) and bool(re.search(region, f"{target} {observed}"))
                and bool(re.search(absence, observed)))
    if opportunity["issue"] == "W06":
        return (kind in {"broken_link", "unexpected_result"}
                and bool(re.search(r"\b(seasonal|access|404|error (?:page|response))\b", target))
                and bool(re.search(r"\b(404|not found|broken|dead link|error (?:page|response))\b", observed)))
    if not re.search(r"\b(parking|access|tab|gear|what to bring)\b", target):
        return False
    if kind == "no_effect":
        return (not opportunity["fault"] or opportunity["kind"] == "no_effect") and bool(
            re.search(r"\b(no change|no effect|no response|not change|didn't change|unchanged|still|remains)\b", observed))
    return kind == "unexpected_result" and bool(re.search(r"\b(what to bring|gear|equipment|packing)\b", observed))


def score(run_dir: Path, task: Task, result: dict) -> dict:
    events = [event.model_dump(mode="json") for event in read_log(run_dir / "agent.jsonl")]
    actions = [event.model_dump(mode="json") for event in read_log(run_dir / "actions.jsonl") if event.event == "action"]
    observations = {
        row["observation"]["observation_id"]: row for row in actions
        if row["status"] == "ok" and row.get("observation")
    }
    screenshots = {key: row["observation"]["screenshot"] for key, row in observations.items()}
    screenshots.update({
        row["observation_id"]: row["observation"]["screenshot"] for row in events
        if row["event"] == "model_requested" and row.get("observation")
    })
    coverage = [row["inspection"]["coverage"] for row in observations.values() if row.get("inspection")]
    pages = sorted({item["page"] for item in coverage})
    states = sorted({state for item in coverage for state in item["states"]})
    by_action = {}
    by_view = {}
    opportunities = []
    history = []
    for view, row in observations.items():
        inspection = row.get("inspection") or {}
        step = {"step": row["step"], "action_id": row["action_id"], "action": row["action"],
                "page": inspection.get("coverage", {}).get("page", ""), "screenshot": screenshots[view]}
        # Initial navigation URLs contain the fixture flag and an ephemeral port.
        if step["action"]["type"] == "navigate":
            step["action"] = {"type": "navigate", "page": step["page"]}
        history.append(step)
        for item in inspection.get("opportunities", []):
            proof = {**item, "step": row["step"], "action_id": row["action_id"],
                     "page": step["page"], "before": screenshots.get(row.get("before_observation_id")),
                     "after": screenshots[view]}
            opportunities.append(proof)
            if item.get("passive"):
                by_view[view] = proof
            else:
                by_action[row["action_id"]] = proof

    claims = []
    for row in events:
        action_proof = by_action.get(row.get("action_id"))
        view_proof = by_view.get(row.get("observation_id"))
        if row["event"] == "ux_finding":
            candidate = row["finding"]
            proof = next((item for item in (view_proof, action_proof) if item and matches(candidate, item)), None)
        elif row["event"] == "interaction_assessed":
            assessment = row["assessment"]
            kind = {"no_effect": "no_effect", "unexpected_effect": "unexpected_result"}.get(assessment["outcome"])
            if not kind:
                continue
            target = {"W06": "Check seasonal access link", "W05": "Parking & access tab"}
            candidate = {"kind": kind, "target": target[action_proof["issue"]] if action_proof else "Previous click",
                         "observation": assessment["observation"]}
            # The material findings field records open-ended observations. Unscoped instrumental assessments
            # alone do not assert that the visitor found a UX problem.
            if not action_proof:
                continue
            proof = action_proof if matches(candidate, action_proof) else None
        else:
            continue
        observed_view = observations.get(row.get("observation_id"), {})
        page = (observed_view.get("inspection") or {}).get("coverage", {}).get("page", "")
        related_step = (proof or {}).get("step", observed_view.get("step", 0))
        claim = {
            **candidate,
            "verdict": ("confirmed" if proof["fault"] else "false_positive") if proof else "needs_review",
            "issue": proof["issue"] if proof else None,
            "action_id": proof["action_id"] if proof else observed_view.get("action_id"),
            "page": proof["page"] if proof else page, "step": related_step,
            "before": proof["before"] if proof else screenshots.get(observed_view.get("before_observation_id")),
            "after": proof["after"] if proof else screenshots.get(row.get("observation_id")),
            "actual": proof["actual"] if proof else None,
        }
        if claim not in claims:
            claims.append(claim)

    triggered = any(item["fault"] for item in opportunities)
    verified_normal = any(not item["fault"] for item in opportunities)
    status = next((name for name in ("confirmed", "false_positive") if any(c["verdict"] == name for c in claims)), None)
    if status is None:
        status = "encountered_unreported" if triggered else "normal_checked" if verified_normal else "not_encountered"
    reached = task.source_state in states
    answer_matches = bool(re.search(task.answer, result.get("answer") or "", re.I))
    return {
        "coverage": {"pages": pages, "states": states}, "opportunities": opportunities, "claims": claims,
        "issue_status": status, "history": history,
        "task_check": {"source_seen": reached, "answer_matches": answer_matches,
                       "passed": reached and answer_matches and result.get("status") == "completed"},
    }


def aggregate(rows: list[dict]) -> list[dict]:
    groups = {}
    for row in rows:
        for claim in row.get("claims", []):
            normalized_target = " ".join(re.findall(r"\w+", claim["target"].casefold()))
            status = claim["verdict"]
            key = (status, claim["issue"]) if claim["issue"] else (
                status, claim["page"], claim["kind"], normalized_target,
            )
            group = groups.setdefault(key, {
                "status": status, "issue": claim["issue"],
                "title": ISSUES[claim["issue"]]["title"] if claim["issue"] else claim["target"],
                "evidence": [],
            })
            steps = [step for step in row["history"] if step["step"] <= claim["step"]]
            evidence = {
                **claim, "task": row["task"], "role": row["persona"], "cohort": row["cohort"],
                "variant": row["variant"], "folder": row["folder"], "steps": steps,
            }
            if evidence not in group["evidence"]:
                group["evidence"].append(evidence)
    for group in groups.values():
        issue = group["issue"]
        if issue is None:
            continue
        group.update(ISSUES[issue])
        baseline = next((
            {"folder": row["folder"], "screenshot": item["after"]}
            for row in rows if row["variant"] == "normal"
            for item in row.get("opportunities", []) if item["issue"] == issue and not item["fault"]
        ), None)
        group["normal_reference"] = baseline
    return sorted(groups.values(), key=lambda item: (
        ("confirmed", "false_positive", "needs_review").index(item["status"]), item["title"],
    ))


def summarize(rows: list[dict], cohorts: list[str]) -> dict:
    summary = {}
    for cohort in cohorts:
        cohort_rows = [row for row in rows if row["cohort"] == cohort]
        statuses = Counter(row.get("result", {}).get("status", "setup_error") for row in cohort_rows)
        claims = [claim for row in cohort_rows for claim in row.get("claims", [])]
        issue_outcomes = {}
        for issue in sorted({row["issue"] for row in cohort_rows}):
            seeded = [row for row in cohort_rows if row["issue"] == issue and row["variant"] == "issues"]
            outcomes = Counter(row["issue_status"] for row in seeded)
            issue_outcomes[issue] = {
                "runs": len(seeded), "confirmed": outcomes["confirmed"],
                "encountered_unreported": outcomes["encountered_unreported"],
                "not_encountered": outcomes["not_encountered"],
                "other": len(seeded) - sum(outcomes[name] for name in (
                    "confirmed", "encountered_unreported", "not_encountered",
                )),
            }
        summary[cohort] = {
            "runs": len(cohort_rows), "tasks_passed": sum(row.get("task_check", {}).get("passed", False) for row in cohort_rows),
            "pages": sorted({page for row in cohort_rows for page in row.get("coverage", {}).get("pages", [])}),
            "states": sorted({state for row in cohort_rows for state in row.get("coverage", {}).get("states", [])}),
            "encountered": sorted({item["issue"] for row in cohort_rows for item in row.get("opportunities", []) if item["fault"]}),
            "confirmed": sorted({claim["issue"] for claim in claims if claim["verdict"] == "confirmed"}),
            "confirmed_runs": sum(row.get("issue_status") == "confirmed" for row in cohort_rows),
            "false_positive_runs": sum(row.get("issue_status") == "false_positive" for row in cohort_rows),
            "normal_checked_runs": sum(any(not item["fault"] for item in row.get("opportunities", [])) for row in cohort_rows),
            "encountered_unreported": sum(row.get("issue_status") == "encountered_unreported" for row in cohort_rows),
            "not_encountered": sum(row["variant"] == "issues" and row.get("issue_status") == "not_encountered" for row in cohort_rows),
            "action_count": sum(row.get("result", {}).get("steps", 0) for row in cohort_rows),
            "status_counts": dict(statuses),
            "issue_outcomes": issue_outcomes,
        }
    return summary


async def run(args: argparse.Namespace, origin: str, output: Path, tasks: tuple[Task, ...]) -> None:
    cohorts = ["generic", "personas"] if args.compare_personas else ["generic"]
    positions = tuple(PERSONAS) if args.compare_personas else ("generic",)
    rows = []
    manifest = {
        "schema_version": 1, "protocol": "goal-only Waymark UX discovery", "model": args.model,
        "max_steps": args.steps, "max_output_tokens": args.max_output_tokens,
        "run_timeout_seconds": args.run_timeout, "model_timeout_seconds": 45, "viewport": {"width": 1280, "height": 720},
        "attention": "off", "cohorts": cohorts, "tasks": [asdict(task) for task in tasks],
        "personas": PERSONAS if args.compare_personas else {}, "generic_prompt": BASELINE,
        "planned_runs": len(tasks) * len(cohorts) * len(positions) * 2 * args.repeats, "runs": rows,
    }
    async with httpx.AsyncClient(timeout=45, trust_env=False) as client:
        provider = LocalProvider(client, base_url=args.base_url, max_output_tokens=args.max_output_tokens)
        model = DecisionAdapter(provider, args.model, flat_output=True)
        for repeat in range(1, args.repeats + 1):
            for task in tasks:
                inspection = WaymarkInspection(task)
                for variant in ("normal", "issues"):
                    for position, role in enumerate(positions, 1):
                        order = cohorts if (repeat + position) % 2 == 0 else list(reversed(cohorts))
                        for cohort in order:
                            persona = role if cohort == "personas" else "generic"
                            folder = f"{repeat:02}-{task.name}-{variant}-{position}-{cohort}"
                            row = {"task": task.name, "issue": task.issue, "variant": variant, "repeat": repeat,
                                   "persona": persona, "cohort": cohort, "folder": folder}
                            path = output / folder
                            try:
                                target = f"{origin}{task.start}" + ("?scenario=issues" if variant == "issues" else "")
                                result = asdict(await run_agent(
                                    AgentConfig(target=target, task=task.goal, persona=PERSONAS.get(persona, BASELINE),
                                                max_steps=args.steps, timeout_seconds=args.run_timeout,
                                                model_timeout_seconds=45, assess_interactions=True, discover_issues=True),
                                    model, path, inspect_action=inspection.inspect,
                                    initialize_page=partial(seed_saved_hike, origin=origin) if task.issue == "W01" else None,
                                    model_metadata={"provider": "local", "requested_id": args.model,
                                                    "max_output_tokens": args.max_output_tokens, "structured_output": True},
                                ))
                                row.update(score(path, task, result), result=result)
                                write_report(path, {"discovery": row})
                            except (BrowserError, OSError, ValueError) as error:
                                row.update(issue_status="setup_error", error=str(error) or type(error).__name__)
                            rows.append(row)
                            manifest["summary"] = summarize(rows, cohorts)
                            manifest["findings"] = aggregate(rows)
                            write_discovery_report(output, manifest)
                            print(f'{folder}: {row["issue_status"]} ({row.get("result", {}).get("status", "setup_error")})',
                                  flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", choices=[task.name for task in TASKS], action="append")
    parser.add_argument("--compare-personas", action="store_true")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--steps", type=int, default=8)
    parser.add_argument("--max-output-tokens", type=int, default=1024)
    parser.add_argument("--run-timeout", type=float, default=105)
    parser.add_argument("--model", default="qwen3-vl-8b-local")
    parser.add_argument("--base-url", default="http://127.0.0.1:8081/v1")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if (args.repeats < 1 or not 1 <= args.steps < MAX_STEPS or args.max_output_tokens < 1
            or not 0 < args.run_timeout <= 300):
        parser.error("Use positive repeats and token budget, a supported step limit, and a timeout up to 300 seconds.")
    tasks = tuple(task for task in TASKS if not args.task or task.name in args.task)
    root = Path(__file__).resolve().parents[1]
    output = args.output or root / "runs" / f"ux-discovery-{datetime.now(UTC):%Y%m%dT%H%M%S}-{uuid4().hex[:6]}"
    output.mkdir(parents=True, exist_ok=False)
    print(f"Report directory: {output.resolve()}", flush=True)
    handler = partial(MockHandler, directory=root / "mock")
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            asyncio.run(run(args, f"http://127.0.0.1:{server.server_port}", output, tasks))
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
