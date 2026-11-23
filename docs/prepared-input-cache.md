# 跨 Run 准备缓存

同一设备上，相同数据与准备设置的不同 Run 自动复用已完成的输入准备。`dataset generate`
已有完整生成包缓存；这里覆盖 Run 中的 Loader → Normalization → Selector → PreparedCorpus。
不需要增加缓存开关或复制生成配置，不缓存请求执行、响应、指标或 Run 结果。

## 命中路径

首次打开 Loader，取得源快照 `fingerprint`，再查准备缓存。命中后加载 selected Arrow metadata，
直接将正文文件映射为只读 mmap，解码不可变 plans。不会读取原始 batch，不调用 Normalization
的 prepare/normalize_batch、Selector，也不构造 tokenizer。Loader 的打开、身份验证、缓存完整性
校验和 plan 解码仍然执行，因此第二次不是零耗时。

Normalized/Selected 中保留源 Session/Turn 标识；每个 Run 的实际 Session/Turn ID 继续由当前
Trial 生成，运行状态、重试、计时和测量事实不进入输入缓存。

## 身份与失效

缓存键覆盖 Loader 源指纹与 schema、三个准备 Stage 的解析配置和实现身份、配置目录绝对路径、
seed、`tool_content`（默认 `send`）、tokenizer 文件内容、Python/相关依赖版本以及公共实现源码。批大小也在配置身份内。
键中加入 `tool_content` 后，升级前已有的准备缓存对不上，下一次准备会重建一次。
typed settings 的稳定哈希复用已安装的 Hugging Face `Hasher`；tokenizer 身份只读取资产文件，
不加载 Transformers 模型。实现修改、数据快照或上述设置变化会得到新条目。

内置实现按当前 `perf_benchmark` Python 源码内容失效；外部插件同时覆盖其实现目录中的 Python
源码，包括本地 helpers。外部资源或非 Python 扩展变化须通过源指纹或显式插件配置表达。
转换必须只依赖这些显式输入；不能偷偷读取当前时间、环境状态或远端可变资源后复用旧身份。

## 存储与生命周期

默认路径为 `platformdirs.user_cache_path("perf-benchmark") / "prepared/v2"`，macOS 通常为
`~/Library/Caches/perf-benchmark/prepared/v2`。这是输入资产缓存，包含数据集请求正文与数据集
提供的 headers，和 Run SQLite/Parquet 正式结果的七天保留策略无关。manifest 只保存哈希与
无正文计数，不保存原始配置或连接凭据。

按 key 使用现有 FileLock 串行化构建。所有缓存 IO 和校验在线程中执行；先写私有临时目录，
完整成功并确认输入未变才原子发布。失败或取消不发布不完整条目。读取时验证文件 SHA256、
Arrow schema、计数和正文引用范围；损坏条目重新构建，不执行旧格式迁移。

每个 Run 独立持有只读 mmap，关闭当前 Run 不删除共享成品；缓存命中仍按正常的三个 Stage
生命周期报告 completed，不伪造逐 batch 处理事件。命中情况保存在 Run metadata 的
`preparation_cache.hit`。没有自动容量淘汰；停止使用相关缓存的所有 Run 后可手工删除目录。

## 验证

行为测试位于 `tests/pipeline/test_preparation_cache.py`，包括独立 Run 命中、禁止重新处理、
新执行身份、内容变化失效、损坏重建、取消、并发与 mmap 生命周期。

`benchmarks/preparation.py --prepared-cache-dir <目录>` 走实际 `PreparedCorpus.prepare()`，
复用同一目录、每次启动新进程可测跨进程命中；不传该参数测未复用准备产物的完整基线。

## 2026-10-15 首轮验收记录

功能已加入工作区并完成本轮验收。用户明确批准将核心硬门槛调整至 10,500 行，规模检查与
相关回归均已通过。

Apple M4 / 16 GiB，使用已有两组各 2,000 条、约 3.8 MB 的本地 fixture；HF 缓存预先命中，
每个样本启动独立 Python 进程，离线运行。基线和跨 Run 缓存按 AB/BA 次序交错测量：已有
token 画像的负载测 7 对，需要本地 tokenizer 的负载测 3 对，避免分组先后与机器状态漂移。

| 负载 | 基线准备中位数 | 命中准备中位数 | 准备耗时下降 | 含启动退出的基线/命中中位数 | 基线/命中峰值 RSS 中位数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 已有 token 画像 | 0.667 s | 0.566 s | 15.2% | 0.999 / 0.890 s | 199.5 / 184.0 MiB |
| 需要 tokenizer 重算 | 3.025 s | 0.574 s | 81.0% | 3.375 / 0.918 s | 331.1 / 184.5 MiB |

准备范围为 Loader 打开至 plans 构造、全部 Session 物化，不含 HTTP 执行或模型服务。
上表是多次命中中位数，不是首次构建后第二个单次样本。此前固定先后分组有时间漂移，已有
画像的负载曾出现 0.694 / 0.833 s 的基线/命中中位数；原始分组与交错测量全部保留在本地
`benchmarks/reports/cache-audit-2026-10-15/` 下，不以单次最好值验收。交错样本中两类负载
均逐对改善，内存没有增加；正文与所选计数由行为测试确认一致。

验证结果：

- 调整门槛前的全量覆盖率运行：1,824 passed、47 skipped、1 failed；唯一失败为核心代码规模。
- 用户批准调整门槛后的规模与相关定点回归：82 passed，无 warning，包含 13 项缓存行为测试，
  以及规模边界、等待取消终态、BlobStore 和 tokenizer 验证。此前的唯一失败已通过。
- 执行链语句与分支综合覆盖率 94.85%；`uv lock --check`、Ruff 与差异检查通过。
- 首轮核心规模：10,405 行，较 HEAD 增加 216 行，低于用户批准的 10,500 行硬门槛。
  8,500 行预警、统计分类与原有校验保持不变。

## 2026-10-15 代码精简

核心代码从 10,405 行降至 10,390 行，净减少 15 行。没有移动职责或调整统计分类。

- 缓存校验直接使用 Arrow 列运算，去掉整批 metadata 转为 Python 字典的过程；仍检查
  schema、计数、连续 Session ordinal 和全部 payload 引用的配对、非负及越界条件。
  Session 计数直接核对实际列的去重数量和边界，避免根据损坏 manifest 中的巨大计数构造集合。
- 删除重复保存的缓存 key，复用既有临时目录完成原子发布。
- 使用标准库 `ExitStack` / `AsyncExitStack` 管理资源，保留失败和取消时的清理顺序；
  删除 sealed BlobStore 导出时不再需要的游标恢复。

新增 6 类损坏缓存回归覆盖空值不配对、负值、整数溢出和错误 Session 计数。独立复核对
729 组边界输入比较精简前后的引用校验，结果一致；缓存命中、重复导出和取消释放均保留验证。

同一份 2,000 行 selected Arrow、7 轮 AB/BA 对照、每轮每种实现 10 次，校验步骤的中位
耗时由 4.96 ms 降至 0.11 ms。该数字只衡量校验步骤，不表示整个加载过程提速约 45 倍。
另做的前后分组完整准备测量存在波动，尚不能据此确认完整准备耗时的改善；完整准备仍包含
Loader 打开和 plans 构造等开销。原始测量保留在本地
`benchmarks/reports/cache-audit-2026-10-15/simplification-benchmarks.json`，不纳入 Git。

额外将警告转为错误的全量检查得到 1,830 passed、47 skipped、2 failed，执行链综合覆盖率
94.85%。两项失败均为资源警告：

- 测试中的 urllib 404 `HTTPError` 响应没有关闭，随后被其他测试触发 GC。已用响应的
  context manager 关闭；相同强制 GC、tracemalloc 和 `-W error` 复现由失败转为通过，
  连同原报错测试共 2 passed，没有警告。只修改测试，没有改动 HTTP 执行链。
- CSV 用例发现 datasets 5.0.1 内部文件 owner 没有关闭。完全不导入本项目、直接同步调用
  `datasets.load_dataset("csv", ...)` 仍可复现；普通定点用例通过，没有 warning summary。
  保留此项严格检查限制，没有猴补丁或警告屏蔽。最小复现及依赖源码证据存于本地
  `benchmarks/reports/cache-audit-2026-10-15/upstream-csv-resource-warning.md`。

修复测试响应关闭后，按项目普通验证命令执行全量覆盖率回归：1,832 passed、47 skipped、
0 failed、0 errors，耗时 459.19 s；执行链语句与分支综合覆盖率 95.00%（语句 96.51%、
分支 90.75%）。跳过项要求显式启用真实服务、外部数据集或专项性能环境，本轮没有新增
跳过。该结果不表示上游 CSV 在 `-W error` 下的问题已修复。

`uv lock --check`、Ruff 和差异检查通过；核心规模检查为 10,390 行，低于 10,500 行。
全量 XML 和 coverage JSON 保留于本地同目录的 `simplification-final-suite.xml`、
`simplification-final-coverage.json`。

2026-10-16 继续独立核对 CSV 严格检查：当前锁定的 datasets 5.0.1、pandas 3.0.5 仍可在
未导入本项目时复现文件 owner 警告；直接由 pandas 打开路径或由调用方管理 buffer
均无此警告。警告发生在 `load_dataset()` 准备 CSV 期间，早于 Loader 取得返回的
Dataset；该对象没有公共 `close()` API，项目的 source 收尾无法取得已丢失的文件 owner。
因此此项仍需依赖侧修复，未改写 CSV 加载路径或依赖锁。Loader 文件普通回归为
12 passed、无 warning summary；CSV 定点的 `-W error` 仍为 1 failed，不能记为已解决。
