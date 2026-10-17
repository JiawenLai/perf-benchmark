# 压测现场可视化验证记录（2026-10-16）

本轮在已有 Workbench、Observation 与 Trace 读取边界上增加默认“压测现场”视图，以及请求切片、客户端终态区间和诊断下钻。验证对象是本地未提交的最终实现；未执行 commit 或 push。

下方原始检查记录保留首轮实现的验收结果；继续优化后的变更与最新检查见文末“追加优化验证”，不能将首轮通过结果替代追加轮次的全量检查结论。

## 检查结果

| 检查 | 本轮结果 |
| --- | --- |
| `uv lock --check` | 通过 |
| 前端单元测试 | 31 passed |
| 前端 TypeScript 类型检查 | 通过 |
| 前端生产构建 | 通过 |
| 前端格式检查 | 通过 |
| Python 全量测试，最终持久化报告轮次 | 1,880 passed，47 skipped；0 failures，0 errors；JUnit 记录总数 1,927，耗时 375.259 秒 |
| 直接相关 Python 读取行为，`-W error` | 49 passed，4.25 秒；没有 warning 或失败 |
| Playwright 浏览器测试 | 10 passed，2 skipped；0 unexpected，0 flaky；报告耗时 348.866 秒 |

前端单测、类型、构建和格式检查覆盖最终文案版本。Python 最终运行命令为：

```bash
uv run pytest -q --junitxml=/tmp/workbench-scene-pytest-20261016.xml
```

已核验该进程结束，且 JUnit XML 完整闭合。47 项跳过来自需要显式提供的官方样本、真实模型服务、本地数据集、Alloy 栈及性能验收开关；不把跳过项计为通过。JUnit 不保存 pytest 的 warnings summary，本轮没有取得全量控制台警告计数，不能用 XML 测试名中的 `prewarning` 推断运行 warning 数。补充以 `-W error` 检查了工作台、结果投影、请求时间线、结果服务与统计读取的 49 项相关测试，全部通过；前端测试、类型与构建输出也未报告 warning。

首轮全量 Python 测试受工具的 260 秒执行时限截断，进度约为 61%，没有完成，不能作为通过依据。上表仅使用随后完整结束并写出持久化 JUnit 的轮次。

## 浏览器交互与数据边界

通过的场景包括默认现场、Trial 与请求选择、现场到诊断与结果视图的往返、移动端宽度、真实冻结 SQLite/Parquet 读取、百万级请求分页、Turn 与全部 Attempt、图表和时间范围、正式比较、过期与迟到响应隔离、子路径部署、重复导航，以及实际 CLI 子进程启动与取消。

请求切片展示当前筛选下已提交的真实总数，并按原有请求顺序取前 6 条，不称为最慢或最近请求。只有选中请求后才读取其客户端终态区间和 Trace 信息；未提交的在途请求不由当前时间补画。界面保留原始 TTFT/E2E 单位和不可用原因，不把输出事件当作 token。

时间范围或 Trial 改变时清理旧请求选择。进入诊断视图后卸载现场查询与图表；返回后使用当前范围。请求明细或 timeline 返回 410 时，同一 Run 的缓存明细和 Trace 入口失效，汇总结果继续可读。零时长区间保留文字证据但不绘制有宽度的色条，小正区间按实际比例显示；请求卡片动效遵循 reduced-motion。

## 请求并发与五分钟刷新

| 测量范围 | 观测结果 |
| --- | --- |
| 新默认现场首次加载及手动刷新 | 浏览器请求峰值 4，完成 19 次 API 请求 |
| 原六项指标场景进入稳定状态后的五分钟刷新 | 请求峰值 4，完成 600 次 API 请求，series 响应累计 384,514 字节 |
| 现场切换到结果页的启动过渡 | CDP pending 请求峰值 8，保留该观测，不声称切视图期间始终不超过 4 |

前端 API 的四槽执行限制仍保留。浏览器 CDP pending 计数与执行槽位不是同一个测量对象；本轮没有证明过渡阶段的 CDP pending 峰值满足四请求门槛，也没有用稳定阶段结果代替该结论。

五分钟测试明确在页面切换、图表选择和初始请求全部稳定后开始计量，验收原有六项指标场景的持续刷新；新默认现场首屏与手动刷新单独验收。六项指标场景实测为 5 个有数据的 Plotly 实例、9 个数据点，不为不可用指标补造图形或数据。

| 经过时间 | 强制回收后的 JS heap，十进制 MB | DOM 节点数 |
| --- | ---: | ---: |
| 0 秒 | 10.18 | 5,537 |
| 60 秒 | 12.00 | 5,699 |
| 120 秒 | 12.68 | 5,699 |
| 180 秒 | 12.82 | 5,699 |
| 240 秒 | 12.51 | 5,699 |
| 300 秒 | 12.59 | 5,699 |

DOM 在 60–300 秒采样中保持 5,699；heap 从 10.18 MB 到 12.59 MB，采样峰值约 12.82 MB。这是五分钟浏览器刷新样本，不外推为无限运行无增长。测试同时覆盖页面隐藏时暂停刷新、恢复可见后继续，以及测试进入终态后停止定时轮询。

首次将切视图过渡混入稳定刷新范围的测量出现 pending 峰值 8，该记录保留。最终通过的峰值 4 仅适用于上文明确的两个测量范围。

## 未验收范围

两项 Playwright 跳过场景分别要求显式的固定版本 Grafana 栈，以及真实已提交 Trace Run、测试入口和鉴权条件。本轮未完成真实 GPU 监控、Tempo 输出 Span 或跨服务链路的现场验收；不把冻结结果数据上的浏览器交互验证写成真实模型服务压测或测量开销验收。

最终文案与已有品牌图标在同一生产构建中重新检查。只读本地预览使用真实 Trial ID 和显式时间范围：`http://127.0.0.1:8090/#/runs/edges-64?trial=edges-64%3Atrial&from=0&to=now`。该冻结 fixture 的默认 Run 时间范围与部分请求记录不一致，因此预览显式扩大范围；不修改数据，不将示例结果作为真实服务容量结论。

最后用独立浏览器会话确认现场存在、六张请求卡可见、无页面横向溢出，页面异常与控制台日志均为空。品牌图标使用已有 `p/` 字样的内嵌 SVG，避免浏览器额外请求不存在的 favicon。

## 本地证据

原始报告、截图和浏览器运行产物保留在本机临时目录，不纳入 Git：

- Python 最终报告：`/tmp/workbench-scene-pytest-20261016.xml`
- Playwright 最终报告：`/tmp/workbench-scene-final-browser-report.json`
- Playwright 运行产物：`/tmp/workbench-scene-final-browser-artifacts/`
- 桌面现场截图：`/tmp/workbench-scene-desktop-2026-10-16.png`
- 请求下钻截图：`/tmp/workbench-scene-request-2026-10-16.png`
- 移动端截图：`/tmp/workbench-scene-mobile-2026-10-16.png`
- 最终文案现场局部截图：`/tmp/workbench-scene-preview-final.png`
- 最终文案请求证据截图：`/tmp/workbench-scene-preview-request-final.png`

本文件只保留紧凑结果和验收边界。临时路径不保证跨机器或长期保留。

## 追加优化验证

压缩任务头部、筛选栏、阶段区域与空轮次列，增加轮次、趋势和请求证据的页内跳转。请求切片改为每页六条，复用既有分页与最多四页缓存；翻页保留选中证据，Trial、时段或请求状态变化时回到第一页并清除旧选择。请求状态只筛选请求列表，不改变正式汇总和趋势。只包含一个采样时刻的曲线明确提示无法观察趋势，不补点。

浏览器检查发现原 Plotly 数值日期输入会受到浏览器时区影响，而坐标和 hover 标为 UTC。已将趋势点和单点坐标范围统一为 UTC ISO 字符串，保持原始 epoch 毫秒事实不变；框选结果继续经 UTC 解析。真实冻结点 `1790639999000` 对应 `2026-09-28T23:59:59.000Z`，不能显示为北京时间后仍标 UTC。此修复同时作用于现场和测试结果中的公共曲线。

在相同 1440 × 1000 桌面窗口和同一冻结 fixture 下，完整页面高度从 3,521 px 降至 2,678 px（约减少 24%），现场起始位置从 518 px 提前至 356 px；请求行高度从 165–189 px 降至 89–126 px。该记录只描述布局密度，不作为性能吞吐提升的证据。补齐有名称分组的语义，调整浅色文字的对比度，并保留 reduced-motion。

| 追加轮次检查 | 结果 |
| --- | --- |
| `uv lock --check` | 通过 |
| 前端单元测试 | 35 passed |
| 前端类型、构建与格式 | 通过 |
| 工作台与 Observation 相关 Python，`-W error` | 49 passed，4.05 秒 |
| 全量 Python，`-W error` | **1 failed，1,879 passed，47 skipped，381.44 秒** |
| Playwright 快速回归 | 分批执行的 10 个不同场景均通过；未重复五分钟场景 |
| 自动 WCAG 2 A/AA 检查，桌面选中请求页 | 0 violations；27 passes；纸纹背景下 50 个文字节点的对比度仍为 incomplete，不宣称完整无障碍合规 |

新增浏览器回归在 `Asia/Shanghai` 时区核对真实点的 UTC hover 文本，验证框选 `2026-09-28 23:59:58` 至 `2026-09-29 00:00:01` 后，URL 分别为 `1790639998000` 与 `1790640001000`。请求翻页、跨页保留证据、失败状态筛选、筛选重置、时段重置、诊断返回与移动端 reduced-motion 均通过。最终 375 px 页面宽度为 375 px，无横向溢出，页面异常与控制台错误为空。

全量严格检查唯一失败为 `tests/loader/test_hf_datasets.py::test_hf_datasets_prepares_common_local_formats[csv-.csv]`：Pandas CSV 读取收尾产生 `ResourceWarning: unclosed file`，由 pytest 转为 `PytestUnraisableExceptionWarning`。同一测试单独以 `-W error` 运行也失败；本次没有改动 Loader、该测试或相关依赖，未通过忽略警告来宣称全量通过。该仓库级严格检查仍未通过。

追加轮次未重复首轮五分钟刷新压力测试，亦未补做真实 GPU、Tempo 或跨服务采集验收。此前视图切换过渡的 CDP pending 峰值 8 的限制仍保留。

追加轮次的 Python XML 和完整日志位于 `/tmp/workbench-polish-pytest-20261016.xml` 与 `/tmp/workbench-polish-pytest-20261016.log`，不纳入 Git。

追加轮次截图为 `/tmp/workbench-polish-final-desktop-2026-10-16.png` 与 `/tmp/workbench-polish-final-mobile-2026-10-16.png`，仅保留本地。

## 工作区结构调整

针对顶部集中堆放操作的问题，删除全局筛选栏和页内跳转按钮，改为上下文栏与主画布：

- 桌面应用导航为 84 px 的图标加文字栏，任务页移除重复的通用页眉。
- 左侧 212 px 上下文栏按真实状态分组选择轮次，并展示执行阶段；右侧依次是运行概况、性能趋势和请求证据。
- 统计范围位于概况旁，曲线时段与重置位于趋势区，请求状态与完整列表入口位于请求切片旁。
- 任务编号、复制和比较收纳在默认折叠的「任务信息与操作」。顶部仅保留任务身份、状态、视图切换与刷新控制。
- 双列证据区限制请求列表的可见高度并独立滚动，切页和筛选重置列表滚动位置；窄容器恢复单列文档流。

本次没有变更查询口径、请求测量、Metrics、Saver 或 Trace 采集路径；诊断继续在当前页面内按需打开和卸载。

| 结构调整检查 | 结果 |
| --- | --- |
| `uv lock --check` | 通过 |
| 前端单元测试 | 37 passed |
| 前端类型、构建、格式、`git diff --check` | 通过 |
| 工作台与 Observation 相关 Python，`-W error` | 49 passed，4.30 秒 |
| 全量 Python，`-W error` | **1 failed，1,879 passed，47 skipped，444.79 秒** |
| Playwright 快速回归 | 分批执行的 11 个不同场景均通过；最终 3 项集中复查通过，13.4 秒，stderr 为空 |

全量严格检查仍为前述同一 CSV 文件资源警告，JUnit 记录 1,927 项、1 failure、0 errors；未忽略警告或改动 Loader。报告为 `/tmp/workbench-layout-pytest-20261016.xml`，完整日志为 `/tmp/workbench-layout-pytest-20261016.log`。

浏览器回归明确检查控件归属、1440/1280/375 px 无横向溢出、轮次与请求联动、状态筛选、完整列表链接保留范围、真实 UTC hover 与框选、诊断往返、原生任务菜单内比较、实际 CLI 启动与取消、reduced-motion。双列请求列表通过原生滚轮产生非零滚动位置，再翻页确认滚动回到顶部，所选证据保留且没有重复读取详情。默认现场首屏与手动刷新 API 峰值为 4；本轮没有重复五分钟或外部 Grafana/Tempo 场景，既有过渡峰值限制继续保留。

最后的实际手机截图发现，旧移动样式 `nav span { display:none }` 同时隐藏了新包裹的导航文字。已改为只隐藏 `.nav-index`，新增三项主导航入口可见性断言；移动场景再次通过（1 passed，5.5 秒）。独立手机浏览器确认三个入口均可见、页面宽度恰为 375 px；修复后截图为 `/tmp/workbench-layout-final-mobile-fixed.png`。

结构版桌面截图为 `/tmp/workbench-layout-qa-final-desktop-first.png`，请求证据选择为 `/tmp/workbench-layout-qa-final-selected-bottom.png`。桌面自动无障碍检查为 0 violations，纸纹背景下 56 个节点对比度仍为 incomplete，保留人工评估限制。

## 本地 Ollama 真实端到端验证

本轮使用当前已运行的 Ollama 0.32.1（`http://127.0.0.1:11434`），选择本地已有的 `qwen3.5:0.8b`（752.39M、Q8_0），没有下载模型。输入为十二个不同的单轮问题，准备阶段使用仓内 `repository/tokenizer/qwen3-5`；正式 token 用量来自服务响应的 `server_usage`，不以本地估算代替。

通过工作台的真实「启动测试」和「取消」操作启动生产 `perf-benchmark run` 子进程，结果写入各自独立的 SQLite 并完成收尾封存；页面通过正式 ResultReader API 读取，没有使用 Mock 推理或冻结页面数据代替本轮请求。测试配置、输入、SQLite、Parquet、浏览器捕获和截图全部留在本地临时目录，不纳入 Git。

| 场景 | 正式 Run | 正式结果 | 目的 |
| --- | --- | --- | --- |
| Benchmark | `run-c9e8710ce6ab` | 24 成功、0 失败、0 取消；子进程退出 0 | C1、C2 各十二个请求，流式 OpenAI Chat 协议，`max_tokens=96`，`temperature=0`，`think=false`，Observation 关闭 |
| Debug | `run-1203b574bf6a` | 4 成功、0 失败、0 取消 | C1、四个请求，`max_tokens=64`，Observation debug，配置采样率 100%，Trace 导出关闭 |
| 取消 | `run-729aac22082d` | 1 成功、0 失败、1 取消；子进程已退出，退出码 1 | 第一条正式结果提交后取消，保留已完成和执行中的部分请求，不产生未发送请求的失败记录 |

正式 Benchmark 的 UTC 起止为 `2026-10-16T09:09:03.780006+00:00` 至 `09:13:02.328819+00:00`。轮次汇总如下，页面与 API 核对一致：

| 轮次 | 成功数 | 请求处理速率 | 整体输出吞吐 | TTFT P99 | E2E P99 |
| --- | --- | --- | --- | --- | --- |
| C1 | 12 | 0.0717833 req/s | 6.89119 tok/s | 25.3006 s | 36.4761 s |
| C2 | 12 | 0.1704064 req/s | 16.3590 tok/s | 18.1195 s | 25.5279 s |

第一轮包含模型冷加载，两个轮次严格先后执行，每轮只有十二个样本。这些数值用于核对真实执行、正式结果和界面展示，不能据此宣称并发收益、服务容量、vLLM/SGLang 或 GPU 验收通过，也没有用两轮 P99 的平均值构造任务指标。

### 从真实数据发现并修复的问题

- 后端阶段记录使用 `started`，现场原先只识别 `running/preparing`。现已展示为「运行中」，真实 Debug 运行时复验通过；终态、未开始和未知仍分别保留。
- 轮次请求总数在结束时正式汇总，运行中零值原先容易误导。现在运行中提示「请求数在轮次结束后汇总」，结束后展示正式数量。
- 标准 Metrics 没有该 Run 的任务级标量时，现场不再留下难以理解的空卡，明确提示选择轮次；保留任务级正式成功、失败和取消数。轮次使用记录中的 ordinal 显示「轮次 1/2」，原始名称和身份仍可查看。
- 正式时间桶有 `workload_completion`，没有 `workload_rps` 时间序列。现场使用固定十秒的整体输出吞吐曲线，结果页默认使用 TTFT、TPOT、整体输出吞吐和同时执行的请求数；正式轮次汇总继续展示 RPS。最终真实结果页四幅图分别有 52、52、26、26 个数据点，全部来自后端已提交结果。
- 请求选择原先触发不相关 Plotly 图表重绘。现缓存图形数据、布局、配置和稳定的框选回调；数据、统计范围或曲线身份变化仍更新图形，回调读取最新处理函数。
- 手动时间原先每输入一位就更新 URL 和查询。现保留本地草稿，点击「应用时段」或按 Enter 一次提交两端；范围改变后仍清除旧请求选择和分页，保留轮次与统计范围。
- 最后审查发现负值、超界和反向时段原先会先清请求选择、写 URL，再由后端报 400。现提交前校验整数格式、包含端点的 `0..10^15` 和起止顺序，缺省起止取 Run 的 `start_ms/end_ms`，`now` 在提交时解析。无效提交保留原范围和所选请求并就地提示；九项失败回归先复现，再修复通过，另覆盖相等、上下限、缺省和 `now` 的有效边界。
- Debug 中真实客户端区间和采集覆盖可用，但 Trace 导出已关闭。现在保留客户端证据和关闭原因，隐藏无法查询导出链路的「查看请求 Trace」按钮；启用导出时仍使用原后端身份链接。

### 页面开销与交互复测

以同一份已完成的 Benchmark 结果复测，不同时启动新的推理负载：

| 操作或观察范围 | 修改前 | 修改后 |
| --- | --- | --- |
| 连续选择三条请求 | 3 次无关 `Plotly.react`，每次约 8.9–13.8 ms；6 次详情读取 | 0 次无关重绘；仍为必要的 6 次详情读取；无长任务记录 |
| 逐键输入十三位开始时间 | 52 次曲线查询，其中 48 次被中止、4 次完成 | 草稿期间 0 次查询、0 次中止；确认后一次提交，4 次查询均为 200 |
| 已结束 Benchmark 稳定停留 11 秒 | 0 次自动查询 | 0 次自动查询 |
| 已结束 Debug、取消页面各稳定停留 11 秒 | 本轮未做修改前采样 | 各 0 次自动查询 |
| 真实页面桌面布局、轮次切换与请求证据 | 记录初始问题截图 | 最终截图没有横向溢出、页面异常或控制台错误 |

选择请求的两次测量使用同一正式结果，但现场支持的曲线由一幅增至两幅，因此只以「无关重绘消除」作为结论，不据此计算整体页面提速比例。首次抓取在切换视图的过渡期记录过 pending 峰值 8；优化后稳定操作抓取为 4，既有过渡限制继续保留，不能宣称所有切换过程均不超过 4。

暂停自动更新后 6.2 秒内为零请求；恢复后正常重取可见范围。隐藏页验证使用模拟 `visibilitychange`（headless 换页时 `document.hidden` 仍为 false），6.2 秒内也为零请求，不当作真实操作系统后台页行为的证明。导航计时包含固定等待且缓存状态不同，不计算首屏速度提升；已记录的短期 heap/DOM 快照也不作为长期无内存泄漏的结论。

Debug 四条请求逐条验证均取得三个客户端终态区间、一条 Attempt 覆盖和真实 Trace/Span 身份。关闭导出时，输出事件覆盖为 0/实际输出事件数，页面明确保留不可用原因，没有补出逐输出 Span，也没有将客户端区间解释为服务端 prefill/decode。当前没有运行 Tempo、Grafana 或 Prometheus，这些外部服务、GPU 与真实服务端 Span 不在本轮验收范围。

### 本轮回归结果

| 检查 | 结果 |
| --- | --- |
| `uv lock --check` | 通过 |
| 前端单元测试（含最后的时间范围校验） | 57 passed，5 个文件 |
| 前端类型、生产构建、全部前端格式检查 | 通过 |
| 工作台与 Observation 相关 Python，`-W error` | 49 passed，5.33 秒，无 warning |
| 全量 Python，`-W error` | **1 failed，1,879 passed，47 skipped，420.67 秒**；JUnit 完整，1,927 项、0 errors |
| 快速浏览器回归 | 12 passed，0 failed/skip/flaky，39 秒；stderr 为空 |
| 最后时间范围校验后的相关浏览器复查 | 3 passed，0 failed/skip/flaky，10.4 秒；覆盖草稿、Apply、Enter、UTC hover/框选和重置，stderr 为空 |
| 最终构建、同一真实 Benchmark 的只读复查 | 五种无效范围均零查询，URL/轮次/选中请求不变；有效 Apply、`now` + Enter 各四次 200，重置保留轮次；四图 156 点，无页面或控制台错误 |

全量严格检查唯一失败仍为此前已记录的 `tests/loader/test_hf_datasets.py::test_hf_datasets_prepares_common_local_formats[csv-.csv]`，CSV 文件未关闭产生 `ResourceWarning`，被 `-W error` 转为 `PytestUnraisableExceptionWarning`。本轮没有修改 Loader、Python/Rust 生产代码或依赖，也没有忽略 warning；因此本轮工作台相关检查通过，但不能宣称仓库全量严格检查通过。

### 本轮证据

- 真实配置与数据：`/tmp/perf-ollama-workbench-e2e-20261016/configs/`、`data/`。
- 三份独立正式结果：`/tmp/perf-ollama-workbench-e2e-20261016/results/`；工作台服务为 `http://127.0.0.1:8091`，`8090` 的旧冻结预览不作为本轮证据。
- 浏览器摘要：`/tmp/perf-ollama-workbench-browser-summary.md`。
- 修改前、修改后、最终构建复验：`/tmp/perf-ollama-workbench-browser-baseline.json`、`/tmp/perf-ollama-workbench-browser-after.json`、`/tmp/perf-ollama-workbench-browser-final-build.json`。
- Debug 与取消：`/tmp/perf-ollama-workbench-browser-debug.json`、`/tmp/perf-ollama-workbench-browser-cancel.json`。
- 最终真实页面：`/tmp/perf-ollama-workbench-final-results.png`、`/tmp/perf-ollama-workbench-final-debug.png`、`/tmp/perf-ollama-workbench-cancelled.png`。
- 快速浏览器回归：`/tmp/workbench-ollama-followup-browser-report.json`，十二项通过、零失败、零 flaky、39 秒；五分钟压力与外部 Grafana/Tempo 三项按范围排除，没有计为通过。
- 时间范围补充回归：`/tmp/workbench-time-boundaries-browser-report.json`；全量 Python XML 与日志：`/tmp/ollama-e2e-pytest.xml`、`/tmp/ollama-e2e-pytest.log`；相关 Python 日志：`/tmp/ollama-e2e-focused.log`。
- 最后构建的真实时间边界复验：`/tmp/perf-ollama-workbench-browser-time-bounds.json`；最终轮次 2 现场与错误提示：`/tmp/perf-ollama-workbench-final-trial2.png`、`/tmp/perf-ollama-workbench-time-range-error.png`。

## 测试结果工作区：分类统计矩阵

此节是上述真实 Ollama 验证之后的界面改造。继续只读同一份 `run-c9e8710ce6ab` 正式结果，没有再次发起推理；前文四幅趋势图是改造前的历史记录，当前默认结果页不显示图表。

### 布局与交互

- 左侧选择“指标统计 / 趋势分析 / 测试信息”；指标按时间、吞吐、Token、并发、请求、缓存及其他分类。轮次与正式统计范围位于内容区旁，时间输入只出现在趋势分析中。
- 默认延迟表以 TTFT、TPOT、ITL、E2E 为列，以 Mean、P50、P90、P95、P99、Min、Max 为行。其他耗时、额外统计和样本数按需展开，整体吞吐等标量保留独立单行。
- 单位合入列头，单元格展开原始数值、来源、口径、范围及不可用原因。秒显示为毫秒不改写原始记录；`0`、`N/A` 与 `—` 分别表示实测零、明确不可用和未记录。不同 Trial 各有自己的矩阵，不混合求均值或百分位。
- 表头的“趋势”进入该指标单图；切换指标替换同一张图。时间草稿不查询，Apply 或 Enter 一次提交；返回矩阵保留正式统计口径，曲线框选不重算矩阵。
- `panel=results`、`panel=diagnostic` 支持直达与刷新恢复，独立于已有统计用的 `view` 参数。切换、诊断返回与浏览器后退保持轮次、统计范围及时间选择。
- 手机使用就地并排筛选和可横向滚动的矩阵，保留键盘访问；压缩重复说明和标题间距后，真实长任务名的 375 × 812 首屏已能看到 Mean 数据行。

### 正式数值与页面开销

| 观察 | 当前结果 |
| --- | --- |
| 轮次 2 TTFT P90 | API `10.070467833 s`，界面 `10,070.5 ms`；显示取六位有效数字，原值可展开 |
| 轮次 2 TTFT P99 | API `18.119452458 s`，界面 `18,119.5 ms` |
| 轮次 2 吞吐 | 请求速率 `0.170406 req/s`、整体输出 `16.359 tok/s`；单值行，不伪造 P90/P99 |
| 不可用与多轮次 | Token 缓存保留 `usage_not_reported` 原因；全部轮次各自分组，轮次 1/2 数值分离 |
| 默认结果页，1440 × 1000 | 七条默认统计数据行都在首屏；表高约 398 px。七行指可见数据行，不是整页 DOM 行数；折叠内容仍有 DOM |
| 默认结果页，首个新文档 | 零序列请求、零 Plotly 对象、零 Plotly vendor/chunk 加载；读请求全部 200 |
| 趋势交互 | 表头进入一张图，切换仍一张；输入草稿零序列请求，应用后一次序列请求 |
| 手机密度修复前后 | 同一 375 × 812 视口、同一真实轮次，表格顶部从 y=836.75 降至约 y=671.23；文档高度从 1551 降至约 1386 px，首屏从零数据行变为一行 |
| 手机表格 | 345 px 滚动容器承载 480 px 表格，页面本身无横向溢出；键盘横向滚动可访问后续指标 |

以上是同一已完成结果的展示与查询观察，不代表推理吞吐提高，也不以短期 DOM/heap 快照证明长期无泄漏。桌面与手机没有页面或控制台错误；没有增加依赖或修改 Python/Rust 执行、Metrics、Saver 与结果 schema。

### 回归与证据

| 检查 | 结果 |
| --- | --- |
| `uv lock --check` | 通过 |
| 前端单元测试 | 70 passed，6 个文件；含 12 项矩阵语义检查及直达导航 |
| 前端类型、生产构建、`src/` 与 `tests/` 格式 | 通过 |
| 工作台与 Observation 相关 Python，`-W error` | 49 passed，6.00 秒 |
| 全量 Python，`-W error` | **1 failed，1,879 passed，47 skipped，415.62 秒**；JUnit 1,927 项、0 errors |
| 首轮快速浏览器回归 | 13 passed，0 failed/skip/flaky，49.5 秒，stderr 为空 |
| 导航补充后重点浏览器复查 | 3 passed，0 failed/skip/flaky，11.4 秒，stderr 为空 |
| 手机密度补充后浏览器复查 | 1 passed，7.9 秒，stderr 为空；Mean 行完整进入 375 px 首屏，控制、选择与返回正常 |

全量严格检查仍只失败于 `tests/loader/test_hf_datasets.py::test_hf_datasets_prepares_common_local_formats[csv-.csv]` 的文件资源警告，未忽略该警告或改动 Loader。扩大到整个前端目录的额外格式扫描发现原有 `index.html`、`tsconfig.json` 及生成的 `test-results/.last-run.json` 格式问题；本节格式通过范围为产品源码与测试目录，不宣称所有前端文件均通过。五分钟压力、外部 Grafana/Tempo 和新推理负载本节未复跑，不计入通过数。

- 矩阵真实数据验收：`/tmp/perf-ollama-result-matrix-browser.json`。
- 桌面与吞吐截图：`/tmp/perf-ollama-result-matrix-final.png`、`/tmp/perf-ollama-result-matrix-throughput.png`；手机首屏与局部截图见同一证据摘要。
- 手机密度调整后的截图：`/tmp/perf-ollama-result-matrix-mobile-density-final.png`；最后构建桌面复查：`/tmp/perf-ollama-result-matrix-desktop-density-final.png`。JSON 的 `mobile_density_revision` 追加本次检查，保留此前首屏没有数据行的记录。
- 首轮浏览器报告：`/tmp/workbench-results-workspace-browser-report.json`；导航复查：`/tmp/workbench-results-panel-navigation-browser-report.json`。
- 手机密度回归：`/tmp/workbench-results-mobile-density-browser-report.json`。
- Python：`/tmp/workbench-results-matrix-focused.log`、`/tmp/workbench-results-matrix-pytest-20261016.log`、`/tmp/workbench-results-matrix-pytest-20261016.xml`。
- AIPerf 设计借鉴、源码快照和当前实现区别见 [研究补充](research/benchmark-visualization-study-2026-10-16.md#后续实现借鉴-aiperf-tui-的结果组织)。

## 直接重构：现场时间图与最终负载图分工

用户进一步明确“现场看随时间变化，结果看并发/Request rate 下的最终统计”。本节取代上一版结果页“矩阵 + 单指标时间趋势”的产品布局；上一节作为历史验收保留。依据用户提供的 Desk 截图，采用紧凑多图区域和按数据语义选图，继续复用现有 React/Plotly 依赖。

### 当前实现

- 现场默认六图：TTFT、TPOT、ITL、E2E、整体输出吞吐、实测并发。核心、Token 与吞吐、执行速度与并发、缓存与投机四组覆盖十四种已存时间序列；仅当前组挂载查询。吞吐按固定桶显示柱图，延迟和占用显示折线。轮次与阶段缩为图表后方的辅助区域，保留请求证据、暂停、刷新、时间草稿和框选。
- 结果默认十二张最终统计图，采用完整页面宽度：目标负载—请求/Token 吞吐点图、吞吐—E2E 散点图、四种延迟的 Mean/P90/P99 点图、每请求 Token 分组柱图、请求结果堆叠柱图、并发与队列、缓存覆盖、投机代理。矩阵与测试信息仍可独立查看；旧结果时间视图、趋势按钮和相关接口已删除。
- 横轴使用 Trial 已存的类型化目标并发、Request rate、Session rate；`/trials` 补回直接读取的负载、资源、比较、重复、资格事实，没有从名称解析或引入新公式。重复点各自保留，不连线推断未测负载。高亮轮次保留其他轮次，数字轴缺失的负载保持未知；独立轮次视图可查看这些记录。
- 结果读取一次所选正式窗口的跨轮次 metrics，不调用 `series`，链接中的 `from/to` 不改变最终图。图卡接近视口时才加载 Plotly，共享模块确保每个文档一次 vendor 加载。现有客户端并发上限四保持不变。

### Grafana 覆盖核对

仓内 `deploy/observation/overview.json` 保留 **107 个非分组面板**，其中 **66 张时间图**；没有删除原面板定义。上一版原生页面只展示少量指标，造成可见覆盖与入口损失。本次恢复全部十四种正式请求序列入口，完整服务诊断仍在同页 Grafana 中打开。

| 领域 | 现在的展示位置与边界 |
| --- | --- |
| TTFT、TPOT、ITL、E2E | 现场时间图；结果负载分位点图与矩阵 |
| 输入/输出 Token、整体输入/输出/总吞吐 | 现场分类时间图；结果分组柱图及负载吞吐点图 |
| 每请求 prefill/decode 吞吐、实测并发 | 现场分类时间图；结果正式指标与占用点图 |
| 每输出事件 Token、投机代理 | 现场与结果明确标记协议事件估算，不改称真实 draft 接受率 |
| Token 缓存 | 已保存 Usage 汇总与可观测覆盖；当前没有缓存时间序列，不补零或构造历史 |
| 服务端 Prefix/HiCache/LMCache、真实投机、PD 队列与传输 | 原 Grafana 服务图表；需要服务侧 Prometheus 事实 |
| GPU、客户端 CPU/RSS/event-loop/writer、Trace、日志和 profile | 原 Grafana 完整监控与排查入口；需要相应采集后端 |

原图逐项清单：`/tmp/workbench-grafana-coverage-audit-20261016.md`。本轮没有启动外部 Grafana、Prometheus、Tempo、GPU 或服务端采集；保留定义、入口与查询语义不等于已取得这些服务的真实数据。

### 同源真实结果验收

继续只读此前完成的 Ollama Run `run-c9e8710ce6ab`，没有再次压测推理。8091 结果服务按原结果根与配置根重启以加载 Trial 投影字段；正式 SQLite/Parquet 未改动。

- 结果数值并发轴为 `1, 2`，请求吞吐为 `0.0717832740200757, 0.17040640140777263 req/s`。
- 两轮 TTFT P90 为 `13375.641208, 10070.467833 ms`，P99 为 `25300.620708, 18119.452458 ms`，均与正式 API 秒值显示换算一致。
- 十二张结果卡完成实际绘图；数值轴、分组柱图、堆叠柱图和散点图均非时间轴。高亮不删除另一轮数据；带过程时段的 URL、刷新及视图切换在结果页均为零序列查询。
- 现场四组图数依次为 `6 / 5 / 3 / 2`，去重恰为十四种正式指标。时间草稿零请求，应用后每张可见图恰好一次序列读取；六图时共六次，不额外放大。分布切到 P90 时仅四个非标量图重新查询。
- 本地 Ollama 未提供缓存用量，页面显示不可用原因；可观测率的实测零仍显示零。两个投机相关图保持代理估算说明。
- 这两轮含冷加载差异、每轮十二样本，资格记录为 `indeterminate`。本轮不据此比较并发收益或宣称容量达标。Request rate / Session rate 轴由类型化投影与模型单测覆盖，没有新增真实速率负载实验。

### 布局与开销

1440、1920、375 px 检查均无页面横向溢出或 JavaScript/控制台错误。默认六图首屏与刷新 API 并发峰值为四；全部读请求有界，未调高原门槛。结果图进入视口附近再绘制，结果页离开现场后卸载时间图及查询。

截图复查发现四张分布图的 UTC 与图例重叠，已将图例移至图上方并缩短为 Mean/P99 等标签；1920 与 375 px 的 SVG 矩形相交数均从四降至零，图标题无遮挡。去除现场图容器多余高度后保持实际 245 px 图高；缓存两图均分内容宽度。结果手机首卡从 y=769.19 上移至 y=623.25，桌面 1440 px 首卡 y=354.92。手机仍使用纵向阅读，不声称整张图在首屏完整容纳。

一次跨尺寸截图只等待 DOM 存在，抓到了尚未完成布局的中间状态；复查等待实际图高后正常。该过早截图已标无效，没有作为产品失败或性能结论。原 agent-browser 会话曾没有动画帧回调，实际视觉验收改用独立 Chrome for Testing 会话；没有修改产品绕过懒加载。短期 DOM/图表观察不用于宣称长期无泄漏，也未复跑五分钟压力。

### 回归结果与最终证据

| 检查 | 结果 |
| --- | --- |
| `uv lock --check` | 通过 |
| 前端单测 | 81 passed，7 个文件 |
| 类型、构建、`npm run format:check`、差异检查 | 通过 |
| Trial API 聚焦测试 | 19 passed，`-W error` |
| 工作台/结果 API 相关检查 | 37 passed，7.30 秒，`-W error` |
| 全量 Python 严格检查 | **1 failed，1,881 passed，47 skipped，371.19 秒**；1,929 项、0 errors |
| 快速浏览器 | 13 个不同场景通过；首轮 12/13，唯一旧左右布局断言按确认的新上下结构修正后单项通过，未放宽行为门槛 |
| 最后布局修正后的重点复查 | 4/4 passed，12.9 秒，stderr 为空；首屏、结果与矩阵、UTC 框选、时间草稿/Apply/Enter、手机 |

全量唯一失败仍为先前已有 CSV 文件资源警告对应的 `tests/loader/test_hf_datasets.py::test_hf_datasets_prepares_common_local_formats[csv-.csv]`，未忽略警告。最初相关测试命令误用不存在的 `tests/observation/test_workbench.py` 路径导致没有运行；随后改用实际 `tests/app/` 路径，以上 37 项为有效结果。不将错误命令计为通过。

- 实际页面与数值总报告：`/tmp/perf-ollama-load-workbench-qa-summary.md`。
- 结果/现场/手机：`/tmp/perf-ollama-load-results-qa.json`、`/tmp/perf-ollama-load-scene-qa.json`、`/tmp/perf-ollama-load-mobile-qa.json`。
- 最后视觉：`/tmp/perf-ollama-load-visual-build2.json`、`/tmp/perf-ollama-load-mobile-visual-final.json`；图例原问题：`/tmp/perf-ollama-load-legend-overlap.json`。
- 最后截图：`/tmp/perf-ollama-load-results-1440-final.png`、`/tmp/perf-ollama-load-results-375-final.png`、`/tmp/perf-ollama-load-scene-core-1920-final.png`、`/tmp/perf-ollama-load-scene-375-final.png`、`/tmp/perf-ollama-load-scene-cache-1440-final.png`。
- 浏览器：`/tmp/workbench-direct-refactor-browser-report.json`、`/tmp/workbench-direct-refactor-locality-report.json`、`/tmp/workbench-direct-refactor-build2-browser-report.json`；首份报告保留已修正的旧几何断言失败。
- Python：`/tmp/workbench-desk-refactor-focused-corrected.log`、`/tmp/workbench-desk-refactor-full.log`、`/tmp/workbench-desk-refactor-pytest.xml`。

原始结果、日志、图像与浏览器捕获均保留本地，不进入 Git；没有 commit 或 push。

## 请求切片补齐单次指标（2026-10-17）

请求卡片按耗时与 Token 分组展示 TTFT、TPOT、ITL Mean、E2E、输入 Token、输出 Token、缓存 Token。选中请求后右侧显示同一份指标摘要；翻页保留选择。轻量请求页取消原先只保留三种指标的过滤，仍省略详情 metadata/profile，不增加逐卡详情查询。缓存来自服务 usage，未上报与实际零值分开显示。

Standard Metrics 在原有 owner thread 复用输出事件原始间隔，为最终 Turn 保存 `itl/am/ms/protocol_output_event`；不从 Trace 或页面计算。Trial/Run 继续聚合全部原始间隔。历史结果未保存单次 ITL 时明确标注，未回填旧归档。

### 真实执行和页面核对

生产 CLI 向本地 Ollama `qwen3.5:0.8b` 发起 4 条流式请求，C1、max_tokens 32；Run `run-eb5fb12effaa`，4/4 成功。正式 Reader 核对输入 Token 为 42/46/50/46，输出均 32，来源均为服务 usage；ITL Mean 为 24.16010143/29.08660691/23.98697396/26.56007609 ms。缓存未上报，没有补造零值。原始证据保留在 `/tmp/perf-ollama-turn-metrics-reader.json` 与同目录报告。

- 浏览器 48 项断言通过；新旧 Run、选中摘要与分页均核对。1440/375 px 无横向溢出，无页面或 console 错误，API 均返回 200。
- 翻页恰好增加一次列表查询，零 Turn/Timeline 请求；首次未选中时也不请求详情。初次导航观测到部分列表/序列重复读取，记录在报告中，不声称整页只有一次读取或据此推导延迟改进。
- 前端 82 项测试、类型检查、生产构建、格式检查、锁文件与差异检查通过。相关 Python 110 项通过，使用 `-W error`。
- 全量 Python：**1 failed、1,892 passed、47 skipped**，1,940 项、0 errors、601.29 秒。唯一失败仍为已有 CSV 加载器资源警告：`tests/loader/test_hf_datasets.py::test_hf_datasets_prepares_common_local_formats[csv-.csv]`；未忽略或放宽警告。

页面报告：`/tmp/perf-ollama-turn-slice-ui-report.md`，断言与 API 记录：`/tmp/perf-ollama-turn-slice-ui-qa.json`。截图：`/tmp/perf-ollama-turn-slice-new-1440.png`、`/tmp/perf-ollama-turn-slice-new-375-card.png`、`/tmp/perf-ollama-turn-slice-old-page2-1440.png`。全量日志与 XML：`/tmp/workbench-request-metrics-full.log`、`/tmp/workbench-request-metrics-full.xml`。

本轮未提交或推送；原始运行与截图均只保留本地。

## 三个工作视图统一样式（2026-10-17）

压测现场、测试结果、监控与排查统一使用浅暖底色、暖白面板、暖灰边框、绿色选中态与相同字体。基础颜色、面板/控件圆角、间距由 `styles.css` 的共享变量提供，删除现场和请求证据各自维护的局部主题变量。现场和结果图共用 `chart-theme.ts` 的字体、坐标轴、网格、顶部图例与提示框；保留指标系列颜色及数据口径。移动端任务标题不再因主视图切换改变字号。

诊断页保留同页嵌入、登录说明、隐藏卸载、慢加载提示与重试，主题链接固定为 `theme=light` 并保留 `kiosk=1`。外层工具栏、空态、加载状态沿用统一面板样式。[Grafana 官方文档](https://grafana.com/docs/grafana/latest/visualizations/dashboards/share-dashboards-panels/)提供 Light 嵌入主题选项。本地未配置 Grafana，真实页面只验证外层与无地址空态；内嵌参数和生命周期由现有测试验证，不声称已连接外部诊断服务。

- 浏览器 66 项检查通过。1440/375 px 下三视图均无横向溢出，页面背景 `#f6f3ed`、面板 `#fffdf8`、边框 `#ddd5c9`、圆角 8 px、选中底色 `#e7efe8` 与前景 `#356b57` 一致。
- 实际挂载现场 6 图、结果 12 图；图例水平越界和 UTC 重叠均为零。切换保留 Trial 2 与 selected_turn；API 均返回 200，无页面或 console 错误。本轮仅只读已有真实结果，没有再次发起推理。
- 前端 82 项测试、类型与生产构建、格式检查、锁文件和差异检查通过。最终入口 `index-DBdAstRj.js`、`index-BwN4KQo2.css`。
- 全量 Python 严格检查：**1 failed、1,892 passed、47 skipped**，1,940 项、0 errors、653.25 秒；唯一失败仍为已有 CSV 加载器未关闭文件的资源警告，没有调整测试门槛。

截图：`/tmp/perf-ollama-style-{scene,results,diagnostic}-{1440,375}.png`，手机图表补图 `/tmp/perf-ollama-style-scene-chart-375.png`。报告 `/tmp/perf-ollama-style-ui-report.md`，断言 `/tmp/perf-ollama-style-ui-qa.json`，全量检查 `/tmp/workbench-unified-style-pytest.log` 与同名 XML。原始证据留本地，未 commit 或 push。

## 多 Run 测试中心与负载对照（2026-10-17）

测试中心采用可搜索的测试列表与勾选对比流程，参考 [MLflow Tracking UI](https://mlflow.org/docs/latest/tracking/) 的任务检索和比较模式，保留本项目 Run / Trial 和正式结果边界。进行中任务置顶、独立分页，历史结果按名称、ID 和状态筛选；最多选四个 Run，通过底部对比栏进入负载图。状态、面板与控件复用工作台主题，没有新增依赖。

工作台内的任务切换器按需读取目录，首次打开新 Run 使用干净查询；返回原 Run 恢复其独立主视图、Trial、统计、时段和请求。当前会话最多记住二十个任务，直接链接优先。测试中心和切换器均对重复 ID 禁选，避免打开无法唯一定位的结果。

跨 Run 图每个 Trial 保留独立点，颜色与形状区分 Run；横轴仅使用类型化目标并发、Request rate 或 Session rate，纵轴读取整体窗口的正式统计。单位不同分图，缺失不画零，部分结果明确标记。正式比较仍为一组基准和候选，沿用条件差异、负载有效性与退化阈值判定；新增交换操作，Trial 随身份交换。修复隐式基准/候选链接中更换一侧导致另一侧换 Run、以及添加 Run 误清 Trial 的问题。

### 真实结果浏览器验证

- 只读 `8091` 上既有 Ollama 结果：四个历史 Run、零个进行中 Run，共五个 Trial。本轮未再次发起推理，也未伪造活动任务。
- 在 1440 / 375 px 检查搜索、状态筛选、同名 ID、选择二至四项、移除/清空、进入对比和工作台切换。真实目录的空第二页返回保留选择；超过五十条的实际分页、进行中卡片与重复 ID 分支由组件/API fixture 覆盖，不将其声称为本地真实运行场景。
- 图中的所有目标并发与 TTFT P90 点逐一对照 `/trials` 与 `/metrics?window=overall`，五个点一致。测试中心只读目录，对比每 Run 两份查询；这两页无 `/series`。首次切换到新 Run 默认压测现场会正常加载时间图。
- 浏览器最大 API 并发为四，无页面/console 错误，无文档横向溢出；手机历史表仅在自身容器横向滚动，日期与操作不拆成竖排。首次切换使用干净查询，返回恢复原 Trial 2 和 selected_turn。
- 最终构建真实浏览器 **42/42** 项通过，共 51 次 API 请求；手机切换器搜索自动获得焦点，Escape 关闭并回焦触发器，下拉未超出 375 px。正式比较实际提交返回 200，`directly_comparable=false`、`load_qualified=[false,false]`；页面保留条件与负载证据不足的提示，Run 汇总 E2E P99 不可用时保留 `metric_unavailable / difference_only`，没有误报可比或退化。

### 回归检查

- 前端 **109/109**；目录服务 **22/22**（`-W error`）；类型检查、格式检查、生产构建、`uv lock --check`、`git diff --check` 全部通过。
- 全量 Python **1,895 passed、47 skipped**，共 1,942 项，455.08 秒，零失败、零 error、无 warning；跳过项要求显式启用真实外部服务、数据集或性能前置条件。本轮没有复现上一轮 CSV 资源警告，没有修改该路径或放宽检查。
- 最终入口 `index-vPxoQWbj.js`、`index-CiSsMSnn.css`；全量日志 `/tmp/workbench-multi-run-pytest.log` 和同名 XML。未 commit 或 push。

证据：`/tmp/perf-multi-run-real-qa.json`、`/tmp/perf-multi-run-real-qa.cjs`，截图 `/tmp/perf-multi-run-center-{1440,375}.png`、`/tmp/perf-multi-run-compare-{1440,375}.png`、`/tmp/perf-multi-run-switcher-return-1440.png`。仅存本地，不纳入 Git。

补充截图：`/tmp/perf-multi-run-formal-1440.png`、`/tmp/perf-multi-run-switcher-375.png`。

既有冻结数据 Playwright 套件本轮因 `/tmp/perf-query-optimization-20261012/frozen-inventory.json` 缺失而无法启动；没有重造冻结基准或把该套件记为通过。本轮实际页面证据来自上述真实服务验证。

## Grok Desk 结构重构（2026-10-17）

本轮按用户提供的视频重排工作台。视频的空间层次和公开页面核对见
[Grok Desk 调研](research/grok-desk-workbench-layout-2026-10-17.md)：用户本地视频直接查看；
同名桌面应用、六席与十二席研究文章分别归因，不将第三方演示当作本项目执行事实。

用户再次核对视频后明确要求“节点对应真实压测状态，曲线作为辅助”。据此移除中央多图网格，
工作台改为黑色终端风格：紧凑横向导航、Run 计数标题条、中央阶段节点场景、
下方辅助曲线与请求 Top 5、最下方三个资源摘要区。Trace 与完整监控进入独立页面。
中央仍可切换“压测现场 / 测试结果”，运行中默认现场，终态默认结果。

现场以白色 Run 为中心，周围六个彩色几何节点对应数据准备、调度、执行、统计、保存、导出。
数据准备归并 loader、normalization、selector 三条已保存阶段记录；其余五个节点一一对应 Stage。
状态直接来自阶段 API；点击展开插件、状态和耗时，未知和未开始分开显示。
连线只表示共同属于 Run，没有方向、流量或虚构百分比。只有运行中的阶段有轻量呼吸动效，
减少动态效果设置会关闭动画。节点按 Run 展示，Trial 只筛选下方指标与请求。

辅助曲线默认仅查询 TTFT 的 Mean/P99，选择器保留全部十四种已存时间序列。
结果视图集中展示一张主图，可切换六种正式统计视角；辅助区展示按 Trial 对照的请求吞吐。
独立完整结果页仍保留十二组图、指标矩阵与测试信息。所有页面共用近黑背景、灰色细边框、等宽字体与直角控件。

Top 5 按所选范围全部最终 Turn 的正式 E2E 排名，恢复 Turn 对最终 Attempt 的正式覆盖值，
显式 NULL、不可用值和无法换算的单位不参与排名，不回落成其他计时字段；只解码返回的五行请求详情。
时间显示复用现有毫秒换算，未知 token 不补零，未采样请求仍参与正式排名。
排序仍为 O(N)：十万 Turn、90,472,448 字节的本地 SQLite 三次查询为 2.842、2.785、2.615 秒。
因此 Top 作为显示查询时间的快照，首次进入可见区域、切换范围或显式“刷新 Top”时读取，
不参与五秒轮询或全局刷新；这不是百万行查询性能验收，也没有验证读取与发压并行时的干扰。

监控读取限于三个固定 Prometheus 查询、所选时段末五分钟、每条六十点、单响应 4 MiB 与四秒超时。
没有增加并行事实来源或写入测量路径。资源是 Run 关联观测，不归因于某一 Trial 独占；
关闭采集、过期、后端不可达、无样本和无效响应分别保留。独立 observe 的重放资源不能冒充原压测客户端资源。

### 最终页面与交互

- 使用 `8091` 的既有真实 Ollama 结果，只读查看，没有再次发起推理。当前这些 Run 未配置资源采集与 Grafana，截图如实显示不可用状态；真实服务/GPU/Trace 后端不在本轮验证范围内。
- 1440 × 1000 的节点版工作台整页高度 1000 px，无整页横向溢出；中央六个节点与下方一张辅助曲线同时可见。真实 Run 的八条 Stage 记录均为 completed，界面显示六个已完成节点。已完成节点不制造运行中动效。
- 1080 × 1350 核对采用与参考视频相同尺寸；375 px 手机端使用独立节点坐标，名称实际约 12.4 px、状态约 10.6 px，整页宽度 375 px、高度 1795 px，无横向溢出。修正了继承样式把手机面包屑拆成三行的问题。节点详情可关闭并把焦点还给原按钮。
- 真实结果页有一张主图和一张辅助吞吐图，没有 `/series` 查询；完整结果页保留十二个图卡。辅助图的两个 Trial 请求吞吐与 API 数值一致：`0.0717832740200757`、`0.17040640140777263 req/s`。Top 5 按 E2E 降序为 `36480 / 25530 / 17190 / 16970 / 15030 ms`。
- 终态等待元数据后再选择视图，不提前发起过程曲线请求；范围草稿原子应用、过期清理、旧查询取消和 iframe 按需加载由组件测试覆盖。节点详情保留真实 Stage 记录，不将未返回的 Trial 列表显示为已确认的 0/0。
- 最终节点截图为 `/tmp/perf-desk-nodes-scene-{1440,375,1080}.png`，节点详情为 `/tmp/perf-desk-nodes-scene-selected-{1440,375}.png`。视觉报告为 `/tmp/perf-desk-nodes-visual-qa.json`，导航与真实数值报告为 `/tmp/perf-final-result-review-evidence-2026-10-17.json`。结果与完整页截图为 `/tmp/perf-final-{results-desk,full-results,trace,diagnostics}-2026-10-17.png`，其构建边界见报告。此前 `/tmp/perf-grok-desk-*` 六图截图属于被本次节点设计替代的版本。排序成本报告仍为 `/tmp/workbench-desk-top-cost-20261017.json`；原始数据与截图仅保存在本地。
- 最终交互核对：终态默认结果以及 results → full → Trace → diagnostics → results 往返均为零 `/series` 查询；显式进入现场只读取一条 TTFT `am,p99` 序列。选择 Trial 后序列携带真实 Trial ID，六个 Run 级节点保持原状态。页面错误与控制台异常为零。当前没有运行中真实 Run，也未接入真实 Trace spans 或 Grafana iframe；这些边界未宣称完成现场验收。

### 验证边界

节点版前端 **128 项测试通过**，类型检查、生产构建与格式检查通过。
浏览器规格保留十六个用例，通过用例发现和静态检查；冻结 SQLite/Parquet 套件的前置文件仍缺失，
没有重造基准或声称该套件本轮运行通过。

首轮全量后端检查发现新监控模块未登记职责分类，被默认计入核心，导致核心 10,509 行超限。
核对后将仅做 Prometheus 诊断展示的 `app/results/monitor.py` 按精确路径登记为 integration，
ResultReader 公共契约继续计入核心，未搬移公共代码或放宽 10,500 行门槛。职责检查十九项通过；
首轮随后中止，原始日志保留为 `/tmp/workbench-grok-desk-pytest-before-classification.log`，不计为全量通过。

完成职责登记后，`uv lock --check` 通过，全量 Python 验证 **1,905 passed、47 skipped**，
耗时 403.17 秒；日志与 XML 为 `/tmp/workbench-grok-desk-pytest.log` 和同名 XML。
跳过项保留其显式前置条件，未将真实外部服务、数据集或性能门槛套件计为通过。
随后节点场景一轮仅修改前端与文档，没有再次改动后端。

## 多指标过程监控（2026-10-17）

用户明确指出中央阶段节点对性能测试帮助有限，要求换成测试过程中的多个监控指标。
本节取代上一节的中央节点布局；黑色 Desk 外观、结果视图、慢请求和资源摘要继续保留。

中央默认同时展示 TTFT、TPOT、ITL、E2E、整体输出 Token 吞吐、实测并发六张图，
宽屏三列、中屏两列、手机单列。每张图可从十四种已保存序列中选择指标，
四个延迟图共用分布统计选择，标量始终使用 `value`。下方补充图默认改为输入 Token，
避免与中央默认指标重复。六节点组件与样式已删除，现场不再读取 `/stages`。

轮次与时段参数传入各图，框选在全页联动；替换一张图的指标不重置其他图。
TTFT/E2E 的秒值仅在显示副本中乘 1000，已有毫秒值保持不变，比例按既有规则显示为百分比，
零值和 unavailable 仍分别表达。时间桶、时间戳、样本分母和正式指标公式没有改变。

每张图使用距视口 160 px 的可见性边界，进入后读取，离开后卸载图表并撤销对应查询。
已有请求队列仍最多四个并行读取，不增加第二套结果查询或聚合路径；
同指标同范围复用原有查询缓存。手机端不为整页所有离屏图持续查询。
结果视图仍不读取过程序列，任务终态的默认视图和详情到期行为保持原有约束。

高度不超过 200 px 的过程图使用固定双列图例，避免手机切换到桌面宽度后
Plotly 重新换行时图例压入曲线；较大图表与结果对比图保持各自布局。

前端 128 项测试、类型检查、生产构建、格式检查与 `uv lock --check` 通过。
行为测试覆盖六个默认主指标和输入 Token 补充图、十四种可选指标、共享分位与标量语义、
轮次/时段联动、毫秒换算、未知和零值、换指标取消、离屏取消以及四个并行读取的上限。

本轮重新执行全量 Python 检查，**1,905 passed、47 skipped**，耗时 438.64 秒，
无 warning 汇总。日志和 XML 为 `/tmp/workbench-multi-monitor-pytest-20261017.log` 及同名 XML。
冻结输入的浏览器规格仍保留十六项并通过发现与静态检查；原输入缺失，未宣称该套件完整执行。

真实 Ollama 已保存 Run 的浏览器验收覆盖 1440 × 1000 与 375 × 900：桌面首屏读取七项，
手机首屏只读取 TTFT、TPOT、ITL，滚动后才读取其余四项。所有图逐项比对 API 值通过，
例如 TTFT `25.300620708 s` 显示为 `25300.620708 ms`，TPOT `117.51620877894736 ms` 保持不变。
两个视口的 API 并发峰值均为四，现场 Stage 读取为零，离屏 Plot 卸载，页面错误为零。
单卡改指标不重置其他卡，所有图应用相同 Trial/from/to，终态默认结果仍为零过程序列查询。

功能证据为 `/tmp/perf-multi-monitor-browser-qa.json`，截图为
`/tmp/perf-multi-monitor-{1440,375,1080}.png`，手机逐指标可见截图另存同前缀文件。
手机整页截图保留离屏占位；没有为了截图强行加载全部图。
最终构建 `index-AfQ4WfhM.js` 另行验证 375 px 新载、逐卡滚动、直接调整为 1080 px：
六张图的图例均未侵入绘图区，1440 px 新载也通过；三个尺寸均无横向溢出。
该复核未重新加载或注入布局修正，记录在 `/tmp/perf-multi-monitor-visual-qa.json`。
本次没有重新发起推理，也没有运行中的真实 Run 或完整监控后端，
因此不将浏览器读取上限和交互验证视为高并发压测时测量无干扰的证明。

## 并发流与数据回放（2026-10-17）

在六张过程监控图上方加入并发流，以光轨密度表达所选范围内各轮次桶平均并发的相对强弱，
显示真实平均并发和按成功响应完成时间归桶的输出 Token 吞吐。不同 Trial 独立显示数值，
共用所选范围的最大桶均值作为视觉刻度，使 C1、C2 的强度差异可见；光点不代表独立请求或 token。
没有恢复 Stage 节点，也没有增加后端事实、指标公式或请求热路径工作。

运行时跟随最新已提交桶；终态现场默认 8× 循环回放，明确显示历史回放标识，
支持暂停、拖动、倍速与完整曲线。中央六图共享实际 UTC 时间范围和游标，按已保存桶展开，
当前桶读数保留 Mean/P99、Trial、单位和 unavailable。回放不会恢复桶首次发布时的旧版本，
正式结果页和 Run 累计计数不随回放重算。时间边界直接使用 API 的 `time/end_time`，不对齐到 UTC 整十秒。

并发和吞吐复用现有 series 查询键；回放时钟每 200 ms 更新界面位置，不改变请求参数。
光轨只使用 CSS transform/opacity，数值更新为 180 ms，游标过渡为 200 ms；
Plotly 图体保持稳定引用，仅到新的记录桶或数据更新时重绘。整个监控区离屏或页面隐藏时暂停，
减少动态效果偏好下默认显示完整曲线。未知并发桶停止光轨，真实零值仍显示零。

两个真实保存 Run 的语义核对发现：`run-eb5fb12effaa` 并发四桶中三桶可用，
`run-c9e8710ce6ab` 二十六桶中二十四桶可用；两者终态仍有 `bucket_in_progress`，不能补零。
后者二十六条记录只有二十五个时间点，不同 Trial 必须分别保留。
现有 `workload_rps` 没有时间序列，因此未把正式汇总 RPS 伪装为随回放变化的速率。
压缩证据为 `/tmp/perf-replay-series-evidence-2026-10-17-complete.json`。

前端全量 **141 项测试通过**；最后的手机数值条布局调整后，另有十九项场景/图表测试通过。
新增十项直接回放测试覆盖桶边界、Trial 隔离与共享刻度、零和未知、播放控制、无逐帧请求、
范围重置、实时尾随、失败停顿、页面可见性和减少动画。

最终构建 `index-Du0A2ImJ.js` 的前端全量仍为 **141 项通过**，类型、构建、格式和差异检查通过。
Python 全量 **1,905 通过、47 跳过**，耗时 551.04 秒，无 warning 汇总；`uv lock --check` 通过。
375 px 首桶与末桶图卡高度同为 267 px，Mean/P99 数值条没有横向溢出；
375/1080 px 的共享游标与公开 SVG 绘图区边界一致，1080 px 宽度差仅为 0.5 px 的取整。
全部分位的十条图例在固定 48 px 区域内可滚动，未侵入曲线；证据为
`/tmp/perf-motion-layout-qa.json`，手机首末桶及全部分位截图使用 `/tmp/perf-motion-final-375-` 前缀。

最终实际浏览器验收包含两个保存 Run 的循环、暂停、拖动、范围切换和未知末桶。
8× 播放十秒期间，六图跨八个记录桶共执行 48 次图体更新，新增 series 请求为零；
同桶内三秒游标持续移动，图体更新与 series 请求均为零。所有可比曲线点使用 API 实际值。
真实页面的十秒 H.264 录像和最终桌面、手机截图位于
`/Users/zcw/.codex/visualizations/2026/10/16/01a14280-a7ef-7b42-b44c-58c951936155/`，
文件分别为 `performance-flow-preview.mp4`、`performance-flow-final-1440.png` 和
`performance-flow-final-mobile.png`；浏览器汇总为 `/tmp/perf-scene-playback-delivery-2026-10-17/QA.json`。
本次没有重新发起推理或验证真实运行中的新桶发布，实时尾随由行为测试覆盖；
无界面浏览器未建立真实后台隐藏状态，该分支只以页面可见性单元测试验收。
这些浏览器检查不构成高并发压测时测量无干扰的性能证明。

## 真实打流与实时动画修复（2026-10-18）

真实打流发现，实时游标落在未结束的并发桶会使光轨一直停顿。修复为跟随最近完整的
10 秒桶，首桶完成前等待，完整未知桶保持未知。修复后的前端全量 143 项测试通过。

新增四组动画开关交叉对照，48 个真实请求全部成功，可独立重算的指标均一致；
最终 API 的 360 行序列与正式 SQLite 一致，数据库哈希未改变。实际观察到运行时
并发与输出吞吐更新、光轨移动，页面和序列请求没有错误。

动画开启时浏览器 CPU 占用增加，同模式重复运行亦有明显波动，因此尚不能认定
动画对同机压测没有性能影响。之前的休眠中断、HTTP 500 和未真正启动动画的旧对照
均保留，未当作通过。详见 [真实动画验证报告](workbench-live-animation-validation-2026-10-18.md)。
