# Trial 汇总与可配置统计视图

## 坐标与统计口径

实时监测保留时间轴，正式结果按 Trial 的目标负载展示性能。闭环横轴为目标并发；开环为目标 request rate；session rate 单独标注，不换算为 request rate。纵轴选择已记录的指标，同图可展示多个统计值。不允许编辑实测值或定义浏览器端公式。下面是设计调研参考，不代表本项目逐项复刻这些交互。

| 工具或视图 | 横轴 | 纵轴 | 参考价值 |
|---|---|---|---|
| InferenceX / 用户提供的 AgentX 图 | P90 Interactivity，tok/s/user | Total Tokens per $1 TCO，tok/$ | 两轴可选、图表/表格切换、系列过滤；成本与 Interactivity 定义不能直接套用 |
| GuideLLM `plot_latency_vs_request_rate` | 已观测请求速率 | TTFT / E2E 的中位数与 P95，ms | 同图比较延迟统计，不把目标到达率当实测吞吐 |
| NVIDIA GenAI-Perf 官方分析示例 | TTFT | 总系统吞吐，requests/s | 延迟预算与容量取舍；坐标方向与我们的默认方向不同，交换坐标应方便 |
| AIPerf 单次运行时间图 | 请求开始时间或时间片 | TTFT、ITL 或对应遥测 | 实时视图保留时间轴；分桶统计与全程汇总分开 |
| 本项目负载视图 | 已记录目标并发 / 请求到达率 / 会话到达率 | 已保存吞吐或延迟统计 | 每个 Trial 独立，禁止从名称猜负载 |

来源：

- [InferenceX 官方界面](https://inferencex.semianalysis.com/inference)：提供独立的 Benchmark Config 与 Chart Config。上表具体 AgentX 坐标来自用户提供截图。
- [GuideLLM 官方绘图源码](https://github.com/vllm-project/guidellm/blob/main/src/guidellm/benchmark/outputs/plot.py)：`plot_latency_vs_request_rate` 读取 observed request rate 和延迟统计。此处核对的是静态图实现，不声称 GuideLLM 所有界面都有同一组编辑控件。
- [GenAI-Perf 官方分析示例](https://developer.nvidia.com/blog/llm-performance-benchmarking-measuring-nvidia-nim-performance-with-genai-perf/)：展示 TTFT 与系统请求吞吐的取舍。
- [AIPerf 可视化文档（dev）](https://docs.nvidia.com/aiperf/dev/tutorials/metrics-analysis/visualization-and-plotting-with-ai-perf)：区分单次时间分析和多次运行比较；交互面板支持统计切换、自定义轴、运行筛选。dev 文档能力不代表所有已发布版本。

## 本版已实现

测试详情 → 测试结果：

- “关键结果 → 显示指标”：搜索后端已记录的 metric/statistic 组合，添加或取消表格列；保留至少一项；恢复默认四项。
- “轮次汇总”：自动使用 Trial 已记录的目标负载作横轴；混合负载类型分组选择。并发上限不冒充开环目标负载。
- 纵轴选择指标，同图多选 Mean、分位数等后端已记录的统计值；每条线对应一个统计值，点对应独立 Trial。
- 图表与表格共用全部 Trial，现场选择不会将汇总图缩为单点；表格按目标负载排序，每个统计值一列；搜索匹配轮次名称及 ID。
- 点击图中点或表格轮次固定详情；图例可隐藏系列。
- URL 保存 result_metric、result_stats、load_axis、plot_view、columns；刷新恢复，链接可分享。搜索与临时固定详情仅在当前页面保留。
- 使用已有 Cobalt 与 Plotly；不增加依赖。

图表只读当前正式窗口的 Trial 记录，按负载排序连线；重复 Trial 不平均，不合并各 Trial 的分位数。缺失值不补零、不跨缺失点连线；不同单位不能画在同一纵轴中，界面提示查看表格。

用户可选组合来自当前后端响应；显式选择的统计值在切换窗口后缺失时保留并说明，不静默换成其他统计。available 与 unavailable 都保留，以便说明协议或样本不足的原因。样本数不与延迟分位数共用纵轴。

后端不需要增加计算：复用 `/api/runs/{id}/metrics?window=...`。表格和坐标读取同一响应中的单位、值与 availability。秒转毫秒、ratio 转百分数只是显示换算；样本数统计保持计数单位。

## 本版边界

实时页使用已提交的 10 秒时间桶，横轴固定时间，没有将汇总统计冒充实时统计。“全部图表与统计”的补充图仍保留原有预设；Trial 负载汇总位于测试详情主结果页。全站仅保留 Cobalt 桌面布局，最小宽度 1200px。

本版尚未提供用户自定义计算、成本指标、可拖动卡片、多指标同轴叠加、跨 Run 自由作图、服务端保存偏好。没有可信成本、GPU 数量或对应公式时不添加相应指标。实时候选序列完整发现接口另行实现，不能从汇总选项推断。

## 验证

- 单元覆盖后端候选集合、真实零值、缺失指标、样本数单位、多统计系列、开闭环负载选择和偏好保留。
- 桌面浏览器覆盖图表/表格切换、统计多选、刷新恢复、搜索、列选择、图表裁切、轮次切换和诊断跳转。
- 完整构建与回归在合入前执行；具体数量见 PR 验证记录。未启用真实模型/GPU 性能验收，模拟结果不代表真实推理性能。

体验：<http://127.0.0.1:8101/#/runs/demo-baseline?panel=results>。
