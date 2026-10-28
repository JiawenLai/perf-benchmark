# The original failed container and its UVA error are retained separately.
# A real UvaBuffer CPU-to-GPU readback passed before enabling this WSL option.
$ErrorActionPreference = 'Stop'
$image = 'vllm/vllm-openai@sha256:c2914767605584b6d8f45686b82de173ecc99e781897aa3d0a66dacd72c51ae1'
docker rename perf-validation-vllm perf-validation-vllm-uva-disabled
if ($LASTEXITCODE -ne 0) { throw 'Could not preserve the failed vLLM container.' }
docker run -d --name perf-validation-vllm --gpus all --shm-size 4g `
    -e VLLM_WSL2_ENABLE_PIN_MEMORY=1 `
    -p 30000:8000 -v F:\models\Qwen3.5-4B:/model:ro `
    $image /model --host 0.0.0.0 --port 8000 --served-model-name Qwen3.5-4B `
    --max-model-len 32768 --max-num-seqs 8 --gpu-memory-utilization 0.80 `
    --max-cudagraph-capture-size 8 --no-enable-prefix-caching `
    --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3 `
    --generation-config vllm
if ($LASTEXITCODE -ne 0) { throw 'vLLM creation failed; preserve and inspect its logs.' }
