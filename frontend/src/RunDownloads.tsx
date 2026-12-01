import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, terminal, type Row } from "./api";
import { ErrorMessage } from "./components";

export default function RunDownloads({ id, row }: { id: string; row: Row }) {
  const [preview, setPreview] = useState(false);
  const base = `api/runs/${encodeURIComponent(id)}`;
  const url = `${base}/launch.yaml?preview=1`;
  const available = row.launch_available === true;
  const ready =
    row.results_ready !== false &&
    terminal(row.result_status ?? row.status) &&
    row.process_state !== "running";
  const yaml = useQuery({
    queryKey: ["api", url],
    queryFn: ({ signal }) =>
      api<{ text: string; truncated: boolean }>(url, signal),
    enabled: available && preview,
    staleTime: Infinity,
  });
  return (
    <section aria-label="任务配置与结果导出" className="run-downloads">
      <h3>任务配置与结果导出</h3>
      <div className="run-download-links">
        {ready && (
          <a href={`${base}/trial-metrics.csv`} download>
            下载轮次指标 CSV
          </a>
        )}
        {(ready || row.report_available === true) && (
          <a href={`${base}/report.html`} download>
            下载 HTML 报告
          </a>
        )}
        {available && (
          <a href={`${base}/launch.yaml`} download>
            下载启动 YAML
          </a>
        )}
      </div>
      {available ? (
        <details onToggle={(event) => setPreview(event.currentTarget.open)}>
          <summary>预览本次启动参数</summary>
          {preview && (
            <>
              <p>记录任务启动时的公开参数。凭据、请求正文和本地路径已省略。</p>
              <ErrorMessage error={yaml.error} />
              {yaml.isPending && <p role="status">正在读取启动参数…</p>}
              {yaml.data && (
                <pre tabIndex={0} aria-label="启动 YAML 内容">
                  {yaml.data.text}
                </pre>
              )}
              {yaml.data?.truncated && <p>预览已截短，下载可查看完整记录。</p>}
            </>
          )}
        </details>
      ) : (
        <p className="muted">此任务没有保存启动 YAML。</p>
      )}
    </section>
  );
}
