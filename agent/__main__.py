import argparse
import asyncio
import json
import os
from contextlib import nullcontext
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import get_args
from uuid import uuid4

import httpx
from playwright.async_api import Error as BrowserError

from browser.input_devices import ContinuousPointerMode
from browser.touch_motion import add_touch_motion_arguments
from browser.viewport import add_viewport_argument
from browser.worker import RUN_TIMEOUT
from models.decision import FLAT_DECISIONS, DecisionAdapter
from models.local import LocalProvider
from models.local_runtime import local_endpoint
from models.responses import ResponsesProvider

from .attention import ATTENTION_MODES
from .engine import AgentConfig, AgentResult, run_agent


async def _run(args: argparse.Namespace, config: AgentConfig, output: Path, api_key: str | None) -> AgentResult:
    async with httpx.AsyncClient(timeout=config.model_timeout_seconds, trust_env=args.provider != "local") as client:
        schema = FLAT_DECISIONS[config.device].model_json_schema() if args.structured_output else None
        if args.provider == "local":
            provider = LocalProvider(
                client, base_url=args.base_url, max_output_tokens=args.max_output_tokens, response_schema=schema,
            )
        else:
            provider = ResponsesProvider(
                args.provider, client, api_key=api_key, max_output_tokens=args.max_output_tokens, response_schema=schema,
            )
        model = DecisionAdapter(provider, args.model, flat_output=args.structured_output)
        return await run_agent(config, model, output, headed=args.headed, model_metadata={
            "provider": args.provider, "requested_id": args.model, "max_output_tokens": args.max_output_tokens,
            "structured_output": args.structured_output,
        })


def main(argv: list[str] | None = None, *, api_key: str | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a vision-based UX-verse Explorer.")
    parser.add_argument("url", help="Start page on the target origin")
    parser.add_argument("--task", help="Required task in task mode, optional brief in explore mode")
    parser.add_argument("--mode", choices=("task", "explore"), default="task")
    parser.add_argument("--device", choices=("desktop", "mobile"), default="desktop")
    parser.add_argument("--provider", choices=("openrouter", "openai", "local"), default="openrouter")
    parser.add_argument("--base-url", help="Use an existing local /v1 endpoint instead of launching the bundled model")
    parser.add_argument("--model", default=os.getenv("UX_VERSE_DECISION_MODEL"), help="Vision model ID")
    parser.add_argument("--persona", help="Visitor profile or behavioral context")
    parser.add_argument("--max-steps", type=int, default=6, help="Maximum actions after initial navigation")
    parser.add_argument("--max-output-tokens", type=int, default=256, help="Output tokens per model call")
    parser.add_argument("--structured-output", action="store_true", help="Require a model that supports JSON Schema")
    parser.add_argument("--model-timeout", type=float, default=20, help="Seconds per model call")
    parser.add_argument("--run-timeout", type=float, default=RUN_TIMEOUT, help="Seconds for an entire Explorer run")
    parser.add_argument("--output", type=Path, help="New directory for session evidence")
    parser.add_argument("--headed", action="store_true", help="Show the Chromium window")
    parser.add_argument("--record-input", action="store_true", help="Record live page video, pointer and keyboard input")
    parser.add_argument("--investigation", type=Path, help="Optional JSON plan for a controlled interaction investigation")
    parser.add_argument("--attention", choices=("auto", *ATTENTION_MODES), default="auto",
                        help="Screenshot attention policy (auto: scan for explore, off for task)")
    parser.add_argument("--pointer-mode", choices=get_args(ContinuousPointerMode), default="continuous")
    add_viewport_argument(parser)
    add_touch_motion_arguments(parser)
    args = parser.parse_args(argv)
    if args.mode == "task" and args.task is None:
        parser.error("--task is required in task mode.")
    if not args.model or not args.model.strip():
        parser.error("Provide --model or set UX_VERSE_DECISION_MODEL.")

    run_id = f"{datetime.now(UTC):%Y%m%dT%H%M%S}-{uuid4().hex[:8]}"
    output = args.output or Path("runs", f"agent-{run_id}")
    attention = args.attention
    if attention == "auto":
        attention = "scan" if args.mode == "explore" else "off"
    try:
        from .evaluator import Investigation

        config = AgentConfig(
            target=args.url, task=args.task, persona=args.persona,
            max_steps=args.max_steps, timeout_seconds=args.run_timeout,
            model_timeout_seconds=args.model_timeout,
            record_input=args.record_input,
            pointer_mode=args.pointer_mode,
            viewport=args.viewport,
            mode=args.mode, device=args.device,
            touch_motion=args.touch_motion, touch_seed=args.touch_seed,
            attention=attention,
            investigation=(Investigation.model_validate_json(args.investigation.read_text(encoding="utf-8"))
                           if args.investigation else None),
        )
        endpoint = local_endpoint(args.base_url, args.model) if args.provider == "local" else nullcontext()
        with endpoint as base_url:
            args.base_url = base_url
            result = asyncio.run(_run(args, config, output, api_key))
    except (BrowserError, OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps({"output": str(output.resolve()), **asdict(result)}, ensure_ascii=False))
    return 0 if result.status == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
