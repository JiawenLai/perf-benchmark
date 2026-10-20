import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, text, useRefresh, type Row, type Settings } from "../api";
import { Json, Panel, Table } from "../components";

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
  const [config, setConfig] = useState("");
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
  const action = useMutation({
    mutationFn: ({ endpoint, body }: { endpoint: string; body: unknown }) =>
      api<Record<string, unknown>>("/api/control/" + endpoint, undefined, body),
    onSuccess: () =>
      client.invalidateQueries({ queryKey: ["api", "/api/control/jobs"] }),
  });
  useRefresh(enabled, "control");
  return (
    <>
      <header className="page-head">
        <div>
          <div className="eyebrow">开始一次性能测试</div>
          <h1>启动测试</h1>
        </div>
      </header>
      {!enabled ? (
        <Panel title="当前为只读查看">
          <p>
            当前部署没有开放网页启动或取消测试，不能从这里开跑。未设置
            config-root
            时，结果目录即使可写也不会启动测试。仍可查看测试结果、请求明细和结果比较。
          </p>
          <p className="muted">
            如需从网页启动测试，请联系管理员准备测试配置并开启网页启动功能。标准
            Docker 默认保持只读；网页起 Run 须显式使用文档中的 web-start 路径。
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
            <div role="status" className="notice">
              {action.variables?.endpoint === "cancel"
                ? "取消请求已处理，请查看下方测试状态。"
                : "启动请求已处理。返回的 id 是进程句柄，不是测试任务编号。请查看下方测试列表。"}
              <details>
                <summary>查看操作详情</summary>
                <Json value={action.data} />
              </details>
            </div>
          )}
          <Panel title="选择测试配置">
            <p className="muted">
              配置由管理员提前准备，例如模型地址、请求数量和并发设置。
            </p>
            {configs.data?.configs.length === 0 && (
              <p className="notice">暂无可用配置，请联系管理员添加测试配置。</p>
            )}
            <form
              className="toolbar"
              onSubmit={(e) => {
                e.preventDefault();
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
              <button className="primary" disabled={action.isPending}>
                启动测试
              </button>
            </form>
          </Panel>
          <Panel title="已启动的测试">
            <p className="muted">
              这里显示当前工作台启动的测试。启动返回的 id
              是进程句柄，不是测试任务编号。结果开始保存后才会出现
              run_id，并可点「查看测试结果」进入
              #/runs/该编号。测试是否成功、是否已取消，请以结果页为准。
            </p>
            {jobs.data &&
              (jobs.data.jobs.length === 0 ? (
                <div className="empty">还没有从当前页面启动的测试。</div>
              ) : (
                <Table
                  rows={jobs.data.jobs}
                  columns={["config", "process_state"]}
                  action={(r) => (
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
                  )}
                />
              ))}
            <details>
              <summary>查看启动记录与运行详情</summary>
              <p className="muted">
                退出码用于排查启动程序，不能代替正式测试结果。关闭控制服务会取消它启动的测试并等待结果保存；服务重启后不会重新接管之前的进程。
              </p>
              <Json value={jobs.data?.jobs ?? []} />
            </details>
          </Panel>
        </>
      )}
    </>
  );
}
