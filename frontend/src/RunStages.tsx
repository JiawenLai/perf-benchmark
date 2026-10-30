import { useState } from "react";
import * as Collapsible from "@radix-ui/react-collapsible";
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
  started: "生命周期已开始",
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

function duration(row: Row | undefined) {
  const value = numeric(row?.duration_s);
  return STAGE_TERMINAL.has(stageStatus(row)) && value !== null && value >= 0
    ? `${value.toLocaleString(undefined, { maximumSignificantDigits: 4 })} s`
    : "耗时未记录";
}

function StageGroup({
  group,
  stages,
  current,
  ended,
  trial,
  compact,
}: {
  group: Group;
  stages: Map<string, Row>;
  current: boolean;
  ended: boolean;
  trial: Row | undefined;
  compact: boolean;
}) {
  const status = groupStatus(group, stages, ended);
  const active = current && !STAGE_TERMINAL.has(status);
  const [manualOpen, setManualOpen] = useState<boolean>();
  const open =
    manualOpen ?? (!compact && (status === "failed" || status === "cancelled"));
  const moment =
    group.id === "execute" && trial ? loadMoment(trial) : undefined;
  const ordinal = numeric(trial?.ordinal);
  return (
    <li className="run-stage-group" data-current={active} data-status={status}>
      <Collapsible.Root open={open} onOpenChange={setManualOpen}>
        <Collapsible.Trigger
          className="run-stage-trigger"
          aria-label={group.title}
        >
          <span className="run-stage-marker" aria-hidden="true">
            {status === "completed"
              ? "✓"
              : status === "failed"
                ? "!"
                : status === "cancelled"
                  ? "−"
                  : "·"}
          </span>
          <span className="run-stage-label">{group.title}</span>
          <span className="run-stage-status">
            {active ? "进行中" : STATUS_LABELS[status]}
          </span>
          <span className="run-stage-chevron" aria-hidden="true">
            ⌄
          </span>
        </Collapsible.Trigger>
        <Collapsible.Content
          className="run-stage-content"
          role="region"
          aria-label={`${group.title}阶段详情`}
        >
          <div className="run-stage-content-inner">
            {group.id === "execute" && trial && (
              <p className="run-stage-trial">
                当前轮次：
                {ordinal !== null
                  ? `轮次 ${ordinal + 1}`
                  : String(trial.name ?? "名称未记录")}
                {moment && moment.duration !== null && (
                  <span>计划位置：{moment.label}</span>
                )}
              </p>
            )}
            <ul className="run-stage-records">
              {group.stages.map(([name, label]) => {
                const row = stages.get(name);
                const raw = stageStatus(row);
                const state = ended && raw === "started" ? "unfinished" : raw;
                return (
                  <li key={name} data-status={state}>
                    <span className="run-stage-record-label" title={name}>
                      {label}
                    </span>
                    <span className="run-stage-record-status" title={raw}>
                      {STATUS_LABELS[state] ?? "状态未知"}
                    </span>
                    <span className="run-stage-duration">{duration(row)}</span>
                  </li>
                );
              })}
            </ul>
          </div>
        </Collapsible.Content>
      </Collapsible.Root>
    </li>
  );
}

export default function RunStages({
  id,
  run,
  trials = [],
  stale = false,
  paused = false,
  compact = false,
}: {
  id: string;
  run: Row;
  trials?: Row[];
  stale?: boolean;
  paused?: boolean;
  compact?: boolean;
}) {
  const result = useRead(path(id, "stages"));
  const stages = new Map(
    (result.data?.items ?? []).map((row) => [String(row.stage), row]),
  );
  const ended = terminal(run.status);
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
      data-compact={compact}
    >
      <header className="run-stages-heading">
        <h2>运行阶段</h2>
        <details className="run-stages-help">
          <summary>口径说明</summary>
          <p className="run-stages-note">
            已提交的生命周期记录可重叠，分组不表示串行执行；阶段耗时不能相加。
          </p>
        </details>
        <Updated time={result.dataUpdatedAt} stale={outdated} />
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
      {paused && (
        <p className="run-stages-notice">自动更新已暂停，阶段动画已停止。</p>
      )}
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
            compact={compact}
          />
        ))}
      </ol>
    </section>
  );
}
