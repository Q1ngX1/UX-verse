"""Run bounded, repeatable UX investigations in isolated browser sessions."""

import argparse
import asyncio
import json
from html import escape
from pathlib import Path
from typing import Annotated
from urllib.parse import parse_qs, quote, urlsplit

from playwright.async_api import Error as BrowserError
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from browser.actions import MAX_STEPS, CenterReading, Click, Hover, HoverPath, KeyText, Navigate, PointerAction, PressKey, Scroll, Wait
from browser.viewport import Viewport
from browser.worker import browser_worker, origin

ReplayAction = Annotated[
    Click | Hover | HoverPath | Scroll | CenterReading | KeyText | PressKey | Wait,
    Field(discriminator="type"),
]


class Investigation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    question: Annotated[str, Field(min_length=1, max_length=500)]
    target: HttpUrl
    setup: tuple[ReplayAction, ...] = Field(max_length=MAX_STEPS - 4)
    movement: HoverPath
    finish: Click
    expected_destination: str
    comparison_target: HttpUrl | None = None
    comparison_waypoint: PointerAction | None = None
    resume_with_workaround: bool = False
    repeats: int = Field(default=3, ge=2, le=5)
    timeout_seconds: float = Field(default=45, gt=0, le=120)

    @model_validator(mode="after")
    def validate_experiment(self) -> "Investigation":
        if (self.comparison_target is None) == (self.comparison_waypoint is None):
            raise ValueError("Specify exactly one comparison: a page variant or a pointer waypoint.")
        if self.target.username is not None:
            raise ValueError("The target must not contain credentials.")
        if self.comparison_target is not None:
            before, after = urlsplit(str(self.target)), urlsplit(str(self.comparison_target))
            first, second = parse_qs(before.query, keep_blank_values=True), parse_qs(after.query, keep_blank_values=True)
            changed = {key for key in first.keys() | second.keys() if first.get(key) != second.get(key)}
            if (origin(str(self.target)) != origin(str(self.comparison_target))
                    or self.comparison_target.username is not None
                    or (before.path, before.fragment) != (after.path, after.fragment)
                    or len(changed) != 1):
                raise ValueError("The comparison page must change exactly one query parameter on the same URL.")
        elif self.movement.via == self.comparison_waypoint:
            raise ValueError("The comparison waypoint must differ from the baseline.")
        if not self.expected_destination.startswith("/") or self.expected_destination.startswith("//"):
            raise ValueError("The expected destination must be a path on the target origin.")
        if (self.finish.x, self.finish.y) != (self.movement.x, self.movement.y):
            raise ValueError("The last click must be at the shared movement endpoint.")
        if self.resume_with_workaround and (
            self.comparison_waypoint is None or any(not isinstance(action, (Hover, Wait)) for action in self.setup)
        ):
            raise ValueError("Resuming with a workaround requires a waypoint and a hover/wait-only setup.")
        return self


async def _trial(
    plan: Investigation, output: Path, viewport: Viewport, *, comparison: bool, record_input: bool,
) -> dict:
    target = plan.comparison_target if comparison and plan.comparison_target else plan.target
    movement = plan.movement
    if comparison and plan.comparison_waypoint is not None:
        movement = movement.model_copy(update={"via": plan.comparison_waypoint})
    result: dict = {"target": str(target), "movement": movement.model_dump(mode="json")}

    async with browser_worker(
        target, output, viewport=viewport, record_input=record_input,
        timeout_seconds=plan.timeout_seconds,
    ) as worker:
        await worker.execute(Navigate(url=target))
        for action in plan.setup:
            await worker.execute(action)
        before = await worker.execute(movement)
        result.update(before_click=before["screenshot"], before_click_url=before["url"])
        final = await worker.execute(plan.finish)
        result.update(final_screenshot=final["screenshot"], click_changed_url=before["url"] != final["url"])
        url = urlsplit(final["url"])
        destination = url.path + (f"?{url.query}" if url.query else "") + (f"#{url.fragment}" if url.fragment else "")
        result.update(url=final["url"], reached=destination == plan.expected_destination and result["click_changed_url"])
    return result


def _write_report(output: Path, report: dict) -> None:
    (output / "evaluation.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    rows = []
    for trial in report["trials"]:
        folder = trial["folder"]
        outcome = trial.get("error") or ("Reached destination" if trial["reached"] else "Destination not reached")
        links = [
            f'<a href="{folder}/{escape(trial[key], quote=True)}">{label}</a>'
            for key, label in (("before_click", "Before click"), ("final_screenshot", "Final screenshot"))
            if key in trial
        ]
        if (output / folder / "recording.json").exists():
            links.append(f'<a href="{folder}/recording.json">Recording index</a>')
        for video in sorted((output / folder / "videos").glob("*.webm")):
            href = quote(video.relative_to(output).as_posix())
            links.append(f'<a href="{href}">Video</a>')
        if (output / folder / "actions.jsonl").exists():
            links.append(f'<a href="{folder}/actions.jsonl">Action log</a>')
        rows.append(f'<tr><td>{folder}</td><td>{escape(outcome)}</td><td>{" · ".join(links)}</td></tr>')
    previews = []
    for group, heading in (("baseline", "Baseline"), ("comparison", "Comparison")):
        valid = next((trial for trial in report["trials"] if trial["group"] == group and "before_click" in trial), None)
        preview = "<p>No screenshot captured.</p>"
        if valid:
            href = quote(f'{valid["folder"]}/{valid["before_click"]}')
            preview = f'<a href="{href}"><img src="{href}" alt="{heading} immediately before the click"></a>'
        previews.append(f'<div><h2>{heading}</h2>{preview}</div>')
    factor = "Page query parameter" if report["plan"]["comparison_target"] else "Pointer waypoint"
    (output / "index.html").write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>UX investigation</title>'
        '<style>body{font:16px system-ui;max-width:1060px;margin:48px auto;padding:0 20px}'
        '.comparison{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr));gap:16px}'
        '.comparison img{display:block;width:100%;border:1px solid #ccc}table{width:100%;margin-top:24px}'
        'td,th{padding:10px;text-align:left;border-bottom:1px solid #ccc}</style>'
        f'<h1>{escape(report["question"])}</h1><p>{escape(report["summary"])}</p>'
        f'<p>Changed condition: {factor}</p><div class="comparison">{"".join(previews)}</div>'
        '<p><a href="evaluation.json">Experiment configuration and results</a></p>'
        '<table><thead><tr><th>Trial</th><th>Outcome</th><th>Evidence</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></html>', encoding="utf-8",
    )


async def evaluate(
    plan: Investigation, output: Path, *, viewport: Viewport = Viewport(), record_input: bool = False,
) -> dict:
    """Alternate baseline and comparison in fresh sessions and retain failed trials."""
    output.mkdir(parents=True, exist_ok=False)
    trials = []
    timed_out = False
    deadline = asyncio.get_running_loop().time() + plan.timeout_seconds
    for repeat in range(1, plan.repeats + 1):
        for comparison in (False, True):
            group = "comparison" if comparison else "baseline"
            folder = f"{group}-{repeat}"
            try:
                async with asyncio.timeout_at(deadline):
                    trial = await _trial(plan, output / folder, viewport, comparison=comparison,
                                         record_input=record_input)
            except TimeoutError:
                trial = {"error": "Investigation time budget exhausted."}
                timed_out = True
            except (BrowserError, OSError, ValueError) as error:
                trial = {"error": str(error) or type(error).__name__}
            trials.append({"group": group, "folder": folder, **trial})
            if timed_out:
                break
        if timed_out:
            break

    baseline = sum(trial.get("reached", False) for trial in trials if trial["group"] == "baseline")
    comparison = sum(trial.get("reached", False) for trial in trials if trial["group"] == "comparison")
    complete = len(trials) == plan.repeats * 2 and all("reached" in trial for trial in trials)
    consistent_difference = complete and {baseline, comparison} == {0, plan.repeats}
    status = "verified" if consistent_difference else "inconclusive" if complete else "incomplete"
    summary = (
        f"{status.capitalize()}. Destination reached in {baseline}/{plan.repeats} planned baseline "
        f"trials and {comparison}/{plan.repeats} planned comparison trials."
    )
    report = {
        "question": plan.question, "status": status, "summary": summary,
        "baseline_successes": baseline, "comparison_successes": comparison,
        "schema_version": 1, "plan": plan.model_dump(mode="json"),
        "viewport": viewport.model_dump(mode="json"), "trials": trials,
    }
    _write_report(output, report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--record-input", action="store_true")
    args = parser.parse_args()
    plan = Investigation.model_validate_json(args.plan.read_text(encoding="utf-8"))
    report = asyncio.run(evaluate(plan, args.output, record_input=args.record_input))
    print(report["summary"])


if __name__ == "__main__":
    main()
