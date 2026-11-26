import { numeric, text, type Row } from "./api";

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

const metrics: Record<string, string> = {
  ttft: "首个输出耗时（TTFT）",
  tpot: "每 token 输出耗时（TPOT）",
  itl: "输出间隔（ITL）",
  e2e: "请求总耗时（E2E）",
  input_tokens: "输入 token 数",
  output_tokens: "输出 token 数",
  offered_rps: "请求 offer 速率",
  admitted_rps: "请求准入速率",
  completed_rps: "已观测响应完成速率",
  pre_output_concurrency: "首输出前在途",
  output_concurrency: "首输出后在途",
  prefill_throughput: "输入阶段吞吐",
  decode_throughput: "输出阶段吞吐",
  workload_prompt: "整体输入吞吐",
  workload_completion: "整体输出吞吐",
  workload_total: "整体 token 吞吐",
  workload_rps: "请求处理速率",
  actual_in_flight_concurrency: "同时执行的请求数",
  actual_active_sessions: "同时进行的会话数",
  target_concurrency: "目标并发请求数",
  successful_concurrency: "成功请求的平均并发数",
  reserved_sessions: "已预留的会话数",
  sessions_started: "已启动的会话数",
  offered: "调度请求数",
  admitted: "已进入执行的请求数",
  succeeded: "成功请求数",
  failed: "失败请求数",
  cancelled: "取消请求数",
  success_rate: "请求成功率",
  cancellation_rate: "请求取消率",
  policy_cancelled: "策略取消的请求数",
  policy_cancellation_rate: "策略取消率",
  attempts: "执行次数（含重试）",
  retries: "重试次数",
  failed_attempts: "失败的执行次数",
  cancelled_attempts: "取消的执行次数",
  output_tokens_per_event_estimate: "每次输出的 token 数（估算）",
  speculative_acceptance_proxy: "推测解码接受率（代理估算）",
  actual_request_rate: "实际请求到达速率",
  actual_session_rate: "实际会话到达速率",
  target_request_rate: "目标请求到达速率",
  target_session_rate: "目标会话到达速率",
  target_active_sessions: "目标并发会话数",
  demand_limited: "负载受需求量限制",
  drain_duration: "测试收尾等待时间",
  response_drain: "响应收尾耗时",
  time_to_last_output: "收到末个输出的耗时",
  turn_total_duration: "请求全流程耗时",
  window_duration: "统计时段长度",
  mean_input_tokens: "平均输入 token 数",
  mean_output_tokens: "平均输出 token 数",
  request_pending_depth: "等待执行的请求数",
  request_queue_delay: "请求排队时间",
  session_pending_depth: "等待执行的会话数",
  session_queue_delay: "会话排队时间",
  scheduler_lag: "调度延迟",
  scheduler_lag_max: "最大调度延迟",
  goodput_rate: "符合性能要求的请求速率",
  goodput_percentage: "符合性能要求的请求比例",
  goodput_qualified: "有效吞吐校验状态",
  request_goodput: "达标请求速率",
  output_token_goodput: "达标输出 token 速率",
  slo_attainment: "全部 SLO 达标比例",
  slo_conforming: "全部 SLO 达标请求数",
  slo_determined: "全部 SLO 可判定请求数",
  slo_attainment_ttft: "TTFT SLO 达标比例",
  slo_conforming_ttft: "TTFT SLO 达标请求数",
  slo_determined_ttft: "TTFT SLO 可判定请求数",
  slo_attainment_tpot: "TPOT SLO 达标比例",
  slo_conforming_tpot: "TPOT SLO 达标请求数",
  slo_determined_tpot: "TPOT SLO 可判定请求数",
  slo_attainment_e2el: "E2EL SLO 达标比例",
  slo_conforming_e2el: "E2EL SLO 达标请求数",
  slo_determined_e2el: "E2EL SLO 可判定请求数",
  goodput_slo_ttft_ms: "TTFT SLO 上限",
  goodput_slo_tpot_ms: "TPOT SLO 上限",
  goodput_slo_e2el_ms: "E2EL SLO 上限",
  sessions_completed: "已完成的会话数",
  sessions_failed: "失败的会话数",
  session_turns: "每个会话的请求数",
  session_duration: "会话总耗时",
  session_first_turn_ttft: "会话首轮请求的首个输出耗时",
  session_subsequent_turn_ttft: "会话后续请求的首个输出耗时",
  session_success_rate: "会话成功率",
  session_expected_turns_total: "会话预期请求总数",
  session_completed_turns_total: "会话已完成请求总数",
  session_incomplete_count: "未完成的会话数",
  total_prompt_tokens: "输入 token 总数",
  total_completion_tokens: "输出 token 总数",
  total_cached_tokens: "缓存命中的 token 总数",
  total_new_prompt_tokens: "未命中缓存的输入 token 总数",
  workload_cached_prompt: "缓存输入 token 吞吐",
  workload_new_prompt: "非缓存输入 token 吞吐",
  token_cache_hit_requests: "命中 token 缓存的请求数",
  token_cache_observable_requests: "可判断 token 缓存的请求数",
  token_cache_observation_rate: "token 缓存可观测比例",
  token_cache_request_hit_rate: "请求的 token 缓存命中率",
  token_cache_token_hit_rate: "输入 token 缓存命中率",
  prefix_cache_query_tokens: "vLLM 前缀缓存查询 token 数",
  prefix_cache_hit_tokens: "vLLM 前缀缓存命中 token 数",
  prefix_cache_hit_rate: "vLLM 前缀缓存命中率",
};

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

const statistics: Record<string, string> = {
  value: "数值",
  mean: "平均值",
  am: "算术平均值",
  hm: "调和平均值（HM）",
  tm: "截尾平均值",
  twm: "时间加权平均值",
  min: "最小值",
  max: "最大值",
  std: "标准差",
  n: "样本数",
  eligible_n: "符合统计条件的样本数",
  p1: "P1 分位值",
  p5: "P5 分位值",
  p10: "P10 分位值",
  p50: "P50（中位数）",
  p90: "P90 分位值",
  p95: "P95 分位值",
  p99: "P99 分位值",
};

const windows: Record<string, string> = {
  overall: "整个测试时段",
  hold: "目标负载保持时段",
  last30s: "最后 30 秒",
  drop_first_20pct: "去除开始 20% 时长",
  steady_occupancy: "并发稳定时段",
  steady_strip_10pct: "稳定时段（去除首尾各 10%）",
};

const states: Record<string, string> = {
  created: "未开始",
  not_started: "未开始",
  pending: "等待执行",
  preparing: "准备中",
  starting: "启动中",
  started: "运行中",
  running: "运行中",
  succeeded: "已完成",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
  exited: "已停止",
  final: "完整结果",
  in_progress: "未最终确定",
  partial: "部分结果",
  available: "可用",
  unavailable: "不可用",
  unknown: "未取得信息",
  difference_only: "仅展示差异（未设阈值）",
  indeterminate: "证据不足，无法判定",
  within_threshold: "退化未超过上限",
  regression: "退化超过阈值",
  metric_unavailable: "缺少可比较的指标",
  not_applicable: "不适用",
  clock_not_observed: "未采集到时间信息",
  "首个 Attempt": "首次执行，无重试等待",
  "前一 Attempt 不在本页": "上一条执行记录在其他页",
  时间事实不足: "缺少时间记录，无法计算",
  "仍有 Attempt 未加载": "其他页还有执行记录",
  "本 Turn 已提交 Attempt 均已加载": "此请求的执行记录已全部加载",
};

const reasons: Record<string, string> = {
  load_duration_elapsed: "爬坡与保持计划完成",
  load_not_configured: "本轮未配置爬坡与保持负载",
  hold_not_started: "尚未进入保持阶段",
  hold_incomplete: "保持阶段未完整覆盖",
  partial_phase_timing: "部分请求缺少有效阶段计时",
  insufficient_arrivals: "到达样本不足",
  non_streaming_response: "非流式响应，无法计算逐输出指标",
  non_text_output: "响应不是文本，此指标不适用",
  usage_not_reported: "服务未返回 token 用量",
  non_positive_duration: "测量窗口时长不是正数",
  no_determined_requests: "没有可判定的请求",
  metric_unavailable: "所选范围没有此指标",
  detail_expired: "请求明细已超过七天保留期",
  validity_not_requested: "未启用负载有效性校验",
  insufficient_output_tokens: "输出 token 不足，无法计算",
  insufficient_output_events: "输出事件不足，无法计算",
  no_output_events: "未收到有效输出，无法计算",
  unbounded_by_scheduler: "本轮未设置并发上限，无法划定稳定并发时段",
  unknown: "未取得相关信息",
  measurement_window_unavailable: "没有可用的测量窗口",
  prefix_cache_not_configured: "未配置 vLLM prefix cache 观测",
  prefix_cache_endpoint_missing: "服务未提供 /metrics",
  prefix_cache_metrics_http_failed: "抓取 /metrics 失败",
  prefix_cache_parse_failed: "无法解析 /metrics 中的 prefix cache 计数",
  prefix_cache_baseline_missing: "测量窗口开始前没有 /metrics 采样",
  prefix_cache_window_sample_missing: "测量窗口内没有 /metrics 采样",
  prefix_cache_legacy_block_counters:
    "旧版 GPU prefix cache 计数单位是 block，不能当作 token",
  prefix_cache_series_mismatch: "两次 /metrics 的 prefix cache 序列不一致",
  prefix_cache_counter_reset: "prefix cache 计数器回退",
  prefix_cache_hits_without_queries: "命中增加但查询没有增加",
  prefix_cache_counters_missing: "/metrics 中没有 vLLM prefix cache token 计数",
  prefix_cache_partial_target_coverage: "部分采集目标缺少可用的前缀缓存计数",
  prefix_cache_observation_failed: "prefix cache 观测失败",
  prefix_cache_zero_queries: "查询 token 增量为 0，命中率无定义",
  prefix_cache_overall_window_only: "该指标只统计整个正式测量窗口",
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
