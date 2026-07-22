#!/usr/bin/env bash
set -euo pipefail

# 重构前命令：保留作为迁移参考，不要直接用于当前版本。
cd /<性能测试工具路径>/perf-benchmark
python mian.py dynamic \
  --base-url http://127.0.0.1:2333 \
  --api-key xxxx \
  --dataset-type openai-messages \
  --dataset-path /mnt/aicp_nfs/datasets/swe_bench_openai_new_matched \
  --num-prompts 10000 \
  --max-concurrency 40 \
  --max-duration 1200 \
  --per-user-replay \
  --metadata arch="IntelR_XeonR_Platinum_8468V" gpu="NVIDIA H100" \
    gpu_num=8 replicas=1 other_params='{}' backend=sllm
