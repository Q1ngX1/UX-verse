"""Build a portable HTML report and versioned data from an Explorer run."""

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import quote

from .jsonl import read_log


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def _asset(root: Path, path: str) -> str:
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        return ""
    return quote(target.relative_to(root).as_posix())


def _event_order(row: dict) -> tuple:
    if "seq" in row:
        return (0, row["seq"])
    return (1, datetime.fromisoformat(row["timestamp"]))


def build_report(root: Path, benchmark: dict | None = None) -> dict:
    root = root.resolve()
    events = [
        event.model_dump(mode="json", exclude_none=True)
        for name in ("agent.jsonl", "actions.jsonl", "inputs.jsonl")
        if (root / name).is_file()
        for event in read_log(root / name)
    ]
    events.sort(key=_event_order)
    if not events:
        raise ValueError(f"No run events found in {root}")
    if len({row["run_id"] for row in events if "run_id" in row}) > 1:
        raise ValueError(f"Logs contain more than one run ID in {root}")

    start = datetime.fromisoformat(events[0]["timestamp"])
    for row in events:
        row["elapsed_ms"] = round((datetime.fromisoformat(row["timestamp"]) - start).total_seconds() * 1000, 3)

    agent = [row for row in events if row.get("source") == "agent"]
    actions = [row for row in events if row["event"] == "action"]
    started = next((row for row in agent if row["event"] == "run_started"), {})
    environment = started.get("environment", {})
    model_metadata = {**environment.get("model", {})}
    if benchmark and benchmark.get("model") and not model_metadata.get("requested_id"):
        model_metadata["requested_id"] = benchmark["model"]
    model_metadata["logged_ids"] = sorted({row["model_id"] for row in agent if row.get("model_id")})
    result = next((row for row in reversed(agent) if row["event"] == "run_finished"), {})
    calls = {row.get("call"): row["elapsed_ms"] for row in agent if row["event"] == "model_requested"}
    replies = {"model_decision", "model_error", "invalid_decision", "repeated_action"}
    usage_rows = [row["usage"] for row in agent if row["event"] in replies and row.get("usage")]
    model_ms = sum(
        row["elapsed_ms"] - calls[row["call"]] for row in agent
        if row["event"] in replies and row.get("call") in calls
    )
    recording_path = root / "recording.json"
    recording = json.loads(recording_path.read_text(encoding="utf-8")) if recording_path.is_file() else {}
    page_open = {row["page_id"]: row["elapsed_ms"] for row in events if row["event"] == "video_page_opened"}
    return {
        "schema_version": 1,
        "run_id": next((row["run_id"] for row in events if "run_id" in row), None),
        "started_at": start.isoformat(),
        "config": started.get("config", {}),
        "environment": {**environment, "model": model_metadata},
        "result": result,
        "benchmark": benchmark,
        "statistics": {
            "elapsed_ms": events[-1]["elapsed_ms"],
            "model_observed_ms": round(model_ms, 3),
            "browser_action_ms": sum(row.get("duration_ms", 0) for row in actions),
            "action_counts": dict(Counter(row.get("action", {}).get("type", "unknown") for row in actions)),
            "repeated_decisions": sum(row["event"] == "repeated_action" for row in agent),
            "input_events": sum(row["event"] == "input_event" for row in events),
            "reported_model_usage": {
                field: sum(usage[field] for usage in usage_rows if usage.get(field) is not None)
                for field in ("input_tokens", "output_tokens", "cost_usd")
                if any(usage.get(field) is not None for usage in usage_rows)
            },
        },
        "recording": {
            "status": recording.get("status", "unavailable"),
            "videos": [
                {**video, "page_open_ms": page_open.get(video["page_id"])}
                for video in recording.get("videos", []) if _asset(root, video["path"])
            ],
        },
        "events": events,
    }


def _e(value: object) -> str:
    return escape(str(value))


def _table(values: dict) -> str:
    return "<dl>" + "".join(f"<dt>{_e(label)}</dt><dd>{_e(value)}</dd>" for label, value in values.items()) + "</dl>"


def _details(title: str, body: str) -> str:
    return f"<details><summary>{_e(title)}</summary>{body}</details>"


def _raw(value: object) -> str:
    return f"<pre>{_e(_json(value))}</pre>"


def _timeline(root: Path, report: dict) -> str:
    events = report["events"]
    by_decision = defaultdict(list)
    by_action = defaultdict(list)
    observations = {}
    actions = []
    for row in events:
        observation = row.get("observation") or {}
        if observation.get("observation_id") and observation.get("screenshot"):
            observations[observation["observation_id"]] = observation["screenshot"]
        if row["event"] == "action":
            actions.append(row)
        elif row["event"] in {"input_event", "input_command"} and row.get("action_id"):
            by_action[row["action_id"]].append(row)
        elif row.get("decision_id"):
            by_decision[row["decision_id"]].append(row)

    def screenshot(label: str, observation_id: str | None) -> str:
        path = _asset(root, observations.get(observation_id, ""))
        if not path:
            return ""
        return (f'<figure><a href="{path}" target="_blank" rel="noopener">'
                f'<img loading="lazy" src="{path}" alt="{label}"></a><figcaption>{label}</figcaption></figure>')

    def decision_chain(rows: list) -> str:
        items = []
        for row in rows:
            reason = (row.get("decision") or {}).get("reason", row.get("error", ""))
            items.append(
                f'<li><time>{row["elapsed_ms"] / 1000:.3f}s</time> <strong>{_e(row["event"])}</strong>'
                f' {_e(reason)}{_details("事件详情", _raw(row))}</li>'
            )
        return "<ol>" + "".join(items) + "</ol>"

    timeline = []
    used_decisions = set()
    videos = {video["page_id"]: (index, video) for index, video in enumerate(report["recording"]["videos"])}
    for row in actions:
        action_id = row.get("action_id")
        decision_id = row.get("decision_id")
        chain = by_decision.get(decision_id, [])
        used_decisions.add(decision_id)
        inputs = by_action.get(action_id, [])
        action = row.get("action", {})
        elapsed = max(0, row["elapsed_ms"] - row.get("duration_ms", 0))
        kind = action.get("type", "action")
        action_label = {
            "navigate": "打开页面", "tap": "轻触", "click": "点击", "scroll": "滚动",
            "type": "输入文字", "wait": "等待", "swipe": "滑动", "center_reading": "调整阅读位置",
        }.get(kind, kind)
        label = f'{elapsed / 1000:07.3f}s · {action_label} · {row.get("status", "unknown")}'
        pictures = screenshot("操作前", row.get("before_observation_id"))
        pictures += screenshot("操作后", (row.get("observation") or {}).get("observation_id"))
        body = f'<div class="frames">{pictures}</div>'
        page_id = next((item["page_id"] for item in inputs if "page_id" in item), None)
        if page_id in videos or (page_id is None and len(videos) == 1):
            index, video = videos[page_id] if page_id in videos else next(iter(videos.values()))
            if video["page_open_ms"] is not None:
                seconds = max(0, elapsed - video["page_open_ms"]) / 1000
                body += f'<button type="button" data-video="{index}" data-seek="{seconds:.3f}">定位录像（约 {seconds:.1f}s）</button>'
        if chain:
            model_view = next((item.get("observation_id") for item in chain if item["event"] == "model_requested"), None)
            if model_view != row.get("before_observation_id"):
                body += screenshot("该次决策对应的原始截图", model_view)
            body += "<h3>决策链</h3>" + decision_chain(chain)
        body += _details("浏览器动作详情", _raw(row))
        if inputs:
            formatted = []
            for item in inputs:
                fields = item.get("input") or {}
                name = fields.get("type") or item.get("method") or item["event"]
                position = f' · ({fields["x"]}, {fields["y"]})' if "x" in fields and "y" in fields else ""
                formatted.append(_details(f'{item["elapsed_ms"] / 1000:.3f}s · {name}{position}', _raw(item)))
            body += _details(f"输入命令和事件（{len(inputs)} 条）", "".join(formatted))
        anchor = f' id="action-{_e(action_id)}"' if action_id else ""
        timeline.append((elapsed, f'<details{anchor}><summary>{_e(label)}</summary>{body}</details>'))
    for decision_id, chain in by_decision.items():
        if decision_id not in used_decisions:
            last = chain[-1]
            elapsed = chain[0]["elapsed_ms"]
            body = screenshot("该次决策对应的原始截图", chain[0].get("observation_id")) + decision_chain(chain)
            timeline.append((elapsed, _details(f'{elapsed / 1000:07.3f}s · {last["event"]}', body)))
    listed = {id(row) for row in actions}
    listed.update(id(row) for chain in by_decision.values() for row in chain)
    listed.update(id(row) for action in actions for row in by_action.get(action.get("action_id"), []))
    other = [row for row in events if id(row) not in listed]
    return "".join(entry for _, entry in sorted(timeline, key=lambda item: item[0])) + _details(
        f"其余运行事件（{len(other)} 条）", decision_chain(other)
    )


def _attention(root: Path, events: list[dict]) -> str:
    looks = []
    for row in events:
        if row["event"] != "attention_observed":
            continue
        frames = []
        for key, label in (("original", "原始截图"), ("heatmap", "预测显著性与观察区域"), ("model_view", "实际模型输入")):
            if path := _asset(root, row.get(key, "")):
                frames.append(f'<figure><a href="{path}"><img loading="lazy" src="{path}" alt="{label}"></a>'
                              f'<figcaption>{label}</figcaption></figure>')
        regions = row.get("regions") or []
        title = f'观察 {len(looks) + 1} · {len(regions)} 个清晰区域 · 新呈现 {row.get("new_words", 0)} 个词'
        body = '<div class="frames">' + "".join(frames) + "</div>" + _details("区域顺序和坐标", _raw(regions))
        looks.append(_details(title, body))
    if not looks:
        return ""
    return "<section><h2>模拟注意力</h2><p>热图颜色表示预测显著性，框线标出本轮提供清晰像素的区域。</p>" + "".join(looks) + "</section>"


UX_VERDICTS = {
    "confirmed": "确认发现", "missed": "触发但未识别", "passed": "正常交互通过",
    "false_positive": "误报", "unresolved": "结果待核验", "not_triggered": "未触发", "error": "运行错误",
    "assessment_missing": "缺少 Agent 评估",
}

DISCOVERY_STATES = {
    "confirmed": "确认发现", "needs_review": "待复核", "false_positive": "误报",
    "encountered_unreported": "已遇到，未识别", "not_encountered": "未遇到",
    "normal_checked": "正常版已覆盖", "setup_error": "运行准备失败",
}


def _discovery_trial(root: Path, trial: dict) -> str:
    check = trial["task_check"]
    answer_states = {"matched": "匹配", "contradicted": "与预期事实矛盾",
                     "missing": "缺少回答", "unverified": "答案待核验"}
    items = _table({
        "任务独立验收": "通过" if check["passed"] else "未通过",
        "看到信息来源": "是" if check["source_seen"] else "否",
        "答案核验": answer_states.get(check.get("answer_status"), "匹配" if check["answer_matches"] else "未匹配"),
        "预置问题状态": DISCOVERY_STATES[trial["issue_status"]],
        "到达页面": " · ".join(trial["coverage"]["pages"]),
        "观察状态": " · ".join(trial["coverage"]["states"]),
    })
    for finding in trial["claims"]:
        items += f'<h3>{_e(finding["target"])} · {_e(DISCOVERY_STATES[finding["verdict"]])}</h3>'
        items += f'<p>{_e(finding["observation"])}</p>'
        for key, label in (("before", "操作前截图"), ("after", "观察截图")):
            if path := _asset(root, finding.get(key) or ""):
                items += f'<p><a href="{path}">{label}</a></p>'
    if trial["opportunities"]:
        views = []
        for item in trial["opportunities"]:
            path = _asset(root, item["after"])
            evidence = f'<a href="{path}">截图</a>' if path else ""
            views.append(f'<li>第 {item["step"]} 步 · {_e(item["actual"])} {evidence}</li>')
        items += _details("浏览器独立观察", "<ul>" + "".join(views) + "</ul>")
    return f'<section><h2>开放探索核验</h2>{items}</section>'


def _ux_findings(root: Path, trial: dict) -> str:
    parts = [f'<section><h2>UX 问题核验</h2><p>{_e(trial["case"])} · {_e(UX_VERDICTS[trial["verdict"]])}</p>']
    if trial["verdict"] == "not_triggered":
        parts.append("<p>运行没有执行满足核验条件的操作。</p>")
    for check in trial["checks"]:
        assessment = check.get("agent_assessment") or {}
        details = _table({
            "操作": f'{check["control"]} · 第 {check["step"]} 步',
            "操作前状态": check["before"],
            "Agent 操作前预期": check.get("agent_expectation") or "未记录",
            "正常情况下的预期结果": check["expected"],
            "页面实际结果": check["after"],
            "Agent 对结果的描述": assessment.get("observation", "未记录"),
            "核验结论": UX_VERDICTS[check["verdict"]],
        })
        frames = []
        for key, caption in (("before_screenshot", "操作前"), ("after_screenshot", "操作后")):
            if path := _asset(root, check.get(key) or ""):
                frames.append(f'<figure><a href="{path}"><img src="{path}" loading="lazy" alt="{caption}"></a>'
                              f'<figcaption>{caption}</figcaption></figure>')
        timeline = f'<a href="#action-{_e(check["action_id"])}">查看原始操作与输入</a>'
        parts.append(f'<div>{details}{timeline}<div class="frames">{"".join(frames)}</div></div>')
    if trial["unverified_claims"]:
        parts.append(_details("超出此用例核验范围的观察", _raw(trial["unverified_claims"])))
    return "".join(parts) + "</section>"


def render_html(root: Path, report: dict) -> str:
    config, result, stats = (report[key] for key in ("config", "result", "statistics"))
    benchmark = report["benchmark"] or {}
    checks = {
        "到达目标页": benchmark.get("page", {}).get("destination"),
        "证据可见": benchmark.get("page", {}).get("evidence_visible"),
        "答案匹配": benchmark.get("answer_matches"),
        "完成必要动作": benchmark.get("required_actions_match"),
    }
    environment = report["environment"]
    model = environment["model"]
    project = environment.get("project", {})
    runtime = environment.get("runtime", {})
    viewport = config.get("viewport") or {}
    dirty = {True: "含未提交变更", False: "干净", None: "未记录"}[project.get("dirty")]
    run_details = _table({
        "模型提供方": model.get("provider", "未记录"),
        "请求模型 ID": model.get("requested_id", "未记录"),
        "调用日志中的模型 ID": ", ".join(model["logged_ids"]) or "未记录",
        "模型适配器": model.get("adapter", "未记录"),
        "输出 token 上限": model.get("max_output_tokens", "未记录"),
        "结构化输出": model.get("structured_output", "未记录"),
        "项目版本": project.get("version") or "未记录",
        "Git 提交": project.get("commit") or "未记录",
        "Git 分支": project.get("branch") or "未记录",
        "Git 工作区": dirty,
        "Python": runtime.get("python", "未记录"),
        "Playwright": runtime.get("playwright", "未记录"),
        "操作系统": runtime.get("os", "未记录"),
        "系统架构": runtime.get("architecture", "未记录"),
        "浏览器": runtime.get("browser", "未记录"),
        "窗口模式": {True: "有窗口", False: "无头", None: "未记录"}[runtime.get("headed")],
        "设备和视口": f'{config.get("device", "未记录")} · {viewport.get("width", "—")} × {viewport.get("height", "—")}',
        "模式": config.get("mode", "未记录"),
        "步数上限": config.get("max_steps", "未记录"),
        "运行超时（秒）": config.get("timeout_seconds", "未记录"),
        "模型超时（秒）": config.get("model_timeout_seconds", "未记录"),
        "指针模式": config.get("pointer_mode", "未记录"),
        "触控轨迹 / 随机种子": f'{config.get("touch_motion", "未记录")} / {config.get("touch_seed", "未记录")}',
        "录像": report["recording"]["status"],
        "运行 ID": report["run_id"] or "未记录",
    })
    summary = _table({
        "任务": config.get("task", "—"), "设备": config.get("device", "—"),
        "模型": ", ".join(model["logged_ids"]) or model.get("requested_id", "—"), "状态": result.get("status", "—"),
        "答案": result.get("answer", "—"), "停止原因": result.get("reason", "—"),
        "步数": result.get("steps", "—"), "模型调用": result.get("model_calls", "—"),
        "开始时间": report["started_at"],
    })
    if "passed" in benchmark:
        outcome = "通过" if benchmark.get("passed") else "未通过"
        summary += f"<h3>Benchmark · {outcome}</h3>" + _table({
            label: {True: "通过", False: "未通过", None: "无记录"}[value] for label, value in checks.items()
        })
    videos = "".join(
        f'<video id="video-{index}" controls preload="metadata" src="{_asset(root, video["path"])}"></video>'
        for index, video in enumerate(report["recording"]["videos"])
    )
    if videos:
        videos += "<p>录像跳转根据页面打开时间估算。事件详情保留原始时间戳。</p>"
    else:
        videos = "<p>没有可用录像。运行时使用 <code>--record-input</code> 可保存录像与输入事件。</p>"
    usage = stats["reported_model_usage"]
    metrics = _table({
        "日志覆盖时间": f'{stats["elapsed_ms"] / 1000:.2f} s',
        "模型请求至日志结果": f'{stats["model_observed_ms"] / 1000:.2f} s',
        "浏览器动作耗时合计": f'{stats["browser_action_ms"] / 1000:.2f} s',
        "动作分布": " · ".join(f"{key} × {value}" for key, value in stats["action_counts"].items()) or "—",
        "重复动作提议": stats["repeated_decisions"], "浏览器输入事件": stats["input_events"],
        "已报告的输入 token": usage.get("input_tokens", "未记录"),
        "已报告的输出 token": usage.get("output_tokens", "未记录"),
        "已报告的模型费用（USD）": usage.get("cost_usd", "未记录"),
    })
    links = " · ".join(
        f'<a href="{_asset(root, name)}">{name}</a>'
        for name in ("run-report.json", "agent.jsonl", "actions.jsonl", "inputs.jsonl", "recording.json", "trace.zip",
                     "investigation/index.html")
        if name == "run-report.json" or _asset(root, name)
    )
    return f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>UX-verse · 运行报告</title>
<style>
:root {{ color-scheme: light; font: 16px/1.55 system-ui, sans-serif; color: #17253a; background: #edf1f5; }}
body {{ max-width: 1060px; margin: 32px auto; padding: 0 16px; }}
section {{ background: white; border: 1px solid #ccd5df; border-radius: 12px; padding: 18px; margin: 16px 0; }}
h1,h2,h3 {{ line-height: 1.2; }} h2 {{ margin-top: 0; }}
dl {{ display: grid; grid-template-columns: minmax(8em,auto) 1fr; gap: 6px 16px; }}
dt {{ font-weight: 600; }} dd {{ margin: 0; overflow-wrap: anywhere; }}
details {{ margin: 8px 0; border: 1px solid #ccd5df; border-radius: 8px; padding: 8px 12px; }}
summary,button {{ cursor: pointer; }} summary,time {{ font-variant-numeric: tabular-nums; }}
.frames {{ display: grid; grid-template-columns: repeat(auto-fit,minmax(min(300px,100%),1fr)); gap: 12px; }}
figure {{ margin: 10px 0; }} img,video {{ width: 100%; height: auto; border-radius: 6px; }}
pre {{ overflow: auto; max-height: 24rem; background: #eef3f8; padding: 12px; }}
a {{ color: #125696; }}
</style>
<h1>UX-verse 运行报告</h1>
<section><h2>运行结果</h2>{summary}</section>
{_ux_findings(root, benchmark["ux"]) if "ux" in benchmark else ""}
{_discovery_trial(root, benchmark["discovery"]) if "discovery" in benchmark else ""}
<section><h2>运行环境与版本</h2>{run_details}</section>
<section><h2>完整录像</h2>{videos}</section>
{_attention(root, report["events"])}
<section><h2>操作时间线</h2>{_timeline(root, report)}</section>
<section><h2>统计</h2>{metrics}</section>
<section><h2>原始产物</h2>{links}</section>
<script>
document.addEventListener("click", event => {{
  const button = event.target.closest("button[data-seek]");
  if (!button) return;
  const video = document.getElementById("video-" + button.dataset.video);
  const seek = () => {{
    video.currentTime = Math.min(Number(button.dataset.seek), video.duration);
    video.scrollIntoView({{block: "center"}});
    video.focus();
  }};
  if (Number.isNaN(video.duration)) {{
    video.addEventListener("loadedmetadata", seek, {{once: true}});
    video.load();
  }} else seek();
}});
</script></html>
"""


def write_report(root: Path, benchmark: dict | None = None) -> Path:
    root = root.resolve()
    report = build_report(root, benchmark)
    html = render_html(root, report)
    (root / "run-report.json").write_text(_json(report) + "\n", encoding="utf-8")
    destination = root / "report.html"
    destination.write_text(html, encoding="utf-8")
    return destination


def write_ux_benchmark_report(root: Path, manifest: dict) -> Path:
    root = root.resolve()
    labels = {"generic": "通用 Agent", "personas": "四种 Persona"}
    summary_rows = []
    for cohort, row in manifest["summary"].items():
        cells = (
            labels[cohort], row["runs"], ", ".join(row["valid_findings"]) or "—",
            ", ".join(row["exposed_issues"]) or "—",
            f'{row["issue_runs_confirmed"]}/{row["issue_runs_triggered"]}',
            f'{row["normal_runs_with_false_positives"]}/{row["normal_runs_checked"]}',
            row.get("runs_with_missing_assessment", 0), row.get("runs_with_unresolved_assessment", 0),
            row["not_triggered"], row["unverified_claims"], row["runtime_failures"],
            row["browser_actions"], row["model_calls"],
        )
        summary_rows.append("<tr>" + "".join(f"<td>{_e(cell)}</td>" for cell in cells) + "</tr>")
    trials = []
    for row in manifest["runs"]:
        path = _asset(root, f'{row["folder"]}/report.html')
        proof = f'<a href="{path}">查看运行证据</a>' if path else _e(row.get("error", "—"))
        cells = (row["case"], "预置问题" if row["variant"] == "issues" else "正常",
                 labels[row["cohort"]], row["persona"], row["repeat"],
                 UX_VERDICTS[row["verdict"]], row.get("result", {}).get("status", "—"))
        trials.append("<tr>" + "".join(f"<td>{_e(cell)}</td>" for cell in cells) + f"<td>{proof}</td></tr>")
    (root / "report.json").write_text(_json(manifest) + "\n", encoding="utf-8")
    destination = root / "index.html"
    destination.write_text(f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>UX-verse · Waymark UX 基准</title>
<style>
:root {{ font: 16px/1.55 system-ui,sans-serif; color: #17253a; background: #edf1f5; }}
body {{ max-width: 1150px; margin: 32px auto; padding: 0 16px; }}
section {{ background: white; border: 1px solid #ccd5df; border-radius: 12px; padding: 18px; margin: 16px 0; }}
.table {{ overflow-x: auto; }} table {{ border-collapse: collapse; width: 100%; }}
th,td {{ text-align: left; padding: 8px; border-bottom: 1px solid #ccd5df; }}
th {{ font-size: .9rem; background: #f4f7fa; }} a {{ color: #125696; }}
</style>
<h1>Waymark UX 基准</h1>
<p>已记录 {len(manifest["runs"])} / {manifest["planned_runs"]} 轮。模型 {_e(manifest["model"])} · 每轮最多 {manifest["max_steps"]} 步。</p>
<section><h2>分组结果</h2>
<div class="table"><table><thead><tr><th>分组</th><th>轮次</th><th>有效发现（去重）</th><th>触发的问题</th>
<th>识别／触发轮次</th><th>误报／正常评估轮次</th><th>缺少评估</th><th>待核验</th><th>未触发</th>
<th>未核验观察</th><th>运行失败</th><th>实际操作</th><th>模型调用</th>
</tr></thead><tbody>{''.join(summary_rows)}</tbody></table></div></section>
<section><h2>运行证据</h2><div class="table"><table><thead><tr><th>用例</th><th>版本</th><th>分组</th><th>访客</th>
<th>重复</th><th>核验</th><th>任务状态</th><th>报告</th></tr></thead><tbody>{''.join(trials)}</tbody></table></div></section>
<p><a href="report.json">下载 JSON 结果</a></p></html>""", encoding="utf-8")
    return destination


def write_discovery_report(root: Path, manifest: dict) -> Path:
    root = root.resolve()

    def link(path: str, label: str, fragment: str = "") -> str:
        href = _asset(root, path)
        return f'<a href="{href}{fragment}">{_e(label)}</a>' if href else _e(label)

    labels = {"generic": "通用 Agent", "personas": "四种 Persona"}
    headings = ("分组", "轮次", "任务通过", "页面数", "交互状态数", "遇到的预置问题", "确认的问题",
                "确认轮次", "遇到未识别", "问题版未遇到", "误报／正常核验", "超时", "模型错误", "浏览器／准备错误")
    summary = []
    issue_rows = []
    for cohort, counts in manifest["summary"].items():
        statuses = counts["status_counts"]
        values = (labels[cohort], counts["runs"], counts["tasks_passed"], len(counts["pages"]), len(counts["states"]),
                  ", ".join(counts["encountered"]) or "—", ", ".join(counts["confirmed"]) or "—",
                  counts["confirmed_runs"], counts["encountered_unreported"], counts["not_encountered"],
                  f'{counts["false_positive_runs"]}/{counts["normal_checked_runs"]}', statuses.get("timeout", 0),
                  statuses.get("model_error", 0), statuses.get("browser_error", 0) + statuses.get("setup_error", 0))
        summary.append("<tr>" + "".join(f"<td>{_e(value)}</td>" for value in values) + "</tr>")
        for issue, outcomes in counts["issue_outcomes"].items():
            items = (issue, labels[cohort], outcomes["runs"], outcomes["confirmed"],
                     outcomes["encountered_unreported"], outcomes["not_encountered"], outcomes["other"])
            issue_rows.append("<tr>" + "".join(f"<td>{_e(value)}</td>" for value in items) + "</tr>")

    findings = []
    for group in manifest["findings"]:
        body = ""
        if group.get("reproduction"):
            body += _table({"复现步骤": group["reproduction"], "正常结果": group["expected"]})
        baseline = group.get("normal_reference")
        if baseline:
            body += f'<p>{link(baseline["folder"] + "/" + baseline["screenshot"], "正常版参照截图")}</p>'
        for item in group["evidence"]:
            folder = item["folder"]
            heading = f'{item["task"]} · {labels[item["cohort"]]} · {item["role"]} · 第 {item["step"]} 步'
            evidence = [link(folder + "/report.html", "本轮报告")]
            if item["action_id"]:
                evidence.append(link(folder + "/report.html", "原始操作", "#action-" + _e(item["action_id"])))
            if item["before"]:
                evidence.append(link(folder + "/" + item["before"], "操作前"))
            if item["after"]:
                evidence.append(link(folder + "/" + item["after"], "观察截图"))
            steps = "".join(f'<li>{_e(step["page"])} · {_e(step["action"]["type"])} · '
                            f'{link(folder + "/" + step["screenshot"], "截图")}</li>' for step in item["steps"])
            content = _table({"Agent 观察": item["observation"], "页面实际结果": item.get("actual") or "待复核"})
            body += _details(heading, content + "<p>" + " · ".join(evidence) + f"</p><ol>{steps}</ol>")
        title = f'{DISCOVERY_STATES[group["status"]]} · {group["title"]} · {len(group["evidence"])} 条证据'
        findings.append(_details(title, body))

    trials = []
    for row in manifest["runs"]:
        values = (row["task"], row["variant"], labels[row["cohort"]], row["persona"],
                  DISCOVERY_STATES[row["issue_status"]], row.get("result", {}).get("status", "setup_error"),
                  "通过" if row.get("task_check", {}).get("passed") else "未通过")
        details = link(row["folder"] + "/report.html", "查看证据") if not row.get("error") else _e(row["error"])
        trials.append("<tr>" + "".join(f"<td>{_e(value)}</td>" for value in values) + f"<td>{details}</td></tr>")

    (root / "report.json").write_text(_json(manifest) + "\n", encoding="utf-8")
    destination = root / "index.html"
    destination.write_text(f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>UX-verse · 开放探索对照</title><style>
:root {{ font: 16px/1.55 system-ui,sans-serif; color: #17253a; background: #edf1f5; }}
body {{ max-width: 1150px; margin: 32px auto; padding: 0 16px; }}
section,details {{ background: white; border: 1px solid #ccd5df; border-radius: 10px; padding: 14px; margin: 12px 0; }}
.table {{ overflow-x: auto; }} table {{ border-collapse: collapse; width: 100%; }}
th,td {{ text-align: left; padding: 8px; border-bottom: 1px solid #ccd5df; }}
th {{ font-size: .9rem; background: #f4f7fa; }} summary {{ cursor: pointer; }} a {{ color: #125696; }}
dt {{ font-weight: 600; }} dd {{ margin: 0 0 6px; }}
</style><h1>Waymark 开放探索对照</h1>
<p>{len(manifest["runs"])} / {manifest["planned_runs"]} 轮 · {_e(manifest["model"])} · 每轮 {manifest["max_steps"]} 步、每次模型调用 {manifest["max_output_tokens"]} 输出 token 上限</p>
<section><h2>覆盖与识别</h2><div class="table"><table><thead><tr>{''.join(f'<th>{_e(h)}</th>' for h in headings)}</tr></thead>
<tbody>{''.join(summary)}</tbody></table></div>
{_details("各组实际到达的页面与状态", _raw({cohort: {k: row[k] for k in ('pages', 'states')} for cohort, row in manifest['summary'].items()}))}
</section><section><h2>预置问题逐项覆盖</h2><div class="table"><table><thead><tr>
<th>问题</th><th>分组</th><th>问题版轮次</th><th>确认发现</th><th>遇到未识别</th><th>未遇到</th><th>其他结果</th>
</tr></thead><tbody>{''.join(issue_rows)}</tbody></table></div></section>
<section><h2>问题清单</h2>{''.join(findings) or '<p>尚无 Agent 提出的问题。</p>'}</section>
<section><h2>逐轮证据</h2><div class="table"><table><thead><tr><th>任务</th><th>版本</th><th>分组</th><th>角色</th>
<th>问题状态</th><th>运行状态</th><th>任务验收</th><th>证据</th></tr></thead><tbody>{''.join(trials)}</tbody></table></div></section>
<p><a href="report.json">下载 JSON 结果</a></p></html>""", encoding="utf-8")
    return destination


def write_diagnostics_report(root: Path, manifest: dict) -> Path:
    root = root.resolve()
    groups = {"saved": "收藏复盘", "home": "停车 · 从首页出发", "detail": "停车 · 从详情页出发"}
    verdicts = {"none": "无明确问题", "uncertain": "证据不足", "confirmed": "确认发现", "false_positive": "误报",
                "needs_review": "待人工复核", "model_error": "模型错误"}
    headers = ("分组", "问题版轮次", "到达详情页", "触发／遇到", "Agent 识别", "复盘识别", "补回",
               "正常版误报／核验", "正常版待复核轮次", "复盘模型错误")
    summaries = []
    for group, counts in manifest["summary"].items():
        values = (groups[group], counts["seeded_runs"], counts["target_reached"] if group != "saved" else "—",
                  counts["triggered"], counts["initial_detected"], counts["review_confirmed"], counts["recovered"],
                  f'{counts["false_positives"]}/{counts["normal_checked"]}', counts["normal_pending"], counts["review_errors"])
        summaries.append("<tr>" + "".join(f"<td>{_e(value)}</td>" for value in values) + "</tr>")

    trials = []
    for trial in manifest["trials"]:
        folder = trial["folder"]
        label = f'{groups[trial["group"]]} · {"正常版" if trial["variant"] == "normal" else "问题版"} · {folder}'
        details = _table({
            "遇到问题": "是" if trial["issues_encountered"] else "否",
            "Agent 识别": "是" if trial["initial_detected"] else "否",
            "复盘补回": "是" if trial["recovered"] else "否",
            "Agent 状态": trial["explorer_status"],
        })
        if trial.get("run_report") and (report := _asset(root, f'{folder}/{trial["run_report"]}')):
            details += f'<p><a href="{report}">原始操作时间线</a></p>'
        for review in trial["reviews"]:
            claim = review.get("review") or {}
            title = f'第 {review["focus_step"]} 步 · {verdicts[review["verdict"]]}'
            body = _table({"复盘判断": claim.get("observation") or review.get("error"),
                           "对象": claim.get("target") or "—",
                           "独立核验": (review.get("proof") or {}).get("actual", "—")})
            frames = []
            for index, filename in enumerate(review["frames"]):
                if url := _asset(root, f"{folder}/{filename}"):
                    caption = ("操作前", "操作后")[index] if review["mode"] == "click" else ("到达页面", "最后一帧")[index]
                    if filename == review.get("evidence"):
                        caption += " · 复盘引用"
                    frames.append(f'<figure><a href="{url}"><img loading="lazy" src="{url}" alt="{caption}"></a>'
                                  f'<figcaption>{caption}</figcaption></figure>')
            details += _details(title, body + '<div class="frames">' + "".join(frames) + "</div>")
        if not trial["reviews"]:
            details += "<p>本轮没有可复盘的点击。</p>"
        trials.append(_details(label, details))

    (root / "report.json").write_text(_json(manifest) + "\n", encoding="utf-8")
    destination = root / "index.html"
    destination.write_text(f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>UX-verse · 路径诊断与独立复盘</title><style>
:root {{ font: 16px/1.5 system-ui,sans-serif; color: #17253a; background: #edf1f5; }}
body {{ max-width: 1150px; margin: 32px auto; padding: 0 16px; }}
section,details {{ background: white; border: 1px solid #ccd5df; border-radius: 10px; padding: 14px; margin: 12px 0; }}
.table {{ overflow-x: auto; }} table {{ border-collapse: collapse; width: 100%; }}
th,td {{ text-align: left; padding: 8px; border-bottom: 1px solid #ccd5df; }}
.frames {{ display: grid; grid-template-columns: repeat(auto-fit,minmax(min(280px,100%),1fr)); gap: 12px; }}
figure {{ margin: 0; }} img {{ width: 100%; border-radius: 6px; }}
summary {{ cursor: pointer; }} a {{ color: #125696; }} dt {{ font-weight: 600; }} dd {{ margin: 0 0 6px; }}
</style><h1>Waymark 路径诊断与独立复盘</h1>
<p>{len(manifest["trials"])} / {manifest["planned_runs"]} 轮 · 复盘模型 {_e(manifest["review_model"])}</p>
<section><h2>覆盖与识别</h2><div class="table"><table><thead><tr>{''.join(f'<th>{h}</th>' for h in headers)}</tr></thead>
<tbody>{''.join(summaries)}</tbody></table></div></section>
<section><h2>逐轮判断与截图</h2>{''.join(trials)}</section><p><a href="report.json">下载 JSON 结果</a></p></html>""",
                           encoding="utf-8")
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    args = parser.parse_args()
    existing = args.run_directory / "run-report.json"
    benchmark = json.loads(existing.read_text(encoding="utf-8")).get("benchmark") if existing.is_file() else None
    print(write_report(args.run_directory, benchmark))


if __name__ == "__main__":
    main()
