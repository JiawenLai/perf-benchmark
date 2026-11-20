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
import TaskStatus, { TaskStatusFilter } from "../TaskStatus";
import { Json, Pager, Panel } from "../components";
import ControlPreview, { type ConfigSummary } from "../ControlPreview";
import ScenarioImport from "../ScenarioImport";
import PresetFields, {
  readPreset,
  type PresetParameters,
} from "../PresetFields";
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
  body: { config: string; parameters?: PresetParameters } | { id: string };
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
      api<{ configs: string[]; titles?: Record<string, string> }>(
        "/api/control/configs",
        signal,
      ),
    enabled,
  });
  const requestedPage = Number(params.get("page"));
  const page =
    Number.isSafeInteger(requestedPage) && requestedPage > 0
      ? requestedPage
      : 1;
  const jobStatus = params.get("status") ?? "";
  const jobQuery = new URLSearchParams({ page: String(page), page_size: "10" });
  if (jobStatus) jobQuery.set("status", jobStatus);
  const jobsPath = "/api/control/jobs?" + jobQuery;
  function showJobs(nextPage: number, status: string) {
    const next = new URLSearchParams(params);
    if (nextPage > 1) next.set("page", String(nextPage));
    else next.delete("page");
    if (status) next.set("status", status);
    else next.delete("status");
    setCancelTarget(null);
    setParams(next);
  }
  const jobs = useQuery({
    queryKey: ["api", jobsPath],
    queryFn: ({ signal }) =>
      api<{ jobs: Row[]; total: number; page: number; page_size: number }>(
        jobsPath,
        signal,
      ),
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
        request.endpoint === "start" ? "正在提交启动请求…" : "正在停止测试…",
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
        navigate(`/runs/${encodeURIComponent(data.id)}`);
      }
      notify.success(
        request.endpoint === "start" ? "启动请求已受理" : "任务已停止",
        {
          id: context?.toastId,
          description:
            request.endpoint === "start"
              ? `${request.target} · 任务 ${text(data.id)}。`
              : `${request.target}。已写入的结果仍可查看。`,
        },
      );
      void client.invalidateQueries({
        predicate: ({ queryKey: [group, path] }) =>
          (group === "api" && String(path).startsWith("/api/control/jobs?")) ||
          group === "run-picker" ||
          (group === "api" && String(path).startsWith("/api/runs")),
      });
    },
    onError: (error, request, context) => {
      notify.error(
        request.endpoint === "start" ? "未能确认启动请求" : "未能确认停止请求",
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
  const summaryReady = !!preview.data && !preview.error && !preview.isFetching;
  const currentStep = !enabled
    ? -1
    : pendingAction?.endpoint === "start"
      ? 2
      : summaryReady
        ? 1
        : 0;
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
      detail: "创建任务后进入详情",
    },
  ];
  return (
    <div className="control-workspace setup-page">
      <header className="page-head setup-page-head">
        <h1>启动测试</h1>
        <p className="muted">选择测试场景，确认模型服务、数据和负载后启动。</p>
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
            当前服务仅开放结果查看，无法在此启动或停止测试。你可以查看测试结果、请求明细和结果对比。
          </p>
          <p className="muted">
            如需从网页启动测试，请联系管理员添加测试配置并开放启动功能。
          </p>
          <p>返回首页，进入“任务中心”查看已有测试结果。</p>
        </Panel>
      ) : (
        <>
          <div className="notice">
            测试启动后，关闭网页仍会继续运行。停止测试后，已经产生的结果仍可查看。
          </div>
          <ControlError error={configs.error ?? null} />
          <div ref={actionFeedback} tabIndex={-1}>
            {pendingAction && (
              <p role="status" className="notice">
                正在等待{pendingAction.endpoint === "start" ? "启动" : "取消"}
                请求确认：{pendingAction.target}
                。确认前暂不可再次启动或停止测试。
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
                <p>返回首页，进入“任务中心”查看已有测试结果。</p>
                <details>
                  <summary>查看操作详情</summary>
                  <p>{action.variables?.target}</p>
                  <Json value={action.data} />
                </details>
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
                        : preview.data?.fields
                          ? "可填写参数"
                          : summaryReady
                            ? "摘要就绪"
                            : "等待读取"}
                </span>
              }
            >
              <p className="muted">
                选择已有场景，或在下方导入 YAML。
                需要管理场景时，返回首页，进入“设置”的场景页。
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
                  const fields = preview.data.fields;
                  const parameters = fields
                    ? readPreset(e.currentTarget, fields)
                    : undefined;
                  if (parameters === null) return;
                  submitAction({
                    endpoint: "start",
                    body: { config, parameters },
                    target: configs.data?.titles?.[config] ?? config,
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
                      <option key={c} value={c}>
                        {configs.data?.titles?.[c] ?? c}
                      </option>
                    ))}
                  </select>
                </label>
                {config && <ControlError error={preview.error} />}
                {config && preview.isPending && (
                  <p role="status" className="muted">
                    正在读取配置摘要…
                  </p>
                )}
                {config && preview.data?.fields && !preview.error && (
                  <PresetFields key={config} fields={preview.data.fields} />
                )}
                {config &&
                  preview.data &&
                  !preview.data.fields &&
                  !preview.error && (
                    <div className="control-selected-config" key={config}>
                      <ControlPreview summary={preview.data} />
                    </div>
                  )}
                {config.startsWith("preset:") && preview.data?.fields && (
                  <a
                    href={
                      "/api/control/template?" +
                      new URLSearchParams({ name: config })
                    }
                    download
                  >
                    下载场景模板
                  </a>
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
                    {jobs.data.total} 项记录
                  </span>
                )
              }
            >
              <TaskStatusFilter
                value={jobStatus}
                onChange={(status) => showJobs(1, status)}
              />
              {jobs.error && (
                <>
                  <ControlError error={jobs.error} />
                  <button
                    type="button"
                    disabled={jobs.isFetching}
                    onClick={() => void jobs.refetch()}
                  >
                    重新读取记录
                  </button>
                </>
              )}
              {jobs.isPending && <p role="status">正在读取启动记录…</p>}
              {jobs.data &&
                (jobs.data.jobs.length === 0 ? (
                  <div className="empty control-job-empty">
                    <p>
                      {page > 1
                        ? "本页暂无记录。"
                        : jobStatus
                          ? "没有符合该状态的测试。"
                          : "还没有从工作台启动的测试。"}
                    </p>
                    {page > 1 ? (
                      <button
                        type="button"
                        onClick={() => showJobs(1, jobStatus)}
                      >
                        返回第一页
                      </button>
                    ) : (
                      jobStatus && (
                        <button type="button" onClick={() => showJobs(1, "")}>
                          清除筛选
                        </button>
                      )
                    )}
                  </div>
                ) : (
                  <ul className="control-jobs">
                    {jobs.data.jobs.map((r) => (
                      <li key={text(r.id)}>
                        <div>
                          <strong>
                            {text(
                              r.name ??
                                configs.data?.titles?.[text(r.config)] ??
                                r.config,
                            )}
                          </strong>
                          <p className="muted">{text(r.config)}</p>
                        </div>
                        <div className="toolbar">
                          <TaskStatus
                            value={r.status}
                            reason={r.failure_reason}
                          />
                          <Link to={`/runs/${encodeURIComponent(text(r.id))}`}>
                            查看任务
                          </Link>
                          {r.process_state === "running" &&
                            r.can_cancel === true && (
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
                                停止测试
                              </button>
                            )}
                        </div>
                        {cancelTarget === text(r.id) &&
                          r.process_state === "running" &&
                          r.can_cancel === true && (
                            <div
                              className="control-cancel-confirmation"
                              role="group"
                              aria-label={`停止 ${text(r.config)}`}
                              onKeyDown={(event) => {
                                if (event.key === "Escape") {
                                  event.preventDefault();
                                  dismissCancellation(text(r.id));
                                }
                              }}
                            >
                              <strong>停止 {text(r.config)}？</strong>
                              <p>
                                任务编号 {text(r.id)}
                                。停止后，已写入的结果仍可查看。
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
                                      target: `${text(r.config)} · 任务 ${text(r.id)}`,
                                    });
                                  }}
                                >
                                  确认停止
                                </button>
                              </div>
                            </div>
                          )}
                      </li>
                    ))}
                  </ul>
                ))}
              {jobs.data &&
                (jobs.data.total > jobs.data.page_size || page > 1) && (
                  <Pager
                    offset={(page - 1) * jobs.data.page_size}
                    size={jobs.data.page_size}
                    total={jobs.data.total}
                    onPage={(offset) =>
                      showJobs(offset / jobs.data.page_size + 1, jobStatus)
                    }
                  />
                )}
              <details>
                <summary>查看启动记录与运行详情</summary>
                <p className="muted">
                  任务编号贯穿启动记录和测试结果。退出码记录启动程序的退出状态。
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
