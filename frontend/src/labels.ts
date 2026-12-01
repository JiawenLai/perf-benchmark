import { numeric, text, type Row } from "./api";
import resultLabels from "../../perf_benchmark/app/result_labels.json";

const {
  metrics,
  statistics,
  windows,
  states,
  reasons,
}: Record<string, Record<string, string>> = resultLabels;

export function timeBound(value: string | number | undefined, empty = "—") {
  if (value === undefined || value === "") return empty;
  if (value === "now") return "当前时间";
  const date = new Date(Number(value));
  return Number.isFinite(date.getTime())
    ? date.toISOString().replace("T", " ").replace(".000Z", "").replace("Z", "")
    : String(value);
}

export function trialLabel(row: Row): string {
  const ordinal = numeric(row.ordinal);
  const number = ordinal === null ? "" : `轮次 ${ordinal + 1}`;
  const name = String(row.name ?? "").trim();
  return (
    [number, name !== number ? name : ""].filter(Boolean).join(" · ") ||
    text(row.trial_id)
  );
}

const help: Record<string, string> = {
  ttft: "请求开始到收到首个有效输出的客户端耗时；非流式响应不提供此指标。",
  tpot: "首个输出后，每个输出 token 的平均耗时；需要服务返回 token 用量。",
  itl: "相邻输出事件的接收间隔。一个输出事件可能包含多个 token。",
  e2e: "请求开始到响应接收完成的客户端耗时。",
  input_tokens:
    "成功请求的服务端 usage 输入 token 数。曲线统计已记录的每请求用量；缺失 usage 不按零计，也不以估算长度替代。",
  output_tokens:
    "成功请求的服务端 usage 输出 token 数。曲线统计已记录的每请求用量，不是每秒输出速率；缺失 usage 不按零计。",
  prefill_throughput:
    "按输入 token 和首个输出耗时计算，包含客户端与网络影响，不代表 GPU 内部处理速率。",
  decode_throughput:
    "按输出 token 和输出接收时间段计算，不代表 GPU 内部解码速率。",
  workload_prompt: "统计时段内每秒处理的输入 token 数。",
  workload_completion: "统计时段内每秒处理的输出 token 数。",
  workload_total: "统计时段内每秒处理的输入与输出 token 总数。",
  workload_rps: "统计时段内每秒处理的请求数。",
  actual_in_flight_concurrency: "同一时间正在执行的请求数量。",
  output_tokens_per_event_estimate:
    "根据服务用量与接收事件数估算，不能还原单个事件的真实 token 数。",
  speculative_acceptance_proxy:
    "客户端代理估算；没有服务端逐 token 证据时不能当作真实接受率。",
  prefix_cache_query_tokens:
    "正式测量窗口内 vLLM Prometheus prefix_cache_queries 的增量，不含 warmup。来源 vllm_prometheus，不是 usage 的 token_cache，也不是 manifest 的 theoretical_prefix_hit_rate。",
  prefix_cache_hit_tokens:
    "正式测量窗口内 vLLM Prometheus prefix_cache_hits 的增量，不含 warmup。来源 vllm_prometheus，不是 usage 的 cached token。",
  prefix_cache_hit_rate:
    "测量窗口内命中 token / 查询 token。查询增量为 0 时不可用，不记成 0。与 token_cache_token_hit_rate 和 theoretical_prefix_hit_rate 不是同一个数。",
  request_goodput:
    "同时满足全部已配置 SLO 的请求数除以测量窗口时长。失败计入未达标，取消和不完整不进入分母。没有可判定请求或窗口时长不是正数时不可用，不记成 0。",
  output_token_goodput:
    "同时满足全部已配置 SLO 的成功请求的服务端 completion token 之和，除以与达标请求速率相同的窗口时长。可判定人口的达标 token 为 0 时记 0。没有可判定请求、窗口时长不是正数，或任一达标成功请求缺少 usage 时不可用，不用输出事件数或分词器计数代替。",
  slo_attainment:
    "全部已配置 SLO 的达标比例：达标请求数 / 可判定请求数。失败计入未达标。取消，以及成功但缺少任一已配置测量的请求，不进入分母。",
  slo_attainment_ttft:
    "TTFT 单独的达标比例。分母是失败请求加上有 TTFT 测量的成功请求。取消和缺少 TTFT 的成功请求不进入这个分母，但仍可进入其他目标的分母。",
  slo_attainment_tpot:
    "TPOT 单独的达标比例。这条检查在输出 token 不超过 1 时把 TPOT 当作 0；已发布的 TPOT 指标仍为不可用。",
  slo_attainment_e2el:
    "E2EL 单独的达标比例。缺少 TTFT 的成功请求只要有 E2E 测量，仍进入这个分母。",
};

const fields: Record<string, string> = {
  name: "名称",
  metric: "指标",
  statistic: "统计值",
  value: "数值",
  value_text: "精确数值",
  unit: "单位",
  availability: "数据状态",
  reason: "原因",
  unavailable_reason: "不可用原因",
  source: "数据来源",
  formula_version: "公式版本",
  window: "统计时段",
  status: "状态",
  state: "结果状态",
  request: "请求位置",
  source_record: "来源记录序号",
  input_tokens: "输入 token",
  output_tokens: "输出 token",
  ttft: "首个输出耗时",
  tpot: "每 token 输出耗时",
  e2e: "请求总耗时",
  ttft_unit: "首个输出耗时单位",
  e2e_unit: "总耗时单位",
  attempt: "执行序号",
  retry_wait_ms: "重试等待（ms）",
  retry_wait_state: "重试等待状态",
  context_page_state: "上下文记录状态",
  id: "记录 ID",
  run_id: "测试任务 ID",
  turn_id: "请求 ID",
  scope_id: "比较范围",
  trial_name: "测试轮次",
  session_id: "会话 ID",
  condition: "测试条件",
  baseline: "基准结果",
  candidate: "待比较结果",
  changed: "是否变化",
  allowed_change: "是否允许变化",
  verified: "是否核对",
  delta: "数值差异",
  relative_delta: "相对变化",
  decision: "判定",
  max_regression_ratio: "允许的退化比例",
  config: "测试配置",
  process_state: "运行状态",
  exit_code: "退出码",
  stage: "执行阶段",
  plugin: "处理方式",
  start_ns: "开始时间（ns）",
  end_ns: "结束时间（ns）",
  duration_s: "持续时间（秒）",
  series: "曲线",
  basis: "统计依据",
  valid_sample_count: "有效样本数",
  expected_sample_count: "应有样本数",
};

const conditions: Record<string, string> = {
  cache: "缓存设置",
  deployment: "服务部署",
  model: "模型",
  protocol: "请求协议",
  quantization: "模型量化",
  seed: "随机种子",
  stream: "流式响应",
  template: "提示模板",
  tokenizer_fingerprint: "分词器",
  source_identity: "数据来源",
  generation: "生成参数",
  effective_generation: "实际使用的生成参数",
  load: "负载设置",
  effective_load: "实际使用的负载设置",
  cache_isolation: "客户端缓存隔离",
  cache_warmup_policy: "缓存预热策略",
  backend_cache_isolation: "服务端缓存隔离证据",
  run_conditions: "测试条件记录",
  server_version: "服务版本",
  launch_args: "服务启动参数",
  gpu_count: "GPU 数量",
  tokenizer_version: "分词器版本",
  tool_git_sha: "工具版本",
  hostname: "压测机器",
  tool_content: "工具定义发送方式",
  sweep: "负载比较范围",
  "loader.plugin": "数据加载方式",
  "loader.settings": "数据加载设置",
  "loader.unverified_fields": "未核实的数据加载设置",
  "normalization.plugin": "数据整理方式",
  "normalization.settings": "数据整理设置",
  "normalization.unverified_fields": "未核实的数据整理设置",
  "selector.plugin": "请求筛选方式",
  "selector.settings": "请求筛选设置",
  "selector.unverified_fields": "未核实的请求筛选设置",
  "scheduler.plugin": "负载调度方式",
  "scheduler.unverified_fields": "未核实的调度设置",
};

// 已移除 rejected、expired、partial_sessions，不再作为可展示正式指标。
const removedMetrics = new Set(["rejected", "expired", "partial_sessions"]);
export const isRemovedMetric = (value: string) => removedMetrics.has(value);
export const metricLabel = (value: string) => metrics[value] ?? value;
export const metricHelp = (value: string) => help[value];
export const statisticLabel = (value: string) => statistics[value] ?? value;
export const windowLabel = (value: string) => windows[value] ?? value;
export const stateLabel = (value: unknown) =>
  states[text(value)] ?? text(value);
export const reasonLabel = (value: unknown) =>
  reasons[text(value)] ?? text(value);
export const fieldLabel = (value: string) => fields[value] ?? value;
export const conditionLabel = (value: string) => conditions[value] ?? value;
export const cacheWarmupSourceLabel = (source: unknown) =>
  source === "first_turns"
    ? "会话首轮"
    : source === "token_prefix"
      ? "精确 token 前缀"
      : source === "dataset"
        ? "独立预热数据集"
        : "未知";

export function taskLabel(value: unknown) {
  if (value === "cancelled") return "已停止";
  if (value === "stopping") return "正在停止";
  return stateLabel(value);
}
