# 结果与过程数据分离：schema19 实施和验收

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

## 状态与边界

HEAD为`bddb53f4`；在未提交的schema18归一化实现上完成schema19。无migration、兼容读取或并行结果文件；没有commit/push。
全部执行请求、Attempt、独立生命周期、原始纳秒、精确指标、失败/取消事实和插件扩展仍保留。公式仍由Metrics Backend拥有。

**功能和空间验收通过；6500 req/s完整消费者及C1000/4压力资格仍未通过，不声明整体容量优化完成。**
本轮没有真实vLLM/SGLang服务，模拟fixture结论不代表实际部署性能。

## 实现

1. [字段账本](result-storage-field-ledger.md)区分永久结果、运行时资源、聚合临时状态、外部诊断和派生展示。
2. 删除`result_changes`及通知历史/触发器。单writer同事务保存当前行修订号和提交水位，提交后仅发送非阻塞唤醒。
   实际结果与revision一次写入，不通过触发器二次更新。相同内容不推进，冲突回滚；只有终态不可变约束保留。
3. `read_updates`按`(revision,entity_kind,internal_record_id)`分页补读当前状态，绑定数据库身份。
   同事务跨页、跨页再更新、乱序完成、Attempt提前提交及回滚均有行为测试；通知可丢，周期补读可靠恢复。
4. `SampledOutputTrace`不属于ResultRecord，不进入Saver/SQLite。完整指标计算后仅提取head-sampled前512事件。
   现有Unix datagram单包最多32KiB，无新增应用请求队列；socket缓冲有界，诊断失败不改变正式结果。
   macOS默认单包2KiB已通过本机验证，显式设置发送32KiB、接收64KiB，避免误把正常512事件消息全部丢弃。
5. Observer输出关联Attempt的诊断子Span；SQLite只保存Trace身份、采样决定和概要边界。
   独立observe只能重建当前结果和概要Span，不能恢复事件序列；Tempo缺失/过期/截断/不可达明确显示，不填造ITL。
6. 低频指标的单位、来源、公式和结构复用定义字典；值、可用性、原因与样本计数保持原样。
7. 请求列表只恢复窄投影，不解码完整画像、计划及插件扩展；选择请求再读取详情。
   Console/HTML只读正式汇总与趋势；TUI显示修订号差、事实新鲜度、诊断发送/丢弃，关闭界面不取消Run。
8. Run收尾保留一次诊断覆盖摘要；Observer未返回的计数是未知。结果服务提供该摘要，并从Tempo取事件细节。

读取示例：[read-result-updates.py](../examples/read-result-updates.py)。公开接口及诊断语义见[Observation](observation.md)。

## 功能验证

- 最终完整`uv run pytest`：1288 passed、47 skipped，无warning；跳过项包括真实服务、外部数据和显式Alloy栈。
- `uv lock --check`、生产代码与改动测试Ruff、compileall、`git diff --check`通过。
- 核心10130行，低于10200硬门槛；未修改Executor/Rust实现或其生命周期。
- 固定5000请求、20000实体提交输入，schema17/18/19规范公开记录及40个分页位置的摘要一致。
  唯一允许剔除的字段为正式Attempt的`output_timestamps_ns`；Reader未重新运行指标公式。
- 覆盖重复/冲突、磁盘满、回滚、writer故障、取消、增量分页、Observer重启、TUI退出、通道拥塞、512截断及后端失败。

## 对照口径与失败轮次

schema18源码在修改前冻结到临时目录。schema17使用独立的`bddb53f4`工作树；schema19使用本工作区。
同fixture、C1000、4 chunks、20 events/s、5秒预热、20秒测量；队列8192、批次100、等待100ms未变。
各组按AB、BA、AB三对交替，性能期间不运行测试/编译。完整命令、环境、源码和native哈希及全部失败轮次随记录归档。

首版schema19曾使用触发器二次写revision；归因后撤销该写法，正式布局只保留一次写入。
30000请求的扰动式cProfile中，SQL调用15510→11959，SQL耗时1.75→1.42秒；这些数字不作为正式性能成绩。
所有首版记录仍保留，不混入最终候选中位数。
性能测试之后仅修正Run启动时从数据库分配revision而非写死1，增加冷启动行为测试；批次消费及测量窗口代码不变。

## 空间与读取

### 同一固定输入（5000请求）

| 项目 | schema17 | schema18三轮中位数 | schema19三轮中位数 |
|---|---:|---:|---:|
| 完整SQLite | 27,705,344 B | 4,571,136 B | 4,431,872 B |
| B/Turn | 5541.1 | 914.2 | 886.4 |
| 完整Saver req/s | 11914.7（单轮） | 9635.0 | 9956.0 |
| 请求分页P99 | 单独保留原始记录 | 12.34 ms | 11.50 ms |
| 全部当前结果补读 | 历史日志接口 | 1.342 s | 1.183 s |

空间相对schema17减少84.00%，相对schema18减少3.05%。新补读索引成本已经计入完整SQLite，未声称节省整个旧通知表比例。
上述Saver容量不等同于完整Metrics+Saver或HTTP能力。

### 最终C1000/4短测

三轮schema19执行完成、全部事实提交，压力资格均indeterminate；schema18有两轮执行完成但资格不合格，另有一轮队列过载。
下表只比较执行完成的**未通过资格**轮次；过载轮次另外保留，不把0 req/s或部分结果混入该中位数。

| 项目 | schema18（2轮） | schema19（3轮） |
|---|---:|---:|
| req/s | 2401.75 | 2456.60 |
| 完整B/Turn | 1153.82 | 1106.88 |
| TTFT P99 | 55.765 ms | 56.470 ms |
| E2E P99 | 214.491 ms | 207.771 ms |
| 客户端CPU核当量 | 1.256 | 1.253 |
| 进程RSS高水位 | 502.28 MiB | 531.22 MiB |

相对schema18空间再降4.07%；相对上一轮schema17同fixture中位数6348.75 B/Turn降低82.57%。
本轮额外schema17固定输入对照也通过80%门槛；历史HTTP值只用于参考，不伪装成本轮新增的三对HTTP基线。
实际压力三轮分别596.76、603.12、584.13，仍低于950；没有改变资格容差或以更长延迟维持压力。
TTFT P99 +1.26%、E2E P99 -3.13%，没有超过10%尾延迟回退门槛，但压力未通过。

### 百万请求离线规模

- Session/Turn/Attempt各100万，全部提交；请求事实关联和原始时间点核对0处不一致。
- 完整SQLite867,794,944 B（867.79 B/Turn）；SQLite/WAL/SHM采样峰值870,110,080 B。
- Metrics临时磁盘采样峰值1,350,598,656 B，完成后确认目录删除；峰值RSS1,308,540,928 B。
- HTML1,203,244 B，只包含汇总与趋势；导出0.742秒。
- 生成+Metrics+保存+聚合收尾238.14秒；精确聚合收尾26.96秒；Saver收尾0.0087秒。
- 40个深分页最大值/P99口径2.598秒；之前schema18规模记录2.527秒，约+2.8%（该基线为前一轮记录）。
- 当前结果重建3004页，共300万实体及正式汇总；188.29秒，页面P99约66.20ms，最大130.32ms；无整个Run物化或随请求增长的Reader缓存。

最终数据库比已保存schema18百万规模记录912,482,304 B减少4.90%。
各磁盘峰值发生时间不一定相同；分项上界合计约2.22GB，不把它当作同时发生的实测峰值。
百万离线测试没有HTTP、不是长测或一周验收。

## 消费能力与剩余归因

100000请求、预生成完整事实流、Session启动和终态都在计时内，Metrics+Saver单owner完整消费：

- schema18三轮中位数5764.04 req/s；schema19为5908.07 req/s，提升2.50%。
- 距6500目标仍差591.93 req/s（9.11%）；需要相对当前再提升约10.02%。
- 单独Saver已超过预算；没有证据触发SQLite替换或恢复结果进程。完整链路不能仅凭单独存储达标宣布完成。
- cProfile显示30000请求约550万次递归事实校验，剩余Python校验/对象遍历与Metrics工作值得继续隔离测量。
  profiler改变执行成本，不把其百分比直接解释为正式GIL时间。

本轮并未解决C1000请求补充能力与结果处理竞争；当前压力差约353，不能靠增加RSS预算或删除正式事实声称通过。

## 控制组与Observation

### 控制组：schema18 → schema19

两组各六轮AB、BA、AB，全都通过既有压力及调度资格。

| 组 | 吞吐 req/s | TTFT P99 | E2E P99 | 客户端CPU核当量 | RSS高水位 |
|---|---:|---:|---:|---:|---:|
| C100/4 | 492.20 → 490.00 | 52.153 → 51.269 ms | 202.312 → 201.389 ms | 0.392 → 0.386 | 256.02 → 247.41 MiB |
| C1000/64 | 300.00 → 300.00 | 51.381 → 53.068 ms | 3202.185 → 3203.556 ms | 0.481 → 0.467 | 370.44 → 344.81 MiB |

C100/4吞吐变化−0.45%，C1000/64为0%；没有稳定超过5%的回退。

### Observation和结果查询

schema18/19均开启Observation、1% head-sampled Trace及相同分页查询的三对对照：吞吐中位数2282.8 → 2302.2 req/s；
TTFT P99 56.107 → 57.166 ms，E2E P99 208.347 → 209.910 ms；全部执行完成但C1000/4压力资格仍未通过。

另对schema19单独做off/on、on/off、off/on三对，对比的是Observation＋Trace＋查询的组合成本：

| 项目 | off | on |
|---|---:|---:|
| req/s | 2473.55 | 2247.25 |
| TTFT P99 | 56.448 ms | 55.983 ms |
| E2E P99 | 208.176 ms | 208.382 ms |
| 客户端CPU核当量 | 1.270 | 1.260 |
| 运行窗口客户端＋Observer采样RSS峰值 | 415.38 MiB | 544.88 MiB |

- 组合吞吐成本约9.15%；TTFT P99 −0.82%、E2E P99 +0.10%。六轮均执行完成，仍没有压力资格pass。
- Observer运行窗口CPU约13.99秒/20秒（0.70核），自身RSS约126 MiB；同时采样的客户端＋Observer峰值增加约129.5 MiB。
  这与包含准备、收尾的进程RSS高水位不是同一口径。
- 三轮输出诊断分别发送574、583、574包，丢弃0；对应输出子Span及两种概要Span共1722、1749、1722条，OTLP失败0。
  样本只覆盖head-sampled请求，不把1%诊断覆盖当作全量事件持久化。
- 测量后最后一次读取快照的revision差分别12、0、0；关闭回执三轮均`complete=true`，确认最终追平。
  差值不是未读请求数。状态快照新鲜度约0.41–0.61秒；本轮没有记录每次提交到Observer的完整延迟分布，不能据此宣称补读P99。
- 每轮138次结果服务请求，0错误；六个查询循环中最慢约0.98–1.01秒。
  HTTP fixture的诊断后端没有返回真实事件序列；Tempo返回、截断及失效的功能测试用固定响应验证，未覆盖真实Tempo部署性能。
- 通道拥塞和Observer退出的故障测试会丢弃诊断包，正式请求仍能补读；真实短测的0丢弃不代表任意负载下不会丢。

### C1000/4逐轮记录

| 轮次 | 布局 | req/s | 实际压力 | Metrics/Saver队列峰值 | 最终提交Turn | 资格/执行 |
|---|---|---:|---:|---:|---:|---|
| 1 | s18 | 2438.65 | 591.54 | 7267/5207 | 61795 | indeterminate / 完成 |
| 2 | s19 | 2456.60 | 596.76 | 7218/4633 | 61983 | indeterminate / 完成 |
| 3 | s19 | 2483.15 | 603.12 | 7294/4472 | 62869 | indeterminate / 完成 |
| 4 | s18 | 2364.85 | 581.01 | 7678/4717 | 60558 | indeterminate / 完成 |
| 5 | s18 | — | — | 测量窗前过载，峰值采样不可用 | 11476（部分） | Metrics队列过载失败 |
| 6 | s19 | 2384.35 | 584.13 | 7658/4712 | 60899 | indeterminate / 完成 |

队列峰值口径包括排队、处理和控制任务，详见原始记录。失败轮次不是零压力成功样本。
短HTTP脚本没有单独计时最后一次提交/完整flush，提交数量已核对；完整收尾耗时只在owner和百万离线记录中计时。


## 未通过与未覆盖

- 6500 req/s完整消费者、C1000/4三轮压力资格：未通过。
- 因短测资格未通过，按计划未启动三轮120秒及十分钟HTTP验收。
- 真实模型服务、真实服务端Trace父子关系、GPU/Alloy实际部署及一周运行：未覆盖。
- 全量正式事实仍随请求数增长；按867.8–1106.9 B/Turn及6500 req/s估算，十分钟约3.38–4.32GB、一周约3.41–4.35TB，另加临时聚合和诊断后端。
  这是条件估算，不是已实现6500 req/s或恒定空间承诺。

## 复现

```bash
uv lock --check
uv run pytest
uv run python -m benchmarks.result_owner --requests 100000 --identity-order prepared
uv run python -m benchmarks.result_storage --requests 1000000 --streaming
uv run python -m benchmarks.client_saturation --scenario full --identity-mode prepared \
  --concurrency 1000 --chunks 4 --rate 20 --warmup 5 --duration 20 --repetitions 1 --json
uv run python -m benchmarks.client_saturation --scenario full --identity-mode prepared \
  --concurrency 1000 --chunks 4 --rate 20 --warmup 5 --duration 20 --repetitions 1 \
  --observation --trace-mode observe --results-refresh --json
```

脚本、原始记录、旧新源码快照和中间失败记录见[验收档案](../benchmarks/reports/result-process-separation-2026-09-30.json.gz)。
源码、native版本和环境均须保持一致后重新交替测量；档案包含测量版本及最终冷启动修正版本的区分。
