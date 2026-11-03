import { useEffect, useId, useRef, useState } from "react";
import {
  Link,
  useLocation,
  useNavigate,
  useSearchParams,
} from "react-router-dom";
import {
  useMutation,
  useMutationState,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api, text, useRefresh, type Row, type Settings } from "../api";
import { Json, Panel } from "../components";
import ControlPreview, { type ConfigSummary } from "../ControlPreview";
import ScenarioImport from "../ScenarioImport";
import { notify } from "../operation-feedback";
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

type ControlAction = {
  endpoint: "start" | "cancel";
  body: { config: string } | { id: string };
  target: string;
};

const CONTROL_ACTION_KEY = ["control-action"] as const;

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
  const [params, setParams] = useSearchParams();
  const config = params.get("config") || "";
  const location = useLocation();
  const navigate = useNavigate();
  const scope = useRef({ config, path: location.pathname, version: 0 });
  // Abandon this visit's follow-up even if the user later returns to the same config.
  if (
    scope.current.config !== config ||
    scope.current.path !== location.pathname
  ) {
    scope.current = {
      config,
      path: location.pathname,
      version: scope.current.version + 1,
    };
  }
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const startScope = useRef<number | null>(null);
  const [following, setFollowing] = useState<{
    id: string;
    version: number;
    stopped?: boolean;
  } | null>(null);
  function selectConfig(value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set("config", value);
    else next.delete("config");
    setParams(next);
  }
  const [cancelTarget, setCancelTarget] = useState<string | null>(null);
  const cancelButtons = useRef(new Map<string, HTMLButtonElement>());
  const cancellationReturn = useRef<string | null>(null);
  const actionFeedback = useRef<HTMLDivElement>(null);
  const actionInFlight = useRef(false);
  const operationId = useId();
  function dismissCancellation(id: string) {
    setCancelTarget(null);
    cancelButtons.current.get(id)?.focus();
  }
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
    mutationKey: CONTROL_ACTION_KEY,
    retry: false,
    mutationFn: ({ endpoint, body }: ControlAction) =>
      api<Record<string, unknown>>("/api/control/" + endpoint, undefined, body),
    onMutate: (request) => ({
      toastId: notify.loading(
        request.endpoint === "start"
          ? "正在提交启动请求…"
          : "正在提交取消请求…",
        { id: operationId, description: request.target },
      ),
    }),
    onSuccess: (data, request, context) => {
      if (
        request.endpoint === "start" &&
        mounted.current &&
        startScope.current === scope.current.version &&
        typeof data.id === "string" &&
        data.id
      ) {
        setFollowing({ id: data.id, version: scope.current.version });
      }
      notify.success(
        request.endpoint === "start" ? "启动请求已受理" : "取消请求已提交",
        {
          id: context?.toastId,
          description:
            request.endpoint === "start"
              ? `${request.target} · 进程 ${text(data.id)}。测试状态与结果请查看启动记录。`
              : `${request.target}。已经产生的结果仍可查看，最终状态请查看测试记录。`,
        },
      );
      void client.invalidateQueries({
        queryKey: ["api", "/api/control/jobs"],
      });
    },
    onError: (error, request, context) => {
      notify.error(
        request.endpoint === "start" ? "未能确认启动请求" : "未能确认取消请求",
        {
          id: context?.toastId,
          description: `${request.target}：${CONTROL_REASONS[error.message.trim()] ?? error.message} 请核对启动记录后重试。`,
        },
      );
    },
    onSettled: () => {
      actionInFlight.current = false;
    },
  });
  const pendingActions = useMutationState({
    filters: { mutationKey: CONTROL_ACTION_KEY, status: "pending" },
    select: (mutation) => mutation.state.variables as ControlAction,
  });
  const pendingAction =
    pendingActions.at(-1) ?? (action.isPending ? action.variables : undefined);
  const actionPending = action.isPending || !!pendingAction;
  function submitAction(request: ControlAction) {
    if (
      actionInFlight.current ||
      client.isMutating({ mutationKey: CONTROL_ACTION_KEY }) > 0
    )
      return;
    actionInFlight.current = true;
    if (request.endpoint === "start") {
      startScope.current = scope.current.version;
      setFollowing(null);
    }
    action.mutate(request);
  }
  useEffect(() => {
    if (actionPending || !cancellationReturn.current) return;
    const button = cancelButtons.current.get(cancellationReturn.current);
    (button ?? actionFeedback.current)?.focus();
    cancellationReturn.current = null;
  }, [actionPending]);
  useRefresh(enabled, "control");
  const accepted = !!following && following.version === scope.current.version;
  const currentJob = accepted
    ? jobs.data?.jobs.find((job) => job.id === following.id)
    : undefined;
  useEffect(() => {
    if (!accepted || following.stopped) return;
    if (currentJob?.process_state === "exited" && !currentJob.run_id) {
      setFollowing({ ...following, stopped: true });
      return;
    }
    if (typeof currentJob?.run_id !== "string" || !currentJob.run_id) return;
    setFollowing(null);
    navigate(`/runs/${encodeURIComponent(currentJob.run_id)}`);
  }, [
    accepted,
    following,
    currentJob?.process_state,
    currentJob?.run_id,
    navigate,
  ]);
  const summaryReady = !!preview.data && !preview.error && !preview.isFetching;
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
          <div ref={actionFeedback} tabIndex={-1}>
            {pendingAction && (
              <p role="status" className="notice">
                正在等待{pendingAction.endpoint === "start" ? "启动" : "取消"}
                请求确认：{pendingAction.target}
                。确认前暂不可再次启动或取消测试。
              </p>
            )}
            {action.error && (
              <>
                <p className="muted">操作对象：{action.variables?.target}</p>
                <ControlError error={action.error} />
              </>
            )}
            {action.isSuccess && action.data && (
              <div className="notice">
                <Link to="/runs">浏览测试结果</Link>
                <details>
                  <summary>查看操作详情</summary>
                  <p>{action.variables?.target}</p>
                  <Json value={action.data} />
                </details>
              </div>
            )}
            {accepted && (
              <div
                role={following.stopped ? "alert" : "status"}
                className="notice control-preparing"
              >
                <strong>
                  {following.stopped
                    ? currentJob?.run_id
                      ? "准备已停止，可手动查看已产生的结果。"
                      : "准备已停止，未产生可读取的结果。"
                    : "启动已受理，正在准备测试…"}
                </strong>
                <p>
                  进程：{following.id}。
                  {following.stopped
                    ? "请查看下方启动记录后，再决定是否重新启动。"
                    : "正式结果可读取后，将进入本次测试详情。"}
                </p>
              </div>
            )}
          </div>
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
                选择已有场景，或在下方导入 YAML。
                <Link to="/settings?tab=scenarios">管理场景</Link>
              </p>
              {configs.data?.configs.length === 0 && (
                <p className="notice">暂无可用配置，可在下方导入 YAML。</p>
              )}
              <form
                className="control-start-form"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (
                    actionPending ||
                    !config ||
                    !preview.data ||
                    preview.error ||
                    preview.isFetching
                  )
                    return;
                  submitAction({
                    endpoint: "start",
                    body: { config },
                    target: config,
                  });
                }}
              >
                <label>
                  测试配置
                  <select
                    required
                    value={config}
                    onChange={(e) => selectConfig(e.target.value)}
                  >
                    <option value="">请选择测试配置</option>
                    {config && !configs.data?.configs.includes(config) && (
                      <option value={config}>{config}</option>
                    )}
                    {configs.data?.configs.map((c) => (
                      <option key={c}>{c}</option>
                    ))}
                  </select>
                </label>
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
                <div className="control-start-action">
                  <p className="muted">
                    {summaryReady
                      ? "确认以上参数后启动测试。"
                      : "选择配置并读取摘要后即可启动。"}
                  </p>
                  <button
                    className="primary"
                    disabled={
                      actionPending ||
                      !config ||
                      !preview.data ||
                      !!preview.error ||
                      preview.isFetching
                    }
                  >
                    {actionPending
                      ? pendingAction?.endpoint === "start"
                        ? "正在启动…"
                        : "等待操作确认…"
                      : "启动测试"}
                  </button>
                </div>
              </form>
              <ScenarioImport
                key={config}
                enabled={enabled}
                onImported={selectConfig}
              />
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
                              type="button"
                              disabled={actionPending}
                              ref={(element) => {
                                if (element)
                                  cancelButtons.current.set(
                                    text(r.id),
                                    element,
                                  );
                                else cancelButtons.current.delete(text(r.id));
                              }}
                              aria-expanded={cancelTarget === text(r.id)}
                              onClick={() => {
                                setCancelTarget(text(r.id));
                              }}
                            >
                              取消测试
                            </button>
                          )}
                        </div>
                        {cancelTarget === text(r.id) &&
                          r.process_state === "running" && (
                            <div
                              className="control-cancel-confirmation"
                              role="group"
                              aria-label={`取消 ${text(r.config)}`}
                              onKeyDown={(event) => {
                                if (event.key === "Escape") {
                                  event.preventDefault();
                                  dismissCancellation(text(r.id));
                                }
                              }}
                            >
                              <strong>取消 {text(r.config)}？</strong>
                              <p>
                                进程：{text(r.id)}
                                {typeof r.run_id === "string"
                                  ? ` · 任务：${r.run_id}`
                                  : ""}
                                。取消后，已经产生的结果仍可查看。
                              </p>
                              <div className="toolbar">
                                <button
                                  type="button"
                                  autoFocus
                                  onClick={() =>
                                    dismissCancellation(text(r.id))
                                  }
                                >
                                  继续运行
                                </button>
                                <button
                                  type="button"
                                  disabled={actionPending}
                                  onClick={() => {
                                    if (actionInFlight.current) return;
                                    setCancelTarget(null);
                                    cancellationReturn.current = text(r.id);
                                    submitAction({
                                      endpoint: "cancel",
                                      body: { id: text(r.id) },
                                      target: `${text(r.config)} · 进程 ${text(r.id)}`,
                                    });
                                  }}
                                >
                                  确认取消
                                </button>
                              </div>
                            </div>
                          )}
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
