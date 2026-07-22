# Metadata 配置

`[metadata]` 记录被测环境，用于结果追溯、HTML 报告展示和远端结果筛选。当前 Run 使用系统自动生成的 `run_id` 作为唯一标识。

```toml
[metadata]
cpu = "Intel Xeon Platinum 8468V"
gpu = "NVIDIA H20"
gpu_count = 8
replica_count = 1
engine = "vllm-0.10.1"
engine_params = """{
  "tensor_parallel_size": 8,
  "enable_prefix_caching": true,
  "gpu_memory_utilization": 0.9
}"""
software_info = """{
  "driver": "570.00",
  "cuda": "12.8",
  "vllm": "0.10.1"
}"""
hardware_info = """{
  "cpu": "Intel Xeon",
  "memory_gb": 1024
}"""
```

## 字段

| 字段 | 类型 | 默认值 | 作用和效果 |
|---|---|---|---|
| `cpu` | 字符串/null | `unknown` | CPU 型号，例如 `Intel Xeon Platinum 8468V`、`AMD EPYC 9654`。写入 Run manifest 和报告。 |
| `gpu` | 字符串/null | `unknown` | GPU/加速卡型号，例如 `NVIDIA H20`、`Ascend 910B`。 |
| `gpu_count` | 非负整数/null | `0` | 本次被测服务使用的 GPU 数量。`0` 表示未填写，不代表一定是 CPU 测试。 |
| `replica_count` | 正整数/null | `1` | 被测推理服务副本数，用于解释总吞吐和部署规模。 |
| `engine` | 字符串/null | `unknown` | 推理引擎及版本，例如 `vllm-0.10.1`、`sglang-0.5.1`、`mindie`。 |
| `engine_params` | 字符串、TOML 表或 null | `"{}"` | 推理引擎启动或调度参数，例如 tensor parallel、显存利用率、prefix cache。 |
| `software_info` | 字符串、TOML 表或 null | `null` | 驱动、CUDA、框架、镜像、提交版本等软件快照。 |
| `hardware_info` | 字符串、TOML 表或 null | `null` | CPU、内存、NUMA、网络、GPU 显存等硬件快照。 |

这些字段不改变请求调度或指标计算，但会进入有效配置、Run manifest、HTML 报告和远端 projection。配置不同但 metadata 未更新，会导致后续对比难以判断环境差异。

## 用 TOML 子表保存结构化信息

除兼容旧配置的 JSON 字符串外，也可以直接使用 TOML 子表：

```toml
[metadata]
cpu = "Intel Xeon Platinum 8468V"
gpu = "NVIDIA H20"
gpu_count = 8
replica_count = 2
engine = "vllm"

[metadata.engine_params]
tensor_parallel_size = 8
enable_prefix_caching = true
gpu_memory_utilization = 0.9

[metadata.software_info]
driver = "570.00"
cuda = "12.8"
framework = "vllm-0.10.1"

[metadata.hardware_info]
cpu = "Intel Xeon"
memory_gb = 1024
gpu_memory_gb = 96
```

结构化子表更容易被报告或后处理程序读取；JSON 字符串则更适合直接迁移旧配置。

## 与旧配置的对应关系

```toml
# 重构前
[save.metadata]
case_id = "manual-case-id"
arch = "x86"
gpu = "NVIDIA H20"
gpu_num = 8
replicas = 1
backend = "vllm"
other_params = "{}"

# 重构后
[metadata]
cpu = "Intel Xeon Platinum 8468V"
gpu = "NVIDIA H20"
gpu_count = 8
replica_count = 1
engine = "vllm"
engine_params = "{}"
```

迁移映射：

| 旧字段 | 新字段 |
|---|---|
| `arch` | `cpu` |
| `gpu_num` | `gpu_count` |
| `replicas` | `replica_count` |
| `backend` | `engine` |
| `other_params` | `engine_params` |
| `case_id` | 删除，由系统生成 `run_id` |

旧字段或其他未声明字段都会因严格配置校验而报错，不会被静默忽略。

## 数据库保存与 run_id

metadata 会与系统生成的 `run_id` 一起保存：

| 存储位置 | 关联方式 | metadata 位置 |
|---|---|---|
| 本地 SQLite `runs` | `run_id` 是主键 | `effective_config_json.metadata` 和 `manifest_json.metadata` |
| 远端 MySQL `benchmark_runs` | `run_id` 是主键 | `manifest_json.metadata` |
| trial | `trials.run_id` / `benchmark_trials.run_id` | 通过 run_id 回到所属 Run 的 metadata |

SQLite 查询示例：

```sql
SELECT
  run_id,
  json_extract(manifest_json, '$.metadata.engine') AS engine,
  json_extract(manifest_json, '$.metadata.gpu') AS gpu,
  json_extract(manifest_json, '$.metadata.gpu_count') AS gpu_count
FROM runs
WHERE run_id = ?;
```

远端 MySQL 查询示例：

```sql
SELECT
  run_id,
  JSON_UNQUOTE(JSON_EXTRACT(manifest_json, '$.metadata.engine')) AS engine,
  JSON_UNQUOTE(JSON_EXTRACT(manifest_json, '$.metadata.gpu')) AS gpu
FROM benchmark_runs
WHERE run_id = ?;
```

目前 metadata 保存在 JSON 中，没有重复拆成独立数据库列。这样字段演进不会频繁改表；如果后续需要经常按 `engine`、`gpu` 做大规模筛选，可以再增加带索引的 metadata projection 表。
