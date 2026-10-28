# CSV 文件句柄：上游修复与最终依赖环境

2026-10-28。全部诊断、依赖解析及下述功能检查均为本地 CPU 操作，没有发送推理、修改服务或回填旧 Run。

## 原因与修复来源

新增离线 count 测试后的全量检查保留原失败：**2985 passed、1 failed、50 skipped、2 deselected**。唯一失败为 HF CSV 本地格式测试，`-W error` 把未关闭文件的 `ResourceWarning` 收为失败。一次带 `tracemalloc=10` 的精确复现再次失败（9.09秒），分配栈指向 `datasets.utils.file_utils.xpandas_read_csv` 新建的二进制流。

该包装把 `xopen(path, "rb")` 直接传给 pandas，却没有保留和关闭自己创建的流；pandas 在迭代结束时按外部流处理并 detach，最后的流引用随即丢失。问题发生在 `datasets.load_dataset()` 返回之前，不能通过修改本工具后续 source.close 修复。归属为上游依赖缺陷，不计作本工具原有产品 bug。

官方修复为 [commit 684c57edeea9d2f5ecbebfbbe92455f38c94e656 / PR 8786](https://github.com/huggingface/datasets/commit/684c57edeea9d2f5ecbebfbbe92455f38c94e656)，2026-10-15。它保留流引用，并在正常结果、异常及迭代器关闭时关闭自有流。当前已发布的 5.1.0（2026-10-05）及原 5.0.1 均不含该修复；已逐函数比较固定源码，未把升级到最新发布版误称为修复。

## 唯一声明依赖与公开 API 适配

`pyproject.toml` 只改变三个既有依赖声明：

- datasets：直接 PEP 508 Git 引用，固定上述完整官方 SHA；pip 与 uv 使用同一来源。
- transformers：`>=5.21,<6`。
- tokenizers：`==0.23.3`。

固定 datasets 要求 Hub `>=1.31,<3`，与旧 Transformers 4.x 的 Hub `<1` 不相容，因此采用当前受支持的 HF 依赖组合。复制旧 lock 后解析为 87 个包，14 个条目变化（含移除）：datasets 为 `5.1.1.dev0`、Transformers `5.21.0`、tokenizers `0.23.3`、Hub `2.3.0`；httpx/httpcore 替换为 httpx2/httpcore2 `2.16.0`，新增其余小型依赖。其余包保持旧 lock。没有强制忽略依赖、override、vendor patch、兼容层或备用来源。

Transformers 5.21 的 `apply_chat_template` 默认 `return_dict=True`。独立环境的既有两个 tokenizer 测试因此精确失败；本工具两个调用显式增加 `return_dict=False`，继续返回原有 token-ID 列表合同。没有版本分支、公式或测量版本变化。

## 验证与保留边界

- 官方 fixed 环境的单次 CSV `-W error` / tracemalloc 检查通过。
- 两处公开 API 参数适配后，现有 HF loader、tokenization、ServeGen 检查 **31 passed、0 skipped、0 warning**；ServeGen 使用已存在的真实外部资产。最初缺少资产环境变量的 3 个 skip 与两个 API 失败报告均保留。
- 32 条冻结请求（随机/GSM8K 各16条）在旧 4.57.6 与新 5.21.0 下，模型文件、每条完整 token-ID hash、渲染文本 hash、单条和批量计数全部相同；随机总数仍为 **8192**，GSM8K 为 **1212**。这不改变旧服务实测随机输入 **8529**，也不证明任意模型或消息完全等价。
- 正式主环境 sync 保留 Observation / production-traces extras，Pillow `11.3.0`、SciPy `1.18.1`；安装后的 Git direct_url 与官方文件 SHA 均匹配。465 个源文件中，本次仅改变 tokenizer 的两处参数及 pyproject/lock；native 仍为 `6741f0714a689aaf9d468211cad64055b9cb9d2887291fff7e99da08724ebb72`。Rust 源未变。
- `uv lock --check --offline`、`uv pip check` 均通过。最终新环境全量 pytest/Executor coverage 由主报告单列，局部通过不替代全量门槛。旧真实矩阵仍保留各自执行时的源码、环境和正式事实。

新依赖环境的首次全量覆盖检查保留为 **2983 passed、3 failed、50 skipped、2 deselected**，综合覆盖率 **95.42%**。三项失败全部是同一 E2E 测试把旧类名 `PreTrainedTokenizerFast` 写死；新库的该公开构造器指向 `TokenizersBackend`，测试 fixture 保存的真实配置也相应改变，协议、Run 成功状态和指纹断言已经通过。生产按真实配置记录名称是正确行为。全量结束后仅将测试预期改为 fixture 所用公开构造器的 `.__name__`，三个本地模拟协议场景全部通过；没有改生产事实或旧 Run 类名。该次覆盖率仍对应不变的生产源码/native；最终干净全套由主报告另行记录，不用这轮有失败的结果冒充全通过。

测试预期修正后的最终普通全套为 **2986 passed、50 skipped、2 deselected、0 warning**，`-W error`、exit0，544.24秒。独立收尾审计确认465个源文件、最新测试及native哈希与冻结值全部相同，实际依赖版本和官方Git来源一致；上述95.42%覆盖率的生产源码未变。详见 [最终验证记录](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.scratch/real-serving-2026-10-28/final-clean-validation/FINALvalidation.json)。原有Rust debug/release各72通过及fmt/clippy记录保留，未重复运行；真实服务功能gate由主报告独立记录。

首次 HTTPS Git 拉取超时、初次 scratch metadata 缺少构建文件、直接 archive URL 格式限制，以及主环境首次构建工具索引 TLS EOF 均独立留档，未判作源码或测试失败。Git 使用任务局部 SSH 路由成功；最后使用已有缓存完成锁定环境安装，没有修改全局网络设置。

证据均相对 `.scratch/real-serving-2026-10-28/`：`hf-csv-resource-diagnosis/` 保存原分配复现及官方 commit/tag 源码；`hf-modern-stack-dry-run/` 保存解析差异、Git/归档来源、API RED/GREEN、`qwen-compatibility-comparison.json`、`main-source-freeze.json` 与全部安装/依赖检查日志；`hf-modern-stack-e2e-diagnosis/` 保存三项类名断言 RED/GREEN、全量覆盖结果的独立只读审计和测试修正后的465源冻结。原始失败的 `final-repository-validation/full-pytest.xml`、`final-modern-hf-validation/full-pytest.xml` 均未覆盖。
