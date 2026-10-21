# ruff: noqa: F401
from perf_benchmark.pipeline.registry import StageRegistry

_catalog = StageRegistry()
register_plugin = _catalog.register


def create_registry() -> StageRegistry:
    """Load the explicit plugin catalog and return an isolated directory."""
    # These imports execute decorators, not plugin constructors. Keep them local
    # so register_plugin is available before an implementation imports it back.
    from .executor import openai_chat, openai_completions, openai_embeddings
    from .executor import openai_responses as responses_executor, rerank as rerank_executor
    from .exporter import console, html, telemetry
    from .loader import hf_datasets
    from .metrics import standard
    from .normalization import embedding, gsm8k, longalpaca, longbench_v1, openai_messages
    from .normalization import openai_responses, openqa, rerank, sharegpt, agentx, azure_2024
    from .normalization import burstgpt, mooncake, qwen_bailian, servegen, bfcl, swebench_verified
    from .normalization import longbench_v2, livecodebench, instructcoder, ifeval, math_500
    from .normalization import mbpp, bigcodebench, hotpot_qa, arena_hard, wildbench, mmlu_pro
    from .normalization import multihop_rag, nemotron_agentic, terminalbench_traj, toucan, tracelab
    from .saver import sqlite
    from .scheduler import session_closed_loop, session_open_loop, turn_closed_loop
    from .scheduler import turn_open_loop, trace_timeline, trace_causal
    from .selector import all, created_turns, token_length
    from .selector import trace_timeline as trace_selector, trace_causal as causal_selector

    return _catalog.copy()


__all__ = ["create_registry", "register_plugin"]
