import {
  useEffect,
  useId,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  useMutation,
  useMutationState,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api, type Settings } from "../api";
import { ErrorMessage } from "../components";
import { notify } from "../operation-feedback";
import { metricLabel, statisticLabel } from "../labels";
import ChartPages from "../ChartPages";
import {
  CHARTS,
  DEFAULT_DISPLAY,
  RESULT_METRICS,
  SCENE_METRICS,
  STATISTICS,
  saveDisplay,
  parseDisplay,
  useDisplayPreferences,
  type DisplayView,
  type DisplayPreference,
} from "../display-preferences";
import "../menu-workspace.css";
import DemoStatus, { isDemo } from "../platform/DemoStatus";
import "../platform/setup-pages.css";

const DRAFT_KEY = "perf-benchmark.display.draft.v1";
const SCENARIO_UPLOAD_KEY = ["scenario-upload"] as const;

type ScenarioUpload = {
  name: string;
  operationId: string;
  notificationId: string;
};

type ScenarioUploadState = {
  request: ScenarioUpload | undefined;
  status: "idle" | "pending" | "success" | "error";
  result: { config: string } | undefined;
  error: Error | null;
};

function Scenarios({ enabled }: { enabled: boolean }) {
  const notificationId = useId();
  const client = useQueryClient();
  const catalog = useQuery({
    queryKey: ["api", "/api/control/configs"],
    queryFn: ({ signal }) =>
      api<{ configs: string[] }>("/api/control/configs", signal),
    enabled,
  });
  const [file, setFile] = useState<File | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const pendingFile = useRef<File | null>(null);
  const nextOperation = useRef(0);
  const uploadInFlight = useRef(false);
  const [validationError, setValidationError] = useState<Error | null>(null);
  const [hiddenOperation, setHiddenOperation] = useState<string | null>(null);
  const upload = useMutation({
    mutationKey: SCENARIO_UPLOAD_KEY,
    retry: false,
    mutationFn: async (request: ScenarioUpload) => {
      const selected = pendingFile.current;
      pendingFile.current = null;
      if (!selected) throw new Error("请重新选择场景文件后上传。");
      try {
        return await api<{ config: string }>("/api/control/upload", undefined, {
          name: request.name,
          content: await selected.text(),
        });
      } catch (reason) {
        throw reason instanceof Error
          ? reason
          : new Error("上传失败，请重试。");
      }
    },
    onMutate: (request) => ({
      toastId: notify.loading("正在校验并上传场景…", {
        id: request.notificationId,
      }),
    }),
    onSuccess: (result, _request, context) => {
      notify.success("场景已导入", {
        id: context?.toastId,
        description: `${result.config} 已加入可用场景。`,
      });
      void client.invalidateQueries({
        queryKey: ["api", "/api/control/configs"],
      });
    },
    onError: (failure, _request, context) => {
      notify.error("场景上传失败", {
        id: context?.toastId,
        description: failure.message,
      });
    },
    onSettled: () => {
      pendingFile.current = null;
      uploadInFlight.current = false;
    },
  });
  const operations = useMutationState<ScenarioUploadState>({
    filters: { mutationKey: SCENARIO_UPLOAD_KEY },
    select: (mutation) => ({
      request: mutation.state.variables as ScenarioUpload | undefined,
      status: mutation.state.status,
      result: mutation.state.data as { config: string } | undefined,
      error: mutation.state.error,
    }),
  });
  const latestOperation = operations.at(-1);
  const currentOperation =
    latestOperation?.request?.operationId === hiddenOperation
      ? undefined
      : latestOperation;
  const busy = upload.isPending || latestOperation?.status === "pending";
  const error =
    validationError ??
    (currentOperation?.status === "error" ? currentOperation.error : null);
  const uploaded =
    currentOperation?.status === "success"
      ? (currentOperation.result?.config ?? "")
      : "";
  useEffect(() => {
    if (!uploaded) return;
    setFile(null);
    if (fileInput.current) fileInput.current.value = "";
  }, [uploaded]);
  function submitUpload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      !enabled ||
      !file ||
      uploadInFlight.current ||
      client.isMutating({ mutationKey: SCENARIO_UPLOAD_KEY }) > 0
    )
      return;
    setValidationError(null);
    if (!/\.ya?ml$/i.test(file.name) || file.size > 262144 || !file.size) {
      setValidationError(
        new Error("请选择非空的 .yaml 或 .yml 文件，最大 256 KB。"),
      );
      return;
    }
    uploadInFlight.current = true;
    pendingFile.current = file;
    upload.mutate({
      name: file.name,
      operationId: `${notificationId}-${++nextOperation.current}`,
      notificationId:
        latestOperation?.request?.notificationId ?? notificationId,
    });
  }
  return (
    <>
      <section className="settings-row scenario-upload-row">
        <div>
          <h2>上传场景</h2>
          <p>导入场景 YAML，校验通过后可在“开始测试”中选择。</p>
        </div>
        <div>
          <ol className="scenario-upload-steps" aria-label="场景导入步骤">
            <li data-current={!file && !busy && !uploaded}>选择文件</li>
            <li data-current={busy}>服务端校验</li>
            <li data-current={!!uploaded}>加入场景列表</li>
          </ol>
          {!enabled ? (
            <p role="status">
              当前服务为只读模式，未开放场景上传。已有结果仍可查看。
            </p>
          ) : (
            <form onSubmit={submitUpload}>
              <label>
                场景 YAML
                <input
                  ref={fileInput}
                  type="file"
                  accept=".yaml,.yml"
                  disabled={busy}
                  onChange={(e) => {
                    setFile(e.target.files?.[0] ?? null);
                    setValidationError(null);
                    setHiddenOperation(
                      latestOperation?.request?.operationId ?? null,
                    );
                  }}
                  aria-describedby="upload-help"
                />
              </label>
              {busy && (
                <p role="status">
                  正在等待场景导入确认：
                  {latestOperation?.request?.name ?? file?.name}
                  。确认前暂不可再次上传。
                </p>
              )}
              <p id="upload-help">
                最大 256
                KB。相对路径以服务端场景目录为基准；数据文件需已存在于服务端。上传不会启动测试，也不会覆盖同名文件。
              </p>
              <div className="settings-save">
                <button className="primary" disabled={!file || busy}>
                  {busy ? "正在校验并上传…" : "校验并上传"}
                </button>
              </div>
            </form>
          )}
          {error && (
            <div role="alert" className="notice error">
              <strong>场景导入遇到问题，请核对后重试。</strong>
              <p>{error.message}</p>
              {!file && currentOperation?.status === "error" && (
                <p>请重新选择该场景文件后重试上传。</p>
              )}
            </div>
          )}
          {uploaded && (
            <p>
              {uploaded} ·{" "}
              <Link to={`/control?config=${encodeURIComponent(uploaded)}`}>
                使用此场景开始测试
              </Link>
            </p>
          )}
        </div>
      </section>
      {enabled && (
        <section className="settings-row">
          <div>
            <h2>可用场景</h2>
            <p>服务端已保存的场景配置。</p>
          </div>
          <div>
            <ErrorMessage error={catalog.error} />
            {catalog.isPending && <p role="status">正在读取场景…</p>}
            <ul className="scenario-list">
              {catalog.data?.configs.map((name) => (
                <li key={name}>
                  <span>{name}</span>
                  <Link to={`/control?config=${encodeURIComponent(name)}`}>
                    使用场景
                  </Link>
                </li>
              ))}
            </ul>
            {catalog.data && !catalog.data.configs.length && (
              <p>还没有场景，上传一个 YAML 开始。</p>
            )}
          </div>
        </section>
      )}
    </>
  );
}

function DisplayPreview({
  view,
  preference,
}: {
  view: DisplayView;
  preference: DisplayPreference;
}) {
  const [expanded, setExpanded] = useState(false);
  const charts = Object.entries(CHARTS[view]).filter(([key]) =>
    preference.charts.includes(key),
  );
  return (
    <aside
      className={`settings-live-preview${expanded ? " is-expanded" : ""}`}
      aria-label="图表布局预览"
    >
      <header>
        <span>布局预览</span>
        <strong>{view === "scene" ? "压测现场" : "测试结果"}</strong>
        <button
          type="button"
          className="settings-preview-toggle"
          aria-expanded={expanded}
          aria-controls="settings-layout-preview-content"
          onClick={() => setExpanded((value) => !value)}
        >
          {expanded ? "收起布局预览" : "展开布局预览"}
        </button>
      </header>
      <div
        className="settings-preview-body"
        id="settings-layout-preview-content"
      >
        <p>按当前选择预览图表位置。</p>
        <div
          className="layout-preview"
          aria-label={`${preference.rows} 行 ${preference.columns} 列布局预览`}
        >
          <ChartPages preference={preference} label="当前设置布局预览">
            {charts.map(([key, label]) => (
              <figure className="settings-preview-chart" key={key}>
                <figcaption>{label}</figcaption>
                <div className="settings-preview-plot" aria-hidden="true">
                  <span />
                  <span />
                  <span />
                </div>
              </figure>
            ))}
          </ChartPages>
        </div>
        <dl className="settings-preview-facts">
          <div>
            <dt>已选图表</dt>
            <dd>{charts.length} 项</dd>
          </div>
          <div>
            <dt>已选指标</dt>
            <dd>{preference.metrics.length} 项</dd>
          </div>
        </dl>
      </div>
    </aside>
  );
}

export default function Preferences({ settings }: { settings?: Settings }) {
  const notificationId = useId();
  const { preferences } = useDisplayPreferences();
  const [draft, setDraft] = useState(() => {
    try {
      const stored = sessionStorage.getItem(DRAFT_KEY);
      return stored ? parseDisplay(stored) : preferences;
    } catch {
      return preferences;
    }
  });
  const [params, setParams] = useSearchParams();
  const requestedTab = params.get("tab");
  const tab =
    requestedTab === "scenarios" || (requestedTab === "demo" && isDemo())
      ? requestedTab
      : "charts";
  const view: DisplayView =
    params.get("view") === "results" ? "results" : "scene";
  const setTab = (value: string) => {
    const next = new URLSearchParams(params);
    next.set("tab", value);
    setParams(next);
  };
  const [saveError, setSaveError] = useState<Error | null>(null);
  const [draftStorageFailed, setDraftStorageFailed] = useState(false);
  const tabButtons = useRef<(HTMLButtonElement | null)[]>([]);
  const tabs = ["charts", "scenarios", ...(isDemo() ? ["demo"] : [])] as const;
  function moveTab(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const next =
      event.key === "ArrowRight"
        ? (index + 1) % tabs.length
        : event.key === "ArrowLeft"
          ? (index - 1 + tabs.length) % tabs.length
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? tabs.length - 1
              : null;
    if (next === null) return;
    event.preventDefault();
    setTab(tabs[next] as typeof tab);
    tabButtons.current[next]?.focus();
  }
  const dirty = JSON.stringify(draft) !== JSON.stringify(preferences);
  useEffect(() => {
    try {
      if (dirty) sessionStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
      else sessionStorage.removeItem(DRAFT_KEY);
      setDraftStorageFailed(false);
    } catch {
      setDraftStorageFailed(dirty);
    }
  }, [draft, dirty]);
  const selected = draft[view];
  const update = (patch: Partial<typeof selected>) => {
    setDraft((prev) => ({ ...prev, [view]: { ...prev[view], ...patch } }));
    setSaveError(null);
  };
  const toggle = (key: "charts" | "metrics" | "statistics", value: string) => {
    const values = selected[key].includes(value)
      ? selected[key].filter((item) => item !== value)
      : [...selected[key], value];
    if (key === "statistics" && !values.length) return;
    update({ [key]: values });
  };
  return (
    <div className="settings-page setup-page">
      <header className="setup-page-head">
        <h1>设置</h1>
        <p>配置现场与结果的展示，管理测试场景。</p>
      </header>
      <div
        className="settings-tabs setup-tabs"
        role="tablist"
        aria-label="设置分类"
      >
        <button
          role="tab"
          type="button"
          id="settings-tab-charts"
          aria-controls="settings-panel-charts"
          tabIndex={tab === "charts" ? 0 : -1}
          ref={(element) => {
            tabButtons.current[0] = element;
          }}
          onKeyDown={(event) => moveTab(event, 0)}
          aria-selected={tab === "charts"}
          onClick={() => setTab("charts")}
        >
          图表
        </button>
        <button
          role="tab"
          type="button"
          id="settings-tab-scenarios"
          aria-controls="settings-panel-scenarios"
          tabIndex={tab === "scenarios" ? 0 : -1}
          ref={(element) => {
            tabButtons.current[1] = element;
          }}
          onKeyDown={(event) => moveTab(event, 1)}
          aria-selected={tab === "scenarios"}
          onClick={() => setTab("scenarios")}
        >
          场景
        </button>
        {isDemo() && (
          <button
            role="tab"
            type="button"
            id="settings-tab-demo"
            aria-controls="settings-panel-demo"
            tabIndex={tab === "demo" ? 0 : -1}
            ref={(element) => {
              tabButtons.current[2] = element;
            }}
            onKeyDown={(event) => moveTab(event, 2)}
            aria-selected={tab === "demo"}
            onClick={() => setTab("demo")}
          >
            演示
          </button>
        )}
      </div>
      {tab === "demo" ? (
        <div role="tabpanel" id="settings-panel-demo" aria-label="演示设置">
          <DemoStatus />
        </div>
      ) : tab === "scenarios" ? (
        <div
          role="tabpanel"
          id="settings-panel-scenarios"
          aria-label="场景设置"
        >
          <Scenarios enabled={!!settings?.control_enabled} />
        </div>
      ) : (
        <div role="tabpanel" id="settings-panel-charts" aria-label="图表设置">
          <div className="settings-editor">
            <div className="settings-editor-controls">
              <section className="settings-row settings-layout-panel">
                <div className="settings-section-heading">
                  <h2>视图与布局</h2>
                  <p>现场与结果分别保存，窄屏自动减少列数。</p>
                </div>
                <div className="settings-fields">
                  <label>
                    配置视图
                    <select
                      value={view}
                      onChange={(event) => {
                        const next = new URLSearchParams(params);
                        next.set("view", event.target.value);
                        setParams(next);
                        setSaveError(null);
                      }}
                    >
                      <option value="scene">压测现场</option>
                      <option value="results">测试结果</option>
                    </select>
                  </label>
                  <label>
                    每页行数
                    <select
                      value={selected.rows}
                      onChange={(event) =>
                        update({ rows: Number(event.target.value) })
                      }
                    >
                      {[1, 2, 3, 4, 5, 6].map((rows) => (
                        <option key={rows} value={rows}>
                          {rows} 行
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    列数
                    <select
                      value={selected.columns}
                      onChange={(event) =>
                        update({ columns: Number(event.target.value) })
                      }
                    >
                      {[1, 2, 3].map((columns) => (
                        <option key={columns} value={columns}>
                          {columns} 列
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              </section>
              <section className="settings-row settings-chart-options">
                <div className="settings-section-heading">
                  <h2>显示图表</h2>
                  <span>{selected.charts.length} 项已选</span>
                </div>
                <div className="settings-checks">
                  {Object.entries(CHARTS[view]).map(([key, label]) => (
                    <label key={key}>
                      <input
                        type="checkbox"
                        checked={selected.charts.includes(key)}
                        onChange={() => toggle("charts", key)}
                      />
                      {label}
                    </label>
                  ))}
                </div>
              </section>
              <section className="settings-row settings-metric-options">
                <div className="settings-section-heading">
                  <h2>显示指标</h2>
                  <span>{selected.metrics.length} 项已选</span>
                </div>
                <p>未选指标不绘制，不可观测的数据仍保留原因。</p>
                <div className="settings-checks">
                  {(view === "scene" ? SCENE_METRICS : RESULT_METRICS).map(
                    (key) => (
                      <label key={key}>
                        <input
                          type="checkbox"
                          checked={selected.metrics.includes(key)}
                          onChange={() => toggle("metrics", key)}
                        />
                        {metricLabel(key)}
                      </label>
                    ),
                  )}
                </div>
              </section>
            </div>
            <div className="settings-preview-column">
              <DisplayPreview view={view} preference={selected} />
              <section className="settings-row settings-statistic-options">
                <div className="settings-section-heading">
                  <h2>统计值</h2>
                  <span>{selected.statistics.length} 项已选</span>
                </div>
                <p>用于分布指标，至少保留一项。</p>
                <div className="settings-checks">
                  {STATISTICS.map((key) => (
                    <label key={key}>
                      <input
                        type="checkbox"
                        checked={selected.statistics.includes(key)}
                        disabled={
                          selected.statistics.length === 1 &&
                          selected.statistics.includes(key)
                        }
                        onChange={() => toggle("statistics", key)}
                      />
                      {statisticLabel(key)}
                    </label>
                  ))}
                </div>
              </section>
            </div>
          </div>
        </div>
      )}
      <div
        className="settings-save settings-page-save"
        aria-label="展示设置保存区"
      >
        <div className="settings-save-feedback">
          <p className="settings-save-hint">
            {dirty ? "有未保存的调整" : "当前设置已应用"}
          </p>
          {saveError && (
            <div role="alert" className="notice error">
              <strong>
                {draftStorageFailed
                  ? "设置未保存，当前调整仍保留在本页"
                  : "设置未保存，草稿已保留"}
              </strong>
              <p>{saveError.message}</p>
            </div>
          )}
          {dirty && (
            <small>
              {draftStorageFailed
                ? "浏览器无法保留草稿，离开或刷新前请保存设置。"
                : "草稿已保留在当前浏览器会话，保存后应用。"}
            </small>
          )}
        </div>
        <div className="settings-save-actions">
          {tab === "charts" && (
            <button
              type="button"
              onClick={() => {
                setDraft((previous) => ({
                  ...previous,
                  [view]: DEFAULT_DISPLAY[view],
                }));
                setSaveError(null);
                notify.info("默认设置已填入草稿", {
                  id: notificationId,
                  description: "保存设置后应用。",
                });
              }}
            >
              恢复当前视图默认
            </button>
          )}
          <button
            type="button"
            disabled={!dirty}
            onClick={() => {
              setDraft(preferences);
              setSaveError(null);
              notify.info("已放弃调整", {
                id: notificationId,
                description: "已恢复为保存的设置。",
              });
            }}
          >
            放弃调整
          </button>
          <button
            type="button"
            className="primary"
            disabled={!dirty}
            onClick={() => {
              if (!dirty) return;
              try {
                saveDisplay(draft);
                setSaveError(null);
                notify.success("设置已保存", {
                  id: notificationId,
                  description: "压测现场与测试结果将使用此设置。",
                });
              } catch {
                const failure = new Error(
                  "浏览器无法保存设置，请检查存储权限后重试。",
                );
                setSaveError(failure);
                notify.error("设置保存失败", {
                  id: notificationId,
                  description: failure.message,
                });
              }
            }}
          >
            保存设置
          </button>
        </div>
      </div>
    </div>
  );
}
