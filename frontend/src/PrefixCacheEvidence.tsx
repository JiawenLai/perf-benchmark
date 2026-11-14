import { Fragment } from "react";
import type { Row } from "./api";
import { cacheWarmupSourceLabel, reasonLabel, stateLabel } from "./labels";

interface CacheSeries {
  model_name: string | null;
  engine: string | null;
  query_tokens: number;
  hit_tokens: number;
  hit_rate: number | null;
}

interface CacheFamily {
  reason: string | null;
  series: CacheSeries[];
}

interface PrefixCacheObservation {
  source: "vllm_prometheus";
  targets: ({ name: string } & Record<"local" | "external", CacheFamily>)[];
  coverage: Record<
    "local" | "external",
    { observed: number; expected: number }
  >;
}

const families = [
  ["local", "本地"],
  ["external", "KV Connector"],
] as const;

interface CacheWarmup {
  source: "first_turns" | "token_prefix";
  status: "not_started" | "completed" | "failed" | "cancelled";
  target_scope: "initial_cycle_0";
  selected_sessions: number | null;
  planned_requests: number | null;
  attempted_requests: number;
  succeeded_requests: number;
  prefix_tokens: number | null;
  input_count: number | null;
  output_policy: "preserve" | "one_token";
  routing_mode: "shared_endpoint" | "explicit_destinations";
  repeats: number;
  concurrency: number;
  request_limit: number;
  duration_ms: number | null;
  formal_start_delay_ms: number | null;
  usage: PreparationUsage;
  destinations: {
    name: string;
    replica: string | null;
    planned_requests: number;
    attempted_requests: number;
    succeeded_requests: number;
    covered_inputs: number;
  }[];
}

interface PreparationUsage {
  input_tokens: number | null;
  output_tokens: number | null;
  input_observed_requests: number;
  output_observed_requests: number;
}

interface Preparation {
  cache_warmup?: CacheWarmup | null;
  duration_ms: number | null;
  planning_duration_ms: number | null;
  service_duration_ms: number | null;
  cleanup_duration_ms: number | null;
  attempted_requests: number;
  service_usage: PreparationUsage;
}

const duration = (value: number | null | undefined) =>
  typeof value === "number" && Number.isFinite(value) && value >= 0
    ? `${value.toFixed(3)} ms`
    : "未知";

function usageSummary(
  usage: PreparationUsage | undefined,
  requests: number,
  kind: "input" | "output",
) {
  const observed = usage?.[`${kind}_observed_requests`];
  const tokens = usage?.[`${kind}_tokens`];
  const coverage = `${observed ?? "未知"}/${requests ?? "未知"} 请求`;
  return observed != null && observed > 0 && tokens != null
    ? `${tokens.toLocaleString()} token（${observed === requests ? "完整" : "部分"}，${coverage}）`
    : `未知（${coverage}）`;
}

interface EvidenceProps {
  trials?: Row[];
  selectedTrial?: string;
  scopeLabels: Record<string, string>;
}

export function CacheWarmupEvidence({
  trials = [],
  selectedTrial,
  scopeLabels,
}: EvidenceProps) {
  const warmups = trials.flatMap((trial) => {
    const id = trial.trial_id;
    const preparation = trial.preparation as Preparation | undefined;
    const warmup = preparation?.cache_warmup;
    return typeof id === "string" &&
      (!selectedTrial || id === selectedTrial) &&
      warmup
      ? [{ id, warmup, preparation }]
      : [];
  });
  if (!warmups.length) return null;

  return (
    <section aria-label="缓存预热">
      <h3>缓存预热</h3>
      <p className="muted">后端未验证。启用预热时，冷启动理论命中率不适用。</p>
      {warmups.map(({ id, warmup, preparation }) => (
        <div key={id}>
          <h4>{scopeLabels[id] ?? id}</h4>
          <p>
            {cacheWarmupSourceLabel(warmup.source)} ·{" "}
            {stateLabel(warmup.status)} ·{" "}
            {warmup.target_scope === "initial_cycle_0"
              ? "初始轮次（cycle 0）"
              : "范围未知"}
          </p>
          <p>
            选定会话 {warmup.selected_sessions ?? "未知"}
            {warmup.prefix_tokens != null &&
              ` · 前缀 ${warmup.prefix_tokens} token`}
            {" · "}成功 {warmup.succeeded_requests} / 尝试{" "}
            {warmup.attempted_requests} / 计划{" "}
            {warmup.planned_requests ?? "未知"}
          </p>
          <p>
            {warmup.routing_mode === "explicit_destinations"
              ? "指定推理目的地"
              : warmup.routing_mode === "shared_endpoint"
                ? "共享推理入口"
                : "路由未知"}
            {" · "}重复 {warmup.repeats ?? "未知"} · 并发{" "}
            {warmup.concurrency ?? "未知"}
            {" · "}总请求上限 {warmup.request_limit ?? "未知"}
            {" · "}
            {warmup.output_policy === "preserve"
              ? "保留原输出预算"
              : warmup.output_policy === "one_token"
                ? "输出预算 1 token"
                : "输出策略未知"}
          </p>
          <p>
            准备总耗时 {duration(preparation?.duration_ms)} · 规划{" "}
            {duration(preparation?.planning_duration_ms)}
            {" · "}服务预热 {duration(preparation?.service_duration_ms)} ·
            缓存预热 {duration(warmup.duration_ms)}
            {" · "}清理 {duration(preparation?.cleanup_duration_ms)}
            {" · "}到正式启动间隔 {duration(warmup.formal_start_delay_ms)}
          </p>
          <p>
            服务预热输入{" "}
            {usageSummary(
              preparation?.service_usage,
              preparation?.attempted_requests ?? 0,
              "input",
            )}
            {" · "}服务预热输出{" "}
            {usageSummary(
              preparation?.service_usage,
              preparation?.attempted_requests ?? 0,
              "output",
            )}
            <br />
            缓存预热输入{" "}
            {usageSummary(warmup.usage, warmup.attempted_requests, "input")}
            {" · "}缓存预热输出{" "}
            {usageSummary(warmup.usage, warmup.attempted_requests, "output")}
          </p>
          <p className="muted">
            用量仅汇总服务回报的已知部分，不计入正式 token
            指标。目的地发送覆盖只说明每份输入曾请求成功，实际副本和缓存驻留仍未验证。
          </p>
          {!!warmup.destinations?.length && (
            <div className="table-scroll">
              <table aria-label={`轮次 ${id} 预热目的地发送覆盖`}>
                <thead>
                  <tr>
                    <th scope="col">推理目的地</th>
                    <th scope="col">声明副本</th>
                    <th scope="col">输入送达</th>
                    <th scope="col">成功 / 尝试 / 计划请求</th>
                  </tr>
                </thead>
                <tbody>
                  {warmup.destinations.map((destination) => (
                    <tr key={destination.name}>
                      <td>{destination.name}</td>
                      <td>{destination.replica ?? "未知"}</td>
                      <td>
                        {destination.covered_inputs}/
                        {warmup.input_count ?? "未知"}
                      </td>
                      <td>
                        {destination.succeeded_requests} /{" "}
                        {destination.attempted_requests} /{" "}
                        {destination.planned_requests}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      ))}
    </section>
  );
}

export default function PrefixCacheEvidence({
  trials = [],
  selectedTrial,
  scopeLabels,
}: EvidenceProps) {
  const observations = trials.flatMap((trial) => {
    const id = trial.trial_id;
    const cache = trial.prefix_cache as PrefixCacheObservation | undefined;
    return typeof id === "string" &&
      (!selectedTrial || id === selectedTrial) &&
      cache?.source === "vllm_prometheus"
      ? [{ id, cache }]
      : [];
  });
  if (!observations.length) return null;

  return (
    <section aria-label="vLLM 前缀缓存观测">
      <h3>vLLM 前缀缓存观测</h3>
      <p className="muted">
        vLLM Prometheus 正式流量前后抓取差分。共享服务的其他请求也可能计入。
      </p>
      {observations.map(({ id, cache }) => (
        <div key={id}>
          <h4>
            {scopeLabels[id] &&
              scopeLabels[id] !== id &&
              `${scopeLabels[id]} · `}
            <code>{id}</code>
          </h4>
          <p className="muted">
            观测目标覆盖{" "}
            {families
              .map(([key, label]) => {
                const { observed, expected } = cache.coverage[key];
                return `${label} ${observed}/${expected}`;
              })
              .join(" · ")}
          </p>
          <div className="table-scroll">
            <table aria-label={`轮次 ${id} 前缀缓存观测`}>
              <thead>
                <tr>
                  <th scope="col">采集目标</th>
                  <th scope="col">缓存类型</th>
                  <th scope="col">模型</th>
                  <th scope="col">Engine</th>
                  <th scope="col">命中 token</th>
                  <th scope="col">查询 token</th>
                  <th scope="col">命中率</th>
                </tr>
              </thead>
              <tbody>
                {cache.targets.map((target) =>
                  families.map(([key, label]) => {
                    const family = target[key];
                    return (
                      <Fragment key={JSON.stringify([target.name, key])}>
                        {family.series.map((series) => (
                          <tr
                            key={JSON.stringify([
                              series.model_name,
                              series.engine,
                            ])}
                          >
                            <td>{target.name}</td>
                            <td>{label}</td>
                            <td>{series.model_name ?? "—"}</td>
                            <td>{series.engine ?? "—"}</td>
                            <td>{series.hit_tokens.toLocaleString()}</td>
                            <td>{series.query_tokens.toLocaleString()}</td>
                            <td>
                              {series.hit_rate === null
                                ? reasonLabel(
                                    series.query_tokens === 0
                                      ? "prefix_cache_zero_queries"
                                      : (family.reason ?? "unknown"),
                                  )
                                : series.hit_rate.toLocaleString(undefined, {
                                    style: "percent",
                                    maximumFractionDigits: 2,
                                  })}
                            </td>
                          </tr>
                        ))}
                        {(!family.series.length || family.reason) && (
                          <tr>
                            <td>{target.name}</td>
                            <td>{label}</td>
                            <td>—</td>
                            <td>—</td>
                            <td>—</td>
                            <td>—</td>
                            <td>{reasonLabel(family.reason ?? "unknown")}</td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  }),
                )}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </section>
  );
}
