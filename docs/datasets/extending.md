# 扩展数据集 Reader 和 Adapter

数据集主流程固定为：

```text
DatasetReader -> RawRecord -> RecordAdapter -> NormalizedRequest
-> DatasetTransform* -> workload-selected WorkloadBuilder -> prepared SQLite
```

新增数据集通常只需“单独文件 + 实现 + 装饰器注册 + 契约测试”。不应修改
prepare、selection、engine 或 protocol 主流程。

## 先判断扩展哪一层

| 需求 | 扩展点 |
|---|---|
| 新物理格式，例如 XML/Avro | `DatasetReader` |
| 现有 Reader 能读，但记录语义不同 | `RecordAdapter` |
| Adapter 之后的逐记录脱敏、过滤或补字段 | `DatasetTransform` |
| 新的公开数据集字段映射 | 注册一个公开 adapter，内部可复用 mapper |
| 内部、私有旧数据格式 | 离线转换为 `openai-messages`，不新增 runtime adapter |
| 新的选择或排序算法 | `Selector` 或 `Orderer` Registry |

`DatasetTransform` 的 factory 只接收 dataset 配置并返回实现；实现只暴露
`apply(normalized_request)`，不再包装或替换 adapter normalizer。这样 transform 的
顺序、配置和 fingerprint 会独立写入 prepared manifest/cache key。多个 transform
严格按冻结 `ComponentGraph` 中的 binding 顺序逐条执行。
Reader、Adapter、Transform 和 Builder 的选择先收敛为一个 immutable
`ResolvedDatasetPlan`；prepare 只执行这个计划。新增插件时不要在 builder 或 application
里再次根据 format、adapter 名称或 protocol 推导组件。

`recipe` 只是部分公开 adapter 内部复用的字段 mapper，不是 canonical 用户配置层。

## 1. 新增 Reader

Reader 只负责有界地读出原始记录，不解释 messages、prompt 或 conversation 语义。

```python
from pathlib import Path
from typing import Iterator

from perf_benchmark.datasets.io.readers import RawRecord
from perf_benchmark.datasets.plugins import reader_plugin


class XmlReader:
    name = "xml"
    version = "1"

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        for index, value in iter_xml_records(path):
            yield RawRecord(value=value, source_ref=f"{path}:record-{index}")


@reader_plugin("xml", version=XmlReader.version)
def build_xml_reader(_dataset):
    return XmlReader()
```

要求：

- `read()` 返回 iterator，不先构造全量 list/DataFrame；
- `source_ref` 稳定且可定位错误；
- batch 大小受 `ingest_batch_rows`/字节边界约束；
- 解析错误显式失败，记录字段错误交给 adapter 并记为 rejected row；
- 行为改变时更新 `version`，使 prepared cache 指纹失效。

如果希望在省略 `[dataset.reader]` 时按新后缀推导 Reader，在
`datasets/pipeline/composition.py::_SUFFIX_FORMATS` 增加物理后缀映射。这只影响
Reader Plugin 的严格默认解析，不得用于推导记录语义或 workload。

## 2. 新增 Adapter

Adapter 将一条 `RawRecord` 规范化为 `NormalizedRequest`。它不发 HTTP、不采样、
不创建 result DB。

```python
from collections.abc import Mapping

from perf_benchmark.core.models import ChatInput, Message, NormalizedRequest
from perf_benchmark.datasets.plugins import AdapterComponents, adapter_plugin


class PublicQaAdapter:
    name = "public-qa"
    version = "1"

    def normalize(self, raw) -> NormalizedRequest:
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected an object")
        row = dict(raw.value)
        return NormalizedRequest(
            source_request_id=str(row["id"]),
            input=ChatInput((Message("user", str(row["question"])),)),
            user_key=None,
            conversation_key=None,
            created_at=None,
            completed_at=None,
            stable_sequence=None,
            expected_input_tokens=None,
            expected_output_tokens=None,
            metadata={"source_ref": raw.source_ref},
        )


@adapter_plugin(
    "public-qa",
    version=PublicQaAdapter.version,
    input_kinds=("chat",),
    unit_kinds=("independent",),
    tokenizer=True,
)
def build_public_qa_adapter(_dataset, _workload):
    return AdapterComponents(PublicQaAdapter())
```

Adapter capability 的含义：

| capability | 用途 |
|---|---|
| `input_kinds` | 该 adapter 产生 chat/completion/embedding/rerank/audio 中的哪些类型 |
| `unit_kinds` | 能否构建 `independent` 或 `conversation` unit |
| `tokenizer` | 是否接受 `[dataset.tokenizer]` |
| `shared_prefix` | 是否接受 `dataset.shared_prefix` |
| `required_context` | 是否强制特定 session context |

Dataset 与 protocol 的组合只比较 `input_kinds`：adapter 的本次可能输出必须
被 protocol 完整覆盖，不在配置模型中添加 adapter/protocol 名称交叉表。

## 3. 公开数据集的简单字段映射

Alpaca、GSM8K 这类数据集可以复用 `MappedDatasetNormalizer`。每个数据集仍对外注册为
独立 adapter 名；mapper/recipe 只是 adapter factory 内部组件。

```python
@adapter_plugin("my-qa", unit_kinds=("independent",), tokenizer=True)
def build_my_qa(dataset, _workload):
    return AdapterComponents(
        MappedDatasetNormalizer(MY_QA_SPEC, token_counter=build_counter(dataset))
    )
```

Canonical TOML 是：

```toml
[dataset]
path = "data/my-qa.jsonl"
work_dir = "work/my-qa"

[dataset.adapter]
kind = "my-qa"
```

不再向用户暴露 `mapped-chat` 或 `recipe` 配置。

## 4. 会话 Adapter

会话 adapter 必须提供稳定的 conversation key、turn 顺序和 request context。它声明
`unit_kinds=("conversation",)`，并可以用 `wrap_reader` 将一条原始会话展开为多个 turn
记录。

至少要测试：

- role/turn pair 校验；
- conversation key 和稳定顺序；
- recorded 与 append-actual-output context；
- system prompt/tool message 保留；
- 历史时间和 think time 字段；
- 空会话、不完整 turn 和过大 context 的错误。

## 5. 注册、冻结和外部插件

内建数据插件由 `datasets/builtin_plugins.py` 显式加载。Plugin catalog 在启动
bootstrap 完成后冻结；最终配置解析后再构建本次 Run 的不可变 `ComponentGraph`。
运行中不允许新增、覆盖或重排。插件名称、版本、capability、配置和顺序进入
manifest。

当前 0.4.0 已由 application 的唯一 bootstrap 入口校验所有内建分类并统一冻结，
但尚未开放 Python entry point discovery。需要仓库外插件时，应在这个入口增加
discovery，不应依赖 CLI 或测试恰好 import 某个模块。

## 6. 用户数据和发布边界

用户数据不放入 Python 包或根目录 `repository/`：

- 本地/pip：`dataset.path` 可指向任意本地文件或目录；
- Docker：用只读 volume 挂载到 `/datasets`；
- Kubernetes：用 PVC 或其他 volume 挂载。

`repository/` 只保存随 wheel/Docker/Helm 发布的内建 tokenizer 和可选 corpus。

## 7. 提交前验证

```bash
uv run perf-benchmark schema --output docs/reference/config-schema.json
uv run pytest -q tests/test_dataset_pipeline.py tests/test_dataset_recipes.py \
  tests/test_huggingface_reader.py tests/test_example_configs.py
uv run ruff check perf_benchmark tests
uv run python -m compileall -q perf_benchmark
git diff --check
```

新可选依赖必须放入对应 extra，未安装时在使用该 Plugin 时给出明确错误，不得让
整个 CLI 在 import 阶段失败。
