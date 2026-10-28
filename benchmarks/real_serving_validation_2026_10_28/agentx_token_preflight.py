"""Count the frozen AgentX messages with the deployed service, without inference."""
import argparse
import hashlib
import json
from pathlib import Path
import urllib.request


def fetch(url, body=None):
    request = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as response:
        raw = response.read()
        return response.status, raw, json.loads(raw)


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared", type=Path, required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--engine", choices=("sglang", "vllm"), required=True)
    args = parser.parse_args()
    prepared = args.prepared.resolve()
    directory = prepared / ("tokenize-preflight-" + args.engine)
    directory.mkdir(exist_ok=False)
    route = {"sglang": "/v1/tokenize", "vllm": "/tokenize"}[args.engine]
    status, raw, schema = fetch(args.base_url + "/openapi.json")
    (directory / "openapi.json").write_bytes(raw)
    if route not in schema["paths"]:
        raise ValueError(f"deployed OpenAPI does not provide the expected route {route}")
    oracle = json.loads((prepared / "official-runtime-oracle-model-matched.json").read_text())
    report = {"engine": args.engine, "scope": "actual service message tokenization; no inference",
              "route": route, "openapi_http_status": status, "openapi_sha256": hashlib.sha256(raw).hexdigest(),
              "context_tokens": 32768, "rows": [], "inference_requests": 0}
    for index, entry in enumerate(oracle["requests"]):
        payload = entry["payload"]
        request = {name: payload[name] for name in ("model", "messages", "chat_template_kwargs") if name in payload}
        save(directory / f"{index:02d}-request.json", request)
        status, raw, response = fetch(args.base_url + route, request)
        (directory / f"{index:02d}-response.json").write_bytes(raw)
        tokens = response["tokens"]
        if not isinstance(tokens, list) or not all(type(value) is int for value in tokens):
            raise ValueError("tokenization endpoint did not return a single token-ID list")
        count = len(tokens)
        row = {"identity": entry["identity"], "http_status": status, "service_input_tokens": count,
               "requested_output_tokens": payload["max_tokens"], "total_context_budget": count + payload["max_tokens"],
               "fits_context": count + payload["max_tokens"] <= 32768,
               "response_sha256": hashlib.sha256(raw).hexdigest(),
               "canonical_inference_payload_sha256": entry["canonical_payload_sha256"]}
        report["rows"].append(row)
        save(directory / "report.json", report)
        print(index, count, payload["max_tokens"], row["fits_context"], flush=True)
    report["passed"] = len(report["rows"]) == 6 and all(row["fits_context"] for row in report["rows"])
    save(directory / "report.json", report)
    if not report["passed"]:
        raise ValueError("at least one frozen source request exceeds the real service context")


if __name__ == "__main__":
    main()
