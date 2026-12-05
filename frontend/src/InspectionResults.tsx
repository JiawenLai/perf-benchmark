import { useState } from "react";
import { numeric, path, text, useRead, type Row } from "./api";
import { ErrorMessage, Table } from "./components";

const workerStates: Record<string, string> = {
  running: "检查中",
  read_failed: "检查结果读取失败",
  finished: "检查已结束",
  startup_failed: "检查启动失败",
  sidecar_failed: "检查进程不可用",
  acknowledgement_failed: "正文提交确认失败",
  drain_timeout: "检查排空超时",
  interrupted: "检查已随任务提前停止",
};

function percent(value: unknown) {
  const number = numeric(value);
  return number === null
    ? "未知"
    : number.toLocaleString("zh-CN", {
        style: "percent",
        maximumFractionDigits: 2,
      });
}

export default function InspectionResults({
  id,
  trial,
}: {
  id: string;
  trial?: string;
}) {
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const summary = useRead(path(id, "inspection-summary", { trial }));
  const page = useRead(
    path(id, "inspections", { trial, offset, limit: 25 }),
    open,
  );
  const row = summary.data?.items?.[0];
  if (summary.error) return <ErrorMessage error={summary.error} />;
  if (!row) return <p role="status">正在读取回复检查汇总…</p>;
  const source = (row.source_coverage || {}) as Row;
  if (row.availability === "disabled" && !Object.keys(source).length)
    return <p>回复检查未启用</p>;
  const issue =
    row.issue_count ??
    {
      waiting: "等待判定",
      no_auto_decisions: "无自动判定",
      disabled: "未启用",
    }[String(row.availability)] ??
    "数据不可用";
  const metrics = [
    ["已记录 Attempt", row.recorded_attempts],
    ["应检查 Attempt", row.expected_attempts],
    ["已关联判定", row.matched_count],
    ["已保存正文", source.saved],
    ["自动通过", row.pass_count],
    ["异常回复", issue],
    ["自动判定", row.auto_count],
    ["待人工复核", row.review_count],
    ["检查错误", row.error_count],
    ["不完整", row.incomplete_count],
    ["不适用", row.not_applicable_count],
    ["未匹配", row.unmatched_count],
    ["缺少关联身份", source.unmatched],
    ["容量拒绝", source.rejected_capacity],
    ["判定冲突", row.conflict_count],
    ["尚未提交", source.uncommitted],
    ["自动问题率", percent(row.issue_rate)],
    ["检查覆盖率", percent(row.coverage)],
  ];
  return (
    <section aria-label="回复检查结果">
      <p role="status">
        {row.availability === "disabled"
          ? "回复检查未启用"
          : (workerStates[String(row.worker_state)] ?? "检查状态未知")}
      </p>
      <dl className="inspection-counts">
        {metrics.map(([label, value]) => (
          <div key={String(label)}>
            <dt>{String(label)}</dt>
            <dd>{value == null ? "未知" : text(value)}</dd>
          </div>
        ))}
      </dl>
      <p className="muted">
        自动问题率的分母为自动通过数与异常回复数之和。网关采样范围未知时，应检查数与覆盖率均显示未知。正文保存与容量计数按
        Run 记录。
      </p>
      {(numeric(row.matched_count) ?? numeric(row.auto_count) ?? 0) > 0 ? (
        <details onToggle={(e) => setOpen(e.currentTarget.open)}>
          <summary>查看已提交的判定</summary>
          {open && (
            <>
              <ErrorMessage error={page.error} />
              {page.data && (
                <>
                  <Table
                    label="回复检查判定"
                    rows={page.data.items ?? []}
                    columns={[
                      "id",
                      "trial_id",
                      "turn_id",
                      "attempt_no",
                      "status",
                      "has_issue",
                      "confidence",
                      "threshold",
                      "modelid",
                      "reason",
                    ]}
                  />
                  {(page.data.total ?? 0) > 25 && (
                    <nav aria-label="判定分页">
                      <button
                        disabled={offset === 0}
                        onClick={() => setOffset(offset - 25)}
                      >
                        上一页
                      </button>
                      <span>
                        {offset + 1}–{Math.min(offset + 25, page.data.total!)} /{" "}
                        {page.data.total}
                      </span>
                      <button
                        disabled={offset + 25 >= page.data.total!}
                        onClick={() => setOffset(offset + 25)}
                      >
                        下一页
                      </button>
                    </nav>
                  )}
                </>
              )}
            </>
          )}
        </details>
      ) : null}
    </section>
  );
}
