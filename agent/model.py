from dataclasses import dataclass
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from browser.actions import CenterReading, Click, Hover, HoverPath, KeyText, PointerAction, PressKey, Scroll, Swipe, Tap, Wait
from browser.input_devices import Device
from models.contracts import ModelError as ModelError, ModelUsage as ModelUsage, RetryableModelError as RetryableModelError

Mode = Literal["task", "explore"]
DesktopAction = Annotated[Click | Hover | Scroll | CenterReading | KeyText | PressKey | Wait, Field(discriminator="type")]
MobileAction = Annotated[Tap | Swipe | CenterReading | KeyText | Wait, Field(discriminator="type")]
ExplorerAction = DesktopAction | MobileAction


class InteractionAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, str_strip_whitespace=True)

    outcome: Literal["as_expected", "no_effect", "unexpected_effect", "uncertain"]
    observation: Annotated[str, Field(min_length=1, max_length=500)]


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, str_strip_whitespace=True)

    kind: Literal["missing_control", "broken_link", "unexpected_result", "no_effect", "other"]
    target: Annotated[str, Field(min_length=1, max_length=120)]
    observation: Annotated[str, Field(min_length=1, max_length=400)]


class DecisionBase(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, str_strip_whitespace=True)

    reason: Annotated[str, Field(min_length=1, max_length=500)]
    assessment: InteractionAssessment | None = None
    finding: Finding | None = None


class Act(DecisionBase):
    type: Literal["act"]
    action: ExplorerAction
    expected_effect: Annotated[str, Field(min_length=1, max_length=500)] | None = None


class Stop(DecisionBase):
    type: Literal["stop"]
    outcome: Literal["completed", "gave_up"]
    answer: Annotated[str, Field(min_length=1, max_length=1000)] | None = None
    reading_point: PointerAction | None = None


class Investigate(DecisionBase):
    type: Literal["investigate"]


class Look(DecisionBase):
    type: Literal["look"]
    point: PointerAction


class DesktopAct(Act):
    action: DesktopAction


class MobileAct(Act):
    action: MobileAction


Decision = Annotated[Act | Stop | Investigate | Look, Field(discriminator="type")]
DECISION = TypeAdapter(Decision)
DEVICE_DECISIONS = {
    "desktop": TypeAdapter(Annotated[DesktopAct | Stop | Investigate | Look, Field(discriminator="type")]),
    "mobile": TypeAdapter(Annotated[MobileAct | Stop | Look, Field(discriminator="type")]),
}


@dataclass(frozen=True)
class Observation:
    screenshot_png: bytes
    width: int
    height: int


@dataclass(frozen=True)
class HistoryEntry:
    action: ExplorerAction | HoverPath
    visual_change: bool
    visual_cycle: bool = False
    expected_effect: str | None = None


@dataclass(frozen=True)
class DecisionRequest:
    task: str
    persona: str | None
    observation: Observation
    history: tuple[HistoryEntry, ...]
    steps_remaining: int
    retry_feedback: str | None = None
    mode: Mode = "task"
    device: Device = "desktop"
    investigation_question: str | None = None
    investigation_result: str | None = None
    attention_looks: int | None = None
    assess_interactions: bool = False
    previous_click_screenshot: bytes | None = None
    discover_issues: bool = False


@dataclass(frozen=True)
class ModelReply:
    decision_json: str
    usage: ModelUsage | None = None
    model_id: str | None = None


class ExplorerModel(Protocol):
    async def decide(self, request: DecisionRequest) -> ModelReply:
        """Use the screenshot and task to return a decision matching DECISION.json_schema()."""
        ...
