"""Invoke original AgentX worker/session/endpoint and metric code without HTTP."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--harness", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.harness / "src"))

    from aiperf.common.enums import CacheBustTarget, CreditPhase, ModelSelectionStrategy
    from aiperf.common.models import Conversation, RequestInfo
    from aiperf.common.models.model_endpoint_info import EndpointInfo, ModelEndpointInfo, ModelInfo, ModelListInfo
    from aiperf.endpoints.openai_chat import ChatEndpoint
    from aiperf.metrics.metric_dicts import MetricRecordDict
    from aiperf.metrics.types.inter_token_latency_metric import InterTokenLatencyMetric
    from aiperf.metrics.types.request_latency_metric import RequestLatencyMetric
    from aiperf.metrics.types.ttft_metric import TTFTMetric
    from aiperf.plugin.enums import EndpointType
    from aiperf.workers.session_manager import UserSession
    import orjson

    model_endpoint = ModelEndpointInfo(
        models=ModelListInfo(models=[ModelInfo(name=args.model)], model_selection_strategy=ModelSelectionStrategy.RANDOM),
        endpoint=EndpointInfo(type=EndpointType.CHAT, base_url="http://127.0.0.1:1",
                              streaming=True, use_legacy_max_tokens=True, use_server_token_count=True,
                              extra=[("ignore_eos", True), ("temperature", 0),
                                     ("chat_template_kwargs", {"enable_thinking": False})]),
    )
    endpoint = ChatEndpoint(model_endpoint)
    rows, sessions = [], []
    for line in (args.reference / "official-conversations.jsonl").read_text().splitlines():
        conversation = Conversation.model_validate_json(line)
        # The reusable offline reference loader was configured with the
        # placeholder alias qwen3-5. Actual comparison configs resolve this
        # same per-turn field from their model list to the deployed alias.
        conversation = conversation.model_copy(update={
            "turns": [turn.model_copy(update={"model": args.model}) for turn in conversation.turns],
        })
        session = UserSession(x_correlation_id=conversation.session_id,
                              conversation=conversation, num_turns=len(conversation.turns),
                              context_mode=conversation.context_mode)
        sessions.append({"id": conversation.session_id, "context_mode": str(session.context_mode),
                         "stores_live_responses": session.should_store_response()})
        if session.should_store_response():
            raise ValueError("runtime would mutate subsequent requests with live output")
        for index in range(len(conversation.turns)):
            turn = session.advance_turn(index)
            request = RequestInfo(model_endpoint=model_endpoint, turns=session.turn_list,
                                  turn_index=index, credit_num=len(rows), credit_phase=CreditPhase.PROFILING,
                                  x_request_id=f"offline-{len(rows)}", x_correlation_id=conversation.session_id,
                                  conversation_id=conversation.session_id,
                                  system_message=conversation.system_message,
                                  user_context_message=conversation.user_context_message,
                                  cache_bust_target=CacheBustTarget.NONE, cache_bust_marker=None)
            payload = endpoint.format_payload(request)
            path = [turn.source_outer_idx]
            if turn.source_inner_idx is not None:
                path.append(turn.source_inner_idx)
            rows.append({"identity": canonical([turn.source_trace_id, path]), "payload": payload,
                         "canonical_payload_sha256": hashlib.sha256(canonical(payload).encode()).hexdigest(),
                         "official_wire_sha256": hashlib.sha256(orjson.dumps(payload)).hexdigest(),
                         "official_wire_bytes": len(orjson.dumps(payload))})

    # A minimal same-facts oracle: 4 tokens arrive in 2 nonempty events; trailers
    # finish 200 ms after the final output. Both distinctions affect comparisons.
    record = SimpleNamespace(request=SimpleNamespace(start_perf_ns=1_000_000_000),
                             start_perf_ns=1_000_000_000, end_perf_ns=2_000_000_000,
                             content_responses=[SimpleNamespace(perf_ns=1_200_000_000),
                                                SimpleNamespace(perf_ns=1_800_000_000)])
    metrics = MetricRecordDict()
    ttft = TTFTMetric()._parse_record(record, metrics)
    latency = RequestLatencyMetric()._parse_record(record, metrics)
    metrics.update(time_to_first_token=ttft, request_latency=latency, output_sequence_length=4)
    itl = InterTokenLatencyMetric()._parse_record(record, metrics)
    sources = ["workers/session_manager.py", "endpoints/openai_chat.py", "transports/aiohttp_client.py",
               "transports/sse_utils.py", "metrics/types/ttft_metric.py", "metrics/types/request_latency_metric.py",
               "metrics/types/inter_token_latency_metric.py", "metrics/types/output_token_throughput_metrics.py",
               "metrics/metric_dicts.py"]
    report = {"scope": "original official worker/endpoint reconstruction and metric code; no HTTP",
              "reference_model_alias": "qwen3-5", "runtime_configured_model_alias": args.model,
              "sessions": sessions, "requests": rows,
              "deterministic_metric_oracle": {"ttft_ns": ttft, "request_latency_ns": latency,
                                               "request_itl_ns": itl, "server_completion_tokens": 4,
                                               "output_event_count": 2, "http_complete_ns": 2_000_000_000},
              "official_source_sha256": {name: hashlib.sha256((args.harness / "src/aiperf" / name).read_bytes()).hexdigest()
                                          for name in sources}}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"requests": len(rows), "sessions": len(sessions), "metric_oracle": report["deterministic_metric_oracle"]}))


if __name__ == "__main__":
    main()
