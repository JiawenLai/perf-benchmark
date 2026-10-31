import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, text, useRefresh, type Row, type Settings } from "../api";
import { Json, Panel } from "../components";
import ControlPreview, { type ConfigSummary } from "../ControlPreview";
import "../control.css";
import "../platform/setup-pages.css";

const CONTROL_REASONS: Record<string, string> = {
  "result root is not writable": "结果目录不可写，测试没有启动。",
  "cannot execute perf-benchmark CLI": "无法执行测试命令，测试没有启动。",
  "config root is not readable": "配置目录不可读，无法列出或启动测试。",
  "config root does not exist": "配置目录不存在，无法从网页启动测试。",
  "config root is not a directory": "配置目录无效，无法从网页启动测试。",
  "result root does not exist": "结果目录不存在，测试没有启动。",
  "result root is not a directory": "结果目录无效，测试没有启动。",
  "local running process limit reached":
    "同时运行的测试已达上限，没有启动新的测试。",
  "select an existing YAML inside config root": "请选择配置目录中已有的 YAML。",
  "start requires config filename": "请选择一个测试配置后再启动。",
  "cannot read config summary":
    "配置摘要无法读取，请检查所选 YAML 的格式和访问权限。",
};

function ControlError({ error }: { error: Error | null }) {
  if (!error) return null;
  const raw = error.message.trim();
  const summary = CONTROL_REASONS[raw] ?? (raw || "操作没有成功。");
  return (
    <div role="alert" className="notice error">
      <strong>{summary}</strong>
      {summary !== raw && raw && (
        <details>
          <summary>查看错误详情</summary>
          {raw}
        </details>
      )}
    </div>
  );
}

export default function Control({ settings }: { settings?: Settings }) {
  const client = useQueryClient();
  const [params] = useSearchParams();
  const [config, setConfig] = useState(params.get("config") || "");
  const enabled = !!settings?.control_enabled;
  const configs = useQuery({
    queryKey: ["api", "/api/control/configs"],
    queryFn: ({ signal }) =>
      api<{ configs: string[] }>("/api/control/configs", signal),
    enabled,
  });
  const jobs = useQuery({
    queryKey: ["api", "/api/control/jobs"],
    queryFn: ({ signal }) => api<{ jobs: Row[] }>("/api/control/jobs", signal),
    enabled,
  });
  const previewPath =
    "/api/control/config?" + new URLSearchParams({ name: config });
  const preview = useQuery({
    queryKey: ["api", previewPath],
    queryFn: ({ signal }) => api<ConfigSummary>(previewPath, signal),
    enabled: enabled && !!config,
  });
  const action = useMutation({
    mutationFn: ({ endpoint, body }: { endpoint: string; body: unknown }) =>
      api<Record<string, unknown>>("/api/control/" + endpoint, undefined, body),
    onSuccess: () =>
      client.invalidateQueries({ queryKey: ["api", "/api/control/jobs"] }),
  });
  useRefresh(enabled, "control");
  const summaryReady = !!preview.data && !preview.error && !preview.isFetching;
  const accepted =
    action.isSuccess &&
    action.variables?.endpoint === "start" &&
    (action.variables.body as { config?: string }).config === config;
  const currentStep = !enabled ? -1 : accepted ? 2 : summaryReady ? 1 : 0;
  const steps = [
    {
      label: "选择配置",
      detail: config ? "已选择场景，读取配置摘要" : "从已有场景开始",
    },
    {
      label: "核对参数",
      detail: summaryReady
        ? "核对模型、协议和负载后启动"
        : "选择配置后查看显式设置",
    },
    {
      label: "启动并查看结果",
      detail: accepted ? "正在等待正式结果" : "由你确认启动，任务持续运行",
    },
  ];
  return (
    <div className="control-workspace setup-page">
      <header className="page-head setup-page-head">
        <h1>启动测试</h1>
        <p className="muted">选择配置，核对模型、协议与负载后启动。</p>
      </header>
      <ol className="control-steps" aria-label="启动步骤">
        {steps.map((step, index) => (
          <li
            key={step.label}
            data-state={
              index < currentStep
                ? "done"
                : index === currentStep
                  ? "current"
                  : "waiting"
            }
            aria-current={index === currentStep ? "step" : undefined}
          >
            <span aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>
            <div>
              <strong>{step.label}</strong>
              <p>{step.detail}</p>
            </div>
          </li>
        ))}
      </ol>
      {!enabled ? (
        <Panel title="当前为只读查看">
          <p>
            当前服务仅开放结果查看，无法在此启动或取消测试。你可以查看测试结果、请求明细和结果对比。
          </p>
          <p className="muted">
            如需从网页启动测试，请联系管理员添加测试配置并开放启动功能。
          </p>
          <Link to="/runs">浏览测试结果</Link>
        </Panel>
      ) : (
        <>
          <div className="notice">
            测试启动后，关闭网页仍会继续运行。取消测试后，已经产生的结果仍可查看。
          </div>
          <ControlError error={configs.error ?? null} />
          <ControlError error={jobs.error ?? null} />
          <ControlError error={action.error ?? null} />
          {action.isSuccess && action.data && (
            <div role="status" className="notice success">
              {action.variables?.endpoint === "cancel"
                ? "取消请求已处理，请查看下方测试状态。"
                : "启动请求已受理，正在等待结果。请查看下方测试状态。"}
              <details>
                <summary>查看操作详情</summary>
                <Json value={action.data} />
              </details>
            </div>
          )}
          <div className="control-layout">
            <Panel
              title="选择测试配置"
              aside={
                <span
                  className="control-config-state"
                  data-ready={summaryReady}
                >
                  {!config
                    ? "等待选择"
                    : preview.isFetching
                      ? "正在读取"
                      : preview.error
                        ? "配置不可用"
                        : summaryReady
                          ? "摘要就绪"
                          : "等待读取"}
                </span>
              }
            >
              <p className="muted">
                选择已保存的场景，或到<Link to="/settings">设置</Link>上传
                YAML。
              </p>
              {configs.data?.configs.length === 0 && (
                <p className="notice">
                  暂无可用配置，可在设置的场景页上传 YAML。
                </p>
              )}
              <form
                className="toolbar control-start-form"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (
                    !config ||
                    !preview.data ||
                    preview.error ||
                    preview.isFetching
                  )
                    return;
                  action.mutate({ endpoint: "start", body: { config } });
                }}
              >
                <label>
                  测试配置
                  <select
                    required
                    value={config}
                    onChange={(e) => setConfig(e.target.value)}
                  >
                    <option value="">请选择测试配置</option>
                    {configs.data?.configs.map((c) => (
                      <option key={c}>{c}</option>
                    ))}
                  </select>
                </label>
                <button
                  className="primary"
                  disabled={
                    action.isPending ||
                    !config ||
                    !preview.data ||
                    !!preview.error ||
                    preview.isFetching
                  }
                >
                  {action.isPending && action.variables?.endpoint === "start"
                    ? "正在启动…"
                    : "启动测试"}
                </button>
              </form>
              {config && <ControlError error={preview.error} />}
              {config && preview.isPending && (
                <p role="status" className="muted">
                  正在读取配置摘要…
                </p>
              )}
              {config && preview.data && !preview.error && (
                <div className="control-selected-config" key={config}>
                  <ControlPreview summary={preview.data} />
                </div>
              )}
            </Panel>
            <Panel
              title="已启动的测试"
              aside={
                jobs.data && (
                  <span className="control-job-count">
                    {jobs.data.jobs.length} 项记录
                  </span>
                )
              }
            >
              <p className="muted">
                结果开始保存后，可进入结果页查看测试进度与结论。
              </p>
              {jobs.data &&
                (jobs.data.jobs.length === 0 ? (
                  <div className="empty control-job-empty">
                    <p>还没有从当前页面启动的测试。</p>
                    <small>
                      启动请求被受理后，状态与结果入口会出现在这里。
                    </small>
                  </div>
                ) : (
                  <ul className="control-jobs">
                    {jobs.data.jobs.map((r) => (
                      <li key={text(r.id)}>
                        <div>
                          <strong>{text(r.config)}</strong>
                          <p className="muted">
                            {typeof r.run_id === "string"
                              ? "结果已开始保存，请到结果页查看测试状态。"
                              : r.process_state === "running"
                                ? "正在等待结果…"
                                : "启动进程已停止，尚无可读取的结果。"}
                          </p>
                        </div>
                        <div className="toolbar">
                          {typeof r.run_id === "string" && (
                            <Link
                              to={`/runs/${encodeURIComponent(text(r.run_id))}`}
                            >
                              查看测试结果
                            </Link>
                          )}
                          {r.process_state === "running" && (
                            <button
                              disabled={action.isPending}
                              onClick={() => {
                                action.mutate({
                                  endpoint: "cancel",
                                  body: { id: r.id },
                                });
                              }}
                            >
                              取消测试
                            </button>
                          )}
                        </div>
                      </li>
                    ))}
                  </ul>
                ))}
              <details>
                <summary>查看启动记录与运行详情</summary>
                <p className="muted">
                  启动返回的 id 是进程句柄，正式结果的 run_id 是测试任务编号。
                  退出码用于排查启动程序，不能代替正式测试结果。关闭控制服务会取消它启动的测试并等待结果保存；服务重启后不会重新接管之前的进程。
                </p>
                <Json value={jobs.data?.jobs ?? []} />
              </details>
            </Panel>
          </div>
        </>
      )}
    </div>
  );
}
