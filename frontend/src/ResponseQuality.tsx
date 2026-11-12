import { path, numeric, text, useRead, type Row } from "./api";
import { ErrorMessage } from "./components";

const count = (row: Row, key: string) => numeric(row[key]) ?? 0;
const names: Record<string, string> = { rules: "规则检查", judge: "模型检查" };
const phases: Record<string, string> = {
  collecting: "采集中",
  draining: "检查收尾中",
  finished: "检查已结束",
  pending: "等待检查状态",
};

export function QualitySummaryView({
  id,
  trial,
  enabled,
}: {
  id: string;
  trial?: string;
  enabled: boolean;
}) {
  const result = useRead(path(id, "response-quality", { trial }), enabled);
  if (!enabled)
    return (
      <section className="notice" aria-label="回答质量">
        回答质量检查已关闭。
      </section>
    );
  const rows = result.data?.items ?? [];
  const state = result.data?.quality_state;
  return (
    <section className="notice" aria-label="回答质量">
      <strong>回答质量</strong> ·{" "}
      {phases[String(result.data?.phase)] ?? "状态未记录"}
      <ErrorMessage error={result.error} />
      {!result.data && !result.error && <span> · 正在读取已提交检查结果…</span>}
      {rows.length === 0 && result.data && (
        <p>尚无已提交检查配置或结果；不能推断回答通过。</p>
      )}
      {rows.map((row) => {
        const expected = count(row, "expected_count");
        const recorded = count(row, "recorded_count");
        return (
          <p key={`${text(row.checker_id)}-${text(row.config_fingerprint)}`}>
            {names[String(row.checker_id)] ?? text(row.checker_id)}：
            {expected === 0
              ? "尚无已提交 Attempt"
              : `已记录 ${recorded}/${expected}`}
            ； 完整 {count(row, "complete_count")}，通过{" "}
            {count(row, "pass_count")}， 不通过 {count(row, "fail_count")}
            ，无法判定 {count(row, "inconclusive_count")}， 不适用{" "}
            {count(row, "not_applicable_count")}，错误{" "}
            {count(row, "error_count")}， 缺失 {count(row, "missing_count")}
            ，未匹配 {count(row, "unmatched_count")}。
          </p>
        );
      })}
      {state && (count(state, "pending") > 0 || count(state, "errors") > 0) && (
        <p>
          待检查 {count(state, "pending")}；处理错误 {count(state, "errors")}
          。上述计数独立于 HTTP 成功和性能指标。
        </p>
      )}
      <small>
        检查覆盖率按已提交 Attempt ×
        已启用检查器计算；质量不通过不会改写请求状态。
      </small>
    </section>
  );
}

export function QualityTurnView({
  id,
  turn,
  enabled,
}: {
  id: string;
  turn: string;
  enabled: boolean;
}) {
  const result = useRead(
    path(id, "response-quality-details", {
      turn_id: turn,
      page_size: 50,
    }),
    enabled,
  );
  if (!enabled) return <p className="muted">回答质量检查已关闭。</p>;
  return (
    <section aria-label="本请求回答质量">
      <h3>回答质量检查</h3>
      <ErrorMessage error={result.error} />
      {result.isPending && !result.error && <p>正在读取检查记录…</p>}
      {result.data && (result.data.items?.length ?? 0) === 0 && (
        <p>本请求尚无已提交检查记录；不能推断回答通过。</p>
      )}
      {(result.data?.items ?? []).map((row) => (
        <p key={`${text(row.attempt_no)}-${text(row.checker_id)}`}>
          第 {text(row.attempt_no)} 次执行 ·{" "}
          {names[String(row.checker_id)] ?? text(row.checker_id)}：
          {text(row.status)} · {row.complete ? "完整" : "不完整"} ·
          {text(row.checked_chars)}/{text(row.input_chars)} 字符
          {Array.isArray(row.reason_codes) &&
            row.reason_codes.length > 0 &&
            ` · 原因 ${row.reason_codes.join("、")}`}
          {row.matched === false && " · 未匹配到已提交 Attempt"}
        </p>
      ))}
      {numeric(result.data?.total) != null &&
        Number(result.data?.total) > 50 && (
          <p>当前仅显示前 50 条；可用结果 API 分页核对全部检查记录。</p>
        )}
    </section>
  );
}
