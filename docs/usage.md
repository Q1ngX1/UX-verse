# UX-verse 使用指南 / UX-verse Usage Guide

本指南涵盖浏览器与 Agent 的运行参数、模型接口、运行证据与交互实验。初次使用可从[项目 README](../README.md)的 Waymark 示例开始。

This guide covers browser and agent options, model interfaces, run evidence, and interaction experiments. Start with the Waymark example in the [project README](../README.md).

## 项目架构 / Project architecture

实线方框表示已实现的模块和产物，虚线方框表示规划中的模块。箭头表示调用或数据流。

Solid boxes show implemented modules and artifacts. Dashed boxes show planned modules. Arrows show calls or data flow.

```mermaid
flowchart TB
    subgraph Entry["入口与配置 / Entry points and configuration"]
        direction LR
        CLI["命令行入口 / CLI<br/>python -m browser"]
        AgentAPI["单 Agent Python 入口<br/>run_agent"]
        Dashboard["本地控制台<br/>Local dashboard"]
        API["本地 API<br/>Local API"]
        Dashboard --> API
    end

    subgraph Runtime["Agent 运行时 / Agent runtime"]
        direction LR
        Personas["Persona 提示<br/>Persona prompt"]
        Orchestrator["评估编排<br/>Orchestrator"]
        Explorer["自主探索 Agent<br/>Explorer agent"]
        State["运行状态<br/>Run state"]
        Personas --> Explorer
        Orchestrator --> Explorer
        Explorer <--> State
    end

    subgraph Browser["浏览器执行 / Browser execution"]
        direction LR
        Actions["动作协议<br/>Action schema"]
        Worker["BrowserWorker"]
        Policy["执行约束<br/>Execution constraints"]
        Session["独立浏览器会话<br/>BrowserContext"]
        Observation["页面观测<br/>Page observation"]
        Actions --> Worker --> Session --> Observation
        Policy --> Worker
    end

    subgraph Model["模型接口 / Model access"]
        direction LR
        Decision["截图决策<br/>DecisionAdapter"]
        Temporal["多帧与视频分析<br/>TemporalAdapter"]
        Provider["模型提供方接口 / Model provider<br/>OpenAI + OpenRouter Responses"]
        Decision --> Provider
        Temporal --> Provider
    end

    subgraph Evidence["运行证据 / Run evidence"]
        direction LR
        Log["操作与错误日志 / Action log<br/>actions.jsonl"]
        RunReport["单次运行报告 / Single-run report<br/>report.html + run-report.json"]
        AgentLog["Agent 决策日志 / Decision log<br/>agent.jsonl"]
        Screens["截图 / Screenshots<br/>screenshots/"]
        Trace["浏览器轨迹 / Trace<br/>trace.zip"]
    end

    subgraph Analysis["评价与交付 / Evaluation and delivery"]
        direction LR
        Investigation["受控交互调查<br/>Controlled interaction investigation"]
        Evaluator["综合 UX 评价引擎<br/>General UX scoring engine"]
        Aggregate["跨 Persona 汇总<br/>Cross-persona aggregation"]
        Report["跨 Persona 报告<br/>Cross-persona report"]
        Benchmark["Waymark UX 基准与角色对照<br/>Waymark UX benchmark and persona comparison"]
        Evaluator --> Aggregate --> Report
    end

    Entry -->|Agent 运行配置 / Run config| Runtime
    Entry -->|CLI 脚本动作 / Scripted actions| Browser
    Runtime -->|候选动作 / Proposed action| Browser
    Browser -.->|下一轮观测 / Next observation| Runtime
    Browser -->|保存 / Write| Evidence
    Runtime -->|决策与用量 / Decisions and usage| Evidence
    Evidence -->|读取日志与截图 / Read logs and screenshots| Analysis
    Log --> RunReport
    AgentLog --> RunReport
    Screens --> RunReport
    Runtime -->|已配置的对照 / Configured comparison| Investigation
    Investigation -->|试验结果 / Trial results| RunReport
    Evidence -->|点击前后证据 / Before-and-after click evidence| Benchmark
    Runtime -.->|Explorer 模型调用 / Model call| Model
    Evaluator -.->|综合评价模型调用 / General scoring model call| Model

    classDef planned stroke-dasharray: 5 4
    class Dashboard,API,Orchestrator,Evaluator,Aggregate,Report planned
```

浏览器层接收结构化动作，返回页面观测并保存运行证据。单 Agent Explorer 将观测、任务和 Persona 提示交给模型接口，校验下一步动作，再交给浏览器执行。现有 Evaluator 在独立会话中比较指定的交互条件。Waymark 基准在独立会话中比较不同角色的覆盖和问题发现。规划中的通用编排与综合 UX 评价将把这套方法扩展到其他任务和网站。

The browser layer accepts structured actions, returns page observations, and saves run evidence. A single Explorer sends the observation, task, and Persona prompt through the model interface, validates the proposed action, then hands it to the browser. The current Evaluator compares configured interaction conditions in separate sessions. The Waymark benchmark compares coverage and findings across personas in independent sessions. Planned general orchestration and UX evaluation will extend this approach to other tasks and sites.

| 模块 / Module | 职责 / Responsibility |
| --- | --- |
| 动作与执行 / Actions and execution | [`actions.py`](../browser/actions.py) 定义并校验 Pydantic 动作模型。[`worker.py`](../browser/worker.py) 用 Playwright 和 Chromium 执行动作，约束步数、超时与请求，并采集 URL、标题与截图。 `actions.py` defines and validates Pydantic action models. `worker.py` executes them with Playwright and Chromium, applies limits and request filters, and captures URLs, titles, and screenshots. |
| 编排与状态 / Orchestration and state | 单 Agent 引擎跟踪动作历史、预算、重试和模型用量。规划中的编排器按 Persona 分配任务、视口和预算。 The single-agent engine tracks action history, budgets, retries, and model usage. The planned orchestrator assigns tasks, viewports, and budgets by Persona. |
| 模型适配 / Model adapters | `DecisionAdapter` 为 Explorer 提议动作或停止。`TemporalAdapter` 从带时间戳的帧或视频提取页面变化。两者可独立选择模型，并共享 `ModelProvider` 接口。 `DecisionAdapter` proposes actions or stops for the Explorer. `TemporalAdapter` identifies visible changes from timestamped frames or video. Both select their model independently and share the `ModelProvider` interface. |
| 评价与交付 / Evaluation and delivery | 当前支持单次运行报告、独立任务验收、受控交互调查和 Waymark 角色对照。规划中的综合评价按量表分析视觉与易用性，跨 Persona 汇总保留路径与分歧。 Current capabilities include single-run reports, independent task checks, controlled investigations, and persona comparison on Waymark. Planned general evaluation applies visual and usability rubrics, and cross-persona aggregation preserves paths and disagreements. |

更长期的扩展包括接入替代交互执行策略、调整探索预算分配，以及将本地任务迁移到托管的浏览器 Worker。

Longer-term extensions include alternative interaction strategies, adaptive exploration budgets, and moving local jobs to hosted browser workers.

## 运行 / Run

使用 Python 3.12 或更高版本及 `uv`。在仓库根目录安装依赖与 Chromium，然后用目标网址开启一次运行。

Use Python 3.12 or later and `uv`. From the repository root, install the dependencies and Chromium, then start a run with the target URL.

```sh
uv sync --locked
uv run --locked playwright install chromium
uv run --locked python -m browser https://example.com
```

用 `--actions actions.json` 提供初始导航后的动作列表。支持 `navigate`（`url`）、`click` 和 `hover`（`x`、`y`）、`type`（`x`、`y`、`text`）、`scroll`（`dx`、`dy`）、`back` 和 `wait`（`ms`）。`type` 点击指定位置的可编辑输入框，替换内容并触发输入事件，不按回车或提交表单。指针坐标以截图左上角为原点，单位为 CSS 像素。用 `--headed` 可以看到浏览器窗口。

Pass `--actions actions.json` to supply actions after initial navigation. Supported actions are `navigate` (`url`), `click` and `hover` (`x`, `y`), `type` (`x`, `y`, `text`), `scroll` (`dx`, `dy`), `back`, and `wait` (`ms`). `type` clicks an editable field at the supplied coordinates, replaces its contents, and fires input events without pressing Enter or submitting the form. Pointer coordinates use CSS pixels from the top-left corner of the screenshot. Use `--headed` to show the browser window.

```json
[
  {"type": "scroll", "dy": 600},
  {"type": "wait", "ms": 200}
]
```

Worker 面向本地或其他受信且已授权的站点。同源请求过滤和独立浏览器会话用于控制测试范围。运行不受信的站点需要在运行环境中提供独立网络隔离。

Use the worker on local or other trusted, authorized sites. Same-origin request filtering and an independent browser session scope each run. Testing untrusted sites requires separate network isolation in the runtime environment.

### 运行视口 / Run viewport

`python -m browser`、`python -m agent` 和 `python -m tools.explorer_benchmark` 都接受 `--viewport WIDTHxHEIGHT`，单位为 CSS 像素，默认 `1280x720`。Python 调用可在 `AgentConfig` 中设置 `viewport={"width": 1440, "height": 900}`，或向 `browser_worker` 传入 `browser.viewport.Viewport` 实例。运行日志保存初始宽高，每张截图的观测保存对应视口，录制视频使用初始视口作为输出画布。

`python -m browser`, `python -m agent`, and `python -m tools.explorer_benchmark` accept `--viewport WIDTHxHEIGHT` in CSS pixels, defaulting to `1280x720`. Python callers can set `viewport={"width": 1440, "height": 900}` in `AgentConfig` or pass a `browser.viewport.Viewport` instance to `browser_worker`. Run logs record the initial dimensions, each screenshot observation records its viewport, and video recording uses the initial viewport as its output canvas.

```sh
uv run --locked python -m tools.explorer_benchmark --group external --case iana-reserved --repeats 1 --record-input --viewport 390x844
```

窄视口可测试响应式排版。完整手机设备模拟还需要配置触控、移动设备模式和像素倍率；一次运行使用一个初始尺寸。

A narrow viewport can test responsive layout. Full phone emulation also requires touch, mobile mode, and device pixel ratio settings. Each run uses one initial size.

如果视口宽或高为奇数，对应的视频画布边长向上取整到偶数，网页和截图仍使用原始视口尺寸。

Odd viewport dimensions round up to the next even pixel for the video canvas. The page and screenshots retain the original viewport dimensions.

### 探索模式和设备 / Exploration mode and device

Agent 默认使用 `--mode task --device desktop`。任务模式要求 `--task` 提供明确目标。自由探索使用 `--mode explore`，此时 `--task` 可用于限定探索范围，完成时返回观察摘要。Python 调用可设置 `AgentConfig` 的 `mode` 和 `device` 字段。

The Agent defaults to `--mode task --device desktop`. Task mode requires a specific goal in `--task`. For open exploration, use `--mode explore`; an optional `--task` provides an exploration brief, and completion returns a summary of observations. Python callers can set the `mode` and `device` fields of `AgentConfig`.

`--device mobile` 启用 Chromium 移动布局和触控。Agent 可用轻点、滑动、在轻点聚焦后输入文字以及等待。输入文字使用浏览器键盘事件，原生手机软键盘和具体机型由独立的设备验证覆盖。视口仍可独立指定，例如 `--device mobile --viewport 390x844`。脚本浏览器和基准测试入口也接受 `--device`，基准测试按预设任务的验收条件检查结果。

`--device mobile` enables Chromium's mobile layout and touch input. The Agent can tap, swipe, enter text after tapping to focus, and wait. Text is entered through browser keyboard events. Native phone keyboards and specific handset behavior require separate device verification. The viewport remains independently configurable, for example `--device mobile --viewport 390x844`. The scripted browser and benchmark entry points also accept `--device`; benchmarks verify their predefined task criteria.

### 触控轨迹 / Touch trajectories

移动运行支持 `--touch-motion linear`（默认）、`phoneos-flick`（加速后抬指）和 `phoneos-drag`（加速后减速）。后两项将 phoneos 滑动算法移植到 Python，以固定的起终点生成带时间的曲线采样点，再交给 Chromium 触控输入。使用 `--touch-seed` 可以复现同一配置下的手势序列，基准测试每次重复将种子加一。

Mobile runs support `--touch-motion linear` (default), `phoneos-flick` (accelerate before lifting), and `phoneos-drag` (accelerate and decelerate). The latter two adapt phoneos's swipe algorithm to Python, generating timed curve samples between fixed endpoints and sending them through Chromium touch input. Use `--touch-seed` to reproduce a gesture sequence with the same configuration. The benchmark increments the seed for each repeat.

```sh
uv run --locked python -m tools.explorer_benchmark --group external --case iana-reserved --repeats 1 --device mobile --viewport 390x844 --touch-motion phoneos-flick --touch-seed 7 --record-input
```

移植参考 [phoneos 源码](https://github.com/mbatinefe/phoneos/blob/161910e11976ae88a3e6b000715a1694f3ce9794/src/humanize/humanizer.ts)，随项目附有 [Apache-2.0 许可证](../licenses/phoneos-Apache-2.0.txt)。

The port is based on the [phoneos source](https://github.com/mbatinefe/phoneos/blob/161910e11976ae88a3e6b000715a1694f3ce9794/src/humanize/humanizer.ts) and includes the [Apache-2.0 license](../licenses/phoneos-Apache-2.0.txt).

## 单 Agent 自主探索 / Single-agent exploration

也可以使用本地视觉模型，无需云端 API key。Hugging Face 权重下载、Windows CUDA 启动与 mock 实测复现步骤见 [本地模型说明](local-model.md)。

Local vision models are also supported without a cloud API key. See [Local model setup](local-model.md) for Hugging Face downloads, Windows CUDA startup, and reproducing the mock-site run.

在环境里设置 `OPENAI_API_KEY` 或 `OPENROUTER_API_KEY`，再通过 `UX_VERSE_DECISION_MODEL` 指定支持图片输入和 JSON 输出的模型 ID。把 `DecisionAdapter` 传给 `run_agent` 即可运行。自定义决策适配器也可以实现 [`ExplorerModel`](../agent/model.py) 协议。`AgentConfig.model_timeout_seconds` 控制单次模型调用时限。

Set `OPENAI_API_KEY` or `OPENROUTER_API_KEY` in the environment. Set `UX_VERSE_DECISION_MODEL` to a model ID with image input and JSON output. Pass `DecisionAdapter` to `run_agent`. Custom decision adapters can implement the `ExplorerModel` protocol. `AgentConfig.model_timeout_seconds` controls the per-call model timeout.

打开 Waymark 测试站后，可以用命令行启动一轮 OpenRouter 决策测试。`--max-steps` 限制浏览器动作，`--max-output-tokens` 限制每次模型调用的输出长度。模型调用可能因临时失败或无效响应而重试。

With Waymark running, use the command line to start an OpenRouter decision test. `--max-steps` caps browser actions and `--max-output-tokens` caps each model response. The engine may retry a transient failure or invalid decision.

`--structured-output` 要求模型支持 JSON Schema。模型返回 0–1000 的指针坐标，适配器将其换算为 Playwright 使用的视口像素。滚动距离以像素表示。

`--structured-output` requires JSON Schema support from the model. The adapter converts pointer coordinates on a 0–1000 scale to Playwright viewport pixels. Scroll deltas use pixels.

```sh
uv run --locked python -m agent http://127.0.0.1:8765/ \
  --provider openrouter --model google/gemini-2.5-flash-lite \
  --task "Starting at Waymark's homepage, use the route directory to find and open the route named exactly Fern Creek Loop. On its detail page, read the first sentence under Parking & access. As soon as that sentence is visible, stop and report where to park in your reason." \
  --persona "First-time visitor checking trailhead parking" \
  --max-steps 8 --max-output-tokens 256 --structured-output
```

```python
import asyncio
import os
from pathlib import Path

import httpx

from agent.engine import AgentConfig, run_agent
from models.decision import DecisionAdapter
from models.responses import ResponsesProvider


async def explore():
    config = AgentConfig(
        target="https://example.com",
        task="Find the link for more information.",
        persona="First-time visitor",
        max_steps=5,
    )
    async with httpx.AsyncClient(timeout=30) as client:
        provider = ResponsesProvider("openai", client)
        model = DecisionAdapter(provider, os.environ["UX_VERSE_DECISION_MODEL"])
        return await run_agent(config, model, Path("runs/explorer-example"))


print(asyncio.run(explore()))
```

### 人类输入与截图观测 / Human input and screenshot observations

引擎打开调用方指定的起始页后，模型只收到页面视口截图、自己执行过的动作、从截图比较得出的变化，以及任务和预算。模型可以点击、悬停、滚动、逐键输入、按 Tab、Shift+Tab、Escape、上下方向键或 Enter，也可以等待、完成或放弃。连续重复且画面无变化的动作会触发一次改选。输出的 `answer` 和停止理由分别记录。

After the engine opens the caller's start page, the model receives only the viewport screenshot, its own actions, changes derived by comparing screenshots, and its task and budget. It can click, hover, scroll, type using key events, press Tab, Shift+Tab, Escape, Up, Down or Enter, wait, complete, or give up. Repeated actions with unchanged screenshots can trigger one retry. The reported `answer` and stopping reason are recorded separately.

Agent 运行入口禁用 DOM 控件和文本提示、自动定位、程序化查找与返回。截图范围是页面视口，浏览器地址栏、原生查找和原生返回尚未接入。文本输入目前支持最多 1000 个可打印 ASCII 字符，由虚拟键盘逐键执行。独立浏览器脚本仍可使用其原有工具。录制、诊断日志和基准验收可保存内部证据，模型决策输入保持截图范围。

The agent entry point disables DOM control and text hints, automatic link location, and programmatic find and back. Capture covers the page viewport. The address bar, native browser find, and native back are outside the current input surface. Text input currently supports up to 1000 printable ASCII characters through virtual key presses. The standalone browser runner retains its scripting tools. Recording, diagnostics, and benchmark verification can retain internal evidence while model input remains scoped to screenshots.

### Explorer 实测基准 / Explorer live benchmark

启动本地视觉模型后，从仓库根目录运行以下命令。工具会启动独立 Waymark 服务，并测试 Waymark、Python 3.12 文档和 IANA 公开页面。每轮交叉检查最终页面、视口中的预期内容和模型回答。运行结果及截图、浏览器日志和 trace 会保存在新建的 `runs/benchmark-*` 目录中。

Start the local vision model and run the following from the repository root. The tool starts an isolated Waymark server and tests Waymark, the Python 3.12 docs, and public IANA pages. Each run checks the final page, the expected content in the viewport, and the model answer. Results, screenshots, browser logs, and traces are saved in a new `runs/benchmark-*` directory.

```sh
uv run --locked python -m tools.explorer_benchmark --repeats 2
```

### 虚拟鼠标与键盘 / Virtual mouse and keyboard

Agent 和浏览器脚本共用虚拟输入设备。桌面模式使用虚拟鼠标和键盘，移动模式使用虚拟触控屏和键盘。鼠标轨迹和滚轮配置适用于桌面模式。

The agent and scripted browser share virtual input devices. Desktop mode uses a virtual mouse and keyboard. Mobile mode uses a virtual touchscreen and keyboard. Mouse trajectory and wheel settings apply to desktop mode.

- 桌面 Agent 在点击、悬停和聚焦输入框前移动到目标。`--pointer-mode continuous`（默认）使用直线缓动。`--pointer-mode cursory` 使用 [Cursory](https://github.com/Vinyzu/cursory) 根据真人记录生成带时间戳的轨迹，由 Playwright 在当前视口内执行。独立桌面浏览器脚本也支持这两种模式，它的默认值是 `--pointer-mode direct`。
- The desktop agent moves to its target before clicking, hovering, or focusing a text field. `--pointer-mode continuous` (default) follows an eased straight line. `--pointer-mode cursory` uses [Cursory](https://github.com/Vinyzu/cursory) to generate a timed path based on recorded human motion, which Playwright executes within the current viewport. The standalone desktop browser runner also supports both modes and defaults to `--pointer-mode direct`.
- 桌面 Agent 在当前指针位置发送先加速、后减速的滚轮事件。每段的速度有小幅变化，长距离滚动会分段并短暂停顿。双轴合成的滚轮输入速度上限是每秒 1,000 CSS 像素，每个轴单次最多请求 2,400 像素。接受的动作仍精确发送请求的总增量。独立桌面浏览器脚本每次发送单次滚轮事件，移动端通过触控滑动滚动。
- The desktop agent sends wheel events at the current pointer position, accelerating and easing to a stop. Speed varies between strokes, and longer scrolls include short pauses between strokes. Combined wheel input across both axes is capped at 1,000 CSS pixels per second, with up to 2,400 pixels per axis in one action. The deltas of an accepted action still sum to the requested distance. Scripted desktop runs send a single wheel event per scroll, and mobile runs use touch swipes.
- 独立浏览器脚本支持 `--text-input insert`（默认）与 `--text-input sequential`。Agent 聚焦输入框后按 450–700 毫秒的反应时间开始键盘操作，然后逐键输入。桌面键间隔为 160–250 毫秒，移动端为 195–275 毫秒，词与词之间会稍作停顿。如果剩余运行时间短于输入计划，Agent 会在输入前记录拒绝。较长输入的单步时限按计划用时延长，仍受 `--run-timeout` 限制。
- The standalone browser runner supports `--text-input insert` (default) and `--text-input sequential`. The agent waits 450–700 milliseconds after focusing a field before using the keyboard, then types one character at a time. Key intervals are 160–250 milliseconds on desktop and 195–275 milliseconds on mobile, with a short extra pause between words. If the plan exceeds the remaining run time, the agent records a rejection before typing. Longer input gets a larger per-action budget based on the plan, subject to `--run-timeout`.

桌面和移动端 Agent 都从新截图可用时开始为下一步计时。每步在 450–700 毫秒之间选一个最短反应时间，模型决策用时计入其中。只有未达到目标时才等待。`agent.jsonl` 的 `reaction_timing` 事件记录目标时长、截图到动作的实际间隔和补足的等待时间。

Desktop and mobile agents time each action from when its screenshot is available. The minimum reaction time is sampled between 450 and 700 milliseconds per action, counting model decision time toward it. The agent waits for any remaining time. The `reaction_timing` event in `agent.jsonl` records the target, elapsed time from observation to action, and added wait.

普通动作另有 750–1,100 毫秒的思考目标。视口中约有 48 个词以上的可见正文时，Agent 会为新内容安排更长的阅读停留，最长 10 秒。模型推理时间计入停留，已读的相同页面区域会复用阅读结果。浏览器只计算渲染后的正文量，模型仍根据截图决策。

Ordinary actions also have a thinking target of 750–1,100 milliseconds. When the viewport contains approximately 48 words of visible prose or more, the agent allows up to 10 seconds to read a new view. Model inference counts toward the dwell, and the agent reuses the dwell for the same visible content. The browser measures rendered text volume while the model still makes decisions from screenshots.

Agent 可从截图选定要读的段落、代码示例或表格。如果可见内容的中点偏离视口中央 30% 的区域，会先尝试一次 `center_reading`。桌面端把指针移到内容处并滚动鼠标滚轮，移动端用手指滑动。随后 Agent 根据新截图阅读，页面边界可能限制移动距离。

The agent can pick the paragraph, code example, or table it wants to read from the screenshot. If the midpoint of the visible content falls outside the middle 30% of the viewport, it can first try `center_reading` once. On desktop it moves the pointer to the content and scrolls the mouse wheel. On mobile it swipes. The agent then reads from the fresh screenshot. Page boundaries can limit the movement.

如果视口底部的点击或轻点改变了当前页面的画面，Agent 在原处再次操作前会先把下方区域移到视口中部。这能让它看清刚展开但被视口裁切的内容。`agent.jsonl` 的 `action_adjusted` 事件记录原动作和实际采用的动作。

If a click or tap near the bottom of the viewport changes the view on the same page, the agent brings the area below it toward the middle before activating the same point again. This can reveal newly expanded content cut off by the viewport. The `action_adjusted` event in `agent.jsonl` records the proposed action and the action used instead.

桌面指针通常停在原位。在较长的阅读停顿或显式等待里，指针偶尔在同一页面元素内随机往返约 6–22 个 CSS 像素。若阅读时的移动改变了画面，Agent 会先获取新截图再决策。`attention_timing` 记录思考或阅读用时，`--record-input` 会把阅读时的指针移动标为 `phase: idle`。移动端的阅读停顿保持静止。

The desktop pointer usually stays put. During longer reading pauses or explicit waits, it occasionally moves about 6–22 CSS pixels within the same page element and returns. If movement during a reading pause changes the view, the agent takes a fresh screenshot before deciding again. `attention_timing` records the thinking or reading dwell, and `--record-input` labels pointer movement during reading as `phase: idle`. Mobile reading pauses stay stationary.

启动本地视觉模型后，可运行以下 Waymark 任务。基准测试独立核对结果，并保存 `inputs.jsonl` 和带指针的视频以便检查轨迹。

With the local vision model running, use the following Waymark task. The benchmark independently checks the result and saves `inputs.jsonl` and a video with the pointer for trajectory inspection.

```sh
uv run --locked python -m tools.explorer_benchmark --group mock --case parking --repeats 1 --pointer-mode cursory --record-input
```

### 实跑视频与输入录制 / Live video and input recording

为 `python -m agent`、`python -m browser` 或 `python -m tools.explorer_benchmark` 加上 `--record-input`，即可在浏览器运行期间同步录制。无头和可见窗口都可以使用。录制依赖 Playwright 的视频组件，缺失时运行 `uv run --locked playwright install ffmpeg`。

Add `--record-input` to `python -m agent`, `python -m browser`, or `python -m tools.explorer_benchmark` to capture the live browser run. The recorder works in both headless and headed Chromium. If Playwright's video runtime is missing, run `uv run --locked playwright install ffmpeg`.

桌面录像显示鼠标箭头，移动录像用圆环标记手指触点，抬指后淡出。

Desktop video shows a mouse arrow. Mobile video shows a ring at the touch contact, which fades after release.

| 文件 / File | 内容 / Contents |
| --- | --- |
| `videos/*.webm` | Playwright 编码的页面视频。指针随浏览器产生的实际指针事件在录制时更新。 Playwright page video. The pointer overlay updates live from browser-generated pointer events. |
| `agent.jsonl`、`actions.jsonl` | 模型选中的决策和浏览器执行结果，包含所选输入文字和虚拟键。 Model decisions and executed actions, including chosen text and virtual keys. |
| `inputs.jsonl` | 下发命令和浏览器收到的指针、点击、滚轮、按键、文字插入及组合输入事件。 Dispatch commands and observed pointer, click, wheel, key, text input, and composition events. |
| `recording.json` | 录制状态、页面 ID 与视频轨道路径。 Recording status, page IDs, and video track paths. |

输入事件携带浏览器事件时间、页面与 frame ID，以及 frame 内 CSS 像素坐标。浏览器提供合并采样时，也会保存这些中间点。命令、浏览器动作和模型决定通过运行 ID、动作 ID 与决策 ID 关联。录制器独立采集 Chromium 实际收到的中间位置。视频按帧采样，验证细节时可查事件日志。模型截图会隐藏录制指针。采集范围是浏览器页面，包含在页面中收到的系统输入。

Input events carry browser event time, page and frame IDs, and frame-local CSS-pixel coordinates. Coalesced samples are preserved when Chromium supplies them. Commands, browser actions, and model decisions are linked by run, action, and decision IDs. The recorder independently captures intermediate positions received by Chromium. The event log preserves detail between video frames. Model screenshots hide the recording pointer. The capture covers browser pages, including native input delivered to them.

桌面指针有实际位置后，在停顿和同一页面窗口内导航时会保留其最后位置，直到收到新的输入或指针离开视口。

Once the recorder has observed a desktop pointer position, it retains that position during pauses and navigation in the same page window until new input arrives or the pointer leaves the viewport.

录制会保存实际输入的键和文字，请仅对可以保留此类输入的会话启用。

Recording stores actual keys and entered text. Enable it for sessions where those inputs can be retained.

### 时序分析与视频 / Temporal and video analysis

使用 [`TemporalAdapter`](../models/temporal.py) 分析已有页面证据。至少两张带递增毫秒时间戳的帧可以走 OpenAI 或 OpenRouter 的图像模型。MP4 或 WebM 片段走 OpenRouter，所选模型及其路由须支持相应的原生视频输入和 JSON 输出。返回结果包含摘要、按时间排序的变化、实际模型 ID 和提供方报告的用量。帧分析的时间戳必须来自输入帧，视频中的时间戳是从片段开头估计的相对时间。

Use `TemporalAdapter` to analyze page evidence you have already captured. Two or more frames with increasing millisecond timestamps can go to an OpenAI or OpenRouter vision model. Use OpenRouter for an MP4 or WebM clip, with a model and route that support the video format and JSON output. Results include a summary, chronological changes, the resolved model ID, and usage reported by the provider. Frame-based results cite supplied timestamps. Video timestamps are estimates relative to the start of the clip.

```python
import os
from pathlib import Path

import httpx

from models.contracts import ImageInput, VideoInput
from models.responses import ResponsesProvider
from models.temporal import TemporalAdapter, TimedFrame


async def analyze_frames(before: Path, after: Path, after_ms: int):
    frames = (
        TimedFrame(0, ImageInput(before.read_bytes())),
        TimedFrame(after_ms, ImageInput(after.read_bytes())),
    )
    async with httpx.AsyncClient(timeout=60) as client:
        provider = ResponsesProvider("openai", client)
        model = TemporalAdapter(provider, os.environ["UX_VERSE_TIMELINE_MODEL"])
        return await model.analyze("Describe the feedback after the click.", frames)


async def analyze_recording(recording: Path):
    video = VideoInput(recording.read_bytes(), "video/webm")
    async with httpx.AsyncClient(timeout=90) as client:
        provider = ResponsesProvider("openrouter", client)
        model = TemporalAdapter(provider, os.environ["UX_VERSE_VIDEO_MODEL"])
        return await model.analyze("Describe the visible page transitions.", video)
```

模型接入层接收调用方提供的媒体。调用上述在线适配器时，截图、帧或视频会随请求发送到选定的模型服务。

The model layer accepts media supplied by the caller. When using the hosted adapters above, requests send screenshots, frames, or video to the selected model service.

## 运行产物 / Run outputs

默认写入 `runs/` 下的新目录。用 `--output` 可指定一个尚不存在的目录。

By default, each run writes to a new directory under `runs/`. Use `--output` to choose a directory that does not exist yet.

| 文件 / File | 内容 / Contents |
| --- | --- |
| `actions.jsonl` | 结构化操作、URL、耗时、结果、截图路径及浏览器错误事件。 Structured actions, URLs, durations, outcomes, screenshot paths, and browser errors. |
| `screenshots/` | 每次成功操作后的视口 PNG，默认 1280 × 720。 A viewport PNG after each successful action, at 1280 × 720 by default. |
| `trace.zip` | 用 Playwright Trace Viewer 查看浏览器轨迹。 Browser trace for the Playwright Trace Viewer. |
| `agent.jsonl` | Agent 运行的决策、模型请求、模型 ID、用量和停止原因，关联观测截图。 Explorer decisions, requests, model IDs, usage, and stop reasons linked to observation screenshots. |

### 关联运行事件 / Correlate run events

Agent 运行结束后会在产物目录生成 `report.html` 和带版本的 `run-report.json`。可直接离线打开 HTML，查看可展开的决策与操作时间线、前后截图和统计。启用 `--record-input` 后，报告包含完整页面录像、输入事件和近似录像跳转。Benchmark 为每轮报告添加检查结果。分享时保留整个产物目录，以使相对路径有效。

Each finished Agent run writes `report.html` and a versioned `run-report.json` to its artifact directory. Open the HTML offline for the expandable decision and action timeline, before-and-after screenshots, and statistics. With `--record-input`, the report includes full page recordings, input events, and approximate video seeking. Benchmark adds its checks to each run report. Share the entire artifact directory to preserve relative paths.

报告记录运行时的模型提供方、请求模型、日志中的模型 ID、项目版本、Git 提交和工作区状态，以及 Python、Playwright 和运行参数。重建旧报告时，原日志没有的版本字段会显示为未记录。

The report records the run-time model provider, requested and logged model IDs, project version, Git commit and worktree status, Python and Playwright versions, and run settings. Rebuilding an older report leaves version fields that were absent from the original logs unrecorded.

用 `uv run --locked python -m logs.report PATH_TO_RUN` 可为已有运行重建报告。

Use `uv run --locked python -m logs.report PATH_TO_RUN` to rebuild the report for an existing run.

[`logs/`](../logs/) 统一定义事件模型与 JSONL 读写。`RunEvents` 为同次运行的两份日志分配同一个 `run_id` 和跨文件连续的 `seq`，以 UTC 记录事件时间。`RunEvent` 校验来源、带时区的时间、版本和关联 ID。合并同一 `run_id` 的日志后按 `seq` 排序即可查看写入顺序。单独运行浏览器命令时，也会生成自己的运行 ID。

`logs/` owns the event models and JSONL I/O. `RunEvents` assigns a shared `run_id` and a sequence number `seq` that spans both files, and records timestamps in UTC. `RunEvent` validates the source, timezone-aware timestamp, schema version, and correlation IDs. Merge records with the same `run_id` and sort by `seq` to recover write order. Standalone browser runs get their own run ID.

`logs.read_log(path)` 支持带 `schema_version: 1` 的日志和早期未标版本的日志。早期事件保留已有字段和文件内顺序。新模块可以扩展事件类型和字段，读取时会保留这些附加字段。如果字段含义发生不兼容的变化，增加一个版本并保留对应读取规则。读取未知版本时会明确报错。

`logs.read_log(path)` reads logs with `schema_version: 1` and older unversioned logs. Legacy records retain their fields and order within each file. New modules can add event types and fields, which the reader preserves. Use a new version and retain the appropriate reader when a field changes incompatibly. The reader reports unsupported versions explicitly.

| 字段 / Field | 如何关联 / How to join |
| --- | --- |
| `decision_id` | 同一次决策的模型请求、重试和结果共享该 ID。 Model requests, retries, and the result for one decision share this ID. |
| `action_id` | 将已接受的 Agent 动作与 Worker 记录的实际执行关联起来。浏览器诊断在动作执行窗口内也会带上该 ID。 Links an accepted Agent action to its browser execution. Browser diagnostics within that action window also carry this ID. |
| `observation_id` | `model_requested` 引用模型看到的观测。浏览器动作的 `before_observation_id` 指向上一张截图，成功动作的 `observation` 含新 ID 和截图路径。 `model_requested` references the model input. A browser action's `before_observation_id` points to the previous screenshot, and a successful action carries the new ID and screenshot path inside `observation`. |

停止决定和超预算的动作提议仍记录为模型决定，浏览器执行记录只对应已派发的动作。初始导航是浏览器动作，第一张截图从这里产生。

Stop decisions and over-budget proposals are recorded as model decisions. Browser execution records correspond to dispatched actions. Initial navigation is a browser action and produces the first screenshot.

## 注意力与扫读 / Attention and skimming

在 CLI 中，自由探索默认使用 `--attention scan`，任务模式默认使用 `--attention off`。可显式切换三种模式。Python API 通过 `AgentConfig.attention` 选择，默认 `off`，方便程序对照。

In the CLI, free exploration defaults to `--attention scan` and task mode defaults to `--attention off`. All three modes can be selected explicitly. Python callers select a mode through `AgentConfig.attention`, which defaults to `off` for controlled comparisons.

| 模式 / Mode | 模型收到的画面 / Model input |
| --- | --- |
| `off` | 完整原图。 Original screenshot. |
| `saliency` | 低分辨率全景配一个清晰区。用截图的局部对比度、细节和色彩选区，降低已观察区域的优先级，并周期性安排较低热度区域。 Coarse overview with a sharp region selected from local contrast, detail, and color. Previously observed regions lose priority, and cooler regions are periodically sampled. |
| `scan` | 同样的显著性引导。焦点落在连续正文时，依照当前视口的实际换行揭示首行、第二行前部和后续行首。 Prose under the focus is sampled using actual viewport line wraps, exposing the first line, the first part of the second line, and later line starts. |

`look` 可以指定需要看清的屏幕位置。首次看向正文时可先扫读，再查看所选正文的完整可见行。每次浏览器动作之间最多追加两次观察。同一画面的观察会积累，滚动或画面变化后重新定位。扫读的额外等待时间按本轮新增显示的词数估算，并计入已有推理时间。

`look` requests a clearer view at a screen point. The first look at prose can skim it, and a follow-up can reveal its complete visible lines. Up to two extra looks are available between browser actions. Observations accumulate while the screen is unchanged, and scrolling or a visual change repositions them. Skimming dwell is estimated from words newly exposed in that view and includes elapsed inference time.

运行目录保存原图、带观察框的预测热图、实际送给模型的画面以及观察坐标顺序。打开 `report.html` 的「模拟注意力」区可以并排核对。热图表示模拟显著性，鼠标和触控仍由各自的输入日志记录。

Each run saves the original screenshot, predicted heatmap with focus boxes, exact model input, and ordered observation coordinates. Compare them in the Simulated Attention section of `report.html`. The heatmap visualizes simulated saliency, with mouse and touch input recorded in their own logs.

用 Waymark 对照案例测试相同页面上的三种注意力配置。保持视口、模型、任务和步数相同，分别用 `off`、`saliency` 和 `scan` 运行以下命令。

Use the Waymark cases to compare three attention settings on the same pages. Keep the viewport, model, task, and step budget fixed, and run the following command with `off`, `saliency`, and `scan`.

```sh
uv run --locked python -m tools.explorer_benchmark --group attention --mode explore --attention scan --repeats 3 --record-input
```

## 交互问题调查 / Interaction investigations

在桌面 Explorer 上使用 `--investigation path/to/plan.json` 挂接一个已定义的问题。模型在发现符合该问题的阻塞时可以发出 `investigate` 决策。原任务保留自己的浏览器和操作历史。Evaluator 用新的浏览器会话交替重放基线和对照，只改变一个查询参数或鼠标路径的一个途经点。调查结束后，原任务获得结论并继续决策，调查步骤不占原任务的动作额度。

Attach one defined issue to a desktop Explorer run with `--investigation path/to/plan.json`. The model can issue an `investigate` decision when it observes a matching blocker. The original task keeps its browser and action history. The Evaluator alternates baseline and comparison in fresh browser sessions, changing one query parameter or one pointer waypoint. The task resumes with the result, and investigation actions do not consume the task's action budget.

当 Agent 在实验基线页连续两次回到先前的视图时，运行器也会开启已配置的调查。每次原任务最多开启一次调查，并预留一部分运行时间以便恢复任务。

The runner also starts the configured investigation when two consecutive actions return to earlier views on the baseline page. Each task can open one investigation and reserves part of the runtime to resume.

若路径对照稳定通过，计划可以用 `resume_with_workaround` 显式授权原任务在基线页重放已验证的轨迹。重放计入原任务动作额度。页面已改变或动作额度不足时，Agent 会收到调查结论并继续自行决策。

After a consistently successful waypoint comparison, a plan may explicitly authorize replay on the baseline page with `resume_with_workaround`. Replay consumes the original task's action budget. If the page has changed or too few actions remain, the agent receives the findings and chooses its next action.

每轮以到达计划中定义的目标页面为成功标准。报告记录两组成功次数、未完成的实验和点击前后的截图。启用 `--record-input` 可同时保留输入日志与录像。独立运行示例见 [Waymark 菜单案例](../mock/README.md#次级菜单预测锥--submenu-predictive-cone)。

Each trial checks whether it reached the configured destination. The report records success counts, incomplete trials, and screenshots before and after the click. Use `--record-input` to save input logs and video as well. See the [Waymark submenu case](../mock/README.md#次级菜单预测锥--submenu-predictive-cone) for a standalone run.

## UX 问题基准与 Persona 对照 / UX benchmark and persona comparison

启动本地模型后，在仓库根目录运行以下命令。基准会启动自己的 Waymark 服务，分别打开正常版和预置问题版。首条命令只运行停车面板用例，第二条运行全部三个用例并比较访客角色。[本地模型启动](local-model.md#下载与启动--download-and-start)

Start the local model and run the commands from the repository root. The benchmark starts its own Waymark server and runs the normal and seeded variants separately. The first command checks only the parking panel. The second runs all three cases and compares personas. [Start the local model](local-model.md#下载与启动--download-and-start)

```sh
uv run --locked python -m tools.ux_benchmark --case W05
uv run --locked python -m tools.ux_benchmark --compare-personas
```

| 用例 / Case | 正常行为 / Normal behavior | 预置问题 / Seeded issue |
| --- | --- | --- |
| W05 | 点击 Parking & access，显示停车面板。 Clicking Parking & access shows the parking panel. | 显示 What to bring 面板。 The What to bring panel opens. |
| W03 | 点击 Clear filters，清除已选难度。 Clicking Clear filters resets the active difficulty. | 难度保持选中。 The difficulty stays selected. |
| W02 | 点击 Fern Creek Loop 的路线照片，进入详情。 Clicking the Fern Creek Loop card photo opens the detail page. | 停留在路线目录。 The route directory stays open. |

Waymark 的两种版本使用相同任务提示。模型用点击前后的截图、动作历史和自己的预期来判断结果。浏览器检查在同一次点击前后读取控件和页面状态，结果不进入模型输入。若点击未发生，报告标记「未触发」。若点击触发了问题，报告进一步显示 Agent 是否正确识别实际结果。正常版上错误声称控件失效或结果异常的运行计入误报。超出用例核验范围的观察单独展示。

Both Waymark variants use the same task prompt. The model evaluates results with screenshots from before and after the click, its action history, and its own expectations. The browser checks the control and page state around the same click and keeps those results out of the model input. If the click never happens, the report marks the case as not triggered. For triggered issues, it shows whether the agent correctly identified the actual result. An incorrect claim of failure or unexpected behavior on the normal variant counts as a false positive. Observations outside the case's checks are listed separately.

对每个用例和版本，Persona 对照在独立会话中运行通用 Agent 四次，并让自由浏览、目标导向、设计爱好者和首次访客各运行一次。两组固定模型、任务、1280 × 720 视口、完整截图和每轮步数上限。报告保留实际动作和模型调用次数。使用 `--repeats` 重复整组实验，使用 `--steps` 调整每轮上限。去重后的有效发现按问题编号统计，同时显示实际触发和正确识别的轮次。

For each case and variant, the comparison runs a generic agent four times and runs the Casual Explorer, Goal-Oriented User, Design Enthusiast, and First-Time User once each in independent sessions. Both groups use the same model, task, 1280 × 720 viewport, full screenshot, and step limit per run. The report preserves actual browser actions and model calls. Use `--repeats` to repeat the whole experiment and `--steps` to adjust the limit. Findings are deduplicated by issue ID, with counts for triggered and correctly recognized trials.

打开输出目录中的 `index.html` 查看分组结果和单次报告，`report.json` 保存机器可读结果。单次报告包含 Agent 的点击前预期、实际结果、前后截图和原动作链接。分享报告时保留整个输出目录。

Open `index.html` in the output directory for group results and individual reports. `report.json` contains the machine-readable results. Each run report includes the agent's pre-click expectation, the actual outcome, before-and-after screenshots, and a link to the original action. Keep the full output directory when sharing the report.

## 开放探索与跨 Persona 汇总 / Open discovery and persona aggregation

开放探索基准使用三个用户目标：找回已收藏的徒步路线、查询湿天气后的季节通行建议、确认 Fern Creek Loop 的停车位置。每轮都从 Waymark 首页开始。收藏任务会为该浏览器会话预置 Fern Creek Loop。正常版和问题版使用相同的任务文字与初始数据。

The discovery benchmark uses three visitor goals: find a previously saved hike, look up seasonal access advice after wet weather, and find parking for Fern Creek Loop. Each run starts on the Waymark homepage. The saved-hike task preloads Fern Creek Loop in the run's browser session. The normal and seeded variants share the same task wording and initial data.

```sh
uv run --locked python -m tools.ux_discovery --task saved-hike
uv run --locked python -m tools.ux_discovery --compare-personas
```

第一个命令实跑收藏任务的两个版本，第二个命令实跑三个任务的 48 轮对照。每个任务和版本使用四次通用运行与四种 Persona 各一次。两组共用相同模型、视口、每轮步数、超时和每次调用的输出 token 上限。用 `--steps`、`--max-output-tokens` 或 `--repeats` 调整复跑条件。

The first command runs the two saved-hike variants. The second runs a 48-trial comparison across all three tasks. For each task and variant, the comparison schedules four generic runs and one run for each of four personas. The cohorts share a model, viewport, action limit, timeout, and output-token limit per call. Use `--steps`, `--max-output-tokens`, or `--repeats` to adjust reproduction settings.

核验端记录浏览器实际到达的页面、可见交互状态和已遇到的问题。它检查 W01 主导航的收藏入口、W06 季节通行链接的目标、W05 停车面板的实际内容。Agent 可报告其他可见阻碍，这些观察进入「待复核」。任务验收同时检查 Agent 的答案和浏览器是否观察到了信息来源。

The evaluator records reached pages, visible interaction states, and encountered issues. It checks the main navigation's Saved entry for W01, the seasonal link destination for W06, and the displayed parking panel for W05. Agents may flag other visible friction, which is marked for review. Task verification checks both the answer and whether the browser observed its source.

打开输出目录中的 `index.html` 查看按分组汇总的覆盖、识别、误报、超时和模型错误。确认的问题按编号去重，每条保留任务、发现角色、复现路径、截图和单次报告。主导航缺失可用正常版截图作参照。点击类问题保留操作前后的截图。`report.json` 包含相同的结果和证据路径。

Open `index.html` in the output directory for coverage, recognition, false positives, timeouts, and model errors by cohort. Confirmed issues are deduplicated by ID and retain the task, reporting persona, reproduction path, screenshots, and run report. A normal-variant screenshot provides a reference for the missing navigation entry. Click findings retain before-and-after screenshots. The same results and evidence paths are available in `report.json`.

### 离线重算 / Offline rescoring

两个工具都可以读取单轮子目录中的 `agent.jsonl` 和 `actions.jsonl`，按当前规则把评分结果以 JSON 打印到终端。重算无需启动浏览器或模型，也不会改写原报告。旧日志缺失的观测证据需要重新跑任务才能采集。

Both tools can read `agent.jsonl` and `actions.jsonl` from an individual trial directory and print JSON scores using the current rules. Rescoring needs no browser or model and leaves the original report intact. Capturing observation evidence missing from an older log requires a new run.

```sh
uv run --locked python -m tools.ux_benchmark --rescore path/to/benchmark/01-W03-normal-1-generic
uv run --locked python -m tools.ux_discovery --rescore path/to/discovery/01-saved-hike-issues-1-generic
```

定向基准分别记录网页实际结果和 Agent 的判断。没有报告判断的轮次单独统计，含糊或缺乏支持的判断标为待核验。开放探索只有在 Agent 收到过信息来源的截图、答案通过任务规则且 Agent 报告完成时，才记为任务通过。

The directed benchmark records what the website did and what the agent reported. Trials with missing assessments are counted separately, and ambiguous or unsupported assessments can be marked unresolved. Discovery passes a task when the agent received a screenshot of the source, its answer satisfied the task rule, and it reported completion.

## 独立复盘与起点对照 / Independent review and starting point comparison

将 `--discovery` 指向之前生成的开放探索目录。以下命令复盘已有的收藏任务，并实跑停车起点对照。默认在本次运行期间启动仓库配套的本地模型，也可以用 `--base-url` 连接已有服务。

Point `--discovery` at a previous open-discovery run directory. This command reviews the saved-hike trials and runs the parking starting-point comparison. It starts the bundled local model for the run by default. Use `--base-url` to connect to an existing server.

```sh
uv run --locked python -m tools.ux_diagnostics --discovery runs/ux-discovery-YYYYMMDDTHHMMSS-example
```

收藏复盘使用原始到达截图、最后一帧和操作时间线。停车复盘逐次查看成功点击的前后截图。有原始日志时，验收器复用离线评分逻辑读取证据。复盘器使用单独的模型调用。若已有服务支持多个模型，可用 `--review-model` 指定另一个模型。测试版本、预置问题及 Agent 的原始判断只提供给验收器。

Saved-hike review uses the arrival screenshot, the last frame, and the action timeline. Parking review inspects the before-and-after screenshots for each successful click. When the original logs are present, the benchmark uses the offline scorer to read the evidence. The reviewer makes separate model calls. If an existing server supports multiple models, use `--review-model` to select one for review. The variant, seeded issue, and original agent judgment stay in the scoring step.

默认每个停车起点在正常版和问题版各跑两轮。两组使用相同的任务、角色、模型、视口、步数和超时。`index.html` 汇总触发、初次识别、复盘补回和正常版误报，逐轮链接到复盘所见的截图。`report.json` 保存原始判断和核验结果。

By default, each parking start runs twice against each variant. Both starts use the same goal, persona, model, viewport, action limit, and timeout. Open `index.html` for exposure, initial recognition, recovered findings, and false positives on the normal variant. Each trial links to the screenshots shown to the reviewer. `report.json` preserves the judgments and scoring results.

## 验证 / Verify

Waymark 测试站提供响应式路线目录、详情、收藏、FAQ 和模拟联系表单。可以比较正常版与预置问题版，启动命令和复现表见 [`mock/README.md`](../mock/README.md)。

The Waymark test site includes a responsive route catalog, detail pages, favorites, FAQ, and a simulated contact form. Compare the baseline and seeded variants using the startup command and reproduction table in `mock/README.md`.

测试覆盖本地浏览器运行、Agent 决策循环、在线适配器请求格式、视频与多帧响应校验、错误分类和证据保存。模型服务用模拟 HTTP 响应验证。

Tests cover local browser runs, the agent loop, hosted adapter payloads, video and frame response validation, error classification, and evidence capture. Provider tests use mocked HTTP responses.

```sh
uv run --locked python -m unittest discover -s tests -v
```

[设计文档 / Design document](design.md)
