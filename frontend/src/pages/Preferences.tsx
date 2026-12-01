import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import { type Settings } from "../api";
import { notify } from "../operation-feedback";
import { metricHelp, metricLabel, statisticLabel } from "../labels";
import ChartPages from "../ChartPages";
import ScenarioManager from "../ScenarioManager";
import WorkbenchAssets from "../WorkbenchAssets";
import MonitorPreferences from "../MonitorPreferences";
import {
  CHARTS,
  DEFAULT_DISPLAY,
  RESULT_METRICS,
  SCENE_METRICS,
  STATISTICS,
  TRIAL_CHART_OPTIONS,
  saveDisplay,
  parseDisplay,
  useDisplayPreferences,
  type DisplayView,
  type DisplayPreference,
} from "../display-preferences";
import "../menu-workspace.css";
import DemoStatus, { isDemo } from "../platform/DemoStatus";
import "../platform/setup-pages.css";
import "../platform/settings-cobalt.css";
import {
  ChartBarIcon,
  DatabaseIcon,
  FilesIcon,
  PlayCircleIcon,
  PulseIcon,
  TextAaIcon,
} from "@phosphor-icons/react";

const DRAFT_KEY = "perf-benchmark.display.draft.v1";
const SETTINGS_TABS = [
  ["charts", "图表", ChartBarIcon],
  ["scenarios", "场景管理", FilesIcon],
  ["tokenizers", "Tokenizer 管理", TextAaIcon],
  ["datasets", "数据集管理", DatabaseIcon],
  ["monitoring", "监控配置", PulseIcon],
] as const;

const COMMON_METRICS = [
  "ttft",
  "tpot",
  "e2e",
  "itl",
  "input_tokens",
  "output_tokens",
];
const COMMON_METRIC_HELP: Record<string, string> = {
  ttft: "等到首个输出的时间",
  tpot: "首个输出后，每 token 的平均耗时",
  e2e: "一次请求从开始到接收完成",
  itl: "相邻输出事件的间隔，并非逐 token 间隔",
  input_tokens: "每个请求的输入 token 用量",
  output_tokens: "每个请求的输出 token 用量",
};
const VIEW_LABELS = { scene: "运行监控", results: "测试结果" };

function DisplayPreview({
  view,
  preference,
}: {
  view: DisplayView;
  preference: DisplayPreference;
}) {
  const charts = (
    view === "scene"
      ? [
          ["metrics", CHARTS.scene.metrics],
          ["load", CHARTS.scene.load],
        ]
      : Object.entries(CHARTS.results)
  )
    .filter(([key]) => preference.charts.includes(key))
    .flatMap(([key, label]) =>
      view === "scene" && key === "metrics"
        ? preference.metrics.map((metric) => ({
            key: metric,
            label: metricLabel(metric),
            metric,
          }))
        : [{ key, label, metric: "" }],
    );
  const commonStatistics = preference.statistics.filter(
    (statistic) => statistic !== "hm",
  );
  const statistics = (commonStatistics.length ? commonStatistics : ["am"])
    .map((statistic) =>
      statistic === "am"
        ? "均值"
        : /^p\d+$/.test(statistic)
          ? statistic.toUpperCase()
          : statisticLabel(statistic),
    )
    .join(" + ");
  return (
    <aside className="settings-live-preview" aria-label="图表布局预览">
      <header>
        <span>布局预览</span>
        <strong>{VIEW_LABELS[view]}</strong>
      </header>
      <div className="settings-preview-body">
        <p>仅展示所选内容与布局，不包含测试数据。</p>
        <div
          className="layout-preview"
          aria-label={`${preference.rows} 行 ${preference.columns} 列布局预览`}
        >
          <ChartPages preference={preference} label="当前设置布局预览">
            {charts.map(({ key, label, metric }) => (
              <figure className="settings-preview-chart" key={key}>
                <figcaption>{label}</figcaption>
                {COMMON_METRICS.includes(metric) ? (
                  <p>
                    {["input_tokens", "output_tokens"].includes(metric)
                      ? "token"
                      : "ms"}
                    <br />
                    {statistics}
                  </p>
                ) : (
                  <p>
                    {metric
                      ? "按指标可用统计值显示"
                      : view === "scene"
                        ? "负载与调度信息"
                        : "按测试轮次展示"}
                  </p>
                )}
              </figure>
            ))}
          </ChartPages>
          {!charts.length && (
            <p className="settings-preview-empty">
              尚未选择可展示的图表，可使用推荐配置恢复。
            </p>
          )}
        </div>
        {view === "scene" && preference.charts.includes("details") && (
          <p>负载明细显示在曲线下方，可按需展开。</p>
        )}
        <p>
          {view === "scene"
            ? "横轴是运行时间；每个常用指标分别绘制所选统计线。"
            : "结果图表展示各轮次的正式统计，所选指标与统计值按图表类型应用。"}
        </p>
        {view === "results" && (
          <details className="settings-additional-metrics">
            <summary>查看已选指标（{preference.metrics.length}）</summary>
            <p>
              {preference.metrics.map(metricLabel).join("、") || "未选择指标"}
            </p>
          </details>
        )}
        <dl className="settings-preview-facts">
          <div>
            <dt>布局图块</dt>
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
  const { state } = useLocation();
  const requestedTab = params.get("tab");
  const tabs = isDemo()
    ? [...SETTINGS_TABS, ["demo", "演示", PlayCircleIcon] as const]
    : SETTINGS_TABS;
  const tab = tabs.find(([id]) => id === requestedTab)?.[0] ?? "charts";
  const view: DisplayView =
    params.get("view") === "results" ? "results" : "scene";
  const [yamlDirty, setYamlDirty] = useState(false);
  useEffect(() => {
    if (!yamlDirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [yamlDirty]);
  useEffect(() => {
    if (tab !== "scenarios") setYamlDirty(false);
  }, [tab]);
  const setTab = (value: string) => {
    if (value === tab) return true;
    if (yamlDirty && !window.confirm("放弃当前 YAML 的未保存修改？"))
      return false;
    setYamlDirty(false);
    const next = new URLSearchParams(params);
    next.set("tab", value);
    setParams(next, { state });
    return true;
  };
  const [saveError, setSaveError] = useState<Error | null>(null);
  const [draftStorageFailed, setDraftStorageFailed] = useState(false);
  const tabButtons = useRef<(HTMLButtonElement | null)[]>([]);
  const [horizontalTabs, setHorizontalTabs] = useState(false);
  useEffect(() => {
    const query = window.matchMedia?.("(max-width: 720px)");
    if (!query) return;
    const update = () => setHorizontalTabs(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  function moveTab(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const next =
      event.key === "ArrowDown" || event.key === "ArrowRight"
        ? (index + 1) % tabs.length
        : event.key === "ArrowUp" || event.key === "ArrowLeft"
          ? (index - 1 + tabs.length) % tabs.length
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? tabs.length - 1
              : null;
    if (next === null) return;
    event.preventDefault();
    if (setTab(tabs[next][0])) tabButtons.current[next]?.focus();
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
  const availableMetrics = view === "scene" ? SCENE_METRICS : RESULT_METRICS;
  const additionalMetrics = availableMetrics.filter(
    (key) => !COMMON_METRICS.includes(key),
  );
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
  const recommend = () => {
    setDraft((previous) => ({
      ...previous,
      [view]: DEFAULT_DISPLAY[view],
      trialCharts:
        view === "results" ? DEFAULT_DISPLAY.trialCharts : previous.trialCharts,
    }));
    setSaveError(null);
    notify.info("推荐配置已填入草稿", {
      id: notificationId,
      description: `仅调整${VIEW_LABELS[view]}，保存设置后应用。`,
    });
  };
  return (
    <div className="settings-page setup-page">
      <div className="preferences-shell">
        <div
          aria-orientation={horizontalTabs ? "horizontal" : "vertical"}
          className="settings-tabs setup-tabs workbench-rail"
          role="tablist"
          aria-label="设置分类"
        >
          {tabs.map(([id, label, Icon], index) => (
            <button
              key={id}
              role="tab"
              type="button"
              id={`settings-tab-${id}`}
              aria-controls={`settings-panel-${id}`}
              tabIndex={tab === id ? 0 : -1}
              ref={(element) => {
                tabButtons.current[index] = element;
              }}
              onKeyDown={(event) => moveTab(event, index)}
              aria-selected={tab === id}
              onClick={() => setTab(id)}
            >
              <Icon size={17} aria-hidden="true" />
              {label}
            </button>
          ))}
        </div>
        <div className="preferences-pane">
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
              <ScenarioManager
                enabled={!!settings?.control_enabled}
                dirty={yamlDirty}
                setDirty={setYamlDirty}
              />
            </div>
          ) : tab === "monitoring" ? (
            <div
              role="tabpanel"
              id="settings-panel-monitoring"
              aria-labelledby="settings-tab-monitoring"
            >
              <MonitorPreferences settings={settings} />
            </div>
          ) : tab === "tokenizers" || tab === "datasets" ? (
            <div
              role="tabpanel"
              id={`settings-panel-${tab}`}
              aria-labelledby={`settings-tab-${tab}`}
            >
              {settings ? (
                <WorkbenchAssets
                  key={tab}
                  kind={tab}
                  enabled={settings.control_enabled}
                />
              ) : (
                <p role="status">正在读取资源管理权限…</p>
              )}
            </div>
          ) : (
            <div
              role="tabpanel"
              id="settings-panel-charts"
              aria-label="图表设置"
            >
              <div className="settings-scope-bar">
                <label>
                  配置视图
                  <select
                    value={view}
                    aria-describedby="settings-scope-help"
                    onChange={(event) => {
                      const next = new URLSearchParams(params);
                      next.set("view", event.target.value);
                      setParams(next, { state });
                      setSaveError(null);
                    }}
                  >
                    <option value="scene">运行监控</option>
                    <option value="results">测试结果</option>
                  </select>
                </label>
                <p id="settings-scope-help">
                  {view === "scene"
                    ? "“压测现场”中随时间更新的观测曲线。"
                    : "测试后查看正式结果与各轮次比较。"}
                  <span>
                    两个视图独立配置，只保存在本浏览器；不改变压测或统计。
                  </span>
                </p>
              </div>
              <section
                className="settings-recommendation"
                aria-label="推荐配置"
              >
                <div>
                  <strong>
                    {view === "scene"
                      ? "首次使用推荐配置"
                      : "恢复完整的结果视图"}
                  </strong>
                  <p>
                    {view === "scene"
                      ? "六个常用指标，均值 + P90。"
                      : "全部结果图表与指标，均值 + P90 + P99。"}
                  </p>
                </div>
                <button type="button" onClick={recommend}>
                  使用推荐配置
                </button>
              </section>
              {view === "results" && (
                <section
                  className="settings-row settings-layout-panel"
                  aria-labelledby="trial-chart-settings"
                >
                  <div className="settings-section-heading">
                    <h2 id="trial-chart-settings">轮次汇总图表</h2>
                  </div>
                  <div className="settings-fields trial-chart-fields">
                    {draft.trialCharts.map((choice, index) => (
                      <label key={index}>
                        图表 {index + 1}
                        <select
                          value={choice}
                          onChange={(event) => {
                            const next = event.target.value;
                            setDraft((previous) => ({
                              ...previous,
                              trialCharts: previous.trialCharts.map(
                                (value, i) => (i === index ? next : value),
                              ),
                            }));
                            setSaveError(null);
                          }}
                        >
                          <option
                            value=""
                            disabled={
                              !!choice &&
                              draft.trialCharts.filter(Boolean).length === 1
                            }
                          >
                            不显示
                          </option>
                          {TRIAL_CHART_OPTIONS.map(({ metric, statistics }) => (
                            <optgroup key={metric} label={metricLabel(metric)}>
                              {statistics.map((statistic) => {
                                const key = `${metric}:${statistic}`;
                                return (
                                  <option
                                    key={key}
                                    value={key}
                                    disabled={
                                      key !== choice &&
                                      draft.trialCharts.includes(key)
                                    }
                                  >
                                    {metricLabel(metric)}
                                    {statistic !== "value" &&
                                      ` · ${statisticLabel(statistic)}`}
                                  </option>
                                );
                              })}
                            </optgroup>
                          ))}
                        </select>
                      </label>
                    ))}
                  </div>
                </section>
              )}
              <div className="settings-editor">
                <div className="settings-editor-controls">
                  <section className="settings-row settings-metric-options">
                    <div className="settings-section-heading">
                      <h2>常用指标</h2>
                      <span>{selected.metrics.length} 项已选</span>
                    </div>
                    <p>
                      时间单位为 ms，输入/输出用量为
                      token。缺少观测数据时保留原因。
                    </p>
                    {view === "scene" &&
                      !selected.charts.includes("metrics") && (
                        <div className="settings-choice-notice" role="status">
                          指标曲线已隐藏，下面的指标选择暂不展示。
                          <button
                            type="button"
                            onClick={() => toggle("charts", "metrics")}
                          >
                            显示指标曲线
                          </button>
                        </div>
                      )}
                    <div className="settings-checks settings-common-metrics">
                      {COMMON_METRICS.map((key) => (
                        <label key={key} title={metricHelp(key)}>
                          <input
                            type="checkbox"
                            aria-label={metricLabel(key)}
                            aria-describedby={`settings-metric-help-${key}`}
                            checked={selected.metrics.includes(key)}
                            onChange={() => toggle("metrics", key)}
                          />
                          <span>
                            {metricLabel(key)}
                            <small id={`settings-metric-help-${key}`}>
                              {COMMON_METRIC_HELP[key]}
                            </small>
                          </span>
                        </label>
                      ))}
                    </div>
                    <details className="settings-additional-metrics" key={view}>
                      <summary>
                        其他指标
                        <span>
                          {
                            additionalMetrics.filter((key) =>
                              selected.metrics.includes(key),
                            ).length
                          }{" "}
                          / {additionalMetrics.length} 项已选
                        </span>
                      </summary>
                      <div className="settings-checks">
                        {additionalMetrics.map((key) => (
                          <label key={key} title={metricHelp(key)}>
                            <input
                              type="checkbox"
                              checked={selected.metrics.includes(key)}
                              onChange={() => toggle("metrics", key)}
                            />
                            {metricLabel(key)}
                          </label>
                        ))}
                      </div>
                    </details>
                    {(!selected.metrics.length || !selected.charts.length) && (
                      <p className="settings-choice-notice" role="status">
                        {!selected.charts.length
                          ? "未选择图表，保存后当前视图将隐藏所有图表。"
                          : "未选择指标，保存后指标曲线将为空。"}
                        可用上方“使用推荐配置”恢复。
                      </p>
                    )}
                  </section>
                </div>
                <div className="settings-preview-column">
                  <section className="settings-row settings-statistic-options">
                    <div className="settings-section-heading">
                      <h2>统计值</h2>
                      <span>{selected.statistics.length} 项已选</span>
                    </div>
                    <p>
                      推荐均值 + P90。均值看整体水平；P90 表示 90%
                      的样本不超过它。
                    </p>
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
                    <p className="settings-statistic-help">
                      至少保留一项。统计值用于耗时、token
                      用量等分布指标；吞吐、并发等单值指标不拆分统计线。
                      运行监控的调和平均仅用于输入阶段吞吐、输出阶段吞吐；其他分布指标会忽略它，没有其他统计值时显示均值。
                    </p>
                  </section>
                </div>
                <div className="settings-editor-controls">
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
                  <section className="settings-row settings-layout-panel">
                    <div className="settings-section-heading">
                      <h2>图表布局</h2>
                      <p>超出每页容量后分页。</p>
                    </div>
                    <div className="settings-fields">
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
                </div>
                <div className="settings-preview-column">
                  <DisplayPreview view={view} preference={selected} />
                </div>
              </div>
            </div>
          )}
          {(tab === "charts" || dirty) && (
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
                        description:
                          "本浏览器的运行监控与测试结果将使用此设置。",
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
          )}
        </div>
      </div>
    </div>
  );
}
