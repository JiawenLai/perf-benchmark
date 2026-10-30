import { lazy, Suspense, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQueries } from "@tanstack/react-query";
import { api, path, text, type Row, type Document } from "../api";
import { ChartBoundary, ErrorMessage, Json, Panel, Table } from "../components";
import RunPicker from "../RunPicker";
import MultiRunCharts from "../MultiRunCharts";
import { comparisonPair, replaceRuns, selectedRuns } from "../multi-run-model";
import { RESULT_COLORS } from "../result-dashboard-model";
import "../multi-run.css";
import { ChartBarIcon } from "@phosphor-icons/react";
import ComparisonRules, {
  type Rule,
  type ComparisonOptions,
} from "../ComparisonRules";
const Plot = lazy(() => import("../Plot"));
interface Comparison {
  conditions: Row[];
  metrics: Row[];
  load_qualified: boolean[];
  repetitions: Row[];
  quality: Row[];
  source_content: string;
  directly_comparable: boolean;
}

function unitGroups(rows: Row[]) {
  const groups = new Map<string, Row[]>();
  for (const row of rows) {
    if (row.reason != null) continue;
    const key = text(row.unit);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(row);
  }
  return [...groups];
}

export default function Compare() {
  const [params, setParams] = useSearchParams();
  const [pickerOpen, setPickerOpen] = useState(false);
  const identity = params.toString();
  const ids = selectedRuns(params);
  const identities = useQueries({
    queries: ids.map((id) => ({
      queryKey: ["api", `/api/runs/${encodeURIComponent(id)}`],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        api<Document>(`/api/runs/${encodeURIComponent(id)}`, signal),
    })),
  });
  const runLabel = (id: string) =>
    text(identities[ids.indexOf(id)]?.data?.items?.[0]?.name ?? id);
  const { baseline, candidate } = comparisonPair(params);
  let rules: Rule[] = [
    {
      metric: "e2e",
      statistic: "p99",
      window: "overall",
      direction: "lower",
      threshold: "",
    },
  ];
  let rulesError: Error | null = null;
  if (params.has("rules")) {
    try {
      const decoded: unknown = JSON.parse(params.get("rules")!);
      if (
        !Array.isArray(decoded) ||
        !decoded.length ||
        decoded.length > 4 ||
        decoded.some(
          (r) =>
            !r ||
            typeof r !== "object" ||
            ["metric", "statistic", "window", "direction", "threshold"].some(
              (k) => typeof r[k] !== "string",
            ) ||
            !["lower", "higher"].includes(r.direction) ||
            (r.threshold !== "" &&
              (!r.threshold.trim() ||
                !Number.isFinite(Number(r.threshold)) ||
                Number(r.threshold) < 0)) ||
            Object.keys(r).some(
              (k) =>
                ![
                  "metric",
                  "statistic",
                  "window",
                  "direction",
                  "threshold",
                ].includes(k),
            ),
        )
      )
        throw new Error("比较指标设置无法读取");
      rules = decoded as Rule[];
    } catch {
      rulesError = new Error(
        "比较设置无法读取，请点击“添加比较指标”重新设置。",
      );
      rules = [];
    }
  }
  const sources = useQueries({
    queries: ids.flatMap((id) =>
      [path(id, "trials"), path(id, "metrics", { window: "overall" })].map(
        (url) => ({
          queryKey: ["api", url],
          queryFn: ({ signal }: { signal: AbortSignal }) =>
            api<Document>(url, signal),
        }),
      ),
    ),
  });
  const a = sources[ids.indexOf(baseline) * 2],
    b = sources[ids.indexOf(candidate) * 2];
  const sourceError =
    [...identities, ...sources].find((source) => source.error)?.error || null;
  const sourcesPending = [...identities, ...sources].some(
    (source) => source.isPending || source.isFetching,
  );
  const chartRuns = ids.map((id, index) => ({
    id,
    label: runLabel(id),
    trials: sources[index * 2]?.data?.items || [],
    metrics: sources[index * 2 + 1]?.data?.items || [],
  }));
  const needsTrial = (id: string) => {
    const metrics = sources[ids.indexOf(id) * 2 + 1]?.data?.items;
    return (
      !!metrics &&
      !metrics.some((row) => row.scope === "run" && row.scope_id === id)
    );
  };
  const missingTrial =
    (needsTrial(baseline) && !params.get("baseline_trial")) ||
    (needsTrial(candidate) && !params.get("candidate_trial"));
  const optionRequests =
    baseline && candidate && baseline !== candidate
      ? [baseline, candidate].flatMap((id, side) =>
          [
            ...new Set(
              rules.length ? rules.map((rule) => rule.window) : ["overall"],
            ),
          ].map((window) => ({
            side,
            window,
            url: path(id, "comparison-options", {
              window,
              trial:
                params.get(side === 0 ? "baseline_trial" : "candidate_trial") ||
                undefined,
            }),
          })),
        )
      : [];
  const optionQueries = useQueries({
    queries: optionRequests.map(({ url }) => ({
      queryKey: ["api", url],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        api<ComparisonOptions>(url, signal),
    })),
  });
  const catalogs = (window: string) =>
    [0, 1].map(
      (side) =>
        optionQueries[
          optionRequests.findIndex(
            (request) => request.side === side && request.window === window,
          )
        ]?.data,
    );
  const optionsError =
    optionQueries.find((query) => query.error)?.error || null;
  const optionsPending = optionQueries.some(
    (query) => query.isPending || query.isFetching,
  );
  const comparison = useMutation({
    mutationFn: async ({
      identity,
      payload,
    }: {
      identity: string;
      payload: unknown;
    }) => ({
      identity,
      value: await api<Comparison>("/api/compare", undefined, payload),
    }),
  });
  const data =
    comparison.data?.identity === identity ? comparison.data.value : undefined;
  const error =
    comparison.variables?.identity === identity ? comparison.error : null;
  const pending =
    comparison.variables?.identity === identity && comparison.isPending;
  const change = (key: string, value: string) => {
    comparison.reset();
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next);
  };
  const edit = (i: number, changes: Partial<Rule>) => {
    comparison.reset();
    const next = rules.map((r, n) => (n === i ? { ...r, ...changes } : r));

    const q = new URLSearchParams(params);
    q.set("rules", JSON.stringify(next));
    setParams(q);
  };
  return (
    <div className="compare-workspace">
      <header className="page-head">
        <div>
          <Link className="eyebrow" to="/runs">
            测试中心
          </Link>
          <h1>结果对比</h1>
          <p className="muted">
            选择 2 至 4 次测试，对比吞吐量、延迟和测试条件。
          </p>
        </div>
      </header>
      <Panel
        title="已选测试"
        aside={
          <button
            type="button"
            disabled={ids.length >= 4}
            onClick={() => setPickerOpen(!pickerOpen)}
          >
            {pickerOpen ? "收起选择" : "添加测试"} · {ids.length}/4
          </button>
        }
      >
        <div className="compare-roster">
          {ids.map((id, index) => (
            <div className="compare-run" key={id}>
              <div className="compare-run-head">
                <span
                  className="compare-color"
                  style={{ background: RESULT_COLORS[index] }}
                />
                <span className="muted">
                  {id === baseline
                    ? "基准"
                    : id === candidate
                      ? "候选"
                      : "数据对照"}
                </span>
              </div>
              <strong>{runLabel(id)}</strong>
              <div className="identity" title={id}>
                {id.slice(-12)}
              </div>
              <button
                type="button"
                aria-label={`移除测试 ${id}`}
                onClick={() => {
                  comparison.reset();
                  setParams(
                    replaceRuns(
                      params,
                      ids.filter((value) => value !== id),
                    ),
                  );
                }}
              >
                移除
              </button>
            </div>
          ))}
        </div>
        {!ids.length && (
          <div className="compare-roster-empty">
            <ChartBarIcon size={40} aria-hidden="true" />
            <strong>选择要对比的测试</strong>
            <p>
              从测试中心勾选记录，或在这里添加测试。选择 2 至 4
              次测试后，可查看指标差异和比较条件。
            </p>
            <button className="primary" onClick={() => setPickerOpen(true)}>
              选择测试
            </button>
          </div>
        )}
        {pickerOpen && (
          <div className="compare-picker">
            <RunPicker
              selectedIds={ids}
              onClose={() => setPickerOpen(false)}
              onSelect={(row) => {
                const id = String(row.id);
                if (ids.includes(id) || ids.length >= 4) return;
                comparison.reset();
                setParams(replaceRuns(params, [...ids, id]));
                setPickerOpen(false);
              }}
            />
          </div>
        )}
      </Panel>
      <ErrorMessage error={sourceError} />
      {sourceError && (
        <button
          type="button"
          onClick={() => {
            void Promise.all(
              [...identities, ...sources].map((source) => source.refetch()),
            );
          }}
        >
          重新加载对照数据
        </button>
      )}
      {ids.length > 0 &&
        !sourceError &&
        (sourcesPending ? (
          <div className="panel empty" role="status">
            正在加载所选测试的最终统计…
          </div>
        ) : (
          <MultiRunCharts runs={chartRuns} />
        ))}
      {ids.length < 2 && (
        <p className="notice">
          {ids.length === 0
            ? "先选择至少两个测试，再设置基准、候选和比较指标。"
            : "再添加一个测试，即可设置正式比较。"}
        </p>
      )}
      {ids.length >= 2 && (
        <details className="compare-form-section" open>
          <summary>基准与候选 · 正式比较</summary>
          <ErrorMessage error={rulesError} />
          <ErrorMessage error={optionsError} />
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (
                rulesError ||
                optionsError ||
                optionsPending ||
                missingTrial ||
                !baseline ||
                !candidate ||
                baseline === candidate
              )
                return;
              comparison.mutate({
                identity,
                payload: {
                  baseline,
                  candidate,
                  specification: {
                    allowed_changes: (params.get("allowed_changes") || "")
                      .split(",")
                      .map((s) => s.trim())
                      .filter(Boolean),
                    ...(params.get("baseline_trial")
                      ? { baseline_trial: params.get("baseline_trial") }
                      : {}),
                    ...(params.get("candidate_trial")
                      ? { candidate_trial: params.get("candidate_trial") }
                      : {}),
                    metrics: rules.map(({ threshold, ...r }) => ({
                      ...r,
                      ...(threshold === ""
                        ? {}
                        : { max_regression_ratio: Number(threshold) }),
                    })),
                  },
                },
              });
            }}
          >
            <div className="toolbar">
              <button
                type="button"
                disabled={!baseline || !candidate}
                onClick={() => {
                  comparison.reset();
                  const next = new URLSearchParams(params);
                  next.set("baseline", candidate);
                  next.set("candidate", baseline);
                  for (const [key, value] of [
                    ["baseline_trial", params.get("candidate_trial")],
                    ["candidate_trial", params.get("baseline_trial")],
                  ] as const) {
                    if (value) next.set(key, value);
                    else next.delete(key);
                  }
                  setParams(next);
                }}
              >
                交换基准与候选
              </button>
            </div>
            <div className="compare-sides">
              {[
                ["baseline", "基准结果", a],
                ["candidate", "待比较结果", b],
              ].map(([key, label, result]) => {
                const k = key as string,
                  data = (result as typeof a)?.data;
                return (
                  <Panel key={k} title={label as string}>
                    <label>
                      测试任务
                      <select
                        required
                        aria-label={`${label as string}测试任务`}
                        value={k === "baseline" ? baseline : candidate}
                        onChange={(e) => {
                          comparison.reset();
                          const next = new URLSearchParams(params);
                          next.set("baseline", baseline);
                          next.set("candidate", candidate);
                          next.set(k, e.target.value);
                          next.delete(k + "_trial");
                          setParams(next);
                        }}
                      >
                        <option value="">先添加测试</option>
                        {ids.map((id) => (
                          <option
                            key={id}
                            value={id}
                            disabled={
                              id === (k === "baseline" ? candidate : baseline)
                            }
                          >
                            {runLabel(id)} · {id.slice(-8)}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      测试轮次
                      <select
                        aria-label={`${label as string}测试轮次`}
                        required={needsTrial(
                          k === "baseline" ? baseline : candidate,
                        )}
                        value={params.get(k + "_trial") || ""}
                        onChange={(e) => change(k + "_trial", e.target.value)}
                      >
                        <option
                          value=""
                          disabled={needsTrial(
                            k === "baseline" ? baseline : candidate,
                          )}
                        >
                          {needsTrial(k === "baseline" ? baseline : candidate)
                            ? "请选择要比较的轮次"
                            : "整个测试任务的汇总"}
                        </option>
                        {data?.items?.map((r) => (
                          <option
                            key={text(r.trial_id)}
                            value={text(r.trial_id)}
                          >
                            {text(r.name)}
                          </option>
                        ))}
                      </select>
                    </label>
                    <ErrorMessage error={(result as typeof a)?.error || null} />
                  </Panel>
                );
              })}
            </div>
            {missingTrial && (
              <p className="notice" role="status">
                此测试按轮次保存结果。请分别选择基准和候选轮次；选择后再检查负载与测试条件是否可比。
              </p>
            )}
            <ComparisonRules
              rules={rules}
              catalogs={catalogs}
              allowed={(params.get("allowed_changes") || "")
                .split(",")
                .map((name) => name.trim())
                .filter(Boolean)}
              onAllowed={(names) => change("allowed_changes", names.join(","))}
              onEdit={edit}
              onRemove={(i) => {
                comparison.reset();
                const next = new URLSearchParams(params);
                next.set(
                  "rules",
                  JSON.stringify(rules.filter((_, index) => index !== i)),
                );
                setParams(next);
              }}
            >
              <p className="muted">
                P99 表示 99%
                的请求不超过该值，适合查看慢请求。退化上限填写比例，例如 0.05
                表示 5%；留空只展示差异。
              </p>
              <div className="toolbar">
                <button
                  type="button"
                  disabled={rules.length >= 4}
                  onClick={() => {
                    const next = [
                      ...rules,
                      {
                        metric: "ttft",
                        statistic: "p99",
                        window: "overall",
                        direction: "lower",
                        threshold: "",
                      },
                    ];

                    const q = new URLSearchParams(params);
                    q.set("rules", JSON.stringify(next));
                    setParams(q);
                    comparison.reset();
                  }}
                >
                  添加比较指标
                </button>
                <button
                  className="primary"
                  disabled={
                    pending ||
                    !!rulesError ||
                    !baseline ||
                    !candidate ||
                    baseline === candidate ||
                    !!sourceError ||
                    sourcesPending ||
                    !!optionsError ||
                    optionsPending ||
                    missingTrial
                  }
                >
                  比较结果
                </button>
              </div>
            </ComparisonRules>
          </form>
        </details>
      )}
      <ErrorMessage error={error} />
      {data && (
        <>
          <div
            className={`notice ${data.directly_comparable ? "success" : "warning"}`}
          >
            {data.directly_comparable
              ? "测试条件满足比较要求，可以直接比较。"
              : "测试条件尚未满足直接比较要求，请先查看下方的条件差异。"}{" "}
            {data.source_content === "已核实固定来源身份"
              ? "两组测试的数据来源已确认"
              : data.source_content}
            。
          </div>
          <Panel title="测试条件与负载有效性">
            <Table
              rows={data.conditions}
              columns={["condition", "changed", "allowed_change", "verified"]}
            />
            <p>
              基准结果：
              {data.load_qualified[0]
                ? "负载有效性检查通过"
                : "尚未满足负载有效性要求"}
              ；待比较结果：
              {data.load_qualified[1]
                ? "负载有效性检查通过"
                : "尚未满足负载有效性要求"}
              。
            </p>
            <p className="muted">
              所选测试轮次需要执行成功，并具备有效的负载证据。未启用检查、证据不足或执行失败都可能尚未满足要求，此时不能据此确认服务容量或判定是否超过退化上限。
            </p>
            <details>
              <summary>查看比较依据与原始判定</summary>
              <Json value={data} />
            </details>
          </Panel>
          <Panel title="指标差异与结论">
            <p className="muted">
              差异按“待比较结果 −
              基准结果”计算。未设置上限时只报告差异，不判定是否退化。已设置上限时，“退化未超过上限”表示仍在允许范围内，不能据此认定性能已经改善；指标、条件或负载证据不足时，结论会显示“无法确定”。
            </p>
            <Table
              rows={data.metrics}
              columns={[
                "metric",
                "statistic",
                "window",
                "baseline",
                "candidate",
                "delta",
                "relative_delta",
                "unit",
                "decision",
                "reason",
                "max_regression_ratio",
              ]}
            />
            <ChartBoundary>
              <Suspense fallback={<p>加载图表…</p>}>
                {unitGroups(data.metrics).map(([unit, rows]) => (
                  <Plot
                    key={unit}
                    rows={rows}
                    title={"指标变化 · " + unit}
                    identity={baseline + "-" + candidate + "-" + unit}
                    comparison
                  />
                ))}
              </Suspense>
            </ChartBoundary>
          </Panel>
        </>
      )}
    </div>
  );
}
