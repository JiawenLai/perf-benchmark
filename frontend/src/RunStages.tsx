import { numeric, path, terminal, useRead, type Row } from "./api";
import { Updated } from "./components";
import { loadMoment } from "./load-story";
import "./run-stages.css";

const GROUPS = [
  {
    id: "prepare",
    title: "准备数据",
    stages: [
      ["loader", "加载数据"],
      ["normalization", "整理请求"],
      ["selector", "选择负载"],
    ],
  },
  {
    id: "execute",
    title: "执行测试",
    stages: [
      ["executor", "执行请求"],
      ["scheduler", "调度负载"],
    ],
  },
  {
    id: "finish",
    title: "收尾结果",
    stages: [
      ["metrics", "统计指标"],
      ["saver", "保存结果"],
      ["exporter", "导出报告"],
    ],
  },
] as const;
type Group = (typeof GROUPS)[number];
type GroupId = Group["id"];
const STAGE_TERMINAL = new Set(["completed", "failed", "cancelled"]);
const STATUS_LABELS: Record<string, string> = {
  started: "已开始",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
  not_started: "尚未开始",
  not_recorded: "尚未记录",
  partial: "部分阶段已完成",
  unknown: "状态未知",
  unfinished: "终态未记录",
};

function stageStatus(row: Row | undefined) {
  return typeof row?.status === "string" ? row.status : "not_recorded";
}

function groupStatus(group: Group, stages: Map<string, Row>, ended: boolean) {
  const statuses = group.stages.map(([name]) => stageStatus(stages.get(name)));
  if (statuses.includes("failed")) return "failed";
  if (statuses.includes("cancelled")) return "cancelled";
  if (statuses.every((value) => value === "completed")) return "completed";
  if (statuses.includes("started")) return ended ? "unfinished" : "started";
  if (statuses.includes("completed")) return "partial";
  if (statuses.every((value) => value === "not_started")) return "not_started";
  if (statuses.every((value) => value === "not_recorded"))
    return "not_recorded";
  return "unknown";
}

function currentGroup(
  run: Row,
  stages: Map<string, Row>,
  trials: Row[],
): GroupId | null {
  if (terminal(run.status)) return null;
  const status = (stage: string) => stageStatus(stages.get(stage));
  // Metrics and Saver start before request execution. Their open lifetimes do
  // not identify the narrative's finalization step.
  if (
    status("exporter") === "started" ||
    ["executor", "scheduler"].every((name) => STAGE_TERMINAL.has(status(name)))
  )
    return "finish";
  if (GROUPS[0].stages.some(([name]) => status(name) === "started"))
    return "prepare";
  if (
    status("scheduler") === "started" ||
    trials.some(
      (trial) => trial.status === "running" || trial.status === "started",
    )
  )
    return "execute";
  if (run.status === "preparing") return "prepare";
  if (status("executor") === "started" || run.status === "running")
    return "execute";
  return null;
}

function seconds(value: number) {
  return `${value.toLocaleString(undefined, { maximumSignificantDigits: 4 })} s`;
}

function duration(
  row: Row | undefined,
  state: string,
  observedAt: number | null,
) {
  if (STAGE_TERMINAL.has(state)) {
    const duration = numeric(row?.duration_s);
    return duration !== null && duration >= 0 ? seconds(duration) : null;
  }
  if (state === "started") {
    const start = numeric(row?.start_ms);
    return start !== null && observedAt !== null && observedAt >= start
      ? `已用 ${seconds((observedAt - start) / 1000)}`
      : "计时中";
  }
  return null;
}

function StageGroup({
  group,
  stages,
  current,
  ended,
  trial,
  observedAt,
}: {
  group: Group;
  stages: Map<string, Row>;
  current: boolean;
  ended: boolean;
  trial: Row | undefined;
  observedAt: number | null;
}) {
  const status = groupStatus(group, stages, ended);
  const active = current && !STAGE_TERMINAL.has(status);
  const moment =
    group.id === "execute" && trial ? loadMoment(trial) : undefined;
  const ordinal = numeric(trial?.ordinal);
  return (
    <li
      className="run-stage-group"
      data-current={active}
      data-status={status}
      aria-current={active ? "step" : undefined}
    >
      <section aria-label={`${group.title}阶段详情`}>
        <header className="run-stage-heading">
          <h3>{group.title}</h3>
          <span className="run-stage-status">
            {active ? "进行中" : STATUS_LABELS[status]}
          </span>
        </header>
        <ul className="run-stage-records">
          {group.stages.map(([name, label]) => {
            const row = stages.get(name);
            const raw = stageStatus(row);
            const state = ended && raw === "started" ? "unfinished" : raw;
            const time = duration(row, state, observedAt);
            return (
              <li key={name} data-status={state}>
                <span title={name}>{label}</span>
                <span className="run-stage-record-status" title={raw}>
                  {STATUS_LABELS[state] ?? "状态未知"}
                </span>
                <span
                  className="run-stage-duration"
                  title={time === null ? "耗时未记录" : undefined}
                >
                  {time ?? "—"}
                </span>
              </li>
            );
          })}
        </ul>
        {group.id === "execute" && trial && (
          <p className="run-stage-trial">
            {ordinal !== null
              ? `当前轮次 ${ordinal + 1}`
              : String(trial.name ?? "名称未记录")}
            {moment && moment.duration !== null && (
              <span title="计划位置"> · {moment.label}</span>
            )}
          </p>
        )}
      </section>
    </li>
  );
}

export default function RunStages({
  id,
  run,
  trials = [],
  stale = false,
  paused = false,
}: {
  id: string;
  run: Row;
  trials?: Row[];
  stale?: boolean;
  paused?: boolean;
}) {
  const result = useRead(path(id, "stages"));
  const stages = new Map(
    (result.data?.items ?? []).map((row) => [String(row.stage), row]),
  );
  const ended = terminal(run.status);
  const observedAt = numeric(result.data?.observed_at_ms);
  const current = currentGroup(run, stages, trials);
  const outdated = stale || !!result.error;
  const trial = trials.find(
    (row) => row.status === "running" || row.status === "started",
  );
  return (
    <section
      className="run-stages"
      aria-label="运行阶段"
      data-stale={outdated}
      data-paused={paused}
      data-terminal={ended}
    >
      <header className="run-stages-heading">
        <h2>运行阶段</h2>
        {result.dataUpdatedAt > 0 && !ended && (
          <Updated time={result.dataUpdatedAt} />
        )}
      </header>
      {result.isPending && !result.error && (
        <p className="run-stages-notice" role="status">
          正在读取阶段记录…
        </p>
      )}
      {outdated && (
        <p className="run-stages-notice" role="status">
          {result.data
            ? "更新失败，当前显示上次成功读取的阶段记录。"
            : "阶段数据读取失败，尚无可用记录。"}
        </p>
      )}
      {paused && <p className="run-stages-notice">自动更新已暂停。</p>}
      {!result.isPending &&
        !result.error &&
        (!stages.size ||
          [...stages.values()].every(
            (row) => stageStatus(row) === "not_recorded",
          )) && (
          <p className="run-stages-notice">
            阶段测量尚未记录；准备期间的记录可能尚未提交。
          </p>
        )}
      <ol className="run-stages-list">
        {GROUPS.map((group) => (
          <StageGroup
            key={`${id}:${group.id}`}
            group={group}
            stages={stages}
            current={current === group.id}
            ended={ended}
            trial={trial}
            observedAt={observedAt}
          />
        ))}
      </ol>
    </section>
  );
}
