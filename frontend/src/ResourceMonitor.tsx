import { useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { numeric, path, useRead } from "./api";
import { ErrorMessage } from "./components";
import { reasonLabel, timeBound } from "./labels";
import { displayUnit, displayValue } from "./result-dashboard-model";
import { formatChartNumber } from "./chart-model";
import "./desk-diagnostics.css";
import { taskHref } from "./task-routes";

type MonitorPoint = {
  evaluated_at_ms: number;
  value: number | null;
  sample_at_ms: number | null;
  availability: "available" | "unavailable";
  reason: string | null;
  state: "fresh" | "stale" | "unknown";
};
type MonitorSeries = {
  series_id: string;
  metric: string;
  name: string;
  unit: string;
  labels: Record<string, string>;
  identity: Record<string, string>;
  points: MonitorPoint[];
  value: number | null;
  state: "fresh" | "stale" | "unknown";
  reason: string | null;
  sample_time_basis: "collector_sample" | "prometheus_sample";
  max_age_ms: number;
  last_observation: {
    value: number;
    sample_at_ms: number;
    evaluated_at_ms: number;
  } | null;
};
type MonitorDevice = { key: string; label: string };
export type MonitorDocument = {
  selected_from_ms?: number;
  selected_to_ms?: number;
  scope?: "run_resource";
  from_ms: number;
  to_ms: number;
  step_ms: number;
  evaluation_count: number;
  items: {
    group: string;
    name: string;
    scope?: "run_resource" | "shared_device";
    query_window?: {
      from_ms: number;
      to_ms: number;
      evaluation_count: number;
    };
    state: string;
    series: MonitorSeries[];
    devices?: MonitorDevice[];
    truncated?: boolean;
  }[];
};
const states: Record<string, string> = {
  available: "已取得可用查询点",
  fresh: "最新查询点可用",
  stale: "样本已过期",
  unknown: "没有可用的最新查询点",
  not_configured: "未配置采集",
  expired: "超出七天诊断保留期",
  no_samples: "所选时段无样本",
  backend_unreachable: "无法连接 Prometheus，暂时无法读取监控样本",
  invalid_response: "监控响应无效",
};
const reasons: Record<string, string> = {
  missing: "没有来源样本",
  missing_sample: "没有来源样本",
  invalid_value: "来源数值无效",
  missing_timestamp: "缺少来源时间",
  unmatched_sample: "数值与来源时间无法匹配",
  clock_inconsistent: "来源时间晚于查询时间",
  invalid_identity: "设备来源不完整或冲突",
  duplicate_series: "同一设备有重复序列",
  unsupported_scope: "暂不支持 GPU 实例级样本",
  collector_unavailable: "本轮采集不可用",
  outside_window: "样本时间不在所选时段",
  stale: "样本已过期",
};
export const displayResourceValue = (value: unknown, unit: unknown = "") => {
  const n = numeric(value);
  if (n === null) return "—";
  if (unit === "bytes") return `${formatChartNumber(n / 1024 / 1024)} MiB`;
  const metric = { value: n, unit, availability: "available" };
  return `${formatChartNumber(displayValue(metric)!)}${unit ? ` ${displayUnit(metric)}` : ""}`;
};

const freshPoint = (point: MonitorPoint) =>
  point.availability === "available" &&
  point.state === "fresh" &&
  numeric(point.value) !== null &&
  numeric(point.sample_at_ms) !== null &&
  numeric(point.evaluated_at_ms) !== null;
const sampleTime = (value: number) =>
  new Date(value).toLocaleString("zh-CN", { hour12: false });
const processNames: Record<string, string> = {
  benchmark_total: "压测合计",
  benchmark: "压测主进程",
  workers: "压测子进程",
  observer: "观测进程",
};

function metricTitle(row: MonitorSeries) {
  const process = row.labels.process ?? row.identity.process;
  if (processNames[process]) return `${processNames[process]} · ${row.name}`;
  const engine =
    row.labels.engine ?? row.identity.engine ?? row.identity.engine_index;
  return engine != null ? `${row.name} · 引擎 ${engine}` : row.name;
}

function clientOverview(series: MonitorSeries[]) {
  // Include the scrape identity: a total from one observer cannot cover another.
  const source = (row: MonitorSeries) =>
    JSON.stringify([
      row.metric,
      Object.entries({
        ...row.labels,
        ...row.identity,
      })
        .filter(([key]) => key !== "process")
        .sort(([a], [b]) => a.localeCompare(b)),
    ]);
  const hasTotal = new Set(
    series
      .filter(
        (row) =>
          row.labels.process === "benchmark_total" &&
          row.state === "fresh" &&
          numeric(row.value) !== null,
      )
      .map(source),
  );
  return series.filter(
    (row) =>
      !["benchmark", "workers", "observer"].includes(row.labels.process) ||
      !hasTotal.has(source(row)),
  );
}

function sourceLabel(row: MonitorSeries, series: MonitorSeries[]) {
  const peers = series.filter(
    (candidate) =>
      candidate.metric === row.metric &&
      candidate.identity.instance === row.identity.instance,
  );
  const differingKeys = [
    ...new Set(peers.flatMap(({ identity }) => Object.keys(identity))),
  ]
    .filter(
      (key) =>
        key !== "__name__" &&
        peers.some(({ identity }) => identity[key] !== row.identity[key]),
    )
    .sort();
  return (
    [
      ...differingKeys.map((key) => `${key}=${row.identity[key] ?? "未标注"}`),
      row.identity.job === "gpu-shared" && row.identity.gpu_target_id
        ? `目标 ${row.identity.gpu_target_id}`
        : null,
      row.labels.instance,
      row.labels.id != null && row.metric.startsWith("npu_chip_info_")
        ? `NPU ${row.labels.id}`
        : null,
      row.labels.gpu != null ? `GPU ${row.labels.gpu}` : null,
      row.labels.process,
      !differingKeys.includes("model_name") && row.labels.model_name,
      !differingKeys.includes("engine") && row.labels.engine,
      ...Object.entries(row.identity)
        .filter(
          ([key]) =>
            !differingKeys.includes(key) &&
            ![
              "instance",
              "gpu",
              "id",
              "vdie_id",
              "gpu_target_id",
              "process",
              "model_name",
              "engine",
              "metric",
              "__name__",
              "UUID",
            ].includes(key),
        )
        .map(([key, value]) => `${key}=${value}`),
    ]
      .filter(Boolean)
      .join(" · ") || "Run 关联资源"
  );
}

function Sparkline({
  row,
  source,
  from,
  to,
  step,
  evaluationCount,
}: {
  row: MonitorSeries;
  source: string;
  from: number;
  to: number;
  step: number;
  evaluationCount: number;
}) {
  const segments: MonitorPoint[][] = [];
  let segment: MonitorPoint[] | undefined;
  for (const point of row.points) {
    if (
      !freshPoint(point) ||
      point.evaluated_at_ms < from ||
      point.evaluated_at_ms > to
    ) {
      segment = undefined;
      continue;
    }
    if (
      !segment ||
      point.evaluated_at_ms - segment.at(-1)!.evaluated_at_ms !== step
    ) {
      segment = [];
      segments.push(segment);
    }
    segment.push(point);
  }
  const points = segments.flat();
  if (!points.length || !Number.isFinite(from) || !Number.isFinite(to))
    return null;
  const values = points.map((p) => p.value!);
  const low = Math.min(...values),
    high = Math.max(...values);
  const x = (point: MonitorPoint) =>
    to === from ? 60 : 3 + ((point.evaluated_at_ms - from) / (to - from)) * 114;
  const y = (point: MonitorPoint) =>
    high === low ? 17 : 30 - ((point.value! - low) / (high - low)) * 26;
  const description = `${metricTitle(row)} · ${source}趋势，可用查询点 ${points.length}/${evaluationCount}；每条独立纵轴`;
  return (
    <svg
      viewBox="0 0 120 34"
      className="desk-spark"
      role="img"
      aria-label={description}
    >
      <title>{description}；空白表示没有可用查询点，不代表零。</title>
      {segments.map((part) => {
        const last = part.at(-1)!;
        const coords = part
          .flatMap((point, i) =>
            i === 0
              ? [`${x(point)},${y(point)}`]
              : [`${x(point)},${y(part[i - 1])}`, `${x(point)},${y(point)}`],
          )
          .join(" ");
        return (
          <g key={part[0].evaluated_at_ms}>
            {part.length > 1 && <polyline points={coords} />}
            <circle cx={x(last)} cy={y(last)} r="2.2" />
          </g>
        );
      })}
    </svg>
  );
}

function ResourceDetails({
  series,
  additional,
  renderSeries,
  evaluationCount,
}: {
  series: MonitorSeries[];
  additional: MonitorSeries[];
  renderSeries: (row: MonitorSeries) => ReactNode;
  evaluationCount: number;
}) {
  const [open, setOpen] = useState(false);
  return (
    <details
      className="desk-resource-details"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        更多指标与覆盖详情
        {additional.length ? `（另 ${additional.length} 条系列）` : ""}
      </summary>
      {open && (
        <>
          {additional.map(renderSeries)}
          <dl>
            {series.map((row) => (
              <div key={row.series_id}>
                <dt>
                  {metricTitle(row)} ·{" "}
                  {Object.entries(row.identity)
                    .map(([key, value]) => `${key}=${value}`)
                    .join(" · ")}
                </dt>
                <dd>
                  可用查询点 {row.points.filter(freshPoint).length}/
                  {row.identity.job === "gpu-shared"
                    ? row.points.length
                    : evaluationCount}
                  ，不是原始采样覆盖率；时效门槛 {row.max_age_ms / 1000} 秒
                </dd>
              </div>
            ))}
          </dl>
        </>
      )}
    </details>
  );
}

export default function ResourceMonitor({
  id,
  params,
  enabled = true,
  compact = false,
  group,
}: {
  id: string;
  params: URLSearchParams;
  enabled?: boolean;
  compact?: boolean;
  group?: "service" | "gpu" | "client";
}) {
  const { pathname, search, state } = useLocation();
  const visible = enabled;
  const [device, setDevice] = useState<MonitorDevice>();
  const monitorPath = path(id, "monitor", {
    trial: params.get("trial") || undefined,
    from: params.get("from") || undefined,
    to: params.get("to") || undefined,
    group,
    device: group === "gpu" ? device?.key : undefined,
  });
  const monitor = useRead(monitorPath, enabled);
  const monitorData = monitor.data as MonitorDocument | undefined;
  const detail = monitorData?.items?.find((item) => item.group === group);
  const shared = detail?.scope === "shared_device";
  const actualWindow = shared ? detail.query_window : monitorData;
  const chartWindow = compact ? monitorData : (actualWindow ?? monitorData);
  const monitorGroups = [
    { key: "service", name: "推理服务" },
    { key: "gpu", name: "GPU / NPU" },
    { key: "client", name: "工具自身" },
  ];
  const selectedGroups = group
    ? monitorGroups.filter(({ key }) => key === group)
    : monitorGroups;
  const allUnconfigured =
    compact &&
    !monitor.error &&
    selectedGroups.every(({ key }) => {
      const group = monitorData?.items?.find((item) => item.group === key);
      return (
        group?.state === "not_configured" &&
        Array.isArray(group.series) &&
        group.series.length === 0
      );
    });
  const link = (section: string) =>
    taskHref(id, "diagnostics", params, { section, source: "" });
  const renderSeries = (row: MonitorSeries, peers: MonitorSeries[]) => {
    const latest = row.points.at(-1);
    const fresh =
      row.state === "fresh" &&
      numeric(row.value) !== null &&
      latest != null &&
      freshPoint(latest);
    const source = sourceLabel(row, peers);
    const identity = Object.entries(row.identity)
      .map(([name, value]) => `${name}=${value}`)
      .join(" · ");
    const basis =
      row.sample_time_basis === "collector_sample"
        ? "采集时间"
        : "Prometheus 样本时间";
    const status = fresh
      ? states.fresh
      : row.reason
        ? (reasons[row.reason] ?? reasonLabel(row.reason))
        : states[row.state];
    const observation = row.last_observation;
    const available = row.points.filter(freshPoint).length;
    const evaluationCount =
      row.identity.job === "gpu-shared"
        ? row.points.length
        : monitorData!.evaluation_count;
    const coverage = `可用查询点 ${available}/${evaluationCount}`;
    const timing = `${basis}；时效门槛 ${row.max_age_ms / 1000} 秒；${coverage}，不是原始采样覆盖率`;
    return (
      <div
        className={`desk-resource-row ${fresh ? "" : "desk-resource-unavailable"}`}
        key={row.series_id}
        title={`${metricTitle(row)} · ${identity}\n${status} · ${timing}`}
      >
        <span className="desk-resource-name">
          <span>{metricTitle(row)}</span>
          <small>{source}</small>
        </span>
        <strong aria-label={`${metricTitle(row)} · ${source}，${status}`}>
          {fresh ? displayResourceValue(row.value, row.unit) : "—"}
        </strong>
        <Sparkline
          row={row}
          source={source}
          from={chartWindow!.from_ms}
          to={chartWindow!.to_ms}
          step={monitorData!.step_ms}
          evaluationCount={evaluationCount}
        />
        <span className="desk-resource-status" title={timing}>
          {fresh
            ? `${coverage} · ${basis} ${sampleTime(latest!.sample_at_ms!)}`
            : `${status}${observation ? `；上次观测 ${displayResourceValue(observation.value, row.unit)}，${basis} ${sampleTime(observation.sample_at_ms)}` : ""}`}
        </span>
      </div>
    );
  };
  return (
    <>
      {!compact &&
        !monitor.error &&
        monitorData &&
        actualWindow &&
        Number.isFinite(actualWindow.from_ms) &&
        Number.isFinite(actualWindow.to_ms) && (
          <p className="desk-resource-range" aria-label="资源实际查询范围">
            实际查询 {timeBound(actualWindow.from_ms)} →{" "}
            {timeBound(actualWindow.to_ms)} · UTC
            {monitorData.selected_from_ms != null &&
            monitorData.from_ms > monitorData.selected_from_ms
              ? " · 仅展示末 5 分钟"
              : ""}
            {" · "}
            {shared ? "共享设备活动，限于当前 Run 时段。" : "Run 关联资源"}
          </p>
        )}
      <div
        className={`desk-monitor-grid${compact ? "" : " is-detail"}${allUnconfigured ? " is-unconfigured" : ""}`}
        role={allUnconfigured ? "group" : undefined}
        aria-label={allUnconfigured ? "监控采集未配置" : undefined}
      >
        {selectedGroups.map(({ key, name }, index) => {
          const group = monitor.error
            ? undefined
            : monitorData?.items?.find((item) => item.group === key);
          const series = group?.series ?? [];
          const render = (row: MonitorSeries) =>
            renderSeries(row, key === "service" ? series : []);
          const devices = group?.devices ?? [];
          const overview = key === "client" ? clientOverview(series) : series;
          const coreMetrics = new Set(
            [...new Set(series.map((row) => row.metric))].slice(
              0,
              key === "client" ? 4 : 2,
            ),
          );
          const preview = compact
            ? overview.slice(0, key === "client" ? 4 : 2)
            : key === "gpu" && device
              ? series
              : overview.filter((row) => coreMetrics.has(row.metric));
          const additional = series.filter((row) => !preview.includes(row));
          const empty = monitor.error
            ? "资源查询失败"
            : monitor.isPending
              ? visible
                ? "正在读取资源样本…"
                : "进入视野后读取监控"
              : (states[String(group?.state)] ?? "采集状态未提供");
          const limited =
            group?.truncated === true || preview.length < series.length;
          return (
            <section
              className={`desk-resource-panel desk-resource-${key} ${preview.length ? "has-series" : "is-empty"}`}
              key={key}
              aria-label={`${name}监控`}
            >
              <header className="desk-panel-heading">
                <h2>
                  {name}
                  {key === "gpu" && group?.scope === "shared_device" && (
                    <small title="多个 Run 可读取同一设备的活动">
                      共享设备活动
                    </small>
                  )}
                </h2>
                {compact && (
                  <Link
                    to={link(key)}
                    state={{ taskReturn: pathname + search }}
                  >
                    展开 ↗
                  </Link>
                )}
              </header>
              <div className="desk-resource-body">
                {!compact &&
                  key === "gpu" &&
                  (device || devices.length > 0) && (
                    <label>
                      设备{" "}
                      <select
                        value={device?.key ?? ""}
                        onChange={(event) =>
                          setDevice(
                            devices.find(
                              (item) => item.key === event.target.value,
                            ),
                          )
                        }
                      >
                        <option value="">全部设备</option>
                        {device &&
                          !devices.some((item) => item.key === device.key) && (
                            <option value={device.key}>{device.label}</option>
                          )}
                        {devices.map((item) => (
                          <option key={item.key} value={item.key}>
                            {item.label}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                {monitor.error && index === 0 ? (
                  <>
                    <ErrorMessage error={monitor.error} />
                    {monitor.dataUpdatedAt > 0 && (
                      <p className="desk-resource-query-time">
                        最后成功查询：{sampleTime(monitor.dataUpdatedAt)}
                      </p>
                    )}
                  </>
                ) : !preview.length ? (
                  <p className="desk-resource-empty">{empty}</p>
                ) : (
                  preview.map(render)
                )}
                {!compact && series.length > 0 && (
                  <ResourceDetails
                    key={`${monitorPath}-${key}`}
                    series={series}
                    additional={additional}
                    renderSeries={render}
                    evaluationCount={monitorData!.evaluation_count}
                  />
                )}
                {group?.truncated && (
                  <p className="desk-resource-query-time">
                    系列数量超过查询上限，当前为部分系列。可在完整看板继续查看。
                  </p>
                )}
              </div>
              {!allUnconfigured && (
                <footer className="desk-panel-footer">
                  <span title="末五分钟内的查询点；Run 资源可能共享，不能归为选中 Trial 独占；每条趋势独立纵轴。">
                    截至所选结束时刻 · {limited ? "部分系列" : "关联资源"}
                  </span>
                  <span aria-hidden="true">
                    {key === "client"
                      ? "CLIENT"
                      : key === "gpu"
                        ? "GPU / NPU"
                        : "SERVICE"}
                  </span>
                </footer>
              )}
            </section>
          );
        })}
      </div>
      {!monitor.error &&
        monitorData?.items?.some(
          (item) =>
            (item.group === "service" || item.group === "gpu") &&
            (!group || item.group === group) &&
            item.state === "not_configured",
        ) && (
          <p className="desk-resource-query-time">
            本次测试未配置全部资源采集地址。{" "}
            <Link
              to="/settings?tab=monitoring"
              state={{
                monitorReturn: pathname + search,
                taskReturn: state?.taskReturn,
              }}
            >
              为后续测试设置监控
            </Link>
          </p>
        )}
    </>
  );
}
