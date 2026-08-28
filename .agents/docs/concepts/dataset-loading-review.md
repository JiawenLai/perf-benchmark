# Dataset Loading 与 Profile：当前实现审阅（ADR-0087）

> 对照代码与 ADR 的现状说明，供对齐审阅。  
> 权威：ADR-0087（Loader Plugin 自动分派）、ADR-0060（Profile 显式）、ADR-0084（path + Dataset Plugin）。  
> 图：本地 `archify/dataset-loading-review.html`（生成图，不入库）。

## 1. 结论（与期望对齐）

你的期望与**当前实现一致**：

| 期望 | 现状 |
| --- | --- |
| 每种 IO 格式自己的 Plugin | **是**：`plugins/loader/{json,jsonl,csv,parquet,arrow,xlsx,huggingface,modelscope}/` |
| 底座加载全部 Plugin，按文件类型自适应 | **是**：`LoaderCatalog.discover()` + 按后缀 / Hub scheme 分派；**用户不配 loader** |
| 加载后保持 raw | **是**：`ProfileInputBatch`（Arrow 源行），无数据集语义 |
| 再经 Profile → 统一结构 | **是**：显式 Dataset Plugin 身份绑定 Profile；**Chassis** `profiles.py` 跑 Normalizer → `CanonicalWorkloadRecord` |

**不要混两层「自动」：**

| | Profile（形状） | Loader（物理 IO） |
| --- | --- | --- |
| 自动探测？ | **否**（必须显式选 Dataset Plugin） | **是**（后缀 / URI） |
| Plugin 形态 | Benchmark **Activation** | 宿主发现，**不是** Activation |

---

## 2. 端到端数据流

```mermaid
flowchart LR
  subgraph act [Activation]
    DP["Dataset Plugin\n如 openai-messages-dataset"]
    DC["DatasetConfig\npath + profile 身份"]
    DP --> DC
  end

  subgraph load [Dataset Loading Module]
    Cat["LoaderCatalog\n发现全部 Loader Plugin"]
    Disp{"按 locator 分派"}
    L1["jsonl / csv / …"]
    L2["huggingface / modelscope"]
    Raw["ProfileInputBatch\nraw 源行"]
    Cat --> Disp
    Disp -->|后缀| L1 --> Raw
    Disp -->|scheme| L2 --> Raw
  end

  subgraph prof [Chassis_Profile]
    Norm["Profile Normalizer\nprofiles.py"]
    Canon["CanonicalWorkloadRecord"]
    Raw --> Norm --> Canon
  end

  DC --> Cat
  Canon --> Prep["Prepared Dataset"]
```

要点：

1. YAML 只选 **Dataset Plugin**（身份即 Profile）+ `path`（+ 可选 Hub `split` / settings）。
2. Loading **自动**选 Loader Plugin；不写 `loader` / `format` Activation。
3. Loader 只解码物理字节 → raw batch。
4. Chassis Profile Normalizer 做字段映射 → 统一 Canonical；下游只吃 Canonical。

---

## 3. Loader Plugin 一览与分派规则

| Plugin | 声称 | 典型 path |
| --- | --- | --- |
| `json` | `.json` | `data/rows.json` |
| `jsonl` | `.jsonl` | `data/requests.jsonl` |
| `csv` | `.csv` | `data/table.csv` |
| `parquet` | `.parquet` | `data/part.parquet` |
| `arrow` | `.arrow` | `data/batch.arrow` |
| `xlsx` | `.xlsx` | `data/sheet.xlsx` |
| `huggingface` | `hf://` / `huggingface://`；也可接无前缀 `owner/name` | `hf://openai/gsm8k` |
| `modelscope` | `modelscope://`；无前缀时可作为 HF 失败后的前进 | `modelscope://ns/ds` |

分派：

- **本地文件**：后缀精确匹配唯一 Plugin；多 Plugin 争同一后缀 → 失败。
- **本地目录**：目录内仅允许一种后缀；多种格式并存 → 失败（不猜）。
- **Hub**：有 scheme 则唯一匹配；无前缀则先 `huggingface`，可前进时再试 `modelscope`。
- 零匹配 / 歧义 → fail closed。

发现：entry point 组 `perf_benchmark.dataset_loaders` → `plugins.loader:register_loaders`。

---

## 4. 加载技术栈（谁读什么）

| Loader Plugin | SDK / 库 | 说明 |
| --- | --- | --- |
| `json` / `jsonl` / `csv` / `parquet` | **DuckDB**（`read_json_objects` / `read_csv` / `read_parquet`） | 扫描后收成有界 Arrow batch |
| `arrow` | **PyArrow IPC**（stream/file） | 直接读 RecordBatch |
| `xlsx` | **openpyxl** | 只读 workbook → 行 dict → batch |
| `huggingface` | **HuggingFace `datasets.load_dataset`** | `streaming=True`，`split` + 可选 `revision` |
| `modelscope` | **ModelScope `MsDataset.load`** | `use_streaming=True`，同上 |

宿主批次形态统一依赖 **PyArrow**（`ProfileInputBatch.records`）。

**是的：HF SDK、ModelScope SDK、DuckDB、PyArrow（以及 xlsx 的 openpyxl）都在用**；只是挂在对应 Loader Plugin 背后，而不是用户选型。

---

## 5. raw → Profile → Canonical

```mermaid
sequenceDiagram
  participant YAML as Dataset Plugin Activation
  participant Host as DatasetPreparer
  participant Cat as LoaderCatalog
  participant L as Loader Plugin
  participant P as Profile Normalizer

  YAML->>Host: path + profile 身份
  Host->>Cat: discover + resolve(path)
  Cat-->>Host: 如 jsonl@1
  Host->>L: load → ProfileInputBatch
  Note over L: raw 源字段，无语义解释
  Host->>P: normalize(batch)
  P-->>Host: CanonicalWorkloadRecord
  Note over Host: chat/completion/embedding/…
```

统一内部结构：`CanonicalWorkloadRecord`（`model_input` + `input_kind` + 历史 usage / session 键等）。

示例：

```yaml
activations:
  - name: corpus
    plugin: openai-messages-dataset   # 显式 Profile
    config:
      path: data/requests.jsonl       # → 自动 jsonl Loader Plugin
```

```yaml
  - name: corpus
    plugin: gsm8k-dataset
    config:
      path: hf://openai/gsm8k         # → huggingface Loader Plugin
      split: test
```

---

## 6. 代码地图

| 职责 | 位置 |
| --- | --- |
| Loader 契约 / Catalog | `datasets/preparation/loaders/contract.py`、`catalog.py` |
| 分派门面 | `datasets/preparation/loaders/__init__.py`（`DatasetLoader`） |
| 物理解码实现 | `datasets/preparation/loaders/support.py` |
| 每格式 Plugin 包 | `plugins/loader/<name>/` |
| Dataset Plugin 注册（身份） | `plugins/dataset/registry.py`（+ `generated/`） |
| Profile catalog / Normalizer 执行 | `datasets/preparation/profiles.py` |
| ADR | `.agents/domain/adr/0087-…md` |

---

## 7. 与「之前对齐」的关系

- **行为**：不配 loader、按类型自动、raw 再 Profile —— 此前已对齐。
- **结构（本次）**：从「固定 Module 内部分支」改为「每格式 Loader Plugin + Catalog 发现」（ADR-0087）。
- **Profile 自动探测**：从未恢复；仍禁止（ADR-0060）。
- **Dataset 插件目录很薄**：现行法是 Activation 编译 `DatasetConfig`；Normalizer 在 Chassis（ADR-0079 / 0084）。一 Profile 一 Plugin **身份**，不必一子目录一包。
