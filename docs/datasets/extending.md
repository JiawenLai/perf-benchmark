# 扩展自定义数据集

数据集管线把“文件怎样读取”“字段怎样解释”“请求或会话怎样构建”分成三个独立扩展点：

```mermaid
flowchart LR
    A[Reader: 物理格式] --> B[RawRecord]
    B --> C[Adapter / Recipe: 字段语义]
    C --> D[NormalizedRequest]
    D --> E[Builder: 独立请求或会话]
    E --> F[Prepared SQLite]
```

先判断需要扩展哪一层：

| 需求 | 扩展位置 | 例子 |
| --- | --- | --- |
| 文件格式尚不支持 | `perf_benchmark/datasets/io/` | XML、Avro、自定义二进制格式 |
| 文件能读取，但字段是新的通用请求 schema | `perf_benchmark/datasets/adapters/` | 新厂商的 messages/request body |
| 文件能读取，只是某个数据集字段名不同 | `perf_benchmark/datasets/recipes/` | `question`/`answer` 映射为 chat |
| 多轮对话结构或上下文规则不同 | `perf_benchmark/datasets/recipes/` | 自定义 turns、角色字段和 recorded answer |
| 只是用户本地 JSONL/目录数据 | 不改代码 | 选择已有 `format` 和 adapter/recipe |

> 当前 0.4.0 使用显式注册表，还没有运行时插件发现机制。因此新增 format、adapter 或 recipe 需要修改代码、补测试并重新构建 Python 包/镜像。不要把数据集特判加到 engine、sampling 或 results 中。

## 1. 新增物理文件格式

Reader 只负责有界地读出原始记录，不解释 prompt、messages 或 conversation 的业务语义。实现类需要提供：

```python
from pathlib import Path
from typing import Iterator

from perf_benchmark.datasets.io.readers import RawRecord


class XmlReader:
    name = "xml"
    version = "1"

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        for index, value in iter_xml_records(path):
            yield RawRecord(
                value=value,
                source_ref=f"{path}:record-{index}",
            )
```

约束：

- `read()` 返回迭代器，不能先把整个数据集构造成 `list`。
- `RawRecord.value` 应是 adapter 能消费的 Python 标量、列表或字段字典。
- `source_ref` 必须稳定且可定位错误，例如文件名、行号、row number 或对象 key。
- 解析失败抛出 `DatasetReadError`；单条字段错误交给 normalizer 记录为 rejected row。
- 大文件按行、batch 或增量 parser 读取；batch 大小应由 `ingest_batch_rows` 等配置约束。
- `name`、`version` 和影响结果的 reader 参数会参与 prepared cache 指纹；行为变化时更新版本。

注册步骤：

1. 在 `perf_benchmark/datasets/io/` 增加 reader，通用 reader 可放在 `readers.py`。
2. 在 `perf_benchmark/datasets/pipeline/composition.py` 的 `_READERS` 中注册名称及是否接收 `batch_rows`。
3. 在 `perf_benchmark/config/models.py` 的 `DatasetConfig.format` 允许值中加入名称。
4. 更新 `docs/configuration/dataset.md`、`docs/datasets/formats.md` 和配置 Schema。
5. 在 `docs/examples/02-datasets-protocols/` 增加一份可校验的完整 TOML。

最小测试应覆盖正常读取、空文件、损坏记录、稳定 `source_ref`、多文件排序（如适用）以及 batch/内存边界。已有参考是 `tests/test_dataset_readers.py`、`tests/test_directory_reader.py` 和 `tests/test_dataset_memory.py`。

## 2. 新增通用字段 Adapter

当物理格式已经能读出字段字典，但记录结构不是现有 OpenAI messages/completions 等 schema 时，新增 adapter。Adapter 实现：

```python
from collections.abc import Mapping

from perf_benchmark.core.models import ChatInput, Message, NormalizedRequest


class VendorChatNormalizer:
    name = "vendor-chat"
    version = "1"

    def normalize(self, raw) -> NormalizedRequest:
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected an object")
        row = dict(raw.value)
        return NormalizedRequest(
            source_request_id=str(row["request_id"]),
            input=ChatInput((Message("user", row["prompt"]),)),
            user_key=None,
            conversation_key=None,
            created_at=None,
            completed_at=None,
            stable_sequence=None,
            expected_input_tokens=None,
            expected_output_tokens=row.get("max_tokens"),
            metadata={"source_ref": raw.source_ref},
        )
```

注册步骤：

1. 在 `perf_benchmark/datasets/adapters/` 新增模块。
2. 在 `pipeline/composition.py::build_normalizer()` 注册。
3. 在 `DatasetConfig.adapter` 的允许值中加入名称，并在 `EffectiveConfig` 的 `expected_adapters` 校验中声明可搭配的 target protocol。
4. 更新 adapter 文档、配置 Schema 和完整示例。
5. 测试字段映射、缺失字段、token 长度、时间戳、tool/multimodal 内容及非法协议组合。

Adapter 不发送 HTTP 请求，不创建 SQLite，也不执行 sampling；这些职责分别属于 protocols、pipeline 和 sampling。

## 3. 新增单轮数据集 Recipe

如果格式和请求 schema 已经支持，只是公开数据集的字段名不同，优先新增 recipe，不要复制 reader 或完整 normalizer。

例如 `perf_benchmark/datasets/recipes/my_qa.py`：

```python
from .spec import MappedRecord
from .support import optional_text, text


def map_record(row) -> MappedRecord:
    return MappedRecord(
        prompt=text(row, "question"),
        answer=optional_text(row.get("answer")),
        source_request_id=optional_text(row.get("id")),
    )
```

然后在 `perf_benchmark/datasets/recipes/catalog.py` 注册：

```python
"my-qa": MappedDatasetSpec("my-qa", my_qa.map_record),
```

并把 `my-qa` 加入 `DatasetConfig.recipe`、文档和示例。使用配置：

```toml
[dataset]
path = "data/my-qa.jsonl"
format = "jsonl"
adapter = "mapped-chat"
recipe = "my-qa"
builder = "independent"
work_dir = "work/my-qa"
```

公共的稳定 ID、token 计数、metadata 和 `NormalizedRequest` 构造由 `MappedDatasetNormalizer` 处理。Recipe 只做字段映射；测试参考 `tests/test_dataset_recipes.py`。

## 4. 新增多轮会话 Recipe

多轮扩展需要输出稳定的 conversation ID、turn 顺序、当前输入 messages 和 recorded answer，并复用 `ConversationTurnReader`、`ConversationTurnNormalizer` 与 `ConversationTraceBuilder`。配置必须使用：

```toml
adapter = "conversation-recipe"
builder = "conversation"
```

需要明确测试：

- role 和 turn pair 校验；
- conversation key 与稳定顺序；
- `recorded` 和 `append-actual-output` 两种上下文；
- system prompt 保留；
- think time/历史时间字段（如适用）；
- 空会话、不完整 turn 和超长上下文错误。

参考实现和测试位于 `perf_benchmark/datasets/recipes/conversation.py` 与 `tests/test_multiturn_recipes.py`。

## 5. 用户数据、内置资源与发布边界

用户自己的数据集不应放入 Python 包：

- 本地/pip 运行：`dataset.path` 指向任意本地文件或目录。
- Docker：用只读 volume 挂载到 `/datasets`。
- Kubernetes：通过 PVC、对象存储同步或其他 volume 挂载到 Pod。

根目录 `repository/` 只保存随程序发布且运行时自动定位的内置 tokenizer 和可选 corpus。它与 `perf_benchmark/` 代码包分离，并由 wheel data-files 和 Docker 构建显式携带；不是用户数据目录，也不是结果 repository。用户通过 `[dataset.tokenizer] kind = "local"` 或 `PERF_TOKENIZER_REPOSITORY` 可以覆盖 tokenizer 来源。

新增必须随发行物携带的资源时，同时更新：

1. `pyproject.toml` 的 package-data；
2. Dockerfile 和 `pack.sh` 的存在性检查；
3. `tests/test_release_assets.py`；
4. 资源来源、license、指纹和用途文档。

## 6. 提交前检查

```bash
uv run perf-benchmark schema --output docs/reference/config-schema.json
uv run pytest -q tests/test_example_configs.py tests/test_dataset_readers.py \
  tests/test_dataset_recipes.py tests/test_release_assets.py
uv run ruff check perf_benchmark tests
uv run python -m compileall -q perf_benchmark
git diff --check
```

如果扩展引入新的可选依赖，应放入 `pyproject.toml` 对应 extra，并保证未安装该 extra 时给出明确错误，而不是在模块 import 阶段让整个 CLI 无法启动。
