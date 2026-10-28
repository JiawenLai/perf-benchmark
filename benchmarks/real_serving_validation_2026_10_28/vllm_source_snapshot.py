"""Read selected installed server files without importing or invoking the model."""

import hashlib
import json
from pathlib import Path


ROOT = Path("/usr/local/lib/python3.12/dist-packages/vllm")
FILES = (
    "config/cache.py",
    "config/vllm.py",
    "engine/arg_utils.py",
    "entrypoints/openai/responses/protocol.py",
    "entrypoints/openai/responses/serving.py",
    "entrypoints/openai/responses/streaming_events.py",
    "v1/core/kv_cache_utils.py",
    "entrypoints/openai/api_server.py",
    "entrypoints/launchers/api_server/routers.py",
    "entrypoints/serve/__init__.py",
    "model_executor/models/config.py",
    "model_executor/models/qwen3_5.py",
    "v1/worker/gpu/model_states/mamba_hybrid.py",
    "entrypoints/launchers/cli_args.py",
    "entrypoints/openai/chat_completion/serving.py",
    "entrypoints/openai/chat_completion/protocol.py",
    "renderers/online_renderer.py",
    "entrypoints/generate/api_router.py",
)

records = []
for relative in FILES:
    path = ROOT / relative
    if not path.is_file():
        records.append({"path": relative, "status": "absent"})
        continue
    data = path.read_bytes()
    records.append(
        {
            "path": relative,
            "status": "present",
            "sha256": hashlib.sha256(data).hexdigest(),
            "source": data.decode("utf-8"),
        }
    )
print(json.dumps({"root": str(ROOT), "files": records}, ensure_ascii=False))
