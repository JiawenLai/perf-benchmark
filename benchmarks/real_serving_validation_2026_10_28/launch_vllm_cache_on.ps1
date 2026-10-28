# Run after the cache-off normalization, seven-tool, Observation and AgentX phases.
# Preserve that deployment. Enable prefix caching, explicit cache usage details,
# and the documented developer reset route for this isolated validation service.
# Verify the installed image source against vllm_cache_source_review.md first.
$ErrorActionPreference = 'Stop'
$image = 'vllm/vllm-openai@sha256:c2914767605584b6d8f45686b82de173ecc99e781897aa3d0a66dacd72c51ae1'
docker stop perf-validation-vllm
if ($LASTEXITCODE -ne 0) { throw 'Could not stop the cache-off vLLM container.' }
docker rename perf-validation-vllm perf-validation-vllm-cache-off
if ($LASTEXITCODE -ne 0) { throw 'Could not preserve the cache-off deployment.' }
docker run -d --name perf-validation-vllm --gpus all --shm-size 4g `
    -e VLLM_WSL2_ENABLE_PIN_MEMORY=1 `
    -e VLLM_SERVER_DEV_MODE=1 `
    -p 30000:8000 -v F:\models\Qwen3.5-4B:/model:ro `
    $image /model --host 0.0.0.0 --port 8000 --served-model-name Qwen3.5-4B `
    --max-model-len 32768 --max-num-seqs 8 --gpu-memory-utilization 0.80 `
    --max-cudagraph-capture-size 8 --enable-prefix-caching --enable-prompt-tokens-details `
    --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3 `
    --generation-config vllm
if ($LASTEXITCODE -ne 0) { throw 'vLLM creation failed; preserve and inspect its logs.' }
