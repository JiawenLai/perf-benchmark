# 工作台验收续查：真实 Tempo、TTFT 与 M4 Docker

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

Request ID: `baeac7c8-63fc-49de-b934-38029d34780f`。

后续 [逐请求 TTFT 关联诊断](react-workbench-request-correlated-ttft-2026-10-13.md) 已完成四模式、两形状、五轮采样，区分同一请求的服务端首写与客户端原始内容读取间隔；原正式未定项仍保留。

承接 [上一轮实现与验收](react-workbench-validation-2026-10-12.md)。没有 commit/push；原门槛、原失败记录和全部配对样本保留。

## 本轮结论

- 真实 Tempo 的逐输出覆盖已验证：集成测试和 C32 全采样刷新探针均通过，原 `timeline_without_output_samples` guard 不再失败。
- TTFT 的七个正式未定项仍保留。新增诊断没有足够证据把波动归因于工作台查询，也不能仅由 Go 首次定时唤醒解释。
- 本机标准 Docker 构建仍未通过。已用独立指令定位到当前 VM 的 SVE 能力与 OpenSSL 初始化路径冲突，没有给生产镜像增加全局 `OPENSSL_armcap` 或降级依赖。该句只描述 2026-10-13 当轮。当前镜像在 aarch64 上仅当 `sve-probe` 的 `cntb` 失败时设置 `OPENSSL_armcap=0`，见[用户手册 7.1](user-guide.md#71-宿主机前置)。

## 真实 Tempo 查询链路

临时运行仓库固定的 `grafana/tempo:2.7.2`，只绑定本机 `3200` 与 `4318`。使用仓库 Tempo 配置；为单独映射接收端口，临时配置将容器内 OTLP 监听改为 `0.0.0.0`，数据保存在容器 tmpfs。生产配置未改变。

首先原有真实后端测试通过：

```bash
PERF_BENCHMARK_OBSERVATION_STACK=trace uv run --extra observation pytest -q tests/observation/test_e2e.py
```

随后在该测试的既有 opt-in 分支中增加实际 `create_app` 时间线请求，验证正式 SQLite/ResultReader 与真实 Tempo 的组合：

- 可读输出数等于实际导出的 `benchmark.output_events` 事件数。
- 按 Turn/Attempt 身份关联覆盖；捕获数与正式 `output_event_count` 一致。
- 首末输出纳秒时间戳与请求事实逐值相等。
- 保留原有成功、取消、失败重试、敏感正文与鉴权信息不泄漏验证。

增加后的测试 **4 passed，52.51 s，无 warning**。原先只确认 OTLP 接收及 Trace 可查询，现同时覆盖生产 HTTP 的输出事件投影。模型接口仍是 fixture，不把这项证据称为真实模型或服务端 SERVER span 验收。

为让现有发压探针明确选择真实后端，仅为 benchmark 增加 `--otlp-endpoint`，要求同时启用 `--observation --trace`；默认仍使用原独立 Go OTLP sink。没有增加生产配置层、修改请求执行、指标或 Reader。

```bash
uv run python -m benchmarks.client_saturation \
  --scenario full --concurrency 32 --chunks 64 \
  --warmup 5 --duration 20 --rate 20 --repetitions 1 \
  --observation --trace-mode debug --workbench-refresh \
  --otlp-endpoint http://127.0.0.1:4318 --json
```

实测 **原 guard_errors=[]**：5 次刷新、97 个查询、无 HTTP 错误；最大刷新批 559.189 ms；最多 50 个请求、**3,200 个输出事件**。最终诊断计数为 sent=256、dropped=0、Observer complete=true、exported spans=768、export failures=0。刷新进程 CPU 3.109 s、RSS 高水位 105.125 MiB。

这是一次 C32 全采样功能/覆盖探针，且 VM 正在运行。它不替代先前同条件配对性能矩阵，不证明 C1000 全采样无干扰。此前缺少 Tempo 的失败报告继续保留。

证据：`benchmarks/reports/workbench-trace-real-tempo-2026-10-13.jsonl.gz`、`workbench-tempo-projection-2026-10-13.log.gz`。

## TTFT 因果诊断

原矩阵 C1000/64 的 none、basic、dashboard 与 workbench 都出现过约 56–57 ms 的 TTFT P99；客户端 loop lag P99 没有一致的同步升高。这只说明不能简单归因于工作台，不能据此删样本或认定噪声无害。

采用临时 Go 诊断 fixture：保持原推流、速率、请求及计时逻辑，仅在已有统计锁内记录首个输出写入之前相对定时目标的滞后。源码与 SHA 单独保留，仓库正式 Go fixture 未修改。

VM 停止后执行 C1000/64、warmup=5 s、duration=20 s、rate=20 的三轮 none/workbench 顺序轮换，共六次。所有诊断 guard 通过，每次采到 6,000 个测量区间内首输出唤醒滞后值。

| 诊断轮次 | 模式 | 客户端 TTFT P99 ms | 服务端首输出唤醒滞后 P99 ms |
|---|---|---:|---:|
| 1 | none | 53.66262 | 0.79550 |
| 1 | workbench | 52.16125 | 1.20917 |
| 2 | workbench | 52.34679 | 1.56642 |
| 2 | none | 56.64229 | 1.47913 |
| 3 | none | 52.16758 | 0.67492 |
| 3 | workbench | 54.58417 | 1.27292 |

服务端唤醒滞后 P99 范围为 0.675–1.566 ms，none 也再次出现较高 TTFT。当前没有逐请求关联客户端发送、连接/请求到达、服务端首写与客户端首读，因此不能把两个 P99 相减，更不能把剩余差值称为客户端开销。计时链的其他环节仍是待验证假设。

三轮与仪表化 fixture 都不满足原正式验收的同条件比较范围；**不并入原 180 次矩阵，不改变 29 passed / 7 inconclusive 的判定**。没有根据这些结果修改请求热路径或正式计时点。

证据：`workbench-first-output-diagnostic-2026-10-13.jsonl.gz`、`workbench-first-output-fixture-2026-10-13.go.gz`、`workbench-first-output-driver-2026-10-13.py.gz`。三者都明确属于诊断资料。

## Docker SIGILL 的可复现实证

在此前构建失败点的同一镜像层 `f6aab0645f29` 内执行：

```bash
docker run --rm --entrypoint /opt/venv/bin/python f6aab0645f29 \
  -X faulthandler -c 'import paramiko'
```

返回 **132**，调用栈进入 cryptography 的 `_rust` 原生模块。仅导入该模块也返回 132。将 cryptography 50.0.2 安装到一次性容器临时目录、通过 PYTHONPATH 选择新 wheel，仍返回 132；未改仓库 `uv.lock`。官方 [changelog](https://cryptography.io/en/latest/changelog/#v50-0-2) 说明两个版本分别采用 OpenSSL 4.0.2 与 4.0.3，本轮不把更新本身当作已解决。

OpenSSL 的 [ARM 能力初始化](https://raw.githubusercontent.com/openssl/openssl/openssl-4.0.2/crypto/armcap.c) 在 SVE2 标志存在时调用获取向量长度的函数；对应 [汇编实现](https://raw.githubusercontent.com/openssl/openssl/openssl-4.0.2/crypto/arm64cpuid.pl) 执行 `cntb x0`。

独立探针不导入 cryptography，在同一容器查询 getauxval 后执行同一条指令：

```text
HWCAP 0xefb3ffff HWCAP2 0x1a03f927383 SVE False SVE2 True
CNTB probe exit 132
```

作为区分验证，独立 `mrs x0, midr_el1` 正常返回 `0x610f0000`，退出码 0。强制指定 OPENSSL_armcap 时初始化提前返回；这些强制 mask 的导入成功不证明向量指令可执行，也不能用来宣称修复。

以上证据把失败定位到当前 M4/VZ VM 的 SVE 能力环境与库初始化路径冲突。标准生产 Docker sanity guard 继续保留；本轮没有改宿主/VM 内核、加入硬编码 CPU mask 或降低加密能力来标通过。真实 Linux 部署仍需单独构建验证。

证据：`workbench-sve-probe-2026-10-13.json.gz`、`workbench-midr-probe-2026-10-13.json.gz`、`workbench-sigill-red-2026-10-13.log.gz`、`workbench-cryptography-patch-red-2026-10-13.log.gz`。

## 数据与交付检查

再次核对同一冻结根 `/tmp/perf-query-optimization-20261012`：72 个 SQLite/Parquet 文件 SHA 一致。生产 Reader、core/runtime/pipeline 未改，原 guard_errors/compare 的 AST 与 HEAD 一致。正式逐值及 HTTP 查询验收继续引用上一轮的 65 项读取和 14 项分页边界复测，本轮没有替换其输入或声称新的查询优化收益。

仅新增 benchmark 的真实 OTLP 选择参数和真实后端集成断言；Ruff、`uv lock --check`、diff whitespace 均通过。完整普通 `uv run pytest`：**1336 passed、47 skipped，283.83 s，无 warning**，原始日志为 `workbench-followup-pytest-2026-10-13.log.gz`。真实 Tempo opt-in 四个测试另行执行通过，不把普通测试中的外部环境跳过项标成已验证。

临时 Tempo 容器已删除，Colima 退出并恢复 default Docker context；用户既有容器未单独修改或删除。源码和报告保留在工作区，未 commit/push。
