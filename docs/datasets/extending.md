# 扩展 Dataset Loading Chain

主流程固定为：

```text
Resource Locator -> native Loader -> Arrow Record Batch -> Record Normalizer
-> Workload Builder -> Orderer -> Selector -> Feed
```

通常只扩展 Record Normalizer。物理格式属于内部 Loader，不是用户可选择的插件槽。

## 扩展点

| 需求 | 扩展位置 |
|---|---|
| 新物理格式 | 实现有界 batch loader，并加入后缀/目录布局推导 |
| 现有格式中的新记录语义 | `Record Normalizer` |
| 新 workload unit | `Workload Builder` |
| 新排序或选择规则 | `Orderer` / `Selector` |

不要在 Normalizer、Builder 或 Protocol 中再次猜测来源格式，也不要新增 provider、revision、
resource-mode 或 local-only 配置。

## Record Normalizer

Normalizer 输入 Arrow `RecordBatch`，输出 canonical normalized batch；不发 HTTP、不采样、
不创建结果库。简单字段映射可以复用 `MappedDatasetNormalizer`。

```python
from collections.abc import Mapping

from perf_benchmark.core.models import ChatInput, Message, NormalizedRequest
from perf_benchmark.datasets.batches import normalize_raw_json_batch
from perf_benchmark.datasets.plugins import NormalizerComponents, normalizer_plugin


class PublicQaNormalizer:
    name = "public-qa"
    version = "1"

    def normalize_batch(self, batch):
        return normalize_raw_json_batch(batch, self._normalize)

    def _normalize(self, value: object, source_ref: str) -> NormalizedRequest:
        if not isinstance(value, Mapping):
            raise ValueError(f"{source_ref}: expected an object")
        return NormalizedRequest(
            source_request_id=str(value["id"]),
            input=ChatInput((Message("user", str(value["question"])),)),
            user_key=None,
            conversation_key=None,
            created_at=None,
            completed_at=None,
            stable_sequence=None,
            expected_input_tokens=None,
            expected_output_tokens=None,
            metadata={"source_ref": source_ref},
        )


@normalizer_plugin(
    "public-qa",
    version=PublicQaNormalizer.version,
    input_kinds=("chat",),
    unit_kinds=("independent",),
    tokenizer=True,
)
def build_public_qa(dataset, workload):
    return NormalizerComponents(PublicQaNormalizer())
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

新后缀加入 `datasets/pipeline/composition.py::_SUFFIX_FORMATS`。新目录布局加入官方 SDK
探测链；SDK 明确认出布局但加载失败时应终止，不能静默退回通用 Reader 掩盖损坏。

## 注册与测试

内建插件由 `datasets/builtin_plugins.py` 注册，bootstrap 后 Registry 冻结。名称、版本、
capability 和配置进入 manifest。至少覆盖 batch 边界、错误 source ref、并发乱序、媒体限制、
source mutation、缓存失效和 Protocol capability 拒绝。

```bash
uv run pytest -q tests/test_core_normalizer_batches.py \
  tests/test_official_dataset_loading.py tests/test_standard_dataset_formats.py
uv run ruff check perf_benchmark tests
uv run python -m compileall -q perf_benchmark
git diff --check
```
