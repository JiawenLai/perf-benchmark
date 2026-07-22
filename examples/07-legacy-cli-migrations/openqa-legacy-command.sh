#!/usr/bin/env bash
set -euo pipefail

# 重构前命令：保留作为迁移参考，不要直接用于当前版本。
./perf-benchmark dynamic \
  --base-url "http://<YOUR_IP>:2233" \
  --api-key "<YOUR_API_KEY>" \
  --dataset-path repository/datasets/open_qa.jsonl \
  --dataset-type openqa \
  --dynamic-max-concurrency 1 2 4 8 16 \
  --num-prompts 10 20 40 80 160 \
  --dynamic-fixed-output-len 1024 \
  --metadata arch=x86 gpu="Ascend 910B3" gpu_num=8 replicas=1 \
    other_params='{}' backend=vllm-ascend \
  --disable-ignore-eos
