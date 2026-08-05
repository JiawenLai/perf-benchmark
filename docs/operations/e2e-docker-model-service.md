# E2E Docker 模型服务

`tests/e2e` 的 Ollama 前置服务由 pytest session fixture 管理：

1. 检查 Docker 是否可用；
2. 启动一个带随机名称的 Ollama 容器；
3. 将模型目录挂载到可复用的 Docker volume；
4. 先检查 volume 中已有的模型，只有缓存中没有时才执行 `ollama pull`；
5. E2E 全部完成、某个用例失败或 fixture 初始化失败时，默认停止并删除容器；
6. 默认保留镜像和模型 volume，下一次测试直接复用。

默认行为是“容器临时、镜像和模型缓存持久”。模型缓存的默认 volume 名称为：

```text
perf-benchmark-e2e-ollama-cache
```

## 可配置参数

| 环境变量 | 默认值 | 作用 |
|---|---:|---|
| `PERF_OLLAMA_IMAGE` | `ollama/ollama:latest` | Ollama 镜像名称。镜像由 Docker 本地缓存管理。 |
| `PERF_OLLAMA_DEFAULT_CACHE_VOLUME` | `perf-benchmark-e2e-ollama-cache` | 未显式指定 volume 时使用的稳定模型缓存 volume 名称。 |
| `PERF_OLLAMA_CACHE_VOLUME` | 空 | 使用指定的外部模型 volume。显式指定的 volume 永远不会由 fixture 删除。 |
| `PERF_OLLAMA_KEEP_MODEL_CACHE` | `true` | 为 `true` 使用稳定缓存；为 `false` 使用随机临时 volume，并在测试后删除。 |
| `PERF_OLLAMA_KEEP_IMAGE` | `true` | 为 `true` 保留镜像；为 `false` 时，仅当镜像在本次测试前不存在且本次拉取后才删除。 |
| `PERF_OLLAMA_KEEP_CONTAINER` | `false` | 默认停止并删除容器；改为 `true` 可保留容器用于失败排查。 |
| `PERF_OLLAMA_CHAT_MODEL` | `qwen3.5:0.8b` | chat/multimodal/rerank 用模型。 |
| `PERF_OLLAMA_EMBEDDING_MODEL` | `all-minilm` | embedding 用模型。 |
| `PERF_OLLAMA_AUDIO_MODEL` | `gabegoodhart/granite4.1-speech:2b` | audio 用模型。 |
| `PERF_E2E_OPENQA_DATASET` | 项目同级的 `open_qa.jsonl` | OpenQA chat sweep E2E 的真实源文件。测试只抽取前 6 条到 pytest 临时目录。 |
| `PERF_E2E_SWE_DATASET` | 项目同级的 `swe_bench_openai_new_matched_v6` | per-user replay E2E 的真实目录。测试流式扫描后只抽取两个同用户记录和一个其他用户记录。 |
| `PERF_E2E_SWE_MAX_MESSAGES` | `16` | SWE-Bench E2E 候选记录允许的最大 messages 数，控制本地 CPU 测试时长。 |
| `PERF_E2E_SWE_SCAN_FILES` | `9600` | SWE-Bench E2E 查找重复 `token_name` 时最多扫描的文件数。 |
| `PERF_OLLAMA_PULL_TIMEOUT_S` | `1800` | 单次模型 pull 超时时间。 |
| `PERF_OLLAMA_PULL_ATTEMPTS` | `5` | 模型 pull 失败后的最大重试次数。 |

布尔值支持 `true/false`、`1/0`、`yes/no`、`on/off`，写成其他值会在 fixture 初始化时直接失败。

## 常用运行方式

默认：保留镜像和模型，测试后删除容器。

```bash
uv run pytest -q tests/e2e -m e2e -s
```

只运行两个真实 chat 迁移场景：

```bash
uv run pytest -q tests/e2e/test_ollama_model_services.py \
  -k 'swe_bench_per_user_replay or openqa_variable_concurrency_sweep' -s
```

这两个测试不会将完整数据集复制进仓库。它们分别验证真实源记录经过 prepared dataset 后的
HTTP chat body 哈希、per-user 会话串行/跨用户并发、OpenQA 的 `1→2、2→4` disjoint
mini-sweep，以及 SQLite 中的 trial range、request/session 数量、HTTP 状态和 token 事实。

普通 Chat 非流式、其他协议与多模态用例：

```bash
uv run pytest -q tests/e2e/test_ollama_model_services.py -s
```

该文件当前包含 22 个模型服务场景 E2E：`openai-chat` 流式与 `stream=false` 普通 Chat、
embedding、rerank、multimodal、audio、SWE-Bench per-user replay、OpenQA 固定 sweep 与 ACC 自适应 sweep，
以及 HTML export、warmup 隔离、request-rate、fixed-active-sessions、瞬时失败重试、length-pair
selection 等独立场景；加上 7 个生命周期策略 E2E，`tests/e2e` 全量共 29 个用例。

当前非 E2E 全量验收为 `873 passed, 2 skipped`；隔离 MySQL、RSS staircase 与 29 个真实 E2E
均已单独执行，详细图与当前架构见
[当前实现基线](../../bluemap/current-implementation-map.md)。

使用团队共享模型缓存：

```bash
PERF_OLLAMA_CACHE_VOLUME=team-ollama-cache \
  uv run pytest -q tests/e2e -m e2e -s
```

失败后保留容器排查日志：

```bash
PERF_OLLAMA_KEEP_CONTAINER=true \
  uv run pytest -q tests/e2e -m e2e -s
```

完全使用临时模型 volume（测试结束删除模型文件）：

```bash
PERF_OLLAMA_KEEP_MODEL_CACHE=false \
  uv run pytest -q tests/e2e -m e2e -s
```

如果同时设置 `PERF_OLLAMA_CACHE_VOLUME`，它被视为外部管理的 volume，即使
`PERF_OLLAMA_KEEP_MODEL_CACHE=false` 也不会删除，避免误删团队共享缓存。
如果同时设置 `PERF_OLLAMA_KEEP_CONTAINER=true`，为了保证保留的容器仍可调试，它关联的 volume 也会保留。

## 手工清理持久缓存

默认缓存是有意保留的，不会在 pytest 结束时删除。确认不再需要后再手工清理：

```bash
docker volume rm perf-benchmark-e2e-ollama-cache
```

镜像同理由 Docker 管理；如需释放空间，可按实际镜像名执行 `docker image rm`。
