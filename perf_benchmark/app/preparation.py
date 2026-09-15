"""Concrete exclusive-service probes; no formal benchmark metrics are produced here."""
import asyncio
import os
from dataclasses import replace
from perf_benchmark.core.profiles import GENERATION_KEYS

import aiohttp

from perf_benchmark.core.models import freeze_snapshot, thaw_snapshot
from perf_benchmark.core.validation import positive_int, positive_number
from perf_benchmark.pipeline.contracts.preparation import PreparationFact


class ServicePreparation:
    def __init__(self, settings, executor):
        if set(settings) - {"adapter", "exclusive", "warmup_requests", "probe", "timeout_seconds"}:
            raise ValueError("unknown service preparation setting")
        if settings.get("adapter") not in {"vllm", "sglang"} or settings.get("exclusive") is not True:
            raise ValueError("service preparation requires adapter vllm/sglang and exclusive=true")
        positive_int(settings.get("warmup_requests", 1), "warmup_requests")
        positive_number(settings.get("timeout_seconds", 60), "preparation timeout_seconds")
        if not isinstance(settings.get("probe"), dict):
            raise ValueError("preparation requires an explicit independent probe body")
        self.settings, self.executor = freeze_snapshot(settings), freeze_snapshot(executor)

    async def prepare(self, trial, cancellation):
        work = asyncio.create_task(self._prepare(trial))
        stopped = asyncio.create_task(cancellation.wait())
        try:
            await asyncio.wait((work, stopped), return_when=asyncio.FIRST_COMPLETED)
            if cancellation.is_cancelled():
                raise asyncio.CancelledError(cancellation.reason)
            return await work
        finally:
            work.cancel()
            stopped.cancel()
            await asyncio.gather(work, stopped, return_exceptions=True)

    async def _prepare(self, trial):
        settings, executor = thaw_snapshot(self.settings), thaw_snapshot(self.executor)
        assert isinstance(settings, dict) and isinstance(executor, dict)
        overrides = thaw_snapshot(trial.request_parameters)
        assert isinstance(overrides, dict)
        target = executor["settings"]
        protocol = executor["plugin"]
        paths = {"openai-chat": "/v1/chat/completions", "openai-completions": "/v1/completions",
                 "openai-responses": "/v1/responses", "openai-embeddings": "/v1/embeddings", "rerank": "/v1/rerank"}
        if protocol not in paths:
            raise ValueError("service preparation does not support this executor")
        base = target["base_url"].rstrip("/")
        headers = dict(target.get("headers", {}))
        if key := os.getenv(target.get("api_key_env", "PERF_TARGET_API_KEY")):
            headers.setdefault("Authorization", f"Bearer {key}")
        body = {**target.get("request_defaults", {}), **overrides, **settings["probe"], "model": target["model"]}
        if protocol in {"openai-chat", "openai-completions", "openai-responses"}:
            body["stream"] = False
            body.pop("stream_options", None)
        if protocol == "openai-responses":
            body["store"] = False
        if protocol == "openai-completions":
            if not isinstance(body.get("prompt"), list) or not body["prompt"] or any(type(t) is not int or t < 0 for t in body["prompt"]):
                raise ValueError("Completions capability probe requires legal target token IDs")
            positive_int(body.get("max_tokens"), "probe.max_tokens")
            body["ignore_eos"] = True
        count = settings.get("warmup_requests", 1)
        timeout = aiohttp.ClientTimeout(total=settings.get("timeout_seconds", 60))
        async with aiohttp.ClientSession(headers=headers, timeout=timeout,
            connector=aiohttp.TCPConnector(ssl=target.get("verify_ssl", False))) as client:
            async with client.get(base + "/v1/models") as response:
                response.raise_for_status()
                models = await response.json()
                if target["model"] not in {m.get("id") for m in models.get("data", [])}:
                    raise ValueError("configured model was not reported by service")
            for _ in range(count + 1):
                async with client.post(base + paths[protocol], json=body) as response:
                    response.raise_for_status()
                    result = await response.json()
                    if result.get("error"):
                        raise ValueError("service rejected capability/warmup probe")
                    if protocol == "openai-completions" and result.get("usage", {}).get("completion_tokens") != body["max_tokens"]:
                        raise ValueError("service did not satisfy fixed token output capability probe")
                    if protocol == "openai-responses" and result.get("status") != "completed":
                        raise ValueError("Responses capability probe did not complete")
                    if protocol == "openai-chat" and not result.get("choices"):
                        raise ValueError("Chat capability probe has no choice")
                    if protocol == "openai-embeddings" and not result.get("data"):
                        raise ValueError("Embeddings capability probe has no vectors")
                    if protocol == "rerank" and not result.get("results"):
                        raise ValueError("Rerank capability probe has no ranking")
            path = "/reset_prefix_cache" if settings["adapter"] == "vllm" else "/flush_cache"
            async with client.post(base + path) as response:
                response.raise_for_status()
                if settings["adapter"] == "vllm" and (await response.json()).get("success") is not True:
                    raise ValueError("vLLM cache reset was not confirmed")
                if settings["adapter"] == "sglang" and not (await response.text()).startswith("Cache flushed."):
                    raise ValueError("SGLang cache reset was not confirmed")
        return PreparationFact(settings["adapter"], protocol + ":probe_passed", count, "reset_confirmed")


class ApplicationPreparation:
    """Associate imported quality with effective generation settings, then prepare service."""
    def __init__(self, service, quality):
        self.service, self.quality = service, freeze_snapshot(quality)

    async def prepare(self, trial, cancellation):
        quality = thaw_snapshot(self.quality)
        assert isinstance(quality, dict)
        status = quality["status"]
        if status in {"pass", "fail"}:
            expected = quality.get("identity", {}).get("generation", {})
            if any(key not in GENERATION_KEYS or expected.get(key) != value for key, value in trial.request_parameters.items()):
                status = "unverified"
        fact = await self.service.prepare(trial, cancellation) if self.service is not None else PreparationFact("none", "not_requested", 0, "unknown")
        return replace(fact, quality_status=status)
