# Run only after all SGLang validation phases have released the GPU.
# Credentials are supplied to the SSH client, never to this file.
$ErrorActionPreference = 'Stop'
$image = 'vllm/vllm-openai@sha256:c2914767605584b6d8f45686b82de173ecc99e781897aa3d0a66dacd72c51ae1'
$existing = docker ps -a --filter 'name=^/perf-validation-vllm$' --format '{{.ID}}'
if ($existing) { throw 'Validation vLLM container already exists; inspect it before changing state.' }
docker stop perf-validation-sglang
if ($LASTEXITCODE -ne 0) { throw 'Could not stop the SGLang validation container.' }
docker run -d --name perf-validation-vllm --gpus all --shm-size 4g `
    -p 30000:8000 -v F:\models\Qwen3.5-4B:/model:ro `
    $image /model --host 0.0.0.0 --port 8000 --served-model-name Qwen3.5-4B `
    --max-model-len 32768 --max-num-seqs 8 --gpu-memory-utilization 0.80 `
    --max-cudagraph-capture-size 8 --no-enable-prefix-caching `
    --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3 `
    --generation-config vllm
if ($LASTEXITCODE -ne 0) { throw 'vLLM creation failed; preserve and inspect the container and logs.' }
