import { Fragment } from "react";
import type { Row } from "./api";
import { reasonLabel } from "./labels";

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

export default function PrefixCacheEvidence({
  trials = [],
  selectedTrial,
  scopeLabels,
}: {
  trials?: Row[];
  selectedTrial?: string;
  scopeLabels: Record<string, string>;
}) {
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
            目标覆盖{" "}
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
