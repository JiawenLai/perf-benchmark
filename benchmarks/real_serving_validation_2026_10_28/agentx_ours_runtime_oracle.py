"""Compare actual request construction and same-facts metric arithmetic offline."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pyarrow.parquet as parquet
import yaml

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.core.profiles import RequestProfile
from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.plugins.executor import openai_chat
from perf_benchmark.plugins.metrics.standard.formulas import request_values


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


async def verify(args):
    prepared = args.prepared.resolve()
    official = json.loads((prepared / "official-runtime-oracle-model-matched.json").read_text())
    expected = {row["identity"]: row for row in official["requests"]}
    configuration = yaml.safe_load((prepared / "finite-round-1/ours.yaml").read_text())
    settings = configuration["pipeline"]["executor"]["settings"]
    plugin = openai_chat.OpenAIChatExecutor(openai_chat.validate(settings))
    settings = plugin.settings_for_trial(ExecutorTrial("offline-identical-body-check"))
    store = BlobStore()
    rows = parquet.read_table(prepared / "prepared/data.parquet").to_pylist()
    refs = [store.append(row["request_json"].encode()) for row in rows]
    store.seal()
    checks = []
    try:
        for row, ref in zip(rows, refs):
            metadata = json.loads(row["metadata_json"])
            key = canonical([row["source_session_id"], metadata["source_request_path"]])
            reference = expected[key]
            turn = Turn(ref, id=row["turn_id"], input_kind="chat", context_mode="snapshot",
                        requested_output_tokens=row["requested_output_tokens"], metadata=metadata,
                        profile=RequestProfile(input_items=1))
            session = Session(id=row["session_id"], turns=[turn])
            session.link()
            value = AttemptInput.capture(session, turn, {}, attempt=1, payloads=store)
            spec = plugin.build_request(value, settings)
            body = await spec.build_body(spec)
            try:
                wire = b"".join(body.segments)
                payload = json.loads(wire)
                if payload != reference["payload"]:
                    mismatch = {name: {"ours": payload.get(name), "official": reference["payload"].get(name)}
                                for name in set(payload) | set(reference["payload"])
                                if payload.get(name) != reference["payload"].get(name)}
                    (prepared / "runtime-body-mismatch.json").write_text(json.dumps(mismatch, ensure_ascii=False, indent=2) + "\n")
                    print("mismatched_fields", sorted(mismatch))
                    raise AssertionError(f"runtime payload differs: {key}")
                fingerprint = hashlib.sha256(canonical(payload).encode()).hexdigest()
                assert fingerprint == reference["canonical_payload_sha256"]
                checks.append({"identity": key, "canonical_payload_sha256": fingerprint,
                               "messages_and_all_parameters_equal": True,
                               "ours_wire_sha256": hashlib.sha256(wire).hexdigest(), "ours_wire_bytes": len(wire),
                               "official_wire_sha256": reference["official_wire_sha256"],
                               "official_wire_bytes": reference["official_wire_bytes"],
                               "serialized_wire_bytes_equal": hashlib.sha256(wire).hexdigest() == reference["official_wire_sha256"]})
            finally:
                body.release()
    finally:
        store.close()
    oracle = official["deterministic_metric_oracle"]
    fact = SimpleNamespace(request_ns=1_000_000_000, first_ns=1_200_000_000, last_ns=1_800_000_000,
                           response_completed_ns=2_000_000_000, total_started_ns=1_000_000_000,
                           turn_completed_ns=2_000_000_000, response_mode="stream", output_kind="text",
                           response_samples=((1_200_000_000, 1, 1), (1_800_000_000, 3, 1)),
                           output_event_count=2, usage={"prompt_tokens": 10, "completion_tokens": 4})
    ours = request_values(fact)
    assert ours["ttft"] == oracle["ttft_ns"] / 1e6
    assert ours["tpot"] == oracle["request_itl_ns"] / 1e6
    assert ours["time_to_last_output"] == oracle["request_latency_ns"] / 1e6
    result = {"passed": True, "scope": "offline actual executor body construction and original official metric methods",
              "inference_requests_sent": 0, "payloads": checks,
              "canonical_bodies_equal": all(row["messages_and_all_parameters_equal"] for row in checks),
              "wire_note": "JSON parameter insertion order may differ; wire hashes are preserved separately and no wire-byte equality is claimed.",
              "ours_metric_values_ms": ours, "official_metric_oracle": oracle,
              "formula_mapping": {"official TTFT": "our ttft", "official request_latency": "our time_to_last_output",
                                  "official inter_token_latency": "our tpot / agentx_request_itl; not event-interval itl",
                                  "HTTP completion tail": "our response_drain and e2e; excluded from both request ITL numerators"}}
    (prepared / "runtime-and-formula-verification.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"passed": True, "requests": len(checks), "canonical_bodies_equal": True,
                      "wire_bytes_equal": all(row["serialized_wire_bytes_equal"] for row in checks)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared", type=Path, required=True)
    asyncio.run(verify(parser.parse_args()))


if __name__ == "__main__":
    main()
