import { useEffect, useId, useMemo, useRef, useState } from "react";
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
import { api, ApiError, text, type Settings } from "../api";
import { Panel } from "../components";
import ControlPreview, { type ConfigSummary } from "../ControlPreview";
import DatasetField, { type DatasetSelection } from "../DatasetField";
import PresetFields, {
  readPreset,
  type PresetParameters,
} from "../PresetFields";
import { notify } from "../operation-feedback";
import { taskHref } from "../task-routes";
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
  body: {
    config: string;
    parameters?: PresetParameters;
    dataset?: DatasetSelection;
    options?: Record<string, string>;
  };
  target: string;
};

const CONTROL_ACTION_KEY = ["control-action"] as const;
const methodGroups = {
  dataset: "使用已有数据集",
  generated: "生成测试数据",
  custom: "自定义场景",
};
type ConfigCatalog = {
  configs: string[];
  titles?: Record<string, string>;
  groups?: Record<string, NonNullable<ConfigSummary["group"]>>;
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
  const [params, setParams] = useSearchParams();
  const config = params.get("config") || "";
  const location = useLocation();
  const navigate = useNavigate();
  const route = location.pathname + location.search;
  const scope = useRef({ route, version: 0 });
  // Abandon this visit's follow-up even if the user later returns to the same config.
  if (scope.current.route !== route)
    scope.current = { route, version: scope.current.version + 1 };
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const startScope = useRef<number | null>(null);
  // Keep shared inputs mounted while the server resolves the new option set.
  const [changing, setChanging] = useState<{
    scope: string;
    summary: ConfigSummary;
    values: Record<string, string>;
  }>();
  function selectConfig(value: string) {
    setChanging(undefined);
    const next = new URLSearchParams(params);
    for (const key of ["dataset", "revision", "source", "options"])
      next.delete(key);
    if (value) next.set("config", value);
    else next.delete("config");
    setParams(next, { state: location.state });
  }
  const actionInFlight = useRef(false);
  const operationId = useId();
  const enabled = !!settings?.control_enabled;
  const configs = useQuery({
    queryKey: ["api", "/api/control/configs"],
    queryFn: ({ signal }) => api<ConfigCatalog>("/api/control/configs", signal),
    enabled,
  });
  const basePath =
    "/api/control/config?" + new URLSearchParams({ name: config });
  const base = useQuery({
    queryKey: ["api", basePath],
    queryFn: ({ signal }) => api<ConfigSummary>(basePath, signal),
    enabled: enabled && !!config,
  });
  const group = base.data?.group ?? configs.data?.groups?.[config];
  const catalog = base.data?.dataset;
  const item = catalog?.fixed
    ? catalog.items[0]
    : catalog?.items.find(
        (entry) =>
          entry.id === params.get("dataset") &&
          entry.revision === params.get("revision"),
      );
  const source =
    item?.sources.find((entry) => entry.id === params.get("source"))?.id ??
    item?.default_source;
  const selection = useMemo(
    () =>
      item && source
        ? { id: item.id, revision: item.revision, source }
        : undefined,
    [item, source],
  );
  function selectDataset(selected?: DatasetSelection) {
    const next = new URLSearchParams(params);
    if (
      selected?.id !== selection?.id ||
      selected?.revision !== selection?.revision
    ) {
      setChanging(undefined);
      next.delete("options");
    }
    for (const key of ["dataset", "revision", "source"]) next.delete(key);
    if (selected) {
      next.set("dataset", selected.id);
      next.set("revision", selected.revision);
      next.set("source", selected.source);
    }
    setParams(next, { replace: true, state: location.state });
  }
  const encodedOptions = params.get("options");
  const variantParams = new URLSearchParams({ name: config });
  if (group === "dataset" && selection) {
    variantParams.set("dataset", selection.id);
    variantParams.set("revision", selection.revision);
  }
  if (group && encodedOptions) variantParams.set("options", encodedOptions);
  const variantPath = "/api/control/config?" + variantParams;
  const needsVariant =
    group === "dataset"
      ? !!selection
      : group === "generated" && !!encodedOptions;
  const variant = useQuery({
    queryKey: ["api", variantPath],
    queryFn: ({ signal }) => api<ConfigSummary>(variantPath, signal),
    enabled: enabled && !!config && !!base.data && needsVariant,
  });
  const preview = needsVariant ? variant : base;
  const fieldScope = JSON.stringify([
    config,
    selection?.id,
    selection?.revision,
  ]);
  const pending =
    fieldScope === changing?.scope && !preview.data ? changing : undefined;
  const summary = preview.data ?? pending?.summary;
  const options = useMemo(
    () =>
      summary?.controls &&
      Object.fromEntries(
        Object.entries(summary.controls).map(([key, control]) => [
          key,
          control.value,
        ]),
      ),
    [summary?.controls],
  );
  const modelContext = useMemo(
    () => (group ? { dataset: selection, options } : undefined),
    [group, selection, options],
  );
  function selectOption(key: string, value: string) {
    if (!summary) return;
    const values = { ...options, ...pending?.values, [key]: value };
    setChanging({ scope: fieldScope, summary, values });
    const next = new URLSearchParams(params);
    next.set("options", JSON.stringify(values));
    setParams(next, { replace: true, state: location.state });
  }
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
        navigate(taskHref(data.id, "scene", new URLSearchParams()));
      }
      notify.success("启动请求已受理", {
        id: context?.toastId,
        description: `${request.target} · 任务 ${text(data.id)}。`,
      });
      void client.invalidateQueries({
        predicate: ({ queryKey: [group, path] }) =>
          group === "api" && String(path).startsWith("/api/runs"),
      });
    },
    onError: (error, request, context) => {
      const rejected =
        error instanceof ApiError && [400, 409].includes(error.status);
      const reason = CONTROL_REASONS[error.message.trim()] ?? error.message;
      notify.error(rejected ? "无法启动测试" : "未能确认启动请求", {
        id: context?.toastId,
        description: `${request.target}：${reason}${rejected ? "" : " 请到任务列表核对后重试。"}`,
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
  const needsDataset = group === "dataset" || !!catalog;
  const summaryReady =
    !!preview.data &&
    !base.error &&
    !base.isFetching &&
    !preview.error &&
    !preview.isFetching &&
    (!needsDataset || !!selection);
  const acceptedId =
    action.isSuccess && typeof action.data.id === "string"
      ? action.data.id
      : null;
  return (
    <div className="control-workspace setup-page">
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
            {acceptedId && (
              <div className="notice">
                已受理 {action.variables?.target} 的启动请求。
                <Link to={taskHref(acceptedId, "scene", new URLSearchParams())}>
                  查看任务详情
                </Link>
              </div>
            )}
          </div>
          <div className="control-layout">
            <Panel
              title="选择测试方法"
              aside={
                <span
                  className="control-config-state"
                  data-ready={summaryReady}
                >
                  {!config
                    ? "等待选择"
                    : base.isFetching || preview.isFetching
                      ? "正在读取"
                      : base.error || preview.error
                        ? "配置不可用"
                        : needsDataset && !selection
                          ? "等待选择数据集"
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
                    !summaryReady ||
                    !preview.data
                  )
                    return;
                  const fields = preview.data.fields;
                  const parameters = fields
                    ? readPreset(e.currentTarget, fields)
                    : undefined;
                  if (parameters === null) return;
                  submitAction({
                    body: { config, parameters, dataset: selection, options },
                    target: configs.data?.titles?.[config] ?? config,
                  });
                }}
              >
                <label>
                  测试方法
                  <select
                    required
                    value={config}
                    onChange={(e) => selectConfig(e.target.value)}
                  >
                    <option value="">请选择测试方法</option>
                    {config && !configs.data?.configs.includes(config) && (
                      <option value={config}>{config}</option>
                    )}
                    {Object.entries(methodGroups).map(([group, title]) => {
                      const names = configs.data?.configs.filter(
                        (name) =>
                          (configs.data?.groups?.[name] ?? "custom") === group,
                      );
                      return names?.length ? (
                        <optgroup label={title} key={group}>
                          {names.map((name) => (
                            <option key={name} value={name}>
                              {configs.data?.titles?.[name] ?? name}
                            </option>
                          ))}
                        </optgroup>
                      ) : null;
                    })}
                  </select>
                </label>
                {config && <ControlError error={base.error ?? preview.error} />}
                {config && (base.error || preview.error) && (
                  <div className="method-recovery">
                    <button
                      type="button"
                      onClick={() =>
                        void (base.error ? base : preview).refetch()
                      }
                    >
                      重新读取
                    </button>
                    {encodedOptions && (
                      <button
                        type="button"
                        onClick={() => {
                          const next = new URLSearchParams(params);
                          next.delete("options");
                          setParams(next, {
                            replace: true,
                            state: location.state,
                          });
                        }}
                      >
                        恢复默认选项
                      </button>
                    )}
                  </div>
                )}
                {config && catalog && (
                  <DatasetField
                    key={config}
                    preview={catalog}
                    selection={selection}
                    onChange={selectDataset}
                  />
                )}
                {config && (base.isPending || preview.isPending) && (
                  <p role="status" className="muted">
                    正在读取测试参数…
                  </p>
                )}
                {config &&
                  summary?.fields &&
                  (group !== "dataset" || selection) && (
                    <>
                      <PresetFields
                        key={fieldScope}
                        config={config}
                        fields={summary.fields}
                        controls={summary.controls}
                        onOptionChange={selectOption}
                        pendingOptions={pending?.values}
                        context={modelContext}
                        ready={!!preview.data && !preview.error}
                      />
                      {preview.data &&
                        !preview.error &&
                        preview.data.items.length > 0 && (
                          <ControlPreview summary={preview.data} />
                        )}
                    </>
                  )}
                {config &&
                  preview.data &&
                  !preview.data.fields &&
                  !preview.error && (
                    <div className="control-selected-config" key={config}>
                      <ControlPreview summary={preview.data} />
                    </div>
                  )}
                <div className="control-start-action">
                  <p className="muted">
                    启动成功后自动进入任务详情的「压测现场」。
                  </p>
                  <button
                    className="primary"
                    disabled={actionPending || !config || !summaryReady}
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
