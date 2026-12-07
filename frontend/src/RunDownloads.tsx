import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, terminal, type Row } from "./api";
import { ErrorMessage } from "./components";

type LaunchYaml = { text: string; truncated: boolean };

function LaunchPreview({ url }: { url: string }) {
  const yaml = useQuery({
    queryKey: ["api", url, "preview"],
    queryFn: ({ signal }) => api<LaunchYaml>(url, signal, { preview: true }),
    gcTime: 0,
    staleTime: Infinity,
  });
  return (
    <>
      <p>
        用 <code>perf-benchmark run launch.yaml</code> 重跑。文件可能包含 API
        Key， 结果会写入新的目录。
      </p>
      <ErrorMessage error={yaml.error} />
      {yaml.isPending && <p role="status">正在读取启动参数…</p>}
      {yaml.data && (
        <pre tabIndex={0} aria-label="启动 YAML 内容">
          {yaml.data.text}
        </pre>
      )}
      {yaml.data?.truncated && <p>预览已截短，下载可查看完整记录。</p>}
    </>
  );
}

export default function RunDownloads({ id, row }: { id: string; row: Row }) {
  const [preview, setPreview] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<Error | null>(null);
  const base = `api/runs/${encodeURIComponent(id)}`;
  const url = `${base}/launch.yaml`;
  const available = row.launch_available === true;
  const ready =
    row.results_ready !== false &&
    terminal(row.result_status ?? row.status) &&
    row.process_state !== "running";
  async function downloadLaunch() {
    setDownloading(true);
    setDownloadError(null);
    try {
      const { text } = await api<LaunchYaml>(url, undefined, {
        preview: false,
      });
      const href = URL.createObjectURL(
        new Blob([text], { type: "application/yaml" }),
      );
      const link = document.createElement("a");
      link.href = href;
      link.download = "launch.yaml";
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(href), 0);
    } catch (error) {
      setDownloadError(
        error instanceof Error ? error : new Error("无法下载启动 YAML。"),
      );
    } finally {
      setDownloading(false);
    }
  }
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
          <button type="button" onClick={downloadLaunch} disabled={downloading}>
            下载启动 YAML
          </button>
        )}
      </div>
      {available ? (
        <details onToggle={(event) => setPreview(event.currentTarget.open)}>
          <summary>预览本次启动参数</summary>
          {preview && <LaunchPreview url={url} />}
        </details>
      ) : (
        <p className="muted">
          此浏览器没有可用的启动
          YAML。快照供启动任务的浏览器读取，任务结束七天后清理。
        </p>
      )}
      <ErrorMessage error={downloadError} />
    </section>
  );
}
