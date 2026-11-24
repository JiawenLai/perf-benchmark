import { useEffect, useId, useRef } from "react";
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
import { api, text, type Settings } from "../api";
import { Json, Panel } from "../components";
import ControlPreview, { type ConfigSummary } from "../ControlPreview";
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
  body: { config: string; parameters?: PresetParameters };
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
  const actionInFlight = useRef(false);
  const operationId = useId();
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
    mutationFn: ({ body }: ControlAction) =>
      api<Record<string, unknown>>("/api/control/start", undefined, body),
    onMutate: (request) => ({
      toastId: notify.loading("正在提交启动请求…", {
        id: operationId,
        description: request.target,
      }),
    }),
    onSuccess: (data, request, context) => {
      if (
        mounted.current &&
        startScope.current === scope.current.version &&
        typeof data.id === "string" &&
        data.id
      ) {
        navigate(`/runs/${encodeURIComponent(data.id)}`);
      }
      notify.success("启动请求已受理", {
        id: context?.toastId,
        description: `${request.target} · 任务 ${text(data.id)}。`,
      });
      void client.invalidateQueries({
        predicate: ({ queryKey: [group, path] }) =>
          group === "run-picker" ||
          (group === "api" && String(path).startsWith("/api/runs")),
      });
    },
    onError: (error, request, context) => {
      notify.error("未能确认启动请求", {
        id: context?.toastId,
        description: `${request.target}：${CONTROL_REASONS[error.message.trim()] ?? error.message} 请到任务列表核对后重试。`,
      });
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
    startScope.current = scope.current.version;
    action.mutate(request);
  }
  const summaryReady = !!preview.data && !preview.error && !preview.isFetching;
  const currentStep = !enabled ? -1 : actionPending ? 2 : summaryReady ? 1 : 0;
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
            测试启动后，关闭网页仍会继续运行。
            <Link to="/runs">查看任务列表</Link>
          </div>
          <ControlError error={configs.error ?? null} />
          <div>
            {pendingAction && (
              <p role="status" className="notice">
                正在等待启动请求确认：{pendingAction.target}
                。确认前暂不可再次启动测试。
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
              {configs.data?.configs.length === 0 && (
                <p className="notice">
                  暂无可用配置。
                  <Link to="/settings?tab=scenarios">前往场景管理</Link>
                </p>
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
                      "api/control/template?" +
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
                    {actionPending ? "正在启动…" : "启动测试"}
                  </button>
                </div>
              </form>
            </Panel>
          </div>
        </>
      )}
    </div>
  );
}
