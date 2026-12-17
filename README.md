# UX-verse

**English** · [简体中文](README_zh-CN.md)

UX-verse is a browser exploration tool for web usability research. A vision agent acts on page screenshots and records what it saw, what it did, and how the page responded. You can review a task journey or reproduce a specific interaction issue in a controlled experiment.

[Quickstart](#quickstart) · [Usage guide](docs/usage.md) · [Waymark test site](mock/README.md) · [Project design](docs/design.md)

## Waymark demo

The task is to find **Fern Creek Loop** on the fictional Waymark hiking site, open **Parking & access**, and report where to park. In the archived run, a local Qwen3-VL-8B model took five actions and six model calls. The final screenshot shows that parking is beside the picnic area.

![Parking information visible at the end of the Waymark run](docs/evidence/local-qwen3-vl-8b-20261121-06/screenshots/006.png)

[Run summary](docs/evidence/local-qwen3-vl-8b-20261121-06/summary.json) · [Agent decisions](docs/evidence/local-qwen3-vl-8b-20261121-06/agent.jsonl) · [Browser trace](docs/evidence/local-qwen3-vl-8b-20261121-06/trace.zip)

## Quickstart

### Run the browser

Use Python 3.12 or later and `uv`. From the repository root, install the dependencies and Chromium, then start Waymark locally.

```sh
uv sync --locked
uv run --locked playwright install chromium
uv run --locked python -m http.server 8765 --bind 127.0.0.1 --directory mock
```

Open Waymark from a second terminal. The scripted browser prints the run directory containing a screenshot, an action log, and a Playwright trace. This example requires no model or API key.

```sh
uv run --locked python -m browser http://127.0.0.1:8765/
```

### Single-agent exploration

Start the Qwen3-VL server using the local model guide and keep Waymark running. Run the command below from the repository root to start on the Fern Creek Loop detail page and ask the agent to open the parking panel. When the run finishes, open `report.html` in the output directory to review its actions and screenshots. [Local model guide for Windows CUDA](docs/local-model.md)

```sh
uv run --locked python -m agent "http://127.0.0.1:8765/route.html?id=fern-creek" --provider local --model qwen3-vl-8b-local --structured-output --task "Open the Parking & access tab and report where to park." --max-steps 10 --model-timeout 45 --run-timeout 180 --max-output-tokens 512
```

You can also use `--provider openai` or `--provider openrouter`. Set the provider’s API key in your environment and pass a model that accepts image input via `--model`. With `--structured-output`, the model must also support JSON Schema. Use local sites or sites you are authorized to test. [Hosted setup and Python API](docs/usage.md#单-agent-自主探索--single-agent-exploration)

## Current capabilities

| Capability | What you can do |
| --- | --- |
| Screenshot-driven exploration | Give a single agent a task or let it explore freely, with an optional visitor persona prompt. |
| Desktop and mobile interaction | Simulate mouse, keyboard, and touch input across viewport sizes in Chromium. |
| Attention and skimming | Compare full screenshots, saliency-based focus, and prose skimming, then inspect the images the model received. |
| Controlled interaction investigations | Replay a baseline and comparison in separate sessions, changing one page parameter or one pointer waypoint. |
| UX verification and persona comparison | Verify interaction findings on Waymark and compare coverage and recognition across generic and persona runs. |
| Open discovery | Give agents goals to explore Waymark and merge observations across personas into a list of findings with screenshots. |
| Reviewable run evidence | Review decisions, browser outcomes, and before-and-after screenshots offline, with optional video and input recording. |

## Run evidence

Runs are stored under `runs/` by default. Share the entire run directory so the report can still load screenshots and recordings.

| Artifact | Purpose |
| --- | --- |
| `report.html`, `run-report.json` | Offline agent timeline and machine-readable report with run settings and version information. |
| `screenshots/`, `actions.jsonl`, `agent.jsonl` | Review the page state at each step, executed actions, agent decisions, and stop reasons. |
| `trace.zip` | Inspect browser execution in Playwright Trace Viewer. |
| `videos/`, `inputs.jsonl` | Replay page recordings and inspect observed inputs with `--record-input`. |

```sh
uv run --locked playwright show-trace docs/evidence/local-qwen3-vl-8b-20261121-06/trace.zip
```

## Benchmarks and controlled experiments

### Check task outcomes

Start the local vision model, then run the command below. The benchmark starts Waymark, checks the destination, expected content visible in the viewport, and the model’s answer after it reports completion, and records the checks in the run report.

```sh
uv run --locked python -m tools.explorer_benchmark --group mock --case parking --repeats 1
```

### Reproduce the submenu issue

Keep the Waymark server running and test the same pointer path with the submenu’s predictive cone off and on. Each arm runs three trials and checks whether the pointer interaction opens the target route details page. This experiment requires no model and writes its report to the new output directory.

[Submenu experiment](mock/README.md#次级菜单预测锥--submenu-predictive-cone) · [Attention experiments](mock/README.md#注意力对照--attention-comparisons)

```sh
uv run --locked python -m agent.evaluator mock/menu-prediction.json runs/menu-prediction-demo
```

In a local verification run, the target page was reached in 0 of 3 trials with the cone off and in all 3 trials with it on. See `index.html` and `evaluation.json` for screenshots and results from each trial.

### Verify UX findings and compare personas

Start the local vision model to run the Waymark parking task against the normal and seeded variants. The report ties the agent's prediction and description, the browser check, and both screenshots to the same click.

```sh
uv run --locked python -m tools.ux_benchmark --case W05
```

Omit `--case` to run all three cases. Add `--compare-personas` to compare four generic runs with four visitor personas under the same task and budget. Open `index.html` in the printed output directory for the summary and individual evidence. [UX benchmark guide](docs/usage.md#ux-问题基准与-persona-对照--ux-benchmark-and-persona-comparison)

### Explore from user goals

Start the local vision model, then let the agents find a saved hike, seasonal access advice, and parking from the homepage. Open `index.html` in the printed directory to compare coverage and recognition and review deduplicated evidence. [Open discovery guide](docs/usage.md#开放探索与跨-persona-汇总--open-discovery-and-persona-aggregation)

```sh
uv run --locked python -m tools.ux_discovery --compare-personas
```

## How it works and roadmap

The Playwright worker captures the current viewport. The Explorer passes the screenshot and task context to a vision model, validates the proposed action, and sends it to the worker. Observations and actions are recorded throughout the run. The Evaluator can reproduce a configured interaction issue in separate sessions.

Planned work includes expanding persona comparisons to more tasks and sites and developing rubrics for visual design and usability. Individual results depend on the task, model, and page configuration. They can suggest hypotheses to test with real users. [Research design and roadmap](docs/design.md)

## Development and licensing

After installing the dependencies and Chromium, run the test suite. The usage guide covers browser options, recording, and log correlation.

```sh
uv run --locked python -m unittest discover -s tests -v
```

The mobile touch implementation includes code ported from phoneos. Its third-party license is included in this repository.

[Usage guide](docs/usage.md) · [phoneos Apache-2.0 license](licenses/phoneos-Apache-2.0.txt)

<details>
<summary>简体中文</summary>

UX-verse 是一个用于网站可用性研究的浏览器探索工具。视觉 Agent 根据页面截图操作网站，记录它看到了什么、选择了什么操作，以及页面如何响应。你可以回看任务路径，或用受控实验复现具体的交互问题。

[快速开始](#快速开始) · [使用指南](docs/usage.md) · [Waymark 测试站](mock/README.md) · [项目设计](docs/design.md)

## Waymark 演示

让 Agent 在虚构的徒步网站 Waymark 上找到 **Fern Creek Loop**，打开 **Parking & access**，回答在哪里停车。归档中的本地 Qwen3-VL-8B 运行用了 5 次操作和 6 次模型调用，最终截图显示停车点在野餐区旁。

![Waymark 实跑结束时显示的停车信息](docs/evidence/local-qwen3-vl-8b-20261121-06/screenshots/006.png)

[运行摘要](docs/evidence/local-qwen3-vl-8b-20261121-06/summary.json) · [Agent 决策](docs/evidence/local-qwen3-vl-8b-20261121-06/agent.jsonl) · [浏览器轨迹](docs/evidence/local-qwen3-vl-8b-20261121-06/trace.zip)

## 快速开始

### 运行浏览器

需要 Python 3.12 或更高版本和 `uv`。在仓库根目录安装依赖、下载 Chromium，并启动本机 Waymark 服务。

```sh
uv sync --locked
uv run --locked playwright install chromium
uv run --locked python -m http.server 8765 --bind 127.0.0.1 --directory mock
```

在另一个终端打开 Waymark。脚本浏览器会打印运行目录，其中有页面截图、动作日志和 Playwright trace。这个示例无需模型或 API 密钥。

```sh
uv run --locked python -m browser http://127.0.0.1:8765/
```

### 单 Agent 自主探索

按本地模型指南启动 Qwen3-VL 服务，并保留 Waymark 服务。从仓库根目录运行下面的命令，直接从 Fern Creek Loop 详情页开始，让 Agent 打开停车信息面板。命令结束后，打开输出目录里的 `report.html` 查看操作和截图。[本地模型指南（Windows CUDA）](docs/local-model.md)

```sh
uv run --locked python -m agent "http://127.0.0.1:8765/route.html?id=fern-creek" --provider local --model qwen3-vl-8b-local --structured-output --task "Open the Parking & access tab and report where to park." --max-steps 10 --model-timeout 45 --run-timeout 180 --max-output-tokens 512
```

也可用 `--provider openai` 或 `--provider openrouter`，在环境中配置相应的 API 密钥，并通过 `--model` 选择支持图像输入的模型。使用 `--structured-output` 时，模型还须支持 JSON Schema。请在本地或已授权的网站上运行。[云端配置与 Python API](docs/usage.md#单-agent-自主探索--single-agent-exploration)

## 当前能力

| 能力 | 可执行的操作 |
| --- | --- |
| 截图驱动的探索 |  给单个 Agent 指定任务或让它自由探索，可加访客角色提示。 |
| 桌面和移动交互 |  在 Chromium 中模拟鼠标、键盘、触控和不同大小的视口。 |
| 注意力与扫读 |  对比完整截图、显著性聚焦和正文扫读，并检查模型实际收到的图像。 |
| 受控交互调查 |  在独立会话中重放基线和对照，改变一个页面参数或一个鼠标路径途经点。 |
| UX 核验与角色对照 |  在 Waymark 核验 Agent 的交互发现，比较通用和 Persona 运行的覆盖与识别结果。 |
| 开放探索 |  用目标描述让 Agent 自行探索 Waymark，并将各角色的观察合并成带截图的问题清单。 |
| 可回看的运行证据 |  离线查看决策、执行结果与前后截图，可选录制视频和输入事件。 |

## 运行证据

运行默认写入 `runs/`。分享报告时保留整个运行目录，以便截图和录像的相对路径继续有效。

| 产物 | 用途 |
| --- | --- |
| `report.html`、`run-report.json` |  Agent 的离线时间线与机器可读报告，含配置和版本信息。 |
| `screenshots/`、`actions.jsonl`、`agent.jsonl` |  核对每步页面状态、实际执行的操作、Agent 决策及停止原因。 |
| `trace.zip` |  用 Playwright Trace Viewer 检查浏览器执行过程。 |
| `videos/`、`inputs.jsonl` |  使用 `--record-input` 时回看实际输入和页面录像。 |

```sh
uv run --locked playwright show-trace docs/evidence/local-qwen3-vl-8b-20261121-06/trace.zip
```

## 基准与对照实验

### 核对任务结果

启动本地视觉模型后运行下面的命令。基准工具会自行启动 Waymark，检查 Agent 报告完成后的目标页面、视口中可见的预期内容和模型回答，并把验收结果写入报告。

```sh
uv run --locked python -m tools.explorer_benchmark --group mock --case parking --repeats 1
```

### 复现菜单问题

在前面的 Waymark 服务保持运行时，用同一条鼠标路径分别测试关闭和开启预测锥的菜单。两组各执行三轮，以能否进入目标路线详情页判定结果。此实验无需模型，报告写到指定的新目录。

[菜单实验说明](mock/README.md#次级菜单预测锥--submenu-predictive-cone) · [注意力实验说明](mock/README.md#注意力对照--attention-comparisons)

```sh
uv run --locked python -m agent.evaluator mock/menu-prediction.json runs/menu-prediction-demo
```

本地验证中，关闭预测锥时有 0/3 轮进入目标详情页，开启时有 3/3 轮进入。各轮截图和结果见 `index.html` 与 `evaluation.json`。

### 核验 UX 问题与比较访客角色

启动本地视觉模型后，运行正常版与预置问题版的 Waymark 停车任务。报告将 Agent 点击前的预期、点击后的描述、浏览器核验结果和前后截图关联到同一次操作。

```sh
uv run --locked python -m tools.ux_benchmark --case W05
```

省略 `--case` 可运行三个用例。加上 `--compare-personas` 可在相同任务和预算下比较四次通用运行与四种访客角色。打开命令打印的 `index.html` 查看汇总和逐轮证据。[UX 基准指南](docs/usage.md#ux-问题基准与-persona-对照--ux-benchmark-and-persona-comparison)

### 使用目标驱动开放探索

启动本地视觉模型后，让 Agent 自己寻找已收藏的路线、季节通行建议和停车地点。输出的 `index.html` 提供两组的页面覆盖、问题识别和去重证据。[开放探索指南](docs/usage.md#开放探索与跨-persona-汇总--open-discovery-and-persona-aggregation)

```sh
uv run --locked python -m tools.ux_discovery --compare-personas
```

## 工作原理与路线图

Playwright Worker 截取当前视口。Explorer 将截图和任务上下文交给视觉模型，校验下一步操作，再由 Worker 执行。每轮观测和操作都进入运行记录，指定的交互问题可交给 Evaluator 在独立会话中复现。

下一步将 Persona 对照扩展到更多任务和网站，并完善视觉与可用性评价量表。单次结果取决于任务、模型和页面配置，适合用来提出可由真实用户研究检验的假设。[研究设计与路线图](docs/design.md)

## 开发与许可

安装依赖和 Chromium 后运行测试。浏览器参数、录制方式和日志关联见使用指南。

```sh
uv run --locked python -m unittest discover -s tests -v
```

移动触控轨迹包含从 phoneos 移植的代码，第三方许可随仓库提供。

[使用指南](docs/usage.md) · [phoneos Apache-2.0 许可](licenses/phoneos-Apache-2.0.txt)

</details>
