import { Suspense, useEffect, useRef, useState } from "react";
import { useInView, useReducedMotion } from "framer-motion";
import { ChartLineUpIcon, PauseIcon, PlayIcon } from "@phosphor-icons/react";
import type Plotly from "plotly.js";
import Graph from "../PlotlyGraph";
import { ChartBoundary } from "../components";
import {
  demoWindow,
  metrics,
  scenarios,
  type DemoMetric,
  type DemoScenario,
} from "./demo-data";

export default function DemoDashboard() {
  const [metric, setMetric] = useState<DemoMetric>("throughput");
  const [scenario, setScenario] = useState<DemoScenario>("steady");
  const [tick, setTick] = useState(0);
  const reduced = useReducedMotion();
  const [running, setRunning] = useState(true);
  const panel = useRef<HTMLDivElement>(null);
  const plot = useRef<HTMLDivElement>(null);
  const graph = useRef<HTMLElement | null>(null);
  const fitGraph = (element: HTMLElement) => {
    const host = plot.current;
    if (!host?.clientWidth || !host.clientHeight) return;
    const frame = element.querySelector(".main-svg");
    if (
      frame &&
      Math.abs(Number(frame.getAttribute("width")) - host.clientWidth) <= 1 &&
      Math.abs(Number(frame.getAttribute("height")) - host.clientHeight) <= 1
    )
      return;
    const library = (window as Window & { Plotly: typeof Plotly }).Plotly;
    void library.relayout(element, {
      width: host.clientWidth,
      height: host.clientHeight,
    });
  };
  useEffect(() => {
    const element = plot.current;
    if (!element) return;
    const observer = new ResizeObserver(() => {
      if (graph.current) fitGraph(graph.current);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const visible = useInView(panel, { amount: 0.2 });
  const [tabVisible, setTabVisible] = useState(!document.hidden);
  useEffect(() => {
    const update = () => setTabVisible(!document.hidden);
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);
  useEffect(() => {
    if (reduced) setRunning(false);
  }, [reduced]);
  useEffect(() => {
    if (!running || !visible || !tabVisible) return;
    const timer = window.setInterval(() => setTick((value) => value + 1), 2000);
    return () => window.clearInterval(timer);
  }, [running, visible, tabVisible]);
  const samples = demoWindow(tick, scenario);
  const current = samples[samples.length - 1];
  return (
    <div
      ref={panel}
      className="demo-panel lp:min-w-0 lp:overflow-hidden lp:border lp:border-line lp:bg-panel"
    >
      <div className="lp:flex lp:flex-wrap lp:items-center lp:justify-between lp:gap-4 lp:border-b lp:border-line lp:px-6 lp:py-4">
        <div className="lp:flex lp:items-center lp:gap-3">
          <span className="lp:flex lp:size-8 lp:items-center lp:justify-center lp:rounded-lg lp:bg-raised lp:text-mint">
            <ChartLineUpIcon size={18} />
          </span>
          <div>
            <span className="lp:block lp:text-sm lp:font-semibold lp:text-white">
              推理性能监控
            </span>
            <span className="lp:block lp:text-xs lp:text-muted">交互预览</span>
          </div>
        </div>
        <span className="lp:rounded-full lp:border lp:border-line lp:px-3 lp:py-1 lp:text-xs lp:text-muted">
          演示数据
        </span>
      </div>
      <div className="lp:grid lp:grid-cols-2 lp:gap-4 lp:p-6 lp:sm:grid-cols-4">
        {(["throughput", "ttft", "e2e"] as const).map((key) => (
          <div key={key}>
            <div className="lp:mb-2 lp:text-xs lp:text-muted">
              {metrics[key].label}
            </div>
            <div className="demo-number lp:whitespace-nowrap lp:text-2xl lp:font-medium lp:tracking-tight lp:text-white">
              {current[key].toLocaleString("en-US")}
              <span className="lp:ml-1 lp:text-xs lp:font-normal lp:text-muted">
                {metrics[key].unit}
              </span>
            </div>
          </div>
        ))}
        <div>
          <div className="lp:mb-2 lp:text-xs lp:text-muted">当前并发</div>
          <div className="demo-number lp:text-2xl lp:font-medium lp:tracking-tight lp:text-white">
            {current.concurrency}
            <span className="lp:ml-1 lp:text-xs lp:text-muted">请求</span>
          </div>
        </div>
      </div>
      <div className="lp:flex lp:flex-wrap lp:items-center lp:justify-between lp:gap-3 lp:px-6">
        <div
          role="group"
          aria-label="预览指标"
          className="lp:flex lp:gap-1 lp:rounded-lg lp:bg-black lp:p-1"
        >
          {(Object.keys(metrics) as DemoMetric[]).map((key) => (
            <button
              key={key}
              aria-pressed={metric === key}
              onClick={() => setMetric(key)}
              className={`preview-tab ${metric === key ? "is-selected" : ""}`}
            >
              {metrics[key].label}
            </button>
          ))}
        </div>
        <label className="lp:flex lp:shrink-0 lp:items-center lp:gap-2 lp:whitespace-nowrap lp:text-xs lp:text-muted">
          <span>负载</span>
          <select
            aria-label="演示负载场景"
            value={scenario}
            onChange={(event) => {
              setScenario(event.target.value as DemoScenario);
              setTick(0);
            }}
            className="lp:rounded-lg lp:border lp:border-control lp:bg-panel lp:px-3 lp:py-2 lp:text-xs lp:text-white"
          >
            {Object.entries(scenarios).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div
        role="img"
        aria-label={`${scenarios[scenario]}的${metrics[metric].label}示例曲线，单位 ${metrics[metric].unit}。下方可展开数据表。`}
        className="lp:h-64 lp:px-2 lp:pt-4"
      >
        <div ref={plot} className="lp:h-full lp:w-full lp:min-w-0">
          <ChartBoundary>
            <Suspense
              fallback={
                <div
                  role="status"
                  className="lp:flex lp:h-full lp:items-center lp:justify-center lp:text-sm lp:text-muted"
                >
                  正在加载图表…
                </div>
              }
            >
              <Graph
                data={[
                  {
                    x: samples.map((sample) => sample.second),
                    y: samples.map((sample) => sample[metric]),
                    type: "scatter",
                    mode: "lines",
                    line: { color: "#83b1ff", width: 2.5, shape: "linear" },
                    fill: "tozeroy",
                    fillcolor: "rgba(131,177,255,0.06)",
                    hovertemplate: `%{x}s · %{y} ${metrics[metric].unit}<extra></extra>`,
                  },
                ]}
                layout={{
                  autosize: true,
                  margin: { l: 48, r: 24, t: 16, b: 40 },
                  paper_bgcolor: "transparent",
                  plot_bgcolor: "transparent",
                  font: {
                    family: "IBM Plex Sans Variable, PingFang SC, sans-serif",
                    size: 12,
                    color: "#adbbcf",
                  },
                  xaxis: {
                    title: { text: "示例时间 / s", font: { size: 12 } },
                    showgrid: false,
                    zeroline: false,
                    fixedrange: true,
                    nticks: 5,
                  },
                  yaxis: {
                    title: { text: metrics[metric].unit, font: { size: 12 } },
                    gridcolor: "#344257",
                    zeroline: false,
                    fixedrange: true,
                    rangemode: "tozero",
                    nticks: 4,
                  },
                  showlegend: false,
                  hovermode: "x",
                  transition: { duration: 0 },
                }}
                config={{
                  displayModeBar: false,
                  scrollZoom: false,
                }}
                onInitialized={(_figure, element) => {
                  graph.current = element;
                  // The parent may resize while the lazy chart is initializing.
                  fitGraph(element);
                }}
                onUpdate={(_figure, element) => fitGraph(element)}
                onPurge={() => {
                  graph.current = null;
                }}
                style={{ width: "100%", height: "100%" }}
              />
            </Suspense>
          </ChartBoundary>
        </div>
      </div>
      <div className="lp:flex lp:items-center lp:justify-between lp:gap-4 lp:border-t lp:border-line lp:px-6 lp:py-4">
        <span className="lp:flex lp:items-center lp:gap-2 lp:text-xs lp:text-muted">
          <span
            className={`lp:size-2 lp:rounded-full ${running ? "lp:bg-mint" : "lp:bg-muted"}`}
          />
          {running ? "示例流量 · 每 2 秒更新" : "示例流量已暂停"}
        </span>
        <button
          onClick={() => setRunning((value) => !value)}
          className="preview-pause lp:flex lp:items-center lp:gap-2 lp:text-xs"
          aria-label={running ? "暂停演示" : "继续演示"}
        >
          {running ? <PauseIcon size={14} /> : <PlayIcon size={14} />}
          {running ? "暂停" : "继续"}
        </button>
      </div>
      <details className="lp:border-t lp:border-line lp:px-6 lp:py-3 lp:text-xs lp:text-muted">
        <summary className="lp:cursor-pointer">查看最近 5 个示例采样</summary>
        <table className="lp:mt-3 lp:w-full lp:text-left">
          <caption className="lp:pb-2 lp:text-left">
            合成示例，不代表任何模型实测性能
          </caption>
          <thead>
            <tr>
              <th>时间 / s</th>
              <th>
                {metrics[metric].label} / {metrics[metric].unit}
              </th>
            </tr>
          </thead>
          <tbody>
            {samples.slice(-5).map((sample) => (
              <tr key={sample.second}>
                <td>{sample.second}</td>
                <td>{sample[metric]}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}
