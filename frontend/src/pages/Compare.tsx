import {
  lazy,
  Suspense,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQueries, useQuery } from "@tanstack/react-query";
import { api, path, text, terminal, type Row, type Document } from "../api";
import {
  ChartBoundary,
  ErrorMessage,
  Json,
  Panel,
  Pager,
  State,
  Table,
} from "../components";
import MultiRunCharts from "../MultiRunCharts";
import { comparisonPair } from "../multi-run-model";
import { runListReturn } from "../workspace-navigation";
import "../multi-run.css";
import "../comparison-page.css";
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

function ComparisonTaskChooser({
  side,
  selectedIds,
  onSelect,
  onClose,
}: {
  side: "baseline" | "candidate";
  selectedIds: string[];
  onSelect: (row: Row) => void;
  onClose: () => void;
}) {
  const [draft, setDraft] = useState("");
  const [filter, setFilter] = useState({ search: "", page: 1 });
  const query = new URLSearchParams({
    group: "history",
    page: String(filter.page),
    page_size: "50",
  });
  if (filter.search) query.set("search", filter.search);
  const catalog = useQuery({
    queryKey: ["comparison-task-catalog", query.toString()],
    queryFn: ({ signal }) => api<Document>(`/api/runs?${query}`, signal),
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  });
  const rows = catalog.data?.items ?? [];
  const duplicates = new Set(catalog.data?.duplicate_run_ids ?? []);
  const seen = new Set<string>();
  for (const row of rows) {
    const id = text(row.id);
    if (seen.has(id)) duplicates.add(id);
    seen.add(id);
  }
  const title = side === "baseline" ? "选择基准任务" : "选择候选任务";
  return (
    <section
      className="compare-task-chooser"
      aria-label={title}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          onClose();
        }
      }}
    >
      <div className="compare-chooser-toolbar">
        <h2>{title}</h2>
        <form
          className="compare-task-search"
          onSubmit={(event) => {
            event.preventDefault();
            setFilter({ search: draft.trim(), page: 1 });
          }}
        >
          <label>
            <span className="compare-visually-hidden">查找任务</span>
            <input
              autoFocus
              type="search"
              value={draft}
              placeholder="任务名称或 ID"
              onChange={(event) => setDraft(event.target.value)}
            />
          </label>
          <button type="submit">搜索任务</button>
        </form>
        <button type="button" onClick={onClose}>
          收起选择
        </button>
      </div>
      <p className="compare-chooser-note">
        已完成、失败或取消的任务可选；比较结论仍以条件与负载证据为准。
      </p>
      <ErrorMessage error={catalog.error} />
      {catalog.error && (
        <button type="button" onClick={() => void catalog.refetch()}>
          重新读取任务
        </button>
      )}
      {!!catalog.data?.errors?.length && (
        <p className="notice">部分任务记录未能读取。</p>
      )}
      {!!duplicates.size && (
        <p className="notice" role="alert">
          存在重复的任务 ID，冲突任务无法选择。
        </p>
      )}
      {catalog.isPending && (
        <p role="status" className="muted">
          正在读取任务…
        </p>
      )}
      {!catalog.error && (
        <ul
          className="compare-task-options"
          aria-label="可选对比任务"
          aria-busy={catalog.isFetching}
        >
          {rows.map((row, index) => {
            const id = text(row.id);
            const reason = duplicates.has(id)
              ? "ID 冲突"
              : !terminal(row.status)
                ? "任务尚未结束"
                : selectedIds.includes(id)
                  ? "已选择"
                  : "";
            return (
              <li key={`${id}-${index}`}>
                <button
                  type="button"
                  aria-label={`选用 ${text(row.name)} (${id})`}
                  disabled={!!reason || catalog.isFetching}
                  onClick={() => onSelect(row)}
                >
                  <span>
                    <strong>{text(row.name)}</strong>
                    <small>{id}</small>
                  </span>
                  <span className="compare-task-option-state">
                    <State value={row.status} />
                    {reason && <small>{reason}</small>}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {!catalog.isPending && !catalog.error && !rows.length && (
        <p className="muted" role="status">
          没有匹配的已结束任务，请调整名称或 ID。
        </p>
      )}
      <Pager
        offset={(filter.page - 1) * 50}
        size={50}
        total={catalog.error ? 0 : (catalog.data?.total ?? 0)}
        onPage={(offset) =>
          setFilter((current) => ({ ...current, page: offset / 50 + 1 }))
        }
      />
    </section>
  );
}

export default function Compare() {
  const [params, setParams] = useSearchParams();
  const chooserButtons = useRef<
    Partial<Record<"baseline" | "candidate", HTMLButtonElement | null>>
  >({});
  const trialInputs = useRef<
    Partial<Record<"baseline" | "candidate", HTMLSelectElement | null>>
  >({});
  const [focusTrials, setFocusTrials] = useState<string | null>(null);
  const conclusion = useRef<HTMLDivElement>(null);
  const identity = params.toString();
  const { baseline, candidate } = comparisonPair(params);
  const ids = [...new Set([baseline, candidate].filter(Boolean))];
  const [chooserSide, setChooserSide] = useState<
    "baseline" | "candidate" | null
  >(
    !baseline
      ? "baseline"
      : !candidate || candidate === baseline
        ? "candidate"
        : null,
  );
  const identities = useQueries({
    queries: ids.map((id) => ({
      queryKey: ["api", `/api/runs/${encodeURIComponent(id)}`],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        api<Document>(`/api/runs/${encodeURIComponent(id)}`, signal),
    })),
  });
  const runLabel = (id: string) =>
    text(identities[ids.indexOf(id)]?.data?.items?.[0]?.name ?? id);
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
  const invalidTask = identities.some(
    (result) =>
      result.data &&
      (result.data.items?.length !== 1 ||
        !terminal(result.data.items[0]?.status)),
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
  useLayoutEffect(() => {
    if (!focusTrials) return;
    const cancelHandoff = () => setFocusTrials(null);
    document.addEventListener("focusin", cancelHandoff, true);
    document.addEventListener("pointerdown", cancelHandoff, true);
    document.addEventListener("keydown", cancelHandoff, true);
    return () => {
      document.removeEventListener("focusin", cancelHandoff, true);
      document.removeEventListener("pointerdown", cancelHandoff, true);
      document.removeEventListener("keydown", cancelHandoff, true);
    };
  }, [focusTrials]);
  useLayoutEffect(() => {
    if (
      focusTrials === identity &&
      !chooserSide &&
      !sourcesPending &&
      !sourceError &&
      !invalidTask
    ) {
      const side =
        needsTrial(baseline) && !params.get("baseline_trial")
          ? "baseline"
          : needsTrial(candidate) && !params.get("candidate_trial")
            ? "candidate"
            : "baseline";
      const input = trialInputs.current[side];
      if (!input || (input.required && input.options.length < 2)) return;
      input.focus();
      setFocusTrials(null);
    }
  }, [
    focusTrials,
    chooserSide,
    identity,
    params,
    sourcesPending,
    sourceError,
    invalidTask,
  ]);
  useEffect(() => {
    if (data) conclusion.current?.focus();
  }, [data]);
  const blockingReason = pending
    ? "正在核对条件并比较指标…"
    : !baseline
      ? "请选择基准任务，再选择候选任务。"
      : !candidate
        ? "请选择候选任务。"
        : baseline === candidate
          ? "基准与候选必须是两个不同任务。"
          : rulesError
            ? "比较规则无法读取，请重新设置比较指标。"
            : invalidTask
              ? "请更换尚未结束或身份无法确认的任务。"
              : sourceError
                ? "对照数据读取失败，请重新加载对照数据。"
                : sourcesPending
                  ? "正在读取任务与轮次…"
                  : needsTrial(baseline) && !params.get("baseline_trial")
                    ? "请选择基准轮次，再核对候选轮次。"
                    : needsTrial(candidate) && !params.get("candidate_trial")
                      ? "请选择候选轮次。"
                      : optionsError
                        ? "比较指标读取失败，请重新读取比较设置。"
                        : optionsPending
                          ? "正在读取可比较的指标与条件…"
                          : "任务与轮次已就绪，可以比较；结论以条件和负载证据为准。";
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
  const readiness = (
    <p
      id="comparison-readiness"
      className="compare-readiness"
      role="status"
      aria-label="比较准备状态"
    >
      {blockingReason}
    </p>
  );
  return (
    <div className="compare-workspace">
      <header className="page-head compare-page-head">
        <div>
          <h1>任务对比</h1>
          <p className="muted">对齐测试条件，查看候选任务相对基准的变化。</p>
        </div>
        <Link className="compare-back-link" to={runListReturn(params)}>
          返回任务列表
        </Link>
      </header>
      <ol className="compare-workflow" aria-label="比较流程">
        {["选择任务", "确认轮次", "设置规则", "查看结论"].map(
          (label, index) => {
            const step =
              !baseline || !candidate || baseline === candidate
                ? 0
                : missingTrial
                  ? 1
                  : data
                    ? 3
                    : 2;
            return (
              <li
                key={label}
                aria-current={step === index ? "step" : undefined}
              >
                <span aria-hidden="true">{index + 1}</span>
                {label}
              </li>
            );
          },
        )}
      </ol>
      {(ids.length < 2 || missingTrial) && readiness}
      <section
        className="compare-roster"
        aria-label="对比任务"
        key={`${baseline}-${candidate}`}
      >
        {(["baseline", "candidate"] as const).map((side) => {
          const id = side === "baseline" ? baseline : candidate;
          const run = identities[ids.indexOf(id)]?.data?.items?.[0];
          const label = side === "baseline" ? "基准任务" : "候选任务";
          const trialResult = side === "baseline" ? a : b;
          return (
            <article
              className="compare-run"
              key={side}
              data-comparison-side={side}
            >
              <div className="compare-run-head">
                <span className="compare-role">
                  <b aria-hidden="true">{side === "baseline" ? "A" : "B"}</b>
                  <span>{label}</span>
                </span>
                <div className="compare-run-actions">
                  {run?.status != null && <State value={run.status} />}
                  <button
                    ref={(element) => {
                      chooserButtons.current[side] = element;
                    }}
                    className="compare-change-task"
                    type="button"
                    aria-expanded={chooserSide === side}
                    onClick={() =>
                      setChooserSide(chooserSide === side ? null : side)
                    }
                  >
                    {id ? "更换" : "选择"}
                    {label}
                  </button>
                </div>
              </div>
              {id ? (
                <>
                  <Link
                    to={`/runs/${encodeURIComponent(id)}?${new URLSearchParams({ return_to: runListReturn(params) })}`}
                  >
                    <strong>{runLabel(id)}</strong>
                  </Link>
                  <div className="identity" title={id}>
                    {id}
                  </div>
                </>
              ) : (
                <p className="compare-unselected">
                  {side === "baseline"
                    ? "选择作为参考的测试任务"
                    : "选择要与基准比较的测试任务"}
                </p>
              )}
              {id && (
                <label className="compare-run-trial">
                  {side === "baseline" ? "基准轮次" : "候选轮次"}
                  <select
                    ref={(element) => {
                      trialInputs.current[side] = element;
                    }}
                    form="comparison-rules"
                    aria-label={
                      side === "baseline"
                        ? "基准结果测试轮次"
                        : "待比较结果测试轮次"
                    }
                    required={needsTrial(id)}
                    value={params.get(side + "_trial") || ""}
                    onChange={(event) =>
                      change(side + "_trial", event.target.value)
                    }
                  >
                    <option value="" disabled={needsTrial(id)}>
                      {needsTrial(id)
                        ? "请选择要比较的轮次"
                        : "整个测试任务的汇总"}
                    </option>
                    {trialResult?.data?.items?.map((trial) => (
                      <option
                        key={text(trial.trial_id)}
                        value={text(trial.trial_id)}
                      >
                        {text(trial.name)}
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </article>
          );
        })}
      </section>
      {chooserSide && (
        <ComparisonTaskChooser
          key={chooserSide}
          side={chooserSide}
          selectedIds={ids}
          onClose={() => {
            const side = chooserSide;
            setChooserSide(null);
            chooserButtons.current[side]?.focus();
          }}
          onSelect={(row) => {
            const id = text(row.id);
            if (!terminal(row.status) || ids.includes(id)) return;
            comparison.reset();
            const next = new URLSearchParams(params);
            next.delete("runs");
            if (baseline) next.set("baseline", baseline);
            if (candidate) next.set("candidate", candidate);
            next.set(chooserSide, id);
            next.delete(chooserSide + "_trial");
            setParams(next);
            const nextSide =
              chooserSide === "baseline" && !candidate
                ? "candidate"
                : chooserSide === "candidate" && !baseline
                  ? "baseline"
                  : null;
            setChooserSide(nextSide);
            if (!nextSide) setFocusTrials(next.toString());
          }}
        />
      )}
      {invalidTask && (
        <p role="alert" className="notice">
          仅可比较已结束且身份明确的任务，请更换未结束或无法确认的任务。
        </p>
      )}
      {baseline && baseline === candidate && (
        <p role="alert" className="notice">
          基准与候选必须是两个不同任务，请更换候选任务。
        </p>
      )}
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
      {ids.length >= 2 && (
        <section className="compare-form-section" aria-label="比较设置">
          <div className="compare-section-heading">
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
              <span aria-hidden="true">↔</span>
              交换基准与候选
            </button>
          </div>
          <details className="compare-rules-disclosure" open={!missingTrial}>
            <summary>
              {missingTrial ? "选齐两侧轮次后设置比较规则" : "比较规则"}
              <span>指标与允许变化的条件</span>
            </summary>
            <ErrorMessage error={rulesError} />
            <ErrorMessage error={optionsError} />
            {optionsError && (
              <button
                type="button"
                onClick={() =>
                  void Promise.all(
                    optionQueries.map((query) => query.refetch()),
                  )
                }
              >
                重新读取比较设置
              </button>
            )}
            <form
              id="comparison-rules"
              aria-busy={pending}
              onSubmit={(e) => {
                e.preventDefault();
                if (
                  rulesError ||
                  invalidTask ||
                  sourceError ||
                  sourcesPending ||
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
              <ComparisonRules
                rules={rules}
                catalogs={catalogs}
                allowed={(params.get("allowed_changes") || "")
                  .split(",")
                  .map((name) => name.trim())
                  .filter(Boolean)}
                onAllowed={(names) =>
                  change("allowed_changes", names.join(","))
                }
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
                  {!missingTrial && readiness}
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
                    aria-describedby="comparison-readiness"
                    aria-busy={pending}
                    disabled={
                      pending ||
                      !!rulesError ||
                      !baseline ||
                      !candidate ||
                      baseline === candidate ||
                      !!sourceError ||
                      invalidTask ||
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
        </section>
      )}
      {pending && (
        <div role="status" className="notice">
          正在核对条件并比较指标…
        </div>
      )}
      <ErrorMessage error={error} />
      {data && (
        <>
          <div
            ref={conclusion}
            role="region"
            aria-label="比较结论"
            tabIndex={-1}
            className={`notice ${data.directly_comparable ? "success" : "warning"}`}
          >
            <h2>比较结论</h2>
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
            {[
              {
                title: "时延",
                rows: data.metrics.filter((row) =>
                  ["ttft", "itl", "tpot", "e2e"].includes(text(row.metric)),
                ),
              },
              {
                title: "吞吐与速率",
                rows: data.metrics.filter((row) =>
                  /throughput|_rate$/.test(text(row.metric)),
                ),
              },
              {
                title: "其他指标",
                rows: data.metrics.filter(
                  (row) =>
                    !["ttft", "itl", "tpot", "e2e"].includes(
                      text(row.metric),
                    ) && !/throughput|_rate$/.test(text(row.metric)),
                ),
              },
            ]
              .filter((group) => group.rows.length)
              .map((group) => (
                <section
                  className="compare-metric-group"
                  key={group.title}
                  aria-label={group.title}
                >
                  <h3>{group.title}</h3>
                  <Table
                    rows={group.rows}
                    label={group.title + "对比"}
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
                </section>
              ))}
            {!data.metrics.length && (
              <p className="empty">
                此比较尚无指标记录。请调整比较指标后重试。
              </p>
            )}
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
      {ids.length === 2 && !sourceError && !invalidTask && (
        <details className="compare-explore">
          <summary>按目标负载查看轮次分布</summary>
          {sourcesPending ? (
            <div className="empty" role="status">
              正在加载所选任务的最终统计…
            </div>
          ) : (
            <MultiRunCharts runs={chartRuns} />
          )}
        </details>
      )}
    </div>
  );
}
