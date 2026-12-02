"""Read the evidence needed to score a completed UX run offline."""

from dataclasses import dataclass
from pathlib import Path

from logs import read_log


@dataclass
class RunEvidence:
    agent_events: list[dict]
    actions: list[dict]
    observations: dict[str, dict]
    screenshots: dict[str, str]
    requested_views: set[str]

    @classmethod
    def read(cls, run_dir: Path) -> "RunEvidence":
        agent = [event.model_dump(mode="json") for event in read_log(run_dir / "agent.jsonl")]
        browser = [event.model_dump(mode="json") for event in read_log(run_dir / "actions.jsonl")]
        actions = [row for row in browser if row["event"] == "action" and row["status"] == "ok"]
        observations = {}
        screenshots = {}
        for row in browser:
            observation = row.get("observation")
            if observation and row["event"] in {"action", "idle_observed"}:
                view = observation["observation_id"]
                observations[view] = row
                screenshots[view] = observation["screenshot"]
        requested_views = set()
        for row in agent:
            if row["event"] == "model_requested" and row.get("observation"):
                observation = row["observation"]
                view = observation["observation_id"]
                requested_views.add(view)
                screenshots.setdefault(view, observation["screenshot"])
        return cls(agent, actions, observations, screenshots, requested_views)

    def event(self, name: str) -> dict:
        for row in self.agent_events:
            if row["event"] == name:
                return row
        raise ValueError(f"The Agent log does not contain a {name} event.")


def normalized(text: str) -> str:
    return " ".join(text.casefold().replace("’", "'").replace("＆", "&").split())
