from perf_benchmark.pipeline.registry import StageRegistry

_catalog = StageRegistry()
register_plugin = _catalog.register


def create_registry() -> StageRegistry:
    """Load the explicit plugin catalog and return an isolated directory."""
    # These imports execute decorators, not plugin constructors. Keep them local
    # so register_plugin is available before an implementation imports it back.
    from .executor import openai_chat, openai_completions, openai_embeddings  # noqa: F401
    from .executor import openai_responses as responses_executor, rerank as rerank_executor  # noqa: F401
    from .exporter import console, html, response_inspector, shareable, telemetry  # noqa: F401
    from .loader import hf_datasets  # noqa: F401
    from .metrics import standard  # noqa: F401
    from .normalization import embedding, gsm8k, longalpaca, longbench_v1, openai_messages, tokenize_prompt  # noqa: F401
    from .normalization import openai_responses, openqa, rerank, sharegpt, agentx, azure_2024  # noqa: F401
    from .normalization import burstgpt, mooncake, qwen_bailian, servegen, bfcl, swebench_verified  # noqa: F401
    from .normalization import mooncake_hf  # noqa: F401
    from .normalization import longbench_v2, livecodebench, instructcoder, ifeval, math_500  # noqa: F401
    from .normalization import mbpp, bigcodebench, hotpot_qa, arena_hard, wildbench, mmlu_pro  # noqa: F401
    from .normalization import multihop_rag, nemotron_agentic, terminalbench_traj, toucan, tracelab, ds1000, global_mmlu, toolace, belebele, hermes_fc, numinamath_cot, frames, longwriter, helpsteer3, cruxeval, aimo_validation_aime, codeforces, aya, opencode_instruct, opencodereasoning, openr1_math, openthoughts, agenttrove, pubmedqa, chinese_r1, qasper, codefeedback  # noqa: F401
    from .saver import sqlite  # noqa: F401
    from .scheduler import session_closed_loop, session_open_loop, turn_closed_loop  # noqa: F401
    from .scheduler import turn_open_loop, trace_timeline, trace_causal  # noqa: F401
    from .scheduler import agentx_replay  # noqa: F401
    from .selector import all, created_turns, token_length  # noqa: F401
    from .selector import trace_timeline as trace_selector, trace_causal as causal_selector  # noqa: F401

    return _catalog.copy()


__all__ = ["create_registry", "register_plugin"]
