# 扩展 Dataset Loading Chain

主流程固定为：

```text
Resource Locator -> fixed Loader -> bounded ProfileInputBatch -> Profile
-> Canonical Workload Records -> Prepared Dataset -> Selection -> Feed
```

通常只扩展 Dataset Profile。物理格式属于内部 Loader，不是用户可选择的插件槽。

## 扩展点

| 需求 | 扩展位置 |
|---|---|
| 新物理格式 | 实现有界 batch loader，并加入后缀/目录布局推导 |
| 现有格式中的新记录语义 | `ProfileDefinition` |
| 新 workload unit | 固定 Workload Construction |
| 新排序或选择规则 | 固定 Selection Policy |

不要在 Profile 或 Protocol 中再次猜测来源格式，也不要新增 provider、revision、
resource-mode 或 local-only 配置。

## Dataset Profile

Profile 接收宿主提供的有界 Arrow `RecordBatch`，输出 canonical records 和 rejection facts；
不发 HTTP、不采样、不创建结果库。简单字段映射可以复用内部 mapped profile helper。

```python
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.datasets.preparation import CanonicalInputKind, CanonicalWorkloadRecord
from perf_benchmark.datasets.preparation.profile_contract import (
    canonical_result,
    source_value,
)
from perf_benchmark.datasets.preparation.profiles import (
    EmptyProfileSettings,
    ProfileCapabilities,
    ProfileDefinition,
)


class PublicQaProfile:
    name = "public-qa"
    version = "1"

    def normalize(self, batch):
        records = tuple(self._normalize(batch, index) for index in range(batch.records.num_rows))
        return canonical_result(
            batch,
            records,
            accepted_source_counts={source_ref: 1 for source_ref in batch.context.source_references},
        )

    def _normalize(self, batch, index):
        source_ref = batch.context.source_references[index]
        return CanonicalWorkloadRecord(
            source_request_id=str(source_value(batch, index, "id")),
            model_input=ChatInput(
                (Message("user", str(source_value(batch, index, "question"))),)
            ),
            input_kind=CanonicalInputKind.CHAT,
            source_order=batch.context.source_orders[index],
            metadata={"source_ref": source_ref},
        )


PUBLIC_QA = ProfileDefinition(
    name="public-qa",
    version=PublicQaProfile.version,
    capabilities=ProfileCapabilities(
        input_kinds=(CanonicalInputKind.CHAT,),
        unit_kinds=("independent",),
    ),
    factory=lambda settings: PublicQaProfile(),
    settings_model=EmptyProfileSettings,
)
```

Capability 定义该插头能接入哪些下游槽：

| capability | 含义 |
|---|---|
| `input_kinds` | 可能产出的 chat/completion/embedding/rerank/audio 类型 |
| `unit_kinds` | 支持 independent 或 conversation unit |
| `tokenizer` | 能否使用 tokenizer capability |
| `shared_prefix` | 能否使用共享前缀 |
| `required_context` | 强制的 session context |
| `media_kinds` | 可产出的 image/audio/video 类型 |

Protocol 必须完整覆盖 Normalizer 可能输出的 input/media capability，否则在目标流量前失败。

## 新物理格式

优先使用 PyArrow、DuckDB 或官方 SDK 的 batch/streaming API。Loader 必须：

- 产生带稳定 source reference 的 Arrow batches；
- 接收宿主按 `dataset.memory_budget_mb` 推导的有界 Arrow batch；
- 对目录使用有界 worker pool，并让 Orderer 定义最终顺序；
- 在读取前后验证 source snapshot，检测 prepare 期间修改；
- 不把全量数据转成 list、DataFrame 或私有中间格式。

新物理格式加入固定 loader 的 suffix/目录探测表；SDK 明确认出布局但加载失败时应终止，
不能静默退回通用 loader 掩盖损坏。

## 注册与测试

Profile 通过 `perf_benchmark.dataset_profiles` entry point 发布，启动后目录冻结。名称、版本、
capability 和配置进入 preparation identity。至少覆盖 batch 边界、错误 source ref、并发乱序、
媒体限制、缓存行为和 Protocol capability 拒绝。

```bash
uv run pytest -q tests/test_dataset_preparer.py tests/test_standard_dataset_formats.py
uv run ruff check perf_benchmark tests
uv run python -m compileall -q perf_benchmark
git diff --check
```
