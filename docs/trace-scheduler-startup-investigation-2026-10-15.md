# 调度停顿与启动连接失败继续排查

本轮目标是定位上一轮20 RPS的27.138 ms调度迟发与测量前的Errno 49连接失败，先验证环境，再按原门槛复测。全部历史失败保留，不commit、push。

## 排查假设和已有证据

1. loop同步工作：若成立，迟醒区间loop线程CPU应接近wall；保留原计时边界，不通过改timer或忙等规避。
2. writer/GIL竞争：若成立，应在同一perf时钟上观察低loop CPU与相关线程工作；时间重叠只能支持候选原因，不等于GIL实锤。
3. 主机调度竞争：需要线程runnable排队等待或系统调度证据，总CPU和桌面进程名不足以唯一归因。
4. 源地址/临时端口状态异常：真实连接失败时应保留原errno、socket状态和资源现场，不自动重试或替换失败轮次。

旧27.138 ms迟发与同一次30.504 ms loop迟醒对应，loop恢复后约62.334微秒完成offer，随后约1.297 ms进入HTTP。它支持producer和monitor共同迟醒；原非profile结果缺少该区间线程CPU与writer时间线，不能仅据旧报告修改Scheduler。

## 本轮macOS诊断

在原暂停环境中固定两轮off、20 RPS、1秒预热、60秒测量，开启既有profile，明确不用于正式验收。

第一轮最大loop采样间隔25.255 ms，其中迟醒15.255 ms、loop线程CPU0.244 ms；同段metrics批次wall47.026 ms、线程CPU13.819 ms。第二轮最大间隔20.747 ms，其中迟醒10.747 ms、loop线程CPU0.859 ms，完全没有≥1 ms writer批次重叠。全部10个≥5 ms迟醒中仅3个与长writer重叠，GC均为0，诊断无样本丢失。旧环境审计记录的部分scan区间内未见重叠，但后续核查发现其遗漏前后工作，不能据此排除完整环境扫描的干扰。

因此低loop CPU削弱持续忙算的解释，但writer仍不能统一解释全部停顿；不能把无批次重叠直接等同OS问题。两轮整体最大请求调度延迟分别6.083、4.548 ms，也说明monitor迟醒不一定恰好覆盖50 ms间隔的请求目标。

## 启动连接现场与反馈信号

独立最小探针保持原Go fixture监听，uvloop与asyncio各128次fresh `POST /control/start`全部成功，无重试，未复现历史Errno 49。关闭自有listener后，首次连接立即失败，原始errno为ECONNREFUSED 61，不能直接解释历史49。没有制造端口耗尽或无效source bind来冒充历史故障。

新增探针不设置source bind或socket选项，不读取会消费状态的SO_ERROR。实际harness的启动控制请求复用同一连接seam；仅失败后在线程采集FD数、IPv4源地址和TCP状态汇总，附到原异常并原样抛出。socket/现场采集失败明确记录，不覆盖原错误。独立worker现在可靠转交结构化`startup_connection`，保留原fatal与traceback；没有自动重试。新测试先复现worker丢失该字段，再验证修复。

Linux的连接汇总使用既有psutil；Darwin使用原生netstat。采集不可用有明确原因，不能当零连接。

## Linux诊断和隔离准备

现有本地Colima为ARM64 Linux、4 CPU、约4 GiB，仍与macOS共享物理硬件；已有Ollama/k3d容器，不宣称专机。旧benchmark镜像缺少当前原生扩展，不能直接复用其性能结果。

新增benchmark专用Dockerfile从当前源码和锁文件构建editable Linux原生扩展，明确Python/Rust/uv/Go版本，不打包报告、缓存、宿主机动态库或Git对象。运行时只读挂载当前真实Git元数据，保留既有source_identity算法；源码从镜像冻结副本读取。构建期验证原生模块路径，并验证非root离线编译fixture。没有修改生产Dockerfile、系统QoS、功耗策略或现有容器。

profile-only `ExecutionProbe`增加Linux当前线程`schedstat`原始runtime、runqueue等待、timeslices及相邻差值，关联既有loop gap，保留读取前后时间边界。正式profile=None不读取这些文件；Darwin和采集失败明确unavailable。低runqueue等待不证明GIL，高runqueue等待支持runnable时等CPU，仍可能与其他等待并存。没有开启全局统计开关。ABI依据[Linux内核文档](https://docs.kernel.org/scheduler/sched-stats.html#proc-pid-schedstat)。

## 预先固定的环境预检与正式门槛

准备完成后先固定3次off基线：20 RPS、并发/pending64、4096 bytes、8个输出事件、200 events/s/request、1秒预热、60秒测量，正式profile关闭。保留3次全部结果；任一次出现原10 ms整体scheduler门槛失败、连接错误或事实缺失，就不启动长矩阵，先定位该现场。

只有预检全部合格才冻结正式off/construct/export各12轮、60秒测量的三组矩阵，沿用轮换配对顺序及Observe10%采样。全部轮次保留，不能提前停在通过或补样替换失败。

原门槛不变：实际RPS偏差≤1%，吞吐下降≤1%，TTFT/TPOT/E2E P99增加≤2%，主进程CPU-seconds增加≤5%，loop P99≤10 ms，TrialValidity整体最大scheduler lag≤10 ms且包含预热；请求/正式事实完整、无writer错误、无Trace丢失/导出失败。原2000次paired bootstrap和95%区间不变，区间跨线或任一负载资格失效仍inconclusive。不同操作系统的结果不混成配对样本，也不用于证明历史macOS唯一根因。

## 本地证据

原始数据仅在被忽略的`benchmarks/reports/`中保留：

- `startup-control-fresh-uvloop-2026-10-15.json`、`startup-control-fresh-asyncio-2026-10-15.json`、`startup-control-closed-fixture-2026-10-15.json`：真实控制连接探针及拒连负例。
- `trace-gap-profile-off-2026-10-15.jsonl`和`trace-gap-profile-off-env-2026-10-15.json`：两轮macOS profile及环境审核。
- `startup-carrier-red-2026-10-15.log`、`trace-startup-schedstat-focused-2026-10-15.log`：worker证据丢失的red及31项针对性验证通过。
- `trace-linux-image-build-vm-2026-10-15.log`：从当前源码构建Linux镜像的记录。

## Linux实际预检结果

从当前源码构建的不可变镜像为`sha256:fe2f475bda998c770944065395411263ea6e43a291d9b82e2b118dea72d3fc92`。离线Cargo vendor的193个包与原锁文件及包校验值完全相符，未修改锁文件。准备期网络故障不进入测试窗口。精简Linux镜像第一次启动暴露benchmark的RSS辅助函数依赖外部`ps`，现改为已有psutil读取当前RSS；它仍只在窗口前与清理后调用。失败smoke与修复后smoke分别保留，未替换正式样本。

测试以非root UID10001运行，源码不可写，运行期禁网；使用CPU集合1–3、1536MiB内存、禁swap、无本cgroup CPU配额。SQLite与临时文件位于普通容器磁盘，不改用tmpfs。这不是独占CPU环境，也不能排除虚拟机宿主或不可见祖先cgroup的影响。

原定三轮off预检全部保留：

| 轮次 | 实际RPS | 预热最大调度延迟ms | 测量最大调度延迟ms | loop P99 ms | 原资格 |
| --- | ---: | ---: | ---: | ---: | --- |
| 1 | 20 | 3.526 | 12.439 | 2.704 | indeterminate |
| 2 | 20 | 2.273 | 5.116 | 2.742 | pass |
| 3 | 20 | 2.130 | 6.494 | 2.845 | pass |

三轮均无启动连接错误。首轮请求目标落在同一次23.536ms loop额外迟醒中，loop恢复后0.194ms即记录offered，随后4.460ms进入native。loop P99合格不能抵消整体最大调度延迟超限。按预先规则，**不启动正式off/construct/export长矩阵**。

整次237.623秒cgroup首尾审计显示：本cgroup节流计数/时间未增加，内存峰值426.609MiB，内存事件均为零，swap为零。CPU pressure累计some增加4.820秒、full增加1.386秒，但包含启动和收尾，不能定位到该尖峰。

## Linux三轮profile进一步定位

另固定三轮相同负载的off profile，均明确`formal_result_claim=false`。最大整体调度延迟分别为12.376、20.651、4.617ms；实际速率均20RPS。三轮各1221个Session/Turn/Attempt事实、1200个测量期请求，无failed/cancelled/unresolved/writer错误，源码和native哈希一致。

共18个≥5ms loop额外迟醒，全部kernel差值可用，四类timeline与refill均无丢失，GC为零。第二轮20.651ms请求迟发时，loop完整采样间隔26.440ms（含原定10ms睡眠）、loop线程CPU2.279ms、kernel runtime2.251ms、runqueue等待0、切片1次，前后proc读取各0.526/0.548ms，未与≥1ms writer批次重叠。arrival等待覆盖主要延迟，offer后约0.050ms就返回wrapper，不能把20.651ms归给offer后的组装代码。

另一些gap确有loop线程CPU忙或metrics高CPU批次重叠，因此不能统一归因writer、GIL或OS。第三轮请求调度虽然合格，仍有14.303ms loop额外迟醒，只是没有落在请求目标附近，不能据此宣布环境稳定。

Linux 6.8的该`/proc/.../schedstat`运行队列字段由`CONFIG_SCHED_INFO`维护，不能因`kernel.sched_schedstats=0`将其当作无效。低runqueue表示已记录的runnable排队等待较低，仍不能区分GIL/锁、timer等待或虚拟机不可见暂停。

本轮原始证据在`benchmarks/reports/trace-linux-20261015-01a1382b/`：`preflight.jsonl`、`preflight-cgroup.json`、`profile.jsonl`、`profile-cgroup.json`，以及对应宿主环境审计。历史Errno49仍未复现，不能声称根因已解决。正式三组验收尚未完成。

## 系统调用跟踪的结果与局限

单独派生debug镜像`sha256:4b991932534b98ec1232bd8c1ace47ffbd7b54c21424cf8c66daf23b99303686`只添加Debian strace6.1与本地launcher；独立核对其前20层与原fe2f镜像完全相同。没有改glibc、Python、原生扩展或生产源码，也未添加系统权限。标准multiprocessing executable wrapper仅跟踪直系Python子进程主线程的epoll/futex等调用，不跟踪writer/Rust/Go线程。日志文件后缀是tracer PID，实际以`getpid()`返回值匹配profile的loop native thread ID。

短smoke成功后，固定三轮60秒独立容器诊断，每容器只跑一轮，全部结果保留。strace6.1没有`--kill-on-exit`，因此以私有PID namespace、GNU timeout及每轮确认容器已消失来限定清理边界。没有把同容器重启当成失败后的重试。

三轮最大调度迟发分别12.257、20.148、54.165ms，全部20RPS、无请求/writer错误、资源清理完成。realtime与perf使用原始整数和前后读取边界映射，端点包络分别约1.000、1.625、0.875微秒；trace另有微秒量化，不能宣称纳秒准确或完全排除中途墙钟调整。

没有一轮最大请求迟发被一个长epoll或重复同址futex WAIT完整覆盖。r1目标附近metrics长批次重叠，r2对应63.148ms loop区间的线程CPU仅3.970ms；r3另一个33.408ms区间却有31.604ms线程CPU。未被选择syscall覆盖的时间包括未选择调用、用户代码、诊断工作及ptrace-stop等待，不能当成纯用户态或VM暂停。工具本身引入明显扰动，**这三轮未能唯一分类根因，不用作正式验收，也不足以据此调整GIL、timer或Scheduler**。

原始诊断保存在上述证据目录的`syscall-smoke/`、`syscall-r1/`、`syscall-r2/`、`syscall-r3/`；工具层、launcher和构建日志同样仅本地保留，不纳入Git。

## 独立进程时钟对照

回到原fe2f镜像，仅固定一次相同60秒off profile，同时启动不共享客户端Python GIL的独立100Hz sleeping timer witness。没有busyspin；witness只在停止后一次写出有界样本，仍明确是诊断成本，不能用于正式开销验收。整轮容器有超时与独立进程组清理，最终确认容器已消失。

两次客户端≥5ms loop额外迟醒都出现独立进程共同迟醒、近同时恢复：

| 测量后恢复时间s | 客户端额外迟醒ms | witness额外迟醒ms | 恢复相差ms | 客户端/witness线程CPU ms | 客户端/witness runqueue ms |
| --- | ---: | ---: | ---: | --- | --- |
| 12.681 | 8.162 | 10.634 | 0.042 | 0.949 / 0.154 | 0.021 / 0.090 |
| 48.058 | 16.348 | 19.912 | 0.269 | 0.622 / 0.304 | 0.016 / 0.499 |

这两段均无GC或已记录的≥1ms writer批次重叠，proc读取远短于共同迟醒；独立进程在客户端迟醒区间内也没有另一次及时tick。第二段对应turn981：目标为测量后48.050340秒，48.059229秒offered，调度迟发8.889ms。因此请求最大值偶然低于10ms，不表示loop已消除16ms停顿。

**当前证据不支持仅用客户端自身GIL阻塞解释这两次事件，更支持共享guest/VM调度或timer效应。** 仍不能区分guest timer、宿主调度或共同CPU压力，不能证明宿主暂停，也不排除客户端同时存在其他GIL/锁等待。另一次witness5.533ms迟醒没有对应客户端≥5ms gap，不能强行合并成共同事件。

witness共7767个样本，无丢失/采集错误，schedstat全部可用，正常SIGTERM停止；测量期内有5711个完整样本、3个≥5ms迟醒。全局29.956ms极值发生在测量前，不用于测量期归因。两次共同事件无witness GC重叠。测量期完整相邻区间线程CPU合计1.276秒，约占60秒一核CPU的2.13%，不能称为零开销。benchmark与witness均退出0、无timeout，宿主环境审计无错误或丢样。

证据在`trace-linux-20261015-01a1382b/witness/`，包括`result.jsonl`、`witness.json`、`driver.json`、`cgroup.json`和`host-env.json`。本次客户端仍为20RPS，无启动连接错误，最大调度8.889ms但`formal_result_claim=false`。保留此前预检超限，**环境尚未达到正式复测的前置条件，off/construct/export三组仍未重跑**。需要进一步可观测的调度环境或独占Linux节点来完成剩余定位与原门槛验收，不以重复尝试碰到通过轮次替代解决。

## 回归验证

`uv lock --check`通过；完整测试1796项通过、47项按条件跳过，用时352.58秒，无warning；相关benchmark和测试文件Ruff通过，差异空白检查通过。修复了新增control connector使既有测试mock不再接受参数的问题，并由完整测试覆盖。完整日志为`benchmarks/reports/trace-investigation-full-tests-2026-10-15.log`。

未暂存、commit或push，保留原有`AGENTS.md`等无关修改。

## 继续本机定位的预先固定对照

用户确认暂无独占Linux节点，继续本机定位。下一组先移除被测请求、Trace、Metrics与SQLite，仅保留timer，避免在没有因果依据时修改生产调度。

固定顺序为A–B–B–A，每轮计划测量60秒，全部结果保留，不按好坏补轮：A沿用宿主`QuietEnvironment(interval=1)`；B复用已有`interval=3600`，初始暂停与结束恢复相同，仅不在60秒内周期扫描。B首尾身份审计若发现watcher新增、消失或状态变化，记录混杂；首尾检查不能证明中间从无短命进程。宿主每次扫描现有部分边界约26–33ms，但不是完整扫描边界，不能据此直接归因；本组在本地driver包裹完整`_sample`起止与线程CPU，内存记录、收尾写出。

每轮在同一冻结fe2f镜像、同样CPU集合1–3/内存1536MiB/禁swap/运行期禁网/私有PID namespace中运行两个独立guest探针：原10ms相对timer，以及7ms固定初始相位timer。后者跳过已错过tick，不追赶、不busyspin。另有宿主10ms相对timer。只读取timer slack、CPU位置/亲和性及现有schedstat；不修改timer slack、GIL、QoS、功耗或全局内核参数。相位负对照用于检验两个相对10ms探针因共同晚醒而重新同步的解释，不能把近同时恢复自动解释为整台VM暂停。

host与guest的perf时钟不能直接相减。计划通过同一持久`docker exec`管道在热段前后各20次四时间戳探测，保存全部原始值。若offset定义为guest−host，每次边界为`[guest_sent-host_received, guest_received-host_sent]`；取交集只校验该短探测内固定offset的一致性。前后边界不交时跨平台关联为indeterminate，不强行平均；guest内两个探针同CLOCK_MONOTONIC的比较仍可用。热段无RPC，不写报告文件。

同一guest内候选共同迟醒预先定义为两个探针均≥5ms、迟醒区间相交且恢复时间差≤2ms；它只用于事件归类。记录≥5ms及≥10ms迟醒数、max/P99、CPU/runqueue、采样CPU位置变化（不声称完整迁移次数）、GC/proc读取及全部丢样。跨host/guest只在时间映射有效且不确定性允许时关联完整scan区间。任何工具失效/超时/清理错误均保留并明确标记，不当成零迟醒。

这四轮仅是诊断对照，不能替代正式20RPS/off/construct/export验收；原门槛与此前失败保持不变。

## 本机ABBA实际结果

预先固定的四轮全部完成，顺序未改、没有补轮。先前短smoke因Docker不接受`--pid=private`失败，原失败日志与正常恢复审计保留；改为Docker默认私有PID namespace并检查`PidMode`为空后，独立smoke-v2通过，才开始四轮。这是工具接线修复，不是替换失败的测量轮。

timer事件统一统计`expected>=planned_start && observed<=planned_end`；线程CPU另外使用`previous>=planned_start && observed<=planned_end`，两者分母不能混用。P99沿用既有floor(n×0.99)排序位置，以下不是正式性能验收指标。

| 轮次 | 热段完整scan次数 | 10ms relative样本 / ≥5ms迟醒 / max ms | 7ms absolute样本 / ≥5ms迟醒 / max ms | 候选共同迟醒对数 | 质量 |
| --- | ---: | --- | --- | ---: | --- |
| A1 | 57 | 5280 / 108 / 9.607 | 8566 / 4 / 16.835 | 2 | collected |
| B1 | 0 | 5295 / 120 / 11.839 | 8563 / 7 / 14.424 | 4 | collected |
| B2 | 0 | 5287 / 93 / 24.161 | 8565 / 2 / 29.138 | 1 | collected |
| A2 | 57 | 5282 / 99 / 6.859 | 8569 / 2 / 8.182 | 1 | watcher身份变化，confounded，保留 |

7ms absolute的格点账本为34286=34263次窗口内观测+21次跳过+2次在end后才观测，未将跳过当成成功或丢样。420次relative迟醒中，259次区间内有absolute低于5ms的实际醒来，不能统称整个guest停止执行。固定相位下仍有8对候选共同迟醒，削弱“仅两个100Hz相对timer重新同步”作为完整解释。两个guest起止timer slack均50000ns（0.05ms）、允许CPU均1–3；采样位置不能恢复完整CPU迁移历史。

四轮各40个桥接样本均校验通过，前后offset总交集宽分别188.219/257.878/250.203/274.384微秒。完整scan无丢样，热段A轮wall中位约40ms；A1的108个relative迟醒与scan在所有允许offset下均不重叠。**B2没有周期scan，仍有24.161/29.138ms共同迟醒，因此扫描不是统一必要原因。** A2有少量重叠但身份混杂，不能据此宣布停用监控或IDE解决了问题。

B2关键事件中，absolute在测量后20.367455秒恢复，relative在20.367878秒恢复，差423微秒；线程CPU分别1.538/1.250ms，runqueue分别0.016/0.450ms，无GC重叠。两个严格映射的guest迟醒区间内部都有一次host实际醒来：约20.363秒，host自身迟醒17.433ms、线程CPU0.070ms。它排除这整段24–29ms内host完全停止执行，但不能排除更短host停顿或仅延迟VM。host相对timer本身大量约5ms迟醒，不能将任意≥5ms重合自动当成共同故障。

8份guest报告同源、全部kernel/CPU字段可用、采样和GC均无丢失；全部进程正常退出，容器消失确认成功。两guest四轮线程CPU合计6.325/9.331秒，即每60秒平均约一核6.5%的额外观测成本；部分proc读取本身超过7ms周期，所以继续采用低开销原生timer验证，不把这些诊断成本当零。

原始数据与预先保存的`protocol.json`在`benchmarks/reports/trace-local-timer-control-20261015/`，失败/成功短smoke分别在`...-smoke/`、`...-smoke-v2/`。原始报告、临时脚本与桥接工具均被Git忽略。

## CPU计时与版本边界

本机版本为Colima0.8.1、Lima/guestagent1.0.7、macOS26.6.2，guest kernel6.8.0-50-generic。未找到与版本及短时迟醒症状同时匹配、已确认根因的官方问题，不能直接套用旧版整机冻结或新版guestagent高CPU问题。

Linux6.8 ARM64的默认steal clock返回零，PVtime需要hypervisor功能探测成功才启用；本机`CONFIG_PARAVIRT=y`、`clocksource=arch_sys_counter`、累计steal为零，但尚未确认VZ提供有效PVtime。因此steal零不证明host从未让出vCPU。guest线程CPU与schedstat runtime都来自guest调度记账，若host暂停vCPU而guest未扣steal，计时器增量可能记入guest runtime；CPU≈wall不能直接写成物理CPU持续忙，二者也不是独立物理证据。[ARM64实现](https://github.com/torvalds/linux/blob/v6.8/arch/arm64/kernel/paravirt.c)、[调度计时](https://github.com/torvalds/linux/blob/v6.8/kernel/sched/core.c)。

nice/PRI不能推导QoS或App Nap。精确Lima版本引用的vz3.6.0控制队列没有显式QoS设置，只能说明该控制队列的配置，不能据此判断vCPU线程实际优先级。[精确版本源码](https://github.com/Code-Hex/vz/blob/v3.6.0/virtualization_11.m#L945-L950)。未修改这些系统策略。

## 下一次低开销验证的固定范围

只固定一次B条件60秒原生timer验证，另有独立2秒工具smoke，均保留。沿用两线程10ms relative/7ms absolute，热路径仅成熟POSIX clock/pthread接口、当前CPU读取和预分配数组，无Python/proc/GC/磁盘采样；不设置实时策略、affinity、slack、mlock或latency target。当前环境无cyclictest，已核实rt-tests2.4与2.10启动均会无条件尝试SCHED_FIFO权限，不能为运行成熟工具而临时改变调度策略或添加CAP。[2.10启动逻辑](https://sources.debian.org/data/main/r/rt-tests/2.10-1/src/cyclictest/cyclictest.c)、[权限探测实现](https://sources.debian.org/data/main/r/rt-tests/2.10-1/src/lib/rt-utils.c)。

该最小原生探针仅用于排除Python观察成本，不能据一次低迟醒轮替换此前失败，也不作为正式Trace验收。正式三组仍待定位和稳定环境后按原门槛重跑。

## 原生低开销复核结果

严格O2编译首先发现errno失败路径可能返回零、导致输出未初始化的告警；修复为失败必定返回非零错误，未用零初始化掩盖失败。最终源码SHA256为`299229d71d69370ac302a06333dfb3c4f879df18fcafbe2f5f77028eaacac56d`，二进制SHA256为`88263b7571f49db95345993099be7e75b066e7b74562493c0dd28521b62186a6`。原生工具镜像`sha256:308ed2b443d8f42ca118e67b3b74419d8a31f67328da81b16f4d57fe87d2f3b7`前20层与原fe2f完全相同，仅添加二进制，没有升级运行库。

独立2秒smoke通过后，唯一一次预定B条件60秒复核正常完成，无failure/confound/drop，所有资源清理完成。窗口内无周期扫描，热路径没有Python、proc、GC、磁盘或动态分配。

| 原生探针 | 窗口内样本 | ≥5ms迟醒 | max / P99 ms | 完整相邻区间guest线程CPU记账ms |
| --- | ---: | ---: | --- | ---: |
| 10ms relative | 5313 | 144 | 23.265 / 5.150 | 223.787 |
| 7ms absolute | 8556 | 8 | 29.170 / 3.531 | 339.237 |

合计约一核guest CPU记账的0.938%，显著低于Python/proc两探针约6.5%，仍非零，也不等于独立物理hostCPU测量。absolute格点守恒8556+14跳过+1跨end=8571，trailing skip为0。共同迟醒按原判据有5对，最大29.170ms与22.522ms的一对恢复仅差10.875微秒；最大relative23.265ms与absolute27.246ms一对仅差3.834微秒。93个relative迟醒窗口内absolute仍实际及时醒来，且一个共同恢复事件前relative已在对方迟醒窗内执行过，不能统称全VM停顿。

桥接40组全部校验通过，offset总交集宽248.039微秒。两个最大事件的严格映射窗口内部各有两次host实际醒来，均无host GC重叠，因此不能称整段host完全暂停。**移除Python、逐tick proc读取和GC后迟醒仍存在，这些开销不是残留迟醒的必要条件。** 当前更需区分guest timer到期派发、线程唤醒与实际调度运行的阶段，而不是据此更改生产代码。

两线程起止slack均50000ns、affinity均1–3、policy均SCHED_OTHER；CPU只记录观测端点。每行MONO与线程CPU读取不同界，guest CPU记账也未确认扣除host steal，不能据某行CPU≈wall推断物理CPU忙。数据位于`benchmarks/reports/trace-native-timer-control-20261015/`与独立`...-smoke/`。

公共`proc_pid_rusage(V4)`对VM XPC进程的前后快照成功，同一PID/启动身份未变；内侧快照间仅legacy桶增加raw268910393，其余桶增量为零。这是累计QoS记账，不暴露App Nap或瞬时线程状态，不据此修改优先级。快照保存在原生轮`protocol.json`/`summary.json`。

## guest timer运行状态进一步核查

仅只读内核状态，未改变配置：4个CPU的`hres_active=1`，每CPU Clock Event Device均为`arch_sys_timer`，`min_delta_ns=1000`，Tick Device mode=1、clockevent mode=3；clocksource为`arch_sys_counter`。因此当前不是low-res timer模式，约5ms分布不能归因于未开启高精度timer。

实际配置为HIGH_RES_TIMERS=y、HZ=1000、NO_HZ_FULL=y但没有配置nohz_full CPU集合、PREEMPT_DYNAMIC=y；运行时preempt选择`voluntary`。更关键的是`CONFIG_PARAVIRT_TIME_ACCOUNTING`未启用，之前讨论的调度steal扣除分支没有编入该kernel，进一步限制guest CPU记账的物理解释。没有修改preempt模式、timer配置或其他全局参数。

下一步仅检查已有tracefs及私有instance能力，拟用受控内核事件把timer到期→目标线程wakeup→sched_switch分开。尚未取得事件证据，不能写成已定位或已修复。原20RPS三组验收仍未重跑，历史失败与全部门槛保留。

## 预先固定的私有内核事件验证

已有tracefs已挂载、所需事件存在，计划固定一次B条件60秒原生探针追踪，另用独立2秒smoke验证接线与清理，不按结果补轮。仅创建本次owner UUID对应的tracefs instance，使用instance自己的`trace_clock=mono`、每CPU16384KiB有界buffer和5个事件；不修改顶层tracing、clock、tracer、trace_options或其他实例。启用tracepoint仍会增加共享内核回调/过滤开销，因此本轮只能诊断。

通过owned容器`State.Pid`和`/proc/.../task/.../status`核验真实VM PID/TID及NSpid、UID10001、native二进制hash。`hrtimer_start`按真实common_pid过滤，`sched_wakeup`按目标pid过滤，`sched_switch`按prev/next pid过滤；expire_entry/exit在IRQ中可能不带目标current PID，先记录这两类timer元数据，结束后按timer地址与启动代次关联。原始内核数据仅写本地0600、被Git忽略的文件，不采请求正文。

准备和导出都在热窗外。收尾读取每CPU overrun/lost统计，关闭本次事件与实例，关闭文件后只删除精确owned instance；异常也执行同样清理，并比较顶层配置前后。任何丢失、映射不明确或清理失败都保留为不可判定/失败，不能补零。

计划将原生deadline与`softexpires/expires → expire_entry事件时间戳 → sched_wakeup → switch-in → native observed`对齐。Linux 6.8的`expire_entry.now`来自该批timer处理的`basenow`快照，不是callback入口重新读取的时钟，单独保留而不用于代替事件时间戳；远端wake-list也允许wakeup发生在expire_exit之后。文本时间戳按整数解析并保留打印量化界，不伪造纳秒精度。[hrtimer实现](https://github.com/torvalds/linux/blob/v6.8/kernel/time/hrtimer.c)、[调度器实现](https://github.com/torvalds/linux/blob/v6.8/kernel/sched/core.c)。缺事件、地址复用或窗口不一致不能强行分账，也不以带追踪的延迟替代无追踪性能结果。

第一次独立smoke在启用事件前因buffer大小精确校验失败，owner为`bb48444b6fa640c488952bc97bff423b`；没有进入热窗，不能记为timer结果。失败回执和重复cleanup均确认owned instance已删除、顶层配置未变。保留`trace-kernel-timer-control-20261015-smoke/`，不覆盖失败记录，先核对内核的buffer分配规则。

独立`...-smoke-v2/`确认每CPU请求16384KiB，实际读回16387KiB，总65548KiB。校验限定4KiB页下`16384 ≤ actual < 16388`，并要求四CPU一致、total等于perCPU之和；实际值先持久化，越界仍在enable前失败。这只是诊断buffer的页取整容量界，不改变性能门槛。Linux 6.8 `trace.c`显示每CPU容量以字节右移10位读出、total累加各CPU读值；ring_buffer.c本次取源失败，不声称已核对其完整实现。[容量读写实现](https://github.com/torvalds/linux/blob/v6.8/kernel/trace/trace.c)。

v2短smoke正常收集9196条事件，四CPU的overrun、commit overrun、dropped events均为零；退出及导出正常，owned instance已删除，顶层配置未变。现在按原预定只执行一轮60秒B条件内核诊断，短smoke不作为性能结果。

同阶段只读检查发现VM仍有`k3d-local-server-0`与`perf-benchmark-e2e-ollama`两个自2026-10-13运行的容器，均未限制CPU集合或配额。一次`docker stats`快照分别为8.20%与0.00%的一核CPU、112与13个任务；这是单次负载快照，不能证明此前迟醒时的竞争，也不能称benchmark的CPU 1–3为独占资源。未暂停、停止或改配这些服务。

## 私有内核事件的单轮结果

预定60秒B条件收集正常完成，failure/confound为空，native与host正常退出；212029条事件、28435888字节原始trace，四CPU的overrun、commit overrun、dropped events均为零，导出hash与VM manifest一致。finish和cleanup均确认owned instance已删除、顶层配置未变；原始trace为0600且被Git忽略。`collected`仅表示收集完成，不是性能验收通过。

| 原生探针 | 窗口内样本 | ≥5ms / >10ms | max / P99 ms |
| --- | ---: | ---: | --- |
| 10ms relative | 5572 | 5 / 2 | 15.836748 / 2.643823 |
| 7ms absolute | 8568 | 7 / 1 | 14.134433 / 1.849624 |

absolute格点账本为8568观测+3跳过=8571，无endcross或trailing skip，样本无丢失。带内核追踪的分布不能替代之前无追踪结果，也不能把本轮较低P99称作环境已稳定。

两个最严重样本具有唯一的真实TID、`softexpires==native expected`、timer地址及启动代次匹配。下表均为墙钟区间，事件打印量化按每个时间戳±1微秒保守处理；不是物理CPU耗时。

| 阶段 | relative tick1395 / ms | absolute tick2150 / ms |
| --- | ---: | ---: |
| native迟醒：observed−expected | 15.836748 | 14.134433 |
| soft到hard期限：expires−softexpires | 0.050000 | 0.050000 |
| hard期限到callback入口：C−H | 15.729990 | 13.994260 |
| callback入口到成功wakeup：W−C | 0.003000 | 0.043000 |
| wakeup到首次switch-in：S−W | 0.046000 | 0.028000 |
| switch-in到native observed：O−S | 0.007758 | 0.019173 |

两个恢复时间相差26.585微秒；主要迟发发生在timer期限已到、callback尚未进入的阶段，不是此次样本唤醒后的长时间可运行等待。absolute的wakeup晚于expire_exit，与远端wake-list语义一致，不强行归入callback内部。

批处理基准`N`本身已分别晚于hard期限15.719161/13.977178ms，随后`C−N`仅10.829/17.082微秒。这进一步表明这两次主要迟发在该批timer基准取时前已经形成，不能把15ms归为记录到的callback内部处理耗时。其他尾部保留独立解释：例如absolute tick646总迟醒5.819464ms，其中wakeup到switch-in为3.304ms；不把所有尾部统称同一原因。

同一时段四CPU已启用的事件流在`171488106813000→171488122674000 ns`之间有15.861ms共同空白，随后多个CPU记录highres tick callback。这与timer派发迟到相符，但只记录5类事件，不能由“所选事件为空”证明整个VM停止执行，也不能区分宿主vCPU派发与guest中断延迟。切入relative线程前的任务名为k3s，但该段wakeup到switch-in仅46微秒，不能据此把前面的15.7ms归因给k3d。

本轮40个时钟桥样本各自有效，但before offset区间`[-983204164430486,-983204164166503] ns`与after区间`[-983204161864262,-983204161476042] ns`分离2.302241ms，固定offset总交集为空。driver保留`valid=false`及`cross_clock_correlation=indeterminate`；不能平均、插值补配宿主事件，宿主实际醒来/GC是否覆盖关键gap保持不可判定。guest native与instance mono事件仍可在guest同钟分析；instance clock依据是冻结helper写mono后读回`[mono]`的成功检查，manifest未独立保存该读回文本。

证据在`benchmarks/reports/trace-kernel-timer-control-20261015/`。本轮没有修复生产调度，也没有新的环境稳定性通过证据；20RPS正式off/construct/export三组仍未启动，原门槛及历史失败全部保留。

## 跨时钟限制与本机下一层证据边界

只读核查确认宿主CPython 3.12.9的perf_counter/monotonic使用`mach_absolute_time()`，Linux使用`CLOCK_MONOTONIC`。Linux的MONOTONIC仍受NTP drift/phase校正影响，`adjustable=false`不意味着两台系统间具有固定offset。实验后一次无特权`adjtimex(modes=0)`读取显示freq为+7.271759ppm、status为STA_PLL|STA_NANO、残余offset为3.103326ms；已核对aarch64 UAPI/glibc结构体尺寸和偏移，仅查询，没有设置时钟。频率项单独约0.436ms/60s，当前残余相位也参与tick校正；这些是机制与当前状态证据，不能反推本轮历史2.302241ms分离的精确成因。[CPython实现](https://github.com/python/cpython/blob/v3.12.9/Python/pytime.c)、[Linux时间接口](https://docs.kernel.org/6.8/core-api/timekeeping.html)、[NTP相位校正](https://github.com/torvalds/linux/blob/v6.8/kernel/time/ntp.c)。未关闭NTP、切换正式测量时钟或用拟合offset补造关联。

宿主仅有CommandLineTools，Xcode.app不存在，`xcrun --find xctrace`失败，不能使用已验证的Instruments System Trace。普通`ktrace info`失败；进一步仅执行`sudo -n /usr/bin/ktrace info`返回`sudo: a password is required`，没有输入密码、采集、enable/init或改配置。该工具的潜在采集使用全局Kdebug且Mach调度事件不受PID过滤限制，不能把它当成与Linux私有instance相同的无关进程隔离。guest可用tracer中没有irqsoff/preemptoff；timerlat/osnoise等会改变探测负载或调度语义，不直接作为原门槛替代验证。

因此已定位到guest timer callback进入前的墙钟迟发，但尚不能在当前证据下区分host vCPU派发、guest中断派发及其具体触发因素。k3d仍是待检验的共享负载候选；其服务状态尚未改动，不将存在该服务本身当作因果证明。

离线解析v2在`analysis-agent-v2-final/analysis.json`保存输入hash、逐样本timer代次、睡眠切出、成功wakeup与首次有效切入证据；14140条native样本均建立唯一链，两个最坏样本由独立原始行核对一致。解析器对缺少S睡眠切出、提前切入、跨CPU同量化时间首切入顺序不明、exit/rearm顺序不明分别保留不可用，不靠最近时间补配。self-test、smoke/完整离线分析与Ruff通过，v1证据保持原样。当前解析器SHA256为`bcfcd463801c5dbc059925691374b7d50b21455b502a6c62ca4cb2c66e947ac7`。

本次新增工作限于诊断工具和报告；此前普通验证为`uv lock --check`通过、pytest 1796 passed / 47 skipped且无warning。后续提交授权前，末次`git diff --check`通过，无暂存内容，HEAD为`2e32a12cf09f19f2cb200b88d533d41e4462ba00`，当时按用户要求未commit、push。性能验收仍未完成。

## 2026-10-16：可执行遗留核对

本次从已合入的 `de23dcc4` 继续，保留原有 AGENTS.md 工作区改动。
启动控制连接的现场采集和 worker 结构化转交此前已经接通，本次独立执行
`tests/performance/test_startup_connection_probe.py`，12 passed；历史 Errno 49
仍未复现，不能将现场采集能力等同于连接错误已解决。

### 无特权跨时钟能力核查

预先固定一次独占 SSH 子进程：before 20 次 RTT bracket、空闲 12 秒、after 20 次，
每次保存宿主 send/receive 与 guest MONO receive、RAW receive、RAW send、MONO send。
总 deadline 28 秒，不重试、不按结果增加样本；没有运行压测、调整系统时钟或暂停共享服务。
单轮实际 12.512216375 秒，40/40 样本、failure=null、子进程正常退出，结构与区间复算一致。

- RAW 全体 offset 区间交集宽 118.042 微秒；MONO 同窗也有交集，宽 117.833 微秒。
- 只确认无特权 RAW 接口可用，以及这个短窗的关联初步资格，尚未实证 RAW 优于 MONO。
- 不能据此恢复历史 60 秒跨钟 gap，也不能证明 VM 稳定或区分宿主 vCPU 派发与 guest 中断延迟。
  `/proc` 累计计数不能补造历史现场。

未来现场可保留正式 MONO 测量，另加 RAW 诊断见证及同点双钟读取界；不能替换正式计时或
用拟合关联恢复旧事件。[Linux 6.8 时钟说明](https://docs.kernel.org/6.8/core-api/timekeeping.html)
解释 RAW 不受 NTP drift 校正，但并不保证两系统之间固定 offset。

原始产物与独立 helper 保留在被 Git 忽略的
`benchmarks/reports/trace-raw-clock-capability-20261016.{json,py}`；JSON SHA256 为
`54f8fdc2e4f35f5860bfae2ee0546871d256ca49cfc46eb12cdecc5d641e312f`。

### 独立 OTLP 实收核对

原有 Go sink 只统计 HTTP 请求和字节数，不能证明 SDK 声称导出的 Span 身份正确。
现在由独立 Go 进程有界保存实际收到的 OTLP wire bytes，Observer 关闭后再取回，
使用已有 observation 依赖中的官方 protobuf decoder 解析；没有新增依赖或手写 protobuf parser。
每请求上限 16 MiB、累计上限 64 MiB、最多 4096 个请求，超限和读取失败明确计数，
不会丢弃后继续声称完整。原始 wire bytes 只在本次夹具内存中保留，不写入正式结果或 Git。

`trace_receiver` 同时核对：

- 全部已提交 Attempt 的 Trace 决策覆盖率；缺失、非法 JSON、非布尔 sampled 或非法 ID 均失效。
  合法 `sampled=False` 计入覆盖总数，不加入 sampled 身份摘要。
- 接收端总 Span 数与 SDK 导出数、Attempt Span 数与 SDK 处理请求数一致。
- trace/span ID 长度与非零约束、身份属性、Run 归属和重复身份。
- SQLite 已提交的 sampled Attempt 身份摘要与接收端一致，摘要包含 Run/Trial/Session/Turn、
  Attempt 序号、trace/span/parent ID；强制保留的未采样诊断 Span 不混入 head-sampled 分母。

export 组只有在 `trace_receiver.status=matched` 时才满足此项证据要求。
外部 OTLP endpoint 没有本夹具的独立接收记录时明确 unavailable，不能只凭 SDK 成功计数判通过。
off/construct 不需要导出证据。JSON、protobuf、重复身份、错误身份及完整性错误都会保留失败状态。
所有解码和 SQLite 对照均在测量收尾后完成；请求计时点、正式指标及数值门槛未改。
接收夹具行为与 harness 指纹已变化，历史矩阵不能作为新版本的性能验收结果。

独立复核曾发现初版以 `trace_json IS NOT NULL` 过滤缺失决策，导致分母不完整仍可能 matched。
新反例先复现失败，再改为遍历本 Run 全部 Attempt，包含缺失 fact 的 LEFT JOIN。
NULL、非法采样决策及合法未采样记录均有回归覆盖；修复后定点 49 passed、无 warning。

功能 smoke 使用 20 RPS、并发 8、每请求 4 个输出事件（200 events/s/request）、0.1 秒预热、
1 秒窗口，每组成功 23 个请求，计数包含预热和 drain，
不能当作 1 秒窗口中的 23 RPS。off/construct 功能正常；最终覆盖修复后再次检查 Observe 10%
与 Debug 100%，两组均覆盖 23 个 Attempt、缺失/非法决策为零：

| 模式 | 接收端实收 Span | SDK 导出 Span | 与 SQLite 匹配的 sampled Attempt | 结果 |
| --- | ---: | ---: | ---: | --- |
| Observe 10% | 7 | 7 | 2 | matched |
| Debug 100% | 92 | 92 | 23 | matched，含 23 个 output_events 的 Parent 关联 |

两组均无请求失败、stderr、清理错误、capture 丢弃、decode 错误、非法或重复 Span。
Go capture 的 `-race` 与 gofmt 检查通过；禁用可选 schema 导入的探针确认普通路径仍可导入运行。
短 smoke 仅证明功能闭环，未用于正式配对或开销判定。
验证摘要位于被 Git 忽略的 `benchmarks/reports/trace-followup-20261016/`；
原始 smoke stdout/OTLP 未持久化，摘要明确标记 derived summary，不将其冒充原始证据。
首个 Debug 失配摘要及修复后的新摘要分别保存，没有覆盖或倒造旧原始数据。

### 缓存与智能判断边界

CSV 严格资源警告已由纯依赖调用独立复现，归属于锁定的 datasets/pandas 准备路径；
本项目取得 Dataset 前文件 owner 已丢失，返回对象没有公共 close API。
没有新增 CSV 解析分支或屏蔽警告。普通 Loader 回归 12 passed，严格 CSV 定点仍失败；
详见 [缓存验证记录](prepared-input-cache.md)。

按 TypeSafe 技能探索后，可用的一个离线机会是：由确定性解析器提供事实、来源行和候选主张，
以 Choice 将报告归因主张分为“证据支持／证据不足／与证据矛盾”，供人工复核。
[官方 citation check 模式](https://docs.typesafe.ai/cookbooks/citation_check.md)适用于这种证据检查。
timer 代次、整数时间解析、唯一事件链、正式指标及门槛仍由代码决定；智能判断不能替代缺失现场、
成为正式因果证据或将 inconclusive 改为通过。本次未接入 TypeSafe 运行依赖。

### 最终代码验证

最终冻结代码执行 `uv run pytest -q -rN`：**1867 passed、47 skipped、无 warning**，
527.98 秒。`-rN` 只关闭跳过项的展开输出，没有过滤测试或增加跳过。
核心代码为 10390 物理行、相对当前 HEAD 增量为零，原 10500 硬门槛未改。
`uv lock --check`、本轮 Python 文件 Ruff、Go capture `-race`、gofmt 与差异检查均通过。

本轮修改限于 benchmark 夹具/核对器、对应测试和说明；正式 Executor、Rust transport、
请求准备、Metrics 与 Saver 实现未变。现有 AGENTS.md 改动保留，原始诊断产物继续留在本地。

### 尚未完成的事项

- 历史 15 ms 级 timer 入口前迟发的具体触发源：仍缺关键时段的宿主/guest 同期证据。
  短时双钟能力核查不能代替现场采集，也不能解除原先环境预检失败。
- 历史 Errno 49 的现场根因：尚未复现，现有连接诊断只保证再次失败时保留证据。
- 新指纹下满足全部原门槛的完整 Trace 开销矩阵，以及真实 vLLM/SGLang SERVER Span 父子链验收：
  本次未运行，不将短 smoke 或旧版本矩阵记为新验收。
- datasets CSV 严格资源警告：依赖侧归属已独立确认，问题仍存在。

原始性能失败、预热资格、置信区间和数值门槛全部保留；本次没有更改共享服务、系统权限或调度配置，
没有 commit、push。

## 2026-10-16：固定预算复查与失败现场补齐

本轮从 `6e9860fa` 继续，只修改失败后的连接诊断与对应测试，不修改生产 Scheduler、
Executor、正式计时或指标公式。全部失败保留，原数值门槛不变；没有自动重试或补样。

### Errno 49：固定连接探针与现场证据

预先固定 uvloop 256 次、asyncio 256 次 fresh `POST /control/start`，使用同一个本轮独占
Go fixture，每次创建新客户端，组内遇首个错误即停止并保留。实际两组各 256/256 成功，
各有 256 个不同源端口；512 个 socket 初态均为 `0.0.0.0:0`，未设置 source bind，
没有复现历史 Errno 49。fixture 的 source/binary hash、PID、启动 URL、退出与清理均有记录。
本次 512 个成功不能解释历史单次失败，也不覆盖所有 fixture 启动或系统压力状态。

已有失败快照只保存 FD、源地址和 TCP 状态总数，缺少临时端口范围及去重端口压力。
新增证据只在原请求失败后通过已有后台线程采集：

- Darwin 读取默认端口范围与原生 netstat；Linux 复用 proc 和已有 psutil。
- 范围独立保存；socket 列表采集失败不会丢弃已经取得的范围。
- 保存采样起止、范围内 TCP/IPv4 条目数、不同本地端口数及状态，不把重复端口或 IPv6 条目
  混为不同 IPv4 端口。失败、格式异常和权限不足明确保留错误，不填零。

先以反例复现缺字段，再验证修复；22 项 startup 严格警告检查及 1 项真实 worker 转交检查通过。
真实 read-timeout 还确认原有 OSError 分支已经覆盖 TimeoutError，没有新增冗余捕获分支。

单次关闭自有 listener 的负例保留 `ECONNREFUSED / errno 61`，没有冒充历史 errno 49。
其失败后的真实快照读到默认范围 49152–65535、16384 个端口，范围内可见 159 条 IPv4 TCP、
158 个不同本地端口（约 0.9644%）。该次采样约 6.08 ms，表示后置的全局可见端口压力，
不表示同目标四元组的 allocator 可用数，不能据此确认或排除历史端口耗尽。
原始 errno、异常对象和 worker 结构化交接均保留；生产成功路径没有新增采集。

### 60 秒 native 双钟诊断

固定一次 60 秒采集，先完成独立 2 秒接线 smoke、13 个确定性区间反例检查及严格 C 编译。
复用原 native 10 ms relative、7 ms absolute、宿主 10 ms witness、容器与资源清理边界；
保留 MONO 睡眠、deadline 和迟发公式。每个 guest 观测新增 `RAW_before -> MONO -> RAW_after`，
预分配保存原值，收尾写出，不对 MONO deadline 伪造 RAW 时间。
热窗前后各 20 次同一持久管道的双钟四时间戳，窗口内不增加桥接 RPC。

| native 探针 | 窗口内完整样本 | 迟发 >=5 ms | 最大迟发 / ms | P99 / ms | 最宽 RAW 夹读 / 微秒 |
| --- | ---: | ---: | ---: | ---: | ---: |
| relative 10 ms | 5568 | 16 | 19.683148 | 2.663856 | 64.667 |
| absolute 7 ms | 8546 | 21 | 25.871801 | 1.894014 | 634.834 |

MONO、RAW 首尾 combined offset 区间均有交集，宽度分别 81.595、244.708 微秒，
只记为 `consistency-qualified`。逐点 MONO−RAW 夹读变化约 0.302 ms；这次不能证明 RAW
优于 MONO，更不能补回历史缺少 RAW 的事件。端点一致不能排除热窗内部 offset excursion；
没有拟合、插值或取中点消除歧义。

在额外假设固定 offset 的条件下，relative 最坏样本的相邻实际观测安全内区间内有 1 个
host wake，absolute 最坏样本有 3 个。对应最坏样本自身 RAW 夹读仅 167/250 ns，
但关联区间包含计划睡眠，不能称为纯迟发段或 timer callback 前段。
两者相邻观测墙钟间隔分别为 29.683148/31.737662 ms，线程 CPU 增量仅
0.028834/0.123209 ms，不支持目标线程全程持续忙算；native 热路径没有 proc 读取，
本轮未采 runqueue delta，低 CPU 不能直接归因为 OS、IRQ 或宿主等待。
宿主 witness 测量窗最大迟醒 27.592167 ms 同样保留；它包含 Python/proc 采样开销，
不能当作纯 OS 调度等待，不同最大值也不能直接当作同一事件。
这些证据仍不足以区分宿主 vCPU 派发、guest 中断延迟或共享环境压力。

本轮 status 为 **confounded**：首审计暂停的 watcher PID 40056 在末审计已消失，
保留 `matched_watcher_identity_or_visibility_changed`，不改判为无混杂。
采集 failure 为空，host/guest 正常退出、owned 容器确认消失、guard 无错误；
独立原始数据复核的 14137 项断言一致，包含全部条件 host tick 与最宽夹读样本。
这仍是侵入式诊断，不能成为环境稳定或正式性能通过证据。

新 source SHA256 `3c834409eb0a9208564ce461139acfc1d0a32e37e6c7d889da8e306ca32d531f`，
binary SHA256 `c0db6ae187f719040bfca811cdab575a16e91e0d329aa7e885b9f26af69136fc`，
image `sha256:f911c8efb316b5a2f8607cd82145cd7d4c726ca7d99e474d58586649413abcea`；
前 20 层与原冻结基础镜像一致。旧 QoS helper 的固定历史 PID 未复用。

### 当前本机生产路径三轮预检

预先固定三轮，均为 Trace-off、20 RPS、并发/pending 64、4096 bytes/request、
8 output events/request、200 events/s/request、1 秒预热与 60 秒测量，无 profile。
使用当前生产 Scheduler 工厂、Engine、Rust HTTP、Metrics、SQLite 与基础 Observer。
每轮 QuietEnvironment 只做首尾两次扫描，interval=3600；没有周期扫描或修改系统调度配置。

| 轮次 | 实际开始/完成 RPS | 预热最大迟发 / ms | 测量最大迟发 / ms | loop P99 / ms | 原资格 |
| --- | --- | ---: | ---: | ---: | --- |
| 1 | 20 / 20 | 1.846042 | 17.521584 | 1.917292 | indeterminate |
| 2 | 20 / 20 | 1.234917 | 11.347709 | 1.761958 | indeterminate |
| 3 | 20 / 20 | 1.319375 | 17.972625 | 1.833708 | indeterminate |

三轮唯一失败原因为 `max_scheduler_lag_ms_violated`，唯一 guard 为 `load_not_qualified`。
overall 最大值均来自 measurement，超过原 10 ms 门槛；平均 RPS 和 loop P99 正常不能覆盖该失败。
每轮正式 Session、Turn、Attempt、终态 Session 均为 1221，与 offered/admitted/completed
Session/Attempt 完全一致：20 次预热、1200 次测量、1 次 drain。`validity.started_requests=1220`
采用其原发压窗口分母，不能与包含 drain 的全生命周期总数混写。

三轮均无失败、取消、accuracy error、request error、fatal、writer error、观察降级/丢失、
Errno 49 或其他启动连接错误；stderr 为空，子进程正常退出，无强制清理，pending/ready 均清空。
三轮源码、native、harness、fixture、正文指纹一致，且每轮前后源码身份相同。
每轮 watcher 暂停与恢复身份准确，无采样/审核丢失或错误；该条件仍不是全系统清静或 CPU 独占证明。

三轮全部保留，没有补轮、筛选好结果或删去预热。最终为 **off_preflight_rejected**，
`matrix_started=false`、`trace_acceptance_claim=false`。纯 timer 与 Trace-off 路径都能复现迟发；
当前证据支持继续定位本机调度/定时器和共享环境，尚不能唯一归因或声称已修复。

本轮原始证据均在被 Git 忽略的 `benchmarks/reports/trace-local-followup-20261016/`：
`errno49-*`、`timer-dual/{smoke,fixed60}/`、`preflight-original-gates/`，没有覆盖旧记录。

### 本轮代码验证与剩余边界

最终冻结代码执行 `uv run pytest -q -rN`：**1877 passed、47 skipped、无 warning**，
481.37 秒；`-rN` 只关闭跳过项展开。`uv lock --check`、修改文件 Ruff 与差异检查通过，
核心代码仍为 10390 行、相对 HEAD 增量为零，门槛和测试跳过条件未改。

本轮完成的是可复现的本机诊断、当前负载资格验证和失败现场取证补齐，尚未修复根因。
迟发仍需关键时段的宿主 vCPU/guest IRQ 证据才能进一步分类；Errno 49 需要再次真实发生时
取得连接资源现场，已有成功样本和 errno 61 负例不能替代它。没有据此修改生产调度、GIL、
timer、fixture 延迟或重试，也没有将平均 RPS 正常改判为完整通过。
本轮变更保持未提交，原始诊断数据与原有 AGENTS.md 改动继续保留在本地。

## 2026-10-16：宿主 vCPU 与 guest IRQ 同窗取证

### 采集边界与有效性

本次沿用已冻结的 native MONOTONIC/RAW 探针、镜像和负载，新增宿主公开
`proc_pidinfo` / `proc_pid_rusage` 采样与 guest IRQ10 action entry/exit。
纯 timer 诊断仍不构成生产 Scheduler 或 Trace overhead 验收；原资格门槛不变。
宿主采样先完成 2 秒自检，再用四轮固定短校准检验 guest CPU 与宿主线程的对应关系，
随后完成一次 60 秒配对窗口。没有替换失败样本或挑选通过轮次。

宿主目标通过当前 UID、创建时间及其持有的 Colima VM 文件核对，未直接复用旧 PID。
`PROC_PIDLISTTHREADS` 返回的句柄是 `cthread_self` 地址，不能称为内核 TID。
四轮分别在独立、无网络的自有容器内，对 guest CPU0..3 运行两秒单线程忙循环；
相应宿主 `cpu-0..3` 的三秒 CPU 累计增量分别为 1778.086、2044.654、2246.422、1850.206 ms，
同轮其他线程为 131.428–283.217 ms。这支持同号映射，未修改生产 affinity、优先级或服务。

guest 为 Linux 6.8.0-50-generic/aarch64，`/proc/interrupts` 的 IRQ10 是 GICv3 PPI27
`arch_timer`。只创建带 owner UUID 的私有 trace instance，保留原五个 hrtimer/sched 事件，
新增过滤为 IRQ10 的 entry/exit。实例中采用 mono 时钟；四 CPU 的 dropped、overrun、
commit-overrun 均为零，316477 个事件全部解析，62300 对 IRQ10 完整且无配对错误。
顶层 trace 设置前后完全相同，自有实例和容器均确认删除。

原生 relative 5350、absolute 8567 个完成样本全部关联到唯一 TID/deadline 的 timer generation、
同 CPU 的严格嵌套 IRQ10 parent 与 callback，不以最近 IRQ 代替。absolute 一条低于 5 ms
的样本因 switch/wakeup 次序不确定，三项 scheduler 分段保留 unavailable。
另一个独立分析器从原始 trace 与 native JSON 核对 111337 处引用、分段和 source hash，
未发现解析、配对、加总或分类错误。七项可失败的自检包含缺失 IRQ parent、跨 CPU、错误 pointer、
缺 exit、交叉上下文和不完整 coverage，不会把缺证据填成零。

窗口状态为 **confounded**，原因仍为 `matched_watcher_identity_or_visibility_changed`；
源码与二进制在采集前后相同，采集、关闭及清理错误均为空。该状态没有改判为通过。

### 迟发位置已经细分，原因仍有限定

relative 最大迟发 8.576714 ms，absolute 最大迟发 16.050122 ms。
13917 个样本中共 122 个达到 5 ms；该阈值仅用于诊断分类，未替换原 10 ms 资格门槛。
分类按某段下界严格大于其他段上界判定；五段加 soft→hard slack 能精确重建每条 native lateness，
没有把重叠的 handler/callback span 再相加。

| 最大耗时位置 | relative | absolute | 合计 |
| --- | ---: | ---: | ---: |
| hard deadline 到 IRQ action entry | 113 | 6 | 119 |
| IRQ action entry 到目标 timer callback | 1 | 1 | 2 |
| callback 到目标线程 wakeup | 1 | 0 | 1 |

absolute tick994 的 16.050122 ms 中，hard deadline→IRQ action entry 为 15.963970 ms，
IRQ entry→callback 仅 0.003 ms。absolute tick526 则在 IRQ entry→callback 段达到
11.787 ms，整个 IRQ handler span 为 11.834 ms；relative tick4523 同段为 4.192 ms。
relative tick334 的 callback 位于 CPU3，目标 wakeup 位于 CPU2，间隔 5.970 ms，
且 wakeup 在该 callback/IRQ 结束之后，不能将其全部计作 callback 执行。

这里的 IRQ entry 是 generic action handler 入口，不是 timer 物理触发、异常入口或之前的 GIC dispatch。
[Linux v6.8 GICv3 映射](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/tree/drivers/irqchip/irq-gic-v3.c?h=v6.8#n1538)、
[per-CPU IRQ action](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/tree/kernel/irq/chip.c?h=v6.8#n924)
和 [ARM timer handler](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/tree/drivers/clocksource/arm_arch_timer.c?h=v6.8#n665)
支持该入口边界；这不是对 Ubuntu 运行二进制逐位审计。当前没有 irq_disable/irq_enable tracepoint，
所以 119 条只能定位到 action entry 之前，仍无法区分宿主未调度、虚拟中断交付、guest IRQ masking
或更早 dispatch。handler 内的 wall span 也可能包含宿主暂停 vCPU，不能直接称为 guest 代码耗时。

### 宿主侧可见性与本轮时钟拒绝条件

宿主以 1 kHz 目标周期在预分配数组中记录四线程的逐次读取包络、累计 user/system、状态、句柄，
以及进程 aggregate runnable raw counter；每 100 ms 复核身份和句柄。热窗不写盘，收到停止请求后
才写 CSV。60 秒保存 59901 个采样批次，自身 CPU 为 1.161803 秒 / 60.005881375 秒，
约占单核 1.94%；批次 P99 45 µs、最大 3.765 ms，最大批次间隔 10.774 ms，所有空洞均保留。
该采样器有可测开销，不能作为无干扰的性能验收。

受控校准已经观察到，短区间累计 CPU 增量可以超过其读取时间包络，不能用 1 ms 内零增量证明 off-CPU，
也不能据此建立短窗口的严格 CPU 时间上下界。`TH_RUN` 包含 runnable，不等同于正在占用 CPU；
进程 aggregate runnable 更不能归给某一 vCPU 或当作纯 runqueue wait。运行 Darwin 内核精确公开 tag
未取得，Apple 公开 main 的 recount/rusage 实现只作为解释该限制的参考，不冒充运行内核证明。

本次 MONOTONIC 的 before offset 为 [-983204122843733, -983204122570733] ns，
after 为 [-983204123407319, -983204122853346] ns，交集为空，最小分离 9.613 µs。
因此 **MONO guest IRQ/deadline→host 对齐 unavailable**，即使聚合 bridge 的 `valid=true` 也不能越过
`per_clock_qualification.mono=indeterminate`。RAW 交集宽度为 272.709 µs，但不能拿 RAW offset
去映射 MONO IRQ 或构造 RAW deadline。未拟合、插值或放宽时钟门槛。
RAW 仅允许在固定 offset 假设下观察相邻真实 native RAW observation 的宿主上下文；该区间含计划 sleep，
不是纯迟发区间，端点一致也不能排除内部 drift。

### Errno 49：补齐真实失败后的目标范围现场

仅在原 control 请求真实失败后，后台快照补充 requested-peer IPv4 地址/端口的 TCP 状态计数
（含 TIME_WAIT）、可观测 source 的同目标端口计数及 source/wildcard 本地占用，
以及该目标的 route、相关接口 IPv4/up 状态、Darwin allocator sysctl。
记录采样起止和距异常捕获记录点的时间；不声称测得内核失败瞬间。
TCP/route 读取失败保持 unavailable/error，不填零。
仍保留原异常身份、errno、socket 初始未绑定状态和关闭前地址，不增加 retry、等待或连接参数修改。
这些是失败之后的可见性，不是失败瞬间 allocator 余量，也不保存无关连接明细。

固定 16 轮 fresh fixture 生命周期，每轮使用不同 PID/监听端口，收到真实 readiness 后只发一次
`/control/start`，全部成功、stderr 为空，未补轮，因此本次仍为 **0 次 Errno 49 复现**。
另一次 owned closed-listener 真实负例原 errno61 保留，快照从异常捕获记录点后 0.237375 ms 开始，
18.442167 ms 结束；目标 tuple 为零条、lo0 up 且有 127.0.0.1。它只验证失败留证链，不能解释历史 49。

Apple 官方运行 tag `xnu-12377.161.14` 查询为 404；固定的
[公开 main in_pcbbind](https://github.com/apple-oss-distributions/xnu/blob/f6217f891ac0bb64f3d375211650a4c1ff8ca1ea/bsd/netinet/in_pcb.c#L846)
可见空 IPv4 地址表、显式非本地地址和自动端口扫描用尽等 EADDRNOTAVAIL 分支，
其候选限制不只取决于全局 TCP 端口计数。
[tcp_connect](https://github.com/apple-oss-distributions/xnu/blob/f6217f891ac0bb64f3d375211650a4c1ff8ca1ea/bsd/netinet/tcp_usrreq.c#L1493)
的分支模型也不能替代运行内核失败现场。没有把未复现写成已修复，历史失败记录保留。

本次原始 trace、CSV、native JSON、脚本、冻结指纹、独立审查和失败现场均保存在被 Git 忽略的
`benchmarks/reports/trace-vcpu-irq-20261016/`，没有覆盖前轮数据。

本次失败留证代码执行 `uv run pytest -q -rN`：**1880 passed、47 skipped、无 warning**，
492.83 秒；`uv lock --check`、三个修改 Python 文件 Ruff 与差异检查通过。
核心代码 10390 行、相对 HEAD 增量零。没有修改生产 Executor、Scheduler、计时、retry/timeout、
验收门槛或真实 E2E 的启用条件。

### 独立 RAW 实际事件协议：进一步支持宿主 vCPU 执行机会不足

为解决上述 MONO 对齐失败，随后采用新的、独立冻结的采集协议：仅将自有 trace instance 的
clock 改为 `mono_raw`，保留原 native 二进制、镜像、负载与宿主采样器。旧 MONO 失败窗口原样保留，
没有替换为新结果。Linux v6.8 的
[trace clock 实现](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/tree/kernel/trace/trace.c?h=v6.8)
将 `mono_raw` 接到 `ktime_get_raw_fast_ns`；实际 setup/finish 两次 readback 均确认选中它。
这只允许对齐已发生的 IRQ、callback、wakeup、switch 事件；soft/hard deadline 保持 MONO 身份字段，
不与 RAW 事件相减，RAW deadline 与 RAW pre-IRQ lateness 始终 unavailable。

2 秒自检完整关联 465 个样本；随后只执行一次新协议的 60 秒窗口，状态为 **collected**，
confounds、采集及清理错误均为空，源码在前后相同，顶层 tracing 未改且私有实例已删除。
341444 个事件完整解析、无已报告丢失，relative 5573 与 absolute 8548 条链全部完整，missing=0。
RAW 校准重新从 40 个原始区间求交，宽度 232.042 µs；仍只是端点固定 offset 一致性，
不声称给内部 drift 或 fast-clock 误差建立了绝对上界。红能自检拒绝实际 clock 错误、
RAW 无交集、缺失/丢失 trace 和 MONO/RAW 混域运算，并保留原七项结构检查。

新窗口 native MONO 最大迟发为 relative tick921 的 **110.749913 ms** 和
absolute tick1414 的 **113.090109 ms**；全部保留，没有据此重试。
二者目标 IRQ entry→callback 都只有 4 µs。整个窗口中目标链的实际 RAW IRQ→callback 最大 81 µs，
callback→wakeup 最大 6.086 ms，wakeup→switch 最大 1.363 ms；这些段有重叠，不能相加重建 MONO lateness。
该结果不能作为新旧协议的性能优劣比较，更不能改判此前生产路径预检通过。

从每 CPU 原始 IRQ10 序列独立核对，巨大迟发附近四 CPU 均出现相邻 action-entry 长间隙：

| guest CPU | 前后 trace line | 相邻 IRQ10 entry 间隙 / ms |
| --- | --- | ---: |
| 0 | 58904 → 58934 | 124.712 |
| 1 | 58920 → 58937 | 117.490 |
| 2 | 58912 → 58944 | 120.723 |
| 3 | 58908 → 58928 | 123.582 |

四组无新 entry 间隙的名义共同交集为 116.989 ms；计入每端 ±1 µs 量化后，保守共同交集为
116.987 ms。CPU0/3 的长间隙在目标 native observation 前约 98/501 µs 已结束；
只取 observation 最近前后 IRQ 会误选其正常后继间隙。因此固定原始 line 身份核对，
旧 bracket 产物保留，新窄输入单独发布，未覆盖证据。这是 generic IRQ10 action-entry 空窗，
本身不证明 IRQ disabled 或 VM 被暂停。
这四组前一 IRQ10 的完整 handler 仅持续 11/16/11/9 µs，exit→后继 entry 间隙分别为
124.701/117.474/120.712/123.573 ms，排除了“前一个 IRQ10 handler 自身延续百毫秒”这一解释。

将共同 RAW entry 空窗按合格 offset 区间条件性映射到宿主，包络为 117.223042 ms；同时检查原窗口、
前后各扩展 20 ms、最近左右 WAITING 快照端点，得到：

| 对应宿主线程 | 共同空窗端点 CPU 增量 | 前后各扩 20 ms 后增量 | 原窗 state1 / state3 快照 |
| --- | ---: | ---: | ---: |
| cpu-0 | user 426 + system 58 = 484 µs | 762 µs | 85 / 4 |
| cpu-1 | user 363 + system 80 = 443 µs | 1120 µs | 85 / 4 |
| cpu-2 | user 122 + system 25 = 147 µs | 818 µs | 82 / 7 |
| cpu-3 | user 551 + system 77 = 628 µs | 1866 µs | 88 / 1 |

四线程最近左右 WAITING 端点的 CPU 增量与原窗完全相同，距离起点约
0.389/1.829/0.387/0.386 ms、距终点约 0.934/0.938/0.939/0.939 ms；
没有观察到在窗口后补记约 100 ms 的 CPU 时间。宿主采样器本轮最大批次间隔
仅 6.806958 ms，共同上下文内最大读取间隔约 6.313 ms，单次线程读取最大仅 10.750 µs，
故不能将百毫秒级 guest 空窗解释成同长的宿主采样空洞或一次 proc 调用卡住。
自采样 CPU 为 1.237445 秒 / 60.007290 秒，约占单核 2.06%，开销仍不计作无干扰。
最终窄输入与宿主关联为 `raw-event-intervals-v3.json` / `host-raw-events-v3.json`，
旧版本保留，结论只使用这组修正后的实际 event line 身份。

这些观测更支持“宿主 vCPU 处于可运行状态却很少获得执行机会”的假说。
四轮受控忙循环已证明本机该计数能反映持续 guest 执行；若将整段解释为 guest 持续执行并屏蔽中断，
还需解释窗口及扩展区间中未出现相应 CPU 累计增量。该判断仍不是严格驻留时间或唯一根因证明：
state1 包含 running/runnable，累计计数可滞后，WAITING 与计数读取未证明原子，且跨系统对齐有固定 offset 假设。
本机 SDK 中 state2 才是 STOPPED，state4 是 UNINTERRUPTIBLE；这两个巨大样本上下文两者均为零，
没有将编号 4 错当暂停。当前仍缺宿主逐 vCPU 的真实 context-switch/runqueue 轨迹、运行内核精确实现证据，
以及 guest IRQ-mask 时间线，不能进一步唯一定位 macOS 调度、虚拟化调度或中断交付的具体责任点。

RAW 独立审查从 341444 条原始事件核对 14121 个完成样本、84726 个事件引用与 12 个冻结依赖，
未发现解析、嵌套、hash 或区间计算错误；24 项 switch/native-observation 量化或 bracket 重叠仍未标为
proven。将单个 soft identity 在内存中偏移 1 ns 的负例会触发 missing-chain 拒绝，封存文件未改。

本协议和前一协议的全部样本均不构成 Trace 正式验收。原 10 ms 最大调度迟发门槛、完整事实与
生产 Scheduler 路径要求保持原样；没有修改生产行为，也没有声称性能问题已修复。
