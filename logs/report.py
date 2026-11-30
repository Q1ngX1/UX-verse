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
        timeline.append((elapsed, _details(label, body)))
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
    if benchmark:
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    args = parser.parse_args()
    existing = args.run_directory / "run-report.json"
    benchmark = json.loads(existing.read_text(encoding="utf-8")).get("benchmark") if existing.is_file() else None
    print(write_report(args.run_directory, benchmark))


if __name__ == "__main__":
    main()
