#!/usr/bin/env bash
set -euo pipefail

# 重构前命令：保留作为迁移参考，不要直接用于当前版本。
./perf-benchmark dynamic \
  --base-url http://<服务ip>:7000 \
  --api-key xxxx \
  --dataset-type openai-messages \
  --dataset-path /<数据集路径>/swe_bench_openai_new_matched_v6 \
  --num-prompts 9600 \
  --max-concurrency 12 \
  --max-duration 1200 \
  --per-user-replay \
  --metadata arch="CPU型号" gpu="Ascend 910B4" \
    gpu_num=8 replicas=1 other_params='{}' backend=sllm
