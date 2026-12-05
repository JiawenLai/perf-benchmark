import { useState } from "react";
import type { Settings } from "./api";
import {
  engineMetricsField,
  engineMetricsHint,
  monitorLabels,
  readMonitorPreferences,
  saveMonitorTargets,
} from "./monitor-targets";
import { notify } from "./operation-feedback";

function health(available?: boolean) {
  if (available === undefined) return "未探测";
  return available ? "可用" : "不可达";
}

export default function MonitorPreferences({
  settings,
}: {
  settings?: Settings;
}) {
  const [{ targets, needsReview }, setPreferences] = useState(
    readMonitorPreferences,
  );
  const [error, setError] = useState("");
  return (
    <section className="asset-workspace monitor-preferences">
      <header>
        <h2>监控配置</h2>
        <p>
          默认采集地址保存在本浏览器。新建测试时，支持服务监控的场景会自动填入这些地址，每次测试都可以修改或清空。
        </p>
      </header>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          try {
            setPreferences({
              targets: saveMonitorTargets(targets),
              needsReview: false,
            });
            setError("");
            notify.success("默认采集地址已保存");
          } catch (cause) {
            setError(cause instanceof Error ? cause.message : "保存失败");
          }
        }}
      >
        {Object.entries(monitorLabels).map(([field, label]) => (
          <div key={field}>
            <label htmlFor={field}>{label}</label>
            <textarea
              id={field}
              aria-describedby={
                field === engineMetricsField ? "engine-metrics-hint" : undefined
              }
              rows={2}
              spellCheck={false}
              placeholder="每行一个 HTTP(S) 地址"
              value={targets[field] ?? ""}
              onChange={(event) => {
                setPreferences({
                  targets: { ...targets, [field]: event.target.value },
                  needsReview,
                });
                setError("");
              }}
            />
            {field === engineMetricsField && (
              <small id="engine-metrics-hint">{engineMetricsHint}</small>
            )}
          </div>
        ))}
        {(error || needsReview) && (
          <p role="alert">
            {error || "部分已保存的监控地址无效，请重新填写并保存。"}
          </p>
        )}
        <button type="submit" className="primary">
          保存默认采集地址
        </button>
      </form>
      <h3>诊断服务</h3>
      {settings ? (
        <dl>
          <dt>Grafana 看板</dt>
          <dd>
            {settings.grafana_url
              ? `${settings.grafana_url} · ${health(settings.grafana_available)}`
              : "未配置看板入口"}
          </dd>
          <dt>Tempo Trace</dt>
          <dd>{health(settings.tempo_available)}</dd>
        </dl>
      ) : (
        <p role="status">正在读取诊断服务配置…</p>
      )}
    </section>
  );
}
