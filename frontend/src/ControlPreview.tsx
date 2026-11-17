import { cacheWarmupSourceLabel } from "./labels";

const LABELS: Record<string, string> = {
  model: "模型",
  protocol: "请求协议",
  dataset: "数据集",
  split: "数据分区",
  normalization: "数据整理方式",
  scheduler: "负载模型",
  max_concurrency: "请求并发上限",
  max_active_sessions: "会话并发上限",
  request_rate: "目标请求速率（req/s）",
  session_rate: "目标会话速率（sessions/s）",
  session_count: "会话数量",
  duration_s: "持续时间（秒）",
  ramp_up_s: "爬坡时间（秒）",
  hold_s: "保持时间（秒）",
  sweep_axis: "比较的负载项",
  sweep_values: "负载比较点",
  cache_warmup_source: "缓存预热来源",
  cache_warmup_sessions: "预热会话数",
  cache_warmup_max_tokens: "预热输出 token 上限",
  cache_warmup_tokens: "预热前缀 token 数",
  cache_warmup_max_requests: "不同前缀请求上限",
  cache_warmup_repeats: "每输入重复次数",
  cache_warmup_concurrency: "预热并发上限",
  cache_warmup_request_limit: "预热总请求上限",
  cache_warmup_destinations: "推理目的地数量",
  cache_warmup_routing_mode: "预热路由",
};
export interface ConfigSummary {
  config: string;
  items: { field: string; value: string | number | null }[];
}
export default function ControlPreview({
  summary,
}: {
  summary: ConfigSummary;
}) {
  return (
    <section className="control-preview" aria-label="配置摘要">
      <header>
        <h3>配置摘要</h3>
        <span className="identity">来源：{summary.config}</span>
      </header>
      <p className="muted">
        所选 YAML 中的显式设置。测试的实际状态与正式结果请在结果页查看。
      </p>
      <dl>
        {summary.items.map(({ field, value }) => (
          <div key={field}>
            <dt>{LABELS[field]}</dt>
            <dd>
              {value === null
                ? "未指定或不可展示"
                : field === "cache_warmup_source"
                  ? cacheWarmupSourceLabel(value)
                  : field === "cache_warmup_routing_mode"
                    ? value === "explicit_destinations"
                      ? "指定推理目的地"
                      : "共享推理入口"
                    : value}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
