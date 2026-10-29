"""Launch an isolated synthetic Workbench: uv run python -m benchmarks.workbench_demo."""

import argparse
import asyncio
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml
from aiohttp import web

from benchmarks.workbench_demo_data import build_demo
from perf_benchmark.app.control import same_origin
from perf_benchmark.app.results import create_app
from perf_benchmark.app.results.service import SERVICE
from perf_benchmark.app.results.web import ASSETS

SCENARIOS = {"full", "empty", "error", "gaps"}


def monitor_document(run, query, gaps=False):
    from datetime import datetime

    start = int(datetime.fromisoformat(run["started_at"]).timestamp() * 1000)
    end = int(datetime.fromisoformat(run["finished_at"]).timestamp() * 1000)
    # Honor the same explicit time range used by all Workbench scenes.
    start, end = int(query.get("from", start)), int(query.get("to", end))
    if end <= start:
        raise ValueError("Demo time range must have positive duration")
    step = max(10_000, (end - start) // 120)
    times = list(range(start, end + 1, step))
    groups = []
    for group, name, specs in (
        ("service", "推理服务", (("CPU 使用率", "%", 42, "mock-service:8000"), ("RSS 内存", "bytes", 2.4 * 1024**3, "mock-service:8000"))),
        ("gpu", "GPU", (("GPU 使用率", "%", 76, "mock-gpu:9400"), ("GPU 显存", "bytes", 17 * 1024**3, "mock-gpu:9400"))),
        ("client", "工具自身", (("客户端 CPU", "%", 18, "mock-client:9100"), ("客户端内存", "bytes", 180 * 1024**2, "mock-client:9100"))),
    ):
        series = []
        for n, (label, unit, level, instance) in enumerate(specs):
            labels = {"instance": instance, "synthetic": "true"}
            if group == "gpu":
                labels.update(gpu="0", UUID="MOCK-GPU-0")
            points = []
            for i, at in enumerate(times):
                missing = gaps and (len(times) // 3 <= i <= len(times) // 2 or i == len(times) - 1)
                value = level * (1 + 0.12 * math.sin(i * 0.7 + n))
                points.append({"evaluated_at_ms": at, "sample_at_ms": None if missing else at - 1000,
                    "value": None if missing else round(value, 2), "availability": "unavailable" if missing else "available",
                    "reason": "missing_sample" if missing else None, "state": "unknown" if missing else "fresh"})
            last = next((p for p in reversed(points) if p["value"] is not None), None)
            metric = f"mock_{group}_{n}"
            series.append({"series_id": metric, "metric": metric, "name": label, "unit": unit,
                "labels": labels, "identity": {**labels, "__name__": metric}, "points": points,
                "value": None if gaps else points[-1]["value"], "state": "unknown" if gaps else "fresh",
                "reason": "missing_sample" if gaps else None, "sample_time_basis": "collector_sample", "max_age_ms": 15000,
                "last_observation": {"value": last["value"], "sample_at_ms": last["sample_at_ms"], "evaluated_at_ms": last["evaluated_at_ms"]} if last else None})
        groups.append({"group": group, "name": name, "state": "available", "series": series})
    return {"items": groups, "from_ms": start, "to_ms": end, "step_ms": step, "evaluation_count": len(times), "synthetic": True}


def demo_configs(root, port):
    """Only local model/tokenizer/data; no credentials or remote datasets."""
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel
    from tokenizers.pre_tokenizers import Whitespace

    tokenizer_root = root / "tokenizer"
    tokenizer_root.mkdir()
    tokenizer = Tokenizer(WordLevel({"[UNK]": 0}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer.save(str(tokenizer_root / "tokenizer.json"))
    (tokenizer_root / "tokenizer_config.json").write_text(json.dumps({"tokenizer_class": "PreTrainedTokenizerFast", "unk_token": "[UNK]"}))
    source = root / "input.jsonl"
    source.write_text("".join(json.dumps({"id": str(i), "question": f"Mock question {i}", "chatgpt_answers": ["mock answer"], "human_answers": []}) + "\n" for i in range(100)))
    configs = root / "configs"
    configs.mkdir()
    for label, mode, count in (("01-快速完成", "quick", 12), ("02-运行与取消", "slow", 100), ("03-模拟服务失败", "fail", 12)):
        config = {"name": f"模拟测试 · {label[3:]}", "logging": {"level": "WARNING"}, "observation": {"enabled": False}, "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {"dataset": "json", "data_files": [str(source)], "split": "train"}},
            "normalization": {"plugin": "openqa", "settings": {"tokenizer_path": str(tokenizer_root)}},
            "selector": {"plugin": "all", "settings": {}},
            "executor": {"plugin": "openai-chat", "settings": {"base_url": f"http://127.0.0.1:{port}/mock/{mode}", "model": "mock-inference-8b", "stream": True, "max_tokens": 8}},
            "scheduler": {"plugin": "turn-closed-loop", "settings": {"max_concurrency": 2, "stop": {"session_count": count}, "on_exhausted": "error"}},
            "metrics": {"plugin": "standard", "settings": {}},
            "saver": {"plugin": "sqlite", "settings": {"path": str(root / "results" / "unused.sqlite")}}, "exporter": {}}}
        (configs / f"{label}.yaml").write_text(yaml.safe_dump(config, allow_unicode=True))
    return configs


async def create_demo_app(root, port):
    manifest = await build_demo(root / "results")
    configs = demo_configs(root, port)
    by_id = {row["id"]: row for row in manifest}

    @web.middleware
    async def demo(request, handler):
        scenario = request.cookies.get("workbench_demo", "full")
        if request.path == "/":
            source = (ASSETS / "index.html").read_text().replace("<html", '<html data-workbench-demo="true"', 1)
            return web.Response(text=source, content_type="text/html", headers={"Cache-Control": "no-store"})
        if request.path == "/api/demo/scenario" and request.method == "POST":
            same_origin(request)
            payload = await request.json()
            if payload.get("scenario") not in SCENARIOS:
                raise web.HTTPBadRequest(text="Unknown demo scenario")
            response = web.json_response({"scenario": payload["scenario"]})
            response.set_cookie("workbench_demo", payload["scenario"], httponly=False, samesite="Strict")
            return response
        if request.path == "/api/demo":
            return web.json_response({"synthetic": True, "scenario": scenario, "runs": manifest})
        if request.path.startswith("/api/runs"):
            if scenario == "error":
                return web.json_response({"reason": "mock_service_unavailable", "message": "模拟结果服务不可用"}, status=503)
            if scenario == "empty" and request.path == "/api/runs":
                return web.json_response({"items": [], "total": 0, "counts": {"active": 0, "history": 0, "total": 0}})
            run_id = request.match_info.get("run_id")
            operation = request.path.rsplit("/", 1)[-1]
            if run_id in by_id and operation == "monitor":
                if run_id == "demo-expired":
                    return web.json_response({"items": [], "state": "detail_expired", "synthetic": True})
                run = by_id[run_id]
                if request.query.get("trial"):
                    service = request.app[SERVICE]
                    trials = await service.read(lambda: service.catalog.reader(run_id).trials(run_id))
                    run = next((trial for trial in trials if trial["trial_id"] == request.query["trial"]), None)
                    if run is None:
                        raise web.HTTPBadRequest(text="Unknown demo trial")
                try:
                    return web.json_response(monitor_document(run, request.query, scenario == "gaps"))
                except ValueError:
                    raise web.HTTPBadRequest(text="Invalid demo time range") from None
            if run_id in by_id and operation == "coverage":
                return web.json_response({"items": [{"source": source, "state": "模拟采集缺口" if scenario == "gaps" else "模拟采集正常", "observed_targets": 1} for source in ("客户端", "推理服务", "DCGM")]})
            if run_id in by_id and operation == "annotations":
                return web.json_response({"items": []})
            if run_id in by_id and operation == "diagnostics":
                return web.json_response({"items": [], "state": "模拟环境：未执行 Nsight 采集"})
        return await handler(request)

    app = create_app(root / "results", config_root=configs, grafana_url=f"http://127.0.0.1:{port}/mock/monitor")
    app.middlewares.insert(0, demo)

    async def completion(request):
        mode = request.match_info["mode"]
        payload = await request.json()
        if mode == "fail":
            return web.json_response({"error": {"message": "模拟服务不可用", "type": "mock_error"}}, status=503)
        delay = 0.04 if mode == "quick" else 0.3
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        for word in ("This ", "is ", "a ", "mock ", "response."):
            await asyncio.sleep(delay)
            chunk = {"id": "mock-completion", "object": "chat.completion.chunk", "model": payload.get("model"), "choices": [{"index": 0, "delta": {"content": word}, "finish_reason": None}]}
            await response.write(("data: " + json.dumps(chunk) + "\n\n").encode())
        final = {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 8, "completion_tokens": 5, "total_tokens": 13}}
        await response.write(("data: " + json.dumps(final) + "\n\ndata: [DONE]\n\n").encode())
        return response

    async def monitor(request):
        return web.Response(text='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><style>body{color:#ededf0;background:#101512;font:16px system-ui;margin:32px}h1{font-size:24px}table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:16px;border-bottom:1px solid #313b35}strong{color:#72e996}</style><h1>模拟监控</h1><p>用于检查诊断面板布局和跳转。此处没有连接 Grafana、Loki 或真实 GPU。</p><table><tr><th>来源</th><th>状态</th><th>说明</th></tr><tr><td>推理服务</td><td><strong>模拟</strong></td><td>CPU、内存与 GPU 曲线见工作台概览</td></tr><tr><td>日志</td><td>模拟记录</td><td>12:00:01 model loaded<br>12:00:02 request accepted<br>12:00:03 response completed</td></tr><tr><td>Profiler / Nsight</td><td>未执行采集</td><td>不会生成虚构的分析报告</td></tr></table></html>', content_type="text/html")

    app.router.add_post("/mock/{mode}/v1/chat/completions", completion)
    app.router.add_get("/mock/monitor/{tail:.*}", monitor)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8097)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="workbench-demo-") as temporary:
        print(f"Synthetic demo at http://127.0.0.1:{args.port}/#/runs — UI fixtures only", flush=True)
        web.run_app(create_demo_app(Path(temporary), args.port), host="127.0.0.1", port=args.port, access_log=None, handler_cancellation=True)


if __name__ == "__main__":
    main()
