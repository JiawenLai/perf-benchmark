"""Render the six-tool Ollama comparison from preserved native evidence.

This is a report renderer, not a metric calculator. Means and percentiles come
from each tool's original report, with the comparison adapters' unit conversion.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import shlex


REPO = Path(__file__).resolve().parents[1]
DEFAULT_EVIDENCE = REPO / "benchmarks/reports/ollama-cross-tool-2026-10-13"
DEFAULT_OUTPUT = REPO / "docs/research/ollama-six-tool-1k-256-2026-10-13.md"
TOOLS = ("evalscope", "vllm", "guidellm", "aiperf", "aisbench", "ours")
LABELS = {
    "evalscope": "EvalScope", "vllm": "vLLM", "guidellm": "GuideLLM",
    "aiperf": "AIPerf", "aisbench": "AISBench", "ours": "perf-benchmark",
}
CONCURRENCIES = (1, 2, 4, 8)


def read_json(path: Path) -> object:
    return json.loads(path.read_text())


def link(path: Path, label: str | None = None) -> str:
    return f"[{label or path.name}](<{path.resolve()}>)"


def number(value: object, digits: int = 3) -> str:
    if not isinstance(value, (float, int)) or not math.isfinite(value):
        return "不可用"
    return str(value) if isinstance(value, int) else f"{value:.{digits}f}"


def table(headers: list[str], rows: list[list[object]]) -> str:
    def escape(item: object) -> str:
        return str(item).replace("|", "\\|").replace("\n", " ")
    return "\n".join([
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
        *("| " + " | ".join(escape(item) for item in row) + " |" for row in rows),
    ])


def counts(tool: str, native: dict) -> dict:
    if tool in {"evalscope", "aisbench"}:
        return {
            "submitted": native.get("requests_total"),
            "succeeded": native.get("requests_succeeded"),
            "failed": native.get("requests_failed"),
            "input_tokens": native.get("input_tokens_total"),
            "output_tokens": native.get("output_tokens_total"),
        }
    return native.get("counts", {})


def metric(tool: str, native: dict, name: str, statistic: str = "mean") -> object:
    if tool in {"evalscope", "aisbench"}:
        if name in {"e2e_ms", "ttft_ms", "tpot_ms", "itl_ms"}:
            return native.get(name.removesuffix("_ms") + "_" + statistic + "_ms")
        return native.get({
            "request_throughput": "request_throughput_rps",
            "output_token_throughput": "output_token_throughput_tps",
            "duration": "duration_s",
        }[name])
    item = native.get("metrics", {}).get(name)
    if name == "duration":
        if tool == "ours":
            return native.get("metrics", {}).get("benchmark_duration", {}).get("value")
        window = native.get("metrics", {}).get("e2e_ms", {}).get("window", {})
        if tool == "guidellm":
            start, end = window.get("start"), window.get("end")
            return end - start if isinstance(start, (int, float)) and isinstance(end, (int, float)) else None
        return window.get("duration_seconds")
    if item is None or item.get("availability") == "unavailable":
        return None
    if statistic == "mean":
        return item.get("value")
    if tool == "ours":
        return item.get("stats", {}).get(statistic)
    native_stats = item.get("native_statistics", {})
    if tool == "guidellm":
        value = native_stats.get("percentiles", {}).get(statistic)
        return value * item["scale_to_comparison_unit"] if isinstance(value, (int, float)) else None
    if tool == "vllm":
        suffix = {"e2e_ms": "e2el_ms", "ttft_ms": "ttft_ms", "tpot_ms": "tpot_ms", "itl_ms": "itl_ms"}[name]
        return native_stats.get(statistic + "_" + suffix)
    return native_stats.get(statistic)


def relative_difference(actual: object, reference: object) -> float | None:
    if not isinstance(actual, (float, int)) or not isinstance(reference, (float, int)) or reference == 0:
        return None
    result = (actual / reference - 1) * 100
    return result if math.isfinite(result) else None


def percent(value: float | None) -> str:
    return f"{value:+.2f}%" if value is not None else "不可用"


def payload_audit(directory: Path, prompts: list[str], limit: int) -> dict | None:
    path = directory / "artifacts/profile_export_raw.jsonl"
    if not path.exists():
        return None
    records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    actual_prompts = []
    valid_parameters = 0
    reasoning_frames = 0
    for record in records:
        body = record.get("payload", {})
        messages = body.get("messages", [])
        actual_prompts.extend(message["content"] for message in messages if message.get("role") == "user" and isinstance(message.get("content"), str))
        valid_parameters += bool(body.get("reasoning_effort") == "none" and body.get("temperature") == 0 and body.get("max_tokens") == limit)
        for response in record.get("responses", []):
            for packet in response.get("packets", []):
                value = packet.get("value", "")
                if packet.get("name") != "data" or value == "[DONE]":
                    continue
                frame = json.loads(value)
                for choice in frame.get("choices", []):
                    delta = choice.get("delta", {})
                    reasoning_frames += bool(delta.get("reasoning") or delta.get("reasoning_content"))
    return {
        "records": len(records), "exact_parameter_records": valid_parameters,
        "same_prompt_multiset": Counter(actual_prompts) == Counter(prompts),
        "reasoning_frames": reasoning_frames,
    }


def request_usage_audit(tool: str, directory: Path, expected_count: int, input_tokens: int, output_tokens: int) -> dict:
    """Read per-request usage facts, never substitute aggregate token totals."""
    if tool == "evalscope":
        source = directory / "native_request_facts.json"
        records = read_json(source)
        pairs = [(row.get("prompt_tokens"), row.get("completion_tokens")) for row in records]
        boundary = "原生 SQLite 逐请求 usage 导出；未保存原始 SSE"
    elif tool == "aisbench":
        sources = list(directory.glob("native/**/performances/mock-chat/fixed-prompt_details.jsonl"))
        if len(sources) != 1:
            raise ValueError(f"{directory.name}: expected one native AISBench details file, got {len(sources)}")
        source = sources[0]
        records = [json.loads(line) for line in source.read_text().splitlines() if line.strip()]
        pairs = [(row.get("input_tokens"), row.get("output_tokens")) for row in records]
        boundary = "原生逐请求 details token 字段；mock-chat/fixed-prompt 仅为结果分组标签"
    elif tool == "guidellm":
        source = directory / "benchmarks.json"
        records = read_json(source)["benchmarks"][0]["requests"]["successful"]
        pairs = [(row.get("input_metrics", {}).get("text_tokens"), row.get("output_metrics", {}).get("text_tokens")) for row in records]
        boundary = "原生请求对象 input/output_metrics，formatter 优先解析 server usage；未保存原始 SSE"
    elif tool == "aiperf":
        source = directory / "artifacts/profile_export_raw.jsonl"
        records = [json.loads(line) for line in source.read_text().splitlines() if line.strip()]
        pairs = []
        for row in records:
            usages = []
            for response in row.get("responses", []):
                for packet in response.get("packets", []):
                    if packet.get("name") != "data" or packet.get("value") == "[DONE]":
                        continue
                    parsed = json.loads(packet["value"])
                    if parsed.get("usage"):
                        usages.append(parsed["usage"])
            usage = usages[-1] if usages else {}
            pairs.append((usage.get("prompt_tokens"), usage.get("completion_tokens")))
        boundary = "保存的原始 SSE 最终 usage；没有以本地 tokenizer 或上限替代"
    elif tool == "vllm":
        source = directory / "request_outputs.json"
        records = [row for row in read_json(source) if row["phase"] == "measurement"]
        pairs = [(row.get("prompt_len"), row.get("output_tokens")) for row in records]
        boundary = "原生 RequestFuncOutput；Chat transport 收到 usage 时覆盖 prompt_len/output_tokens，readiness 单独排除；未保存原始 SSE"
    elif tool == "ours":
        source = directory / "per-request.json"
        records = read_json(source)
        pairs = [(row.get("usage", {}).get("prompt_tokens"), row.get("usage", {}).get("completion_tokens")) for row in records]
        boundary = "正式 SQLite/ResultReader 逐 Turn 服务 usage，另做独立事实复算"
    else:
        raise ValueError(f"Unsupported tool: {tool}")
    inputs = [value for value, _ in pairs if isinstance(value, (int, float)) and math.isfinite(value)]
    outputs = [value for _, value in pairs if isinstance(value, (int, float)) and math.isfinite(value)]
    anomalies = sum(prompt != input_tokens or completion != output_tokens for prompt, completion in pairs)
    result = {
        "count": len(pairs), "expected_count": expected_count,
        "input_min": min(inputs) if inputs else None, "input_max": max(inputs) if inputs else None,
        "output_min": min(outputs) if outputs else None, "output_max": max(outputs) if outputs else None,
        "anomalies": anomalies, "input_sum": sum(inputs), "output_sum": sum(outputs),
        "passed": len(pairs) == expected_count and anomalies == 0,
        "source": source, "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "boundary": boundary,
    }
    if tool == "guidellm":
        events = []
        for row in records:
            timings = row.get("info", {}).get("timings", {})
            start, end = timings.get("request_start"), timings.get("request_end")
            if isinstance(start, (float, int)) and isinstance(end, (float, int)):
                events.extend(((start, 1), (end, -1)))
        active = peak = 0
        for _, change in sorted(events):
            active += change
            peak = max(peak, active)
        result["request_interval_peak_concurrency"] = peak if events else None
    return result


def load_cases(evidence: Path, allow_incomplete: bool) -> tuple[dict, list[dict]]:
    runs = evidence / "runs"
    results_file = runs / "experiment-results.json"
    results = read_json(results_file) if results_file.exists() else []
    cases = {}
    for item in results:
        directory = runs / item["id"]
        manifest_path = directory / "run-manifest.json"
        manifest = read_json(manifest_path) if manifest_path.exists() else item
        cases[(manifest["tool"], manifest["concurrency"])] = {
            "manifest": manifest, "directory": directory,
            "normalized": read_json(directory / "normalized.json") if (directory / "normalized.json").exists() else {},
        }
    absent = [f"{tool}-c{concurrency}" for concurrency in CONCURRENCIES for tool in TOOLS
              if (tool, concurrency) not in cases or cases[(tool, concurrency)]["manifest"].get("status") != "completed"]
    if absent and not allow_incomplete:
        raise ValueError("Experiment is incomplete or has invalid selected attempts: " + ", ".join(absent))
    selected_ids = {case["manifest"]["id"] for case in cases.values()}
    excluded = []
    for manifest_path in sorted(runs.glob("*/run-manifest.json")):
        manifest = read_json(manifest_path)
        if manifest["id"] not in selected_ids:
            excluded.append(manifest | {"directory": manifest_path.parent})
    return cases, excluded


def render(evidence: Path, output: Path, allow_incomplete: bool = False) -> str:
    workload = read_json(evidence / "workload/workload-manifest.json")
    prompts = read_json(evidence / "workload/prompts.json")
    tokenizer = read_json(evidence / "metadata/tokenizer-manifest.json")
    backend_file = evidence / "metadata/backend-manifest.json"
    backend = read_json(backend_file) if backend_file.exists() else {}
    cases, excluded = load_cases(evidence, allow_incomplete)
    completed = [case for case in cases.values() if case["manifest"].get("status") == "completed"]
    failures = [case for case in cases.values() if case["manifest"].get("status") == "failed"]
    usage_audits = {}
    for case in cases.values():
        manifest = case["manifest"]
        if manifest.get("status") != "completed":
            continue
        if manifest.get("corpus_sha256") != workload["prompts_sha256"]:
            raise ValueError(f"{manifest['id']}: selected run used a different corpus")
        cohort = counts(manifest["tool"], case["normalized"])
        if cohort.get("submitted") != workload["requests"] or cohort.get("succeeded") != workload["requests"]:
            raise ValueError(f"{manifest['id']}: selected native result does not cover the whole request cohort")
        if manifest.get("input_target_matches_native_total") is not True or manifest.get("output_target_matches_native_total") is not True:
            raise ValueError(f"{manifest['id']}: preserved target-token checks are missing or failed")
        if cohort.get("input_tokens") != workload["requests"] * workload["input_tokens_target_server_usage"] or cohort.get("output_tokens") != workload["requests"] * workload["output_tokens_target"]:
            raise ValueError(f"{manifest['id']}: actual native token totals do not match the 1K/256 workload")
        audit = request_usage_audit(manifest["tool"], case["directory"], workload["requests"],
                                    workload["input_tokens_target_server_usage"], workload["output_tokens_target"])
        usage_audits[(manifest["tool"], manifest["concurrency"])] = audit
        if not audit["passed"] or audit["input_sum"] != cohort["input_tokens"] or audit["output_sum"] != cohort["output_tokens"]:
            raise ValueError(f"{manifest['id']}: per-request usage does not match the workload/native totals: {audit}")
        if manifest["tool"] == "aiperf":
            audit = payload_audit(case["directory"], prompts, workload["output_tokens_target"])
            if not audit or audit["records"] != workload["requests"] or audit["exact_parameter_records"] != workload["requests"] or not audit["same_prompt_multiset"] or audit["reasoning_frames"]:
                raise ValueError(f"{manifest['id']}: raw AIPerf payload/response does not match the common workload: {audit}")
    exact_counts = sum(counts(case["manifest"]["tool"], case["normalized"]).get("input_tokens") == workload["requests"] * workload["input_tokens_target_server_usage"]
                       and counts(case["manifest"]["tool"], case["normalized"]).get("output_tokens") == workload["requests"] * workload["output_tokens_target"]
                       for case in completed)
    facts = []
    for concurrency in CONCURRENCIES:
        case = cases.get(("ours", concurrency))
        if case and (case["directory"] / "fact-validation.json").exists():
            value = read_json(case["directory"] / "fact-validation.json")
            facts.append((concurrency, case, value))
    lines = [
        "# Ollama 六工具实测：随机 1K 输入、256 输出、并发 1/2/4/8",
        "",
        f"实际完成 {len(completed)}/24 组，失败 {len(failures)} 组；完成组中 {exact_counts} 组的服务 usage 总量与 1K/256 目标一致。"
        "下表保留各工具原生统计，不把不同时间运行的服务延迟强行调整成一致。",
        "",
        "Git 保留本报告、[精简结果摘要](evidence/ollama-six-tool-1k-256-2026-10-13.json)和重跑代码；"
        "原始日志、SQLite / Parquet、工具原生报告及完整运行目录只保留在本地。"
        "本文指向 `benchmarks/reports/` 的原始证据链接仅在拥有对应本地文件时可访问，重新运行可生成新的原始证据。",
        "",
        "## 实测条件",
        "",
        f"模型 `qwen3.5:0.8b`，OpenAI-compatible Chat endpoint `http://127.0.0.1:11434/v1/chat/completions`。"
        f"每组 {workload['requests']} 个请求，使用同一组 {workload['unique_prompts']} 条随机且互不相同的文本，seed `{workload['seed']}`。"
        "各组依次运行，组内采用指定并发；没有让六个工具同时争抢服务。",
        "",
        f"这里 1K 指服务端 `usage.prompt_tokens={workload['input_tokens_target_server_usage']}`："
        f"正文实际 tokenizer 长度为 `{workload['body_tokens']}`，加上校准得到的 {workload['chat_overhead_from_preflight']} 个 Chat 模板 token。"
        f"输出请求上限为 {workload['output_tokens_target']} token，统计总量使用实际服务 usage；不会把请求上限充当实际输出数。"
        f"工作集 SHA-256：`{workload['prompts_sha256']}`。"
        "文本包含要求连续生成长编号列表的指令，以实际检验 256 输出目标。",
        "",
        f"共同请求参数是 `max_tokens:{workload['output_tokens_target']}`、`temperature:{workload['temperature']}`、"
        f"`reasoning_effort:'{workload['reasoning_effort']}'`、`stream:true`、`stream_options.include_usage:true`。"
        "原始 Hello/32 示例用于服务探测；正式对照关闭思考，以避免 reasoning-only 输出改变首 token 与正文计时口径。"
        "Ollama 对 `max_completion_tokens` 的支持情况和探测证据以运行环境记录为准；正式请求显式使用 `max_tokens`。",
        "",
        f"工作集：{link(evidence / 'workload/prompts.json')}；校准：{link(evidence / 'workload/calibration.json')}；"
        f"条件及哈希：{link(evidence / 'workload/workload-manifest.json')}。",
        "",
        f"部署模型 digest：`{tokenizer['model_digest']}`；量化 `{tokenizer['model_details']['quantization_level']}`。"
        f"该本地标签的 parent_model 为 `{tokenizer['model_details']['parent_model']}`，"
        f"实际家族 `{tokenizer['model_details']['family']}`、参数量 `{tokenizer['model_details']['parameter_size']}`，"
        f"部署模板为 `{tokenizer['ollama_template']}`；这些结果对应当前自定义模型标签。"
        f"Tokenizer 使用 [Qwen/Qwen3.5-0.8B 固定版本]({tokenizer['official_source']})，revision `{tokenizer['hf_revision']}`。"
        f"完整词表、added tokens、merges 与部署 GGUF 的验证记录见 {link(evidence / 'metadata/tokenizer-manifest.json')}。"
        "客户端正文编码不包含服务端 Chat 模板，正式 token 总量仍以服务 usage 为准。",
        "",
    ]
    if backend:
        lines += [f"服务容器、版本、CPU/GPU 及环境变量的实际记录：{link(backend_file)}。", "",
                  "```json", json.dumps(backend, ensure_ascii=False, indent=2), "```", ""]
    else:
        lines += ["尚未保存独立的容器版本/环境变量证据；本报告不推断该服务的 GPU 或运行参数。", ""]
    source_file = evidence / "metadata/tool-source-manifest.json"
    if source_file.is_file():
        sources = read_json(source_file)
        source_rows = [[
            LABELS[row["tool"]], f"[GitHub]({row['github']})",
            row["git_head"] or "源码快照无 Git HEAD",
            len(row["tracked_dirty_paths"]) if row["tracked_dirty_paths"] is not None else "不可用",
            len(row["key_source_files_sha256"]),
        ] for row in sources["tools"]]
        lines += ["工具源码身份见 " + link(source_file) + "，包含项目 GitHub 地址、可用的 Git HEAD、"
                  "工作区状态及内容哈希。EvalScope/AISBench 的入口、HTTP 和指标文件哈希是实测结束后的本地快照；"
                  "其余工具逐次启动的源码身份保存在 command.json。实测没有修改上游源码，"
                  "Git HEAD 不能代表未提交文件的内容。", "",
                  table(["工具", "项目", "本地 HEAD", "已跟踪改动数", "另存关键文件哈希数"], source_rows), ""]
    times = sorted(case["manifest"].get("started_at") for case in cases.values() if case["manifest"].get("started_at"))
    finishes = sorted(case["manifest"].get("finished_at") for case in cases.values() if case["manifest"].get("finished_at"))
    if times and finishes:
        lines += [f"保存的实际运行时间范围：`{times[0]}` 至 `{finishes[-1]}`，均按 manifest 原始时区表示。", ""]
    for concurrency in CONCURRENCIES:
        lines += [f"## 并发 {concurrency} 的结果", "",
                  "吞吐、计数与原生统计窗口：", ""]
        count_rows, latency_rows = [], []
        for tool in TOOLS:
            case = cases.get((tool, concurrency))
            if not case:
                count_rows.append([LABELS[tool], "待运行", *("不可用" for _ in range(10))])
                latency_rows.append([LABELS[tool], *("不可用" for _ in range(8))])
                continue
            native, manifest = case["normalized"], case["manifest"]
            cohort = counts(tool, native)
            audit = usage_audits.get((tool, concurrency))
            per_request_tokens = [
                number(audit[f"{kind}_min"], 0)
                if audit[f"{kind}_min"] == audit[f"{kind}_max"]
                else f"{number(audit[f'{kind}_min'], 0)} 至 {number(audit[f'{kind}_max'], 0)}"
                for kind in ("input", "output")
            ] if audit else ["不可用", "不可用"]
            count_rows.append([
                LABELS[tool], manifest["status"], number(cohort.get("submitted"), 0), number(cohort.get("succeeded"), 0),
                number(cohort.get("failed"), 0), *per_request_tokens,
                number(cohort.get("input_tokens"), 0), number(cohort.get("output_tokens"), 0),
                number(metric(tool, native, "duration")), number(metric(tool, native, "request_throughput"), 6),
                number(metric(tool, native, "output_token_throughput")),
            ])
            latency_rows.append([LABELS[tool], *(
                number(metric(tool, native, name, statistic))
                for name in ("ttft_ms", "tpot_ms", "itl_ms", "e2e_ms") for statistic in ("mean", "p99")
            )])
        lines += ["每请求输入/输出来自逐条服务 usage 核验；token 总量是本组已记录请求的合计。"
                  "完整8条请求即输入1024×8=8192、输出256×8=2048，单条请求仍为1K/256。", "",
                  table(["工具", "状态", "提交", "成功", "失败", "每请求输入 token", "每请求输出 token", "输入 token 总量", "输出 token 总量", "窗口秒", "请求/s", "输出 token/s"], count_rows),
                  "", "延迟单位全部为毫秒；P99 保留原生分位数算法，8 个请求不能形成稳定的尾延迟估计。", "",
                  table(["工具", "TTFT mean", "TTFT P99", "TPOT mean", "TPOT P99", "ITL mean", "ITL P99", "E2E mean", "E2E P99"], latency_rows), ""]
        ours_case = cases.get(("ours", concurrency))
        if ours_case and ours_case["manifest"].get("status") == "completed":
            ours_native = ours_case["normalized"]
            comparison_rows = []
            ranges = {name: [] for name in ("request_throughput", "output_token_throughput", "ttft_ms", "e2e_ms", "tpot_ms")}
            for tool in TOOLS[:-1]:
                reference_case = cases.get((tool, concurrency))
                if not reference_case or reference_case["manifest"].get("status") != "completed":
                    continue
                reference = reference_case["normalized"]
                changes = {}
                for name in ranges:
                    ours_name = "time_to_last_output_ms" if tool == "aiperf" and name == "e2e_ms" else name
                    value = relative_difference(metric("ours", ours_native, ours_name), metric(tool, reference, name))
                    changes[name] = value
                    if value is not None and not (tool == "guidellm" and name == "output_token_throughput"):
                        ranges[name].append(value)
                qualification = {
                    "evalscope": "首 qualifying chunk/usage 收尾与我们存在解析边界差异",
                    "vllm": "首 choices/末 content-or-usage；我们完整收尾，TPOT 末点略不同",
                    "guidellm": "输出吞吐是原生 token 时间线均值，此列仅数值差异、不进入范围；TPOT token 加权，本次每请求256 token",
                    "aiperf": "E2E 采用我们 time_to_last_output 与其 last-content 端点对齐；TPOT first-chunk token 分母语义保留",
                    "aisbench": "首响应事件、完整响应计时；最终空内容/usage 可能影响原生事件间隔",
                }[tool]
                comparison_rows.append([LABELS[tool], *(percent(changes[name]) for name in ranges), qualification])
            lines += ["与各有效参照工具的实际均值差异：`(我们 / 参照 - 1) × 100%`。"
                      "吞吐正值表示我们读到的吞吐更高，延迟正值表示我们读到的延迟更长；全部有效参照均列出，不挑最近结果。", "",
                      table(["参照", "请求/s 差异", "输出 token/s 差异", "TTFT 差异", "E2E 差异", "TPOT 差异", "口径说明"], comparison_rows), ""]
            range_rows = []
            for name, label in (("request_throughput", "请求吞吐"), ("output_token_throughput", "输出吞吐"),
                                ("ttft_ms", "TTFT"), ("e2e_ms", "E2E"), ("tpot_ms", "TPOT")):
                values = ranges[name]
                range_rows.append([label, len(values), f"{percent(min(values))} 至 {percent(max(values))}" if values else "不可用"])
            lines += [table(["指标", "数值参照数量（见口径限制）", "实际相对差异范围"], range_rows), "",
                      "范围保留上述计时边界限制；未设置或宣称跨真实服务延迟 5% 一致门槛。"
                      "这些单次运行的实际差异应与请求计数、usage 严格一致和独立事实公式核验分开判断。", ""]
        for tool in TOOLS:
            case = cases.get((tool, concurrency))
            if case:
                directory = case["directory"]
                lines += [f"- {LABELS[tool]}：{link(directory / 'run-manifest.json', '实际运行记录')}、"
                          f"{link(directory / 'normalized.json', '原生结果及单位映射')}、"
                          f"{link(directory / 'harness-command.json', '执行 argv')}。"]
        lines.append("")
    lines += ["## 指标口径与准确性核验", "",
              "请求数、成功/失败数、实际 usage 是严格计数对照。TTFT/TPOT/ITL/E2E 的绝对值来自不同时间的真实服务运行，"
              "可能受模型加载、排队、CPU 调度、缓存及服务输出波动影响，本次未逐项归因；"
              "本次没有同步时钟下相同响应的确定性 oracle，"
              "因此仅凭跨工具相近或不同的延迟，不能判定某个工具计时正确或错误。", "",
              "perf-benchmark E2E 截止完整响应收尾；AIPerf 截止最后非空输出，vLLM Chat 的 E2EL 截止最后解析到的内容或 usage，"
              "GuideLLM 是 request_end-request_start。EvalScope/AISBench 的首事件及流间隔仍按各自解析规则。"
              "部署配置含 draft_num_predict=2，实测输出事件数与256 token不等；"
              "事件可包含多个 token，具体成因未通过服务内部 trace 验证。ITL 是事件间隔，不能当成逐 token 间隔。", "",
              "GuideLLM 的 output_tokens_per_second 是其原生 token 时间线速率分布均值，未导出精确时间线端点；"
              "不能直接用 token 总量 / 表中整体窗口代替它。GuideLLM 未导出可比的 pooled 内容事件 ITL，表中明确为不可用。"
              "我们使用离散分位数及样本标准差；部分工具使用线性分位数/总体标准差，P99 不强制一致。", ""]
    usage_rows = []
    for concurrency in CONCURRENCIES:
        for tool in TOOLS:
            audit = usage_audits.get((tool, concurrency))
            if not audit:
                continue
            usage_rows.append([concurrency, LABELS[tool], audit["count"],
                               f"{number(audit['input_min'], 0)} / {number(audit['input_max'], 0)}",
                               f"{number(audit['output_min'], 0)} / {number(audit['output_max'], 0)}",
                               audit["anomalies"], link(audit["source"], "逐请求原始来源"),
                               audit["source_sha256"], audit["boundary"]])
    lines += ["逐请求 usage 核验同时要求每组 8 条、每条输入1024/输出256、逐行合计等于原生报告总量；"
              "不只验证8192/2048汇总值。下面列出读取到的逐请求最小/最大值、异常行数及来源边界。", "",
              table(["并发", "工具", "逐请求行数", "输入 min/max", "输出 min/max", "异常行数", "来源", "来源 SHA-256", "证据边界"], usage_rows), "",
              "AISBench 的原生目录名 mock-chat/fixed-prompt 是适配脚本保留的性能分组标签；"
              "本实验的实际 endpoint/model 始终以 manifest/config 为准，是11434的 qwen3.5:0.8b真实服务。", ""]
    validation_rows = []
    for concurrency, case, value in facts:
        checks = value.get("checks", [])
        validation_rows.append([concurrency, value.get("request_cohort_size"),
                                "通过" if value.get("passed") else "失败", len(checks),
                                sum(check.get("passed") is False for check in checks),
                                link(case["directory"] / "fact-validation.json", "逐项证据")])
    lines += ["对我们的正式 SQLite 结果，另外从原始整数纳秒事实独立复算请求身份、usage、TTFT、TPOT、E2E、"
              "各原生统计、窗口和吞吐，而不是调用生产指标公式验证自身。", "",
              table(["并发", "请求事实行数", "独立复算", "检查数", "失败数", "证据"], validation_rows), "",
              "ITL 的原始逐间隔样本已按运行时契约释放，独立核验只覆盖 telescoping mean/count；"
              "ITL 标准差与分位数保留正式聚合值，本次未独立复算。", ""]
    overlap_rows = []
    for concurrency in CONCURRENCIES:
        case = cases.get(("ours", concurrency))
        if case:
            overlap_evidence = case["directory"] / "request-overlap.json"
            if overlap_evidence.is_file():
                overlap = json.loads(overlap_evidence.read_text())
                overlap_rows.append([
                    concurrency, overlap["peak_active_requests"],
                    number(overlap["time_weighted_active_requests"], 6),
                    number(overlap["window_duration_seconds"]),
                    overlap["request_timeout_seconds"], link(overlap_evidence, "区间及来源哈希"),
                ])
    lines += ["我们的实际请求并发由整数纳秒请求区间独立叠加验证，采用半开区间并在相同时间先处理结束。"
              "时间加权平均并发为请求区间总时长除以最早开始至最晚结束的跨度；"
              "这些是客户端在途请求，不能据此证明服务端同时执行的请求数。", "",
              table(["配置并发", "实际峰值", "时间加权平均", "请求跨度秒", "请求超时秒", "证据"], overlap_rows), "",
              "C1/C2 的请求超时为60秒且均未超时；C4/C8 提升至300秒以容纳CPU服务排队。"
              "只调整实验启动设置，未修改生产默认值或测量公式。", ""]
    audit_rows = []
    for concurrency in CONCURRENCIES:
        case = cases.get(("aiperf", concurrency))
        if case:
            audit = payload_audit(case["directory"], prompts, workload["output_tokens_target"])
            if audit:
                audit_rows.append([concurrency, audit["records"], audit["exact_parameter_records"],
                                   audit["same_prompt_multiset"], audit["reasoning_frames"],
                                   link(case["directory"] / "artifacts/profile_export_raw.jsonl", "原始 payload/响应")])
    if audit_rows:
        lines += ["AIPerf 原始发包与响应额外审计：", "",
                  table(["并发", "原始请求", "max_tokens/temperature/reasoning 参数一致", "同一 prompt 集", "非空 reasoning 帧", "证据"], audit_rows), ""]
    lines += ["## 每个工具的启动命令", "",
              "下面保存已实际执行的 C1 命令。配置及实际 argv 保留绝对路径；临时环境和 tokenizer 目录需仍存在。"
              "其他并发命令在每组的执行 argv 链接中逐一保存。统一复现可使用文末四并发入口。", ""]
    qualifications = {
        "evalscope": "调用原生 evalscope.perf.main.run_perf_benchmark(config)。只加载官方 serving/OpenAI/line_by_line 注册，跳过不相关准确性和数据集插件；使用原始 HTTP 与指标代码。",
        "vllm": "调用原生 vllm.benchmarks.serve.benchmark。macOS 不安装推理 engine，scoped loader 排除五项 CLI/engine 导入，原有 22 个函数/class 节点保持不变；原始 transport/计时/指标均保留。每组额外 1 次原生 readiness 请求不计入 8 个测量请求。",
        "guidellm": "使用安装自本地源码的原生 guidellm run CLI，生成场景 JSON、JSONL 数据和官方 reports。Chat formatter 的 extras.body 明确追加 Ollama 接受的 max_tokens；原生 max_completion_tokens/ignore_eos/stop 字段仍由工具生成。C2 原始尝试在原生进程收尾只交接7/8结果；后续通过官方 GUIDELLM__MAX_WORKER_PROCESSES=1、GUIDELLM__MP_POLL_INTERVAL=1 设置收尾，单 worker 的异步请求上限仍取实际并发数，原始计时和公式未修改。每轮实际环境以 command.json 为准，保留原7/8证据。",
        "aiperf": "使用安装自本地源码的原生 aiperf profile CLI。single_turn.extra 注入 reasoning_effort 字符串 none 与 temperature0，原生 --use-legacy-max-tokens 选择 max_tokens；避免 CLI extra_inputs 重复类型转换把字符串 none 变成 null。",
        "aisbench": "调用原生 ais_bench.benchmark.cli.main。macOS 启动前选择 fork；24-byte 进度 IPC 初始化只写逻辑长度，避免页大小 SharedMemory 全缓冲赋值失败。请求收发、响应解析、计时、指标计算及 IPC 消费代码保持原实现；平台适配源代码和哈希单独保留。",
        "ours": "调用正式生产入口 uv run perf-benchmark run Run.yaml，观察/Trace 关闭、warmup0、retry0，结果通过 Metrics→Saver→SQLite→ResultReader。commit 标识只表示底层 HEAD，包含本工作区未提交的 accuracy 修复。",
    }
    for tool in TOOLS:
        case = cases.get((tool, 1))
        lines += [f"### {LABELS[tool]}", "", qualifications[tool], ""]
        if not case:
            lines += ["尚未执行 C1；未生成假命令。", ""]
            continue
        directory = case["directory"]
        harness = read_json(directory / "harness-command.json")
        lines += ["实际启动/生成配置命令：", "", "```bash", "cd " + shlex.quote(harness["cwd"]),
                  shlex.join(harness["argv"]), "```", ""]
        command_path = directory / "command.json"
        if command_path.exists():
            command = read_json(command_path)
            native_argv = command if isinstance(command, list) else command.get("argv")
            if native_argv and native_argv != harness["argv"]:
                if isinstance(command, dict) and command.get("python_executable") and native_argv[0].endswith(".py"):
                    native_argv = [command["python_executable"], *native_argv]
                native_cwd = command.get("cwd", harness["cwd"]) if isinstance(command, dict) else harness["argv"][harness["argv"].index("--root") + 1]
                native_environment = command.get("environment", {}) if isinstance(command, dict) else {
                    "PYTHONPATH": ":".join([str(REPO / "benchmarks/cross_tool_runners/aisbench_platform"),
                                           native_cwd, str(REPO / "benchmarks/cross_tool_runners")]),
                    "TOKENIZERS_PARALLELISM": "false", "PERF_BENCHMARK_AIS_PLATFORM": "1",
                    "PERF_BENCHMARK_PLATFORM_PROVENANCE": str(directory / "platform-provenance.json"),
                }
                prefix = ["env", *(f"{key}={value}" for key, value in native_environment.items() if isinstance(value, str))]
                lines += ["工具原生入口保存的 argv（补齐对应 adapter 的启动环境）：", "", "```bash",
                          "cd " + shlex.quote(native_cwd), shlex.join([*prefix, *native_argv]), "```", ""]
            lines += [f"启动命令及该工具保存的运行元数据：{link(command_path)}。", ""]
        adapter_path = directory / "adapter_result.json"
        if adapter_path.exists():
            lines += [f"原生函数入口、加载范围及产物清单：{link(adapter_path)}。", ""]
        platform_path = directory / "platform-provenance.json"
        if platform_path.exists():
            lines += [f"macOS 平台适配的完整源代码及 SHA-256：{link(platform_path)}。", ""]
        if tool == "guidellm":
            process_rows = []
            for concurrency in CONCURRENCIES:
                guide_case = cases.get((tool, concurrency))
                audit = usage_audits.get((tool, concurrency))
                if guide_case and audit:
                    guide_command = read_json(guide_case["directory"] / "command.json")
                    environment = guide_command.get("environment", {})
                    process_rows.append([concurrency, environment.get("GUIDELLM__MAX_WORKER_PROCESSES") or "未显式覆盖",
                                         environment.get("GUIDELLM__MP_POLL_INTERVAL") or "未显式覆盖",
                                         audit["request_interval_peak_concurrency"]])
            lines += ["GuideLLM 官方进程设置与原生 request_start/request_end 区间叠加得到的实际在途峰值：", "",
                      table(["请求并发设置", "MAX_WORKER_PROCESSES", "MP_POLL_INTERVAL 秒", "请求区间峰值"], process_rows), "",
                      "进程数与异步请求并发独立；单 worker 不表示只能发送一个并发请求。", ""]
        lines += ["各并发的实际命令： " + "、".join(
            link(cases[(tool, concurrency)]["directory"] / "harness-command.json", f"C{concurrency}")
            for concurrency in CONCURRENCIES if (tool, concurrency) in cases
        ) + "。", ""]
    lines += ["四个并发按序执行的复现入口（写入新的 replay 目录）：", "", "```bash",
              "cd " + shlex.quote(str(REPO)),
              shlex.join([str(REPO / '.venv/bin/python'), str(REPO / 'benchmarks/ollama_compare.py'),
                          '--base-url', 'http://127.0.0.1:11434/v1', '--model', 'qwen3.5:0.8b',
                          '--tokenizer', tokenizer['tokenizer_dir'], '--prompts-file', str(evidence / 'workload/prompts.json'),
                          '--requests', str(workload['requests']), '--concurrencies', '1', '2', '4', '8',
                          '--output', str(evidence / 'replay'), '--timeout', '3600']),
              "```", "", "报告重建：", "", "```bash",
              shlex.join([str(REPO / '.venv/bin/python'), str(REPO / 'benchmarks/ollama_report.py'),
                          '--evidence-root', str(evidence), '--output', str(output)]), "```", "",
              "## 失败尝试与保留证据", "",
              "正式对照按 experiment-results.json 中选中的最终尝试显示。启动环境失败或请求参数不一致的早期尝试单独保留，"
              "不能计入服务失败率或拿来替代当前有效结果。", ""]
    excluded_rows = []
    for item in excluded:
        reason = item.get("reason") or item.get("normalization_error") or item.get("invalid_reason") or "见原始 manifest 和日志"
        excluded_rows.append([item["id"], item.get("status"), item.get("returncode"), reason,
                              link(item["directory"] / "run-manifest.json", "manifest"),
                              link(item["directory"] / "harness.log", "日志")])
    lines += [table(["尝试", "状态", "退出码", "原因", "事实", "日志"], excluded_rows), "",
              f"最终实验索引：{link(evidence / 'runs/experiment-results.json')}。本报告生成器仅读取本地结果，不发送 HTTP 请求、"
              "不修改原生 report，也不按服务耗时反推不存在的 GPU 或模型内部计时。", ""]
    verification_file = evidence / "verification.json"
    verification_log = evidence / "verification.log"
    if verification_file.is_file():
        verification = read_json(verification_file)
        lines += ["## 仓库最终验证", "",
                  table(["命令", "退出码", "运行秒"], [
                      ["`" + shlex.join(row["argv"]) + "`", row["returncode"], number(row["wall_seconds"])]
                      for row in verification
                  ]), ""]
        if verification_log.is_file():
            summaries = [line.strip("= ") for line in verification_log.read_text().splitlines()
                         if line.startswith("=") and " passed" in line]
            lines += ["；".join(summaries), "", f"验证记录：{link(verification_file)}；日志：{link(verification_log)}。", ""]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-root", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--allow-incomplete", action="store_true")
    args = parser.parse_args()
    rendered = render(args.evidence_root.resolve(), args.output.resolve(), args.allow_incomplete)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered)
    print(json.dumps({"output": str(args.output.resolve()), "bytes": len(rendered.encode())}, ensure_ascii=False))


if __name__ == "__main__":
    main()
