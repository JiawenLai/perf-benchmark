import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import RunScene from "../src/RunScene";
import { SceneMetricPreview } from "../src/SceneCharts";
import type { Row } from "../src/api";
import { metricLabel, reasonLabel } from "../src/labels";
import type { SceneObservation } from "../src/Plot";

const plot = vi.hoisted(() => vi.fn());
const sampling = vi.hoisted(() => ({
  initial: undefined as SceneObservation | undefined,
  update: undefined as
    ((value: SceneObservation | undefined) => void) | undefined,
}));
vi.mock("../src/SceneLoadView", () => ({
  useSceneLoadView: () => {
    const [observation, setObservation] = useState(sampling.initial);
    sampling.update = setObservation;
    return { ref: { current: null }, observation, panel: <div>实测负载</div> };
  },
}));
vi.mock("../src/Plot", () => ({
  default: (props: {
    title: string;
    onRange?: (a: number, b: number) => void;
    chartType: string;
    rows: Row[];
  }) => {
    plot(props);
    return (
      <button
        data-chart-type={props.chartType}
        onClick={() => props.onRange?.(100, 200)}
      >
        {"框选" + props.title}
      </button>
    );
  },
}));
const clients: QueryClient[] = [];
beforeEach(() => {
  sampling.initial = undefined;
  sampling.update = undefined;
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(private callback: IntersectionObserverCallback) {}
      observe(target: Element) {
        this.callback(
          [{ target, isIntersecting: true } as IntersectionObserverEntry],
          this as unknown as IntersectionObserver,
        );
      }
      disconnect() {}
    },
  );
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  plot.mockClear();
  localStorage.clear();
});
const defaults = [
  "ttft",
  "tpot",
  "e2e",
  "itl",
  "input_tokens",
  "output_tokens",
];
const trials: Row[] = [
  { trial_id: "first", name: "基准", ordinal: 0, status: "succeeded" },
  { trial_id: "active", name: "高负载", ordinal: 1, status: "running" },
];
function provider(children: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  clients.push(client);
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}
function app(
  options: {
    selected?: string;
    preview?: boolean;
    metrics?: Row[];
    observation?: SceneObservation;
    seriesFetch?: (url: URL, signal?: AbortSignal) => Promise<Response>;
  } = {},
) {
  sampling.initial = options.observation;
  const read = vi.fn(async (input: URL, init?: RequestInit) =>
    options.seriesFetch
      ? options.seriesFetch(input, init?.signal ?? undefined)
      : new Response(JSON.stringify({ items: [] })),
  );
  vi.stubGlobal("fetch", read);
  const onTrial = vi.fn();
  const onDiagnostic = vi.fn();
  function Harness() {
    const [params, setParams] = useState(
      new URLSearchParams(options.selected ? { trial: options.selected } : {}),
    );
    const range = (from: number, to: number) => {
      const next = new URLSearchParams(params);
      next.set("from", String(from));
      next.set("to", String(to));
      setParams(next);
    };
    return (
      <>
        <RunScene
          id="run"
          run={{
            name: "真实测试",
            status: "running",
            run_url: "diagnostic/run",
          }}
          trials={trials}
          metrics={options.metrics ?? []}
          params={params}
          onTrial={onTrial}
          onSettings={(values) =>
            setParams((current) => {
              const next = new URLSearchParams(current);
              Object.entries(values).forEach(([key, value]) =>
                next.set(key, value),
              );
              return next;
            })
          }
          onDiagnostic={onDiagnostic}
          onRange={range}
          metricControls={<button>切换统计范围</button>}
          timeControls={<button>重置趋势时段</button>}
        />
        {options.preview && (
          <SceneMetricPreview id="run" params={params} onRange={range} />
        )}
      </>
    );
  }
  return { ...render(provider(<Harness />)), read, onTrial, onDiagnostic };
}
function urls(read: ReturnType<typeof vi.fn>) {
  return read.mock.calls.map(([url]) => url as URL);
}
async function ready() {
  await waitFor(() =>
    expect(screen.getAllByRole("button", { name: /^框选/ })).toHaveLength(6),
  );
}

describe("测试过程多指标监控", () => {
  it("offers HM only for throughput curves and sends the selected statistic", async () => {
    const view = app({ preview: true });
    await waitFor(() =>
      expect(screen.getByRole("combobox", { name: "现场指标" })).toBeTruthy(),
    );
    const metric = screen.getByRole("combobox", { name: "现场指标" });
    const statistic = screen.getByRole("combobox", { name: "分布曲线" });
    expect(within(statistic).queryByRole("option", { name: /HM/ })).toBeNull();
    fireEvent.change(metric, { target: { value: "decode_throughput" } });
    expect(within(statistic).getByRole("option", { name: /HM/ })).toBeTruthy();
    fireEvent.change(statistic, { target: { value: "hm" } });
    await waitFor(() =>
      expect(urls(view.read).at(-1)?.searchParams.get("statistics")).toBe("hm"),
    );
    fireEvent.change(metric, { target: { value: "ttft" } });
    await waitFor(() =>
      expect(urls(view.read).at(-1)?.searchParams.get("statistics")).toBe("am"),
    );
  });
  it("uses global HM only on throughput cards", async () => {
    const view = app();
    await ready();
    fireEvent.change(screen.getByRole("combobox", { name: "监控指标 1" }), {
      target: { value: "decode_throughput" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: "监控分布曲线" }), {
      target: { value: "hm" },
    });
    await waitFor(() =>
      expect(
        urls(view.read).some(
          (url) =>
            url.searchParams.get("metric") === "decode_throughput" &&
            url.searchParams.get("statistics") === "hm",
        ),
      ).toBe(true),
    );
    expect(
      urls(view.read).some(
        (url) =>
          url.searchParams.get("metric") === "tpot" &&
          url.searchParams.get("statistics") === "hm",
      ),
    ).toBe(false);
  });
  it("shows all six recommended metrics immediately with mean and P90", async () => {
    const view = app();
    await ready();
    expect(
      urls(view.read)
        .map((url) => url.searchParams.get("metric"))
        .sort(),
    ).toEqual([...defaults].sort());
    expect(urls(view.read)).toHaveLength(6);
    expect(
      urls(view.read).every(
        (url) => url.searchParams.get("statistics") === "am,p90",
      ),
    ).toBe(true);
    expect(screen.queryByText("更多现场指标")).toBeNull();
    expect(screen.queryByRole("link", { name: "自定义监控曲线" })).toBeNull();
  });
  it("mounts six distinct real series without querying removed stage data", async () => {
    const view = app();
    await ready();
    const queries = urls(view.read);
    expect(queries).toHaveLength(6);
    expect(queries.every((url) => url.pathname.endsWith("/series"))).toBe(true);
    expect(queries.map((url) => url.searchParams.get("metric")).sort()).toEqual(
      [...defaults].sort(),
    );
    expect(
      queries
        .filter((url) =>
          ["workload_completion", "actual_in_flight_concurrency"].includes(
            url.searchParams.get("metric")!,
          ),
        )
        .every((url) => url.searchParams.get("statistics") === "value"),
    ).toBe(true);
    expect(
      queries
        .filter((url) => defaults.includes(url.searchParams.get("metric")!))
        .every((url) => url.searchParams.get("statistics") === "am,p90"),
    ).toBe(true);
    expect(
      screen.queryByRole("region", { name: "Run 级阶段状态场景" }),
    ).toBeNull();
  });
  it("changes all distribution charts together while retaining scalar value semantics", async () => {
    const view = app();
    await ready();
    fireEvent.change(screen.getByRole("combobox", { name: "监控指标 5" }), {
      target: { value: "workload_completion" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: "监控指标 6" }), {
      target: { value: "actual_in_flight_concurrency" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: "监控分布曲线" }), {
      target: { value: "p90" },
    });
    await waitFor(() =>
      expect(
        urls(view.read).filter(
          (url) => url.searchParams.get("statistics") === "p90",
        ),
      ).toHaveLength(4),
    );
    expect(
      urls(view.read).filter(
        (url) => url.searchParams.get("statistics") === "value",
      ),
    ).toHaveLength(2);
  });
  it("offers nineteen grouped metrics per card and replaces only the selected card", async () => {
    const view = app();
    await ready();
    const select = screen.getByRole("combobox", { name: "监控指标 1" });
    expect(within(select).getAllByRole("option")).toHaveLength(19);
    expect(select.querySelectorAll("optgroup")).toHaveLength(4);
    fireEvent.change(select, { target: { value: "workload_prompt" } });
    const chart = await screen.findByRole("button", {
      name: "框选" + metricLabel("workload_prompt"),
    });
    expect(chart.getAttribute("data-chart-type")).toBe("bar");
    expect(urls(view.read)).toHaveLength(7);
    expect(urls(view.read).at(-1)?.searchParams.get("statistics")).toBe(
      "value",
    );
    expect(screen.getAllByRole("button", { name: /^框选/ })).toHaveLength(6);
  });
  it("shares the selected Trial and brushed time range across all six charts", async () => {
    const view = app({ selected: "active" });
    await ready();
    fireEvent.click(
      screen.getByRole("button", { name: "框选" + metricLabel("ttft") }),
    );
    await waitFor(() =>
      expect(
        urls(view.read).filter((url) => url.searchParams.get("from") === "100"),
      ).toHaveLength(6),
    );
    expect(
      urls(view.read).every(
        (url) => url.searchParams.get("trial") === "active",
      ),
    ).toBe(true);
    expect(
      urls(view.read)
        .filter((url) => url.searchParams.get("from") === "100")
        .every((url) => url.searchParams.get("to") === "200"),
    ).toBe(true);
  });
  it("uses API metric scope without inventing task counters or zero values", async () => {
    app({
      selected: "active",
      metrics: [
        {
          scope: "trial",
          scope_id: "first",
          metric: "workload_rps",
          statistic: "value",
          value: 999,
          unit: "req/s",
          availability: "available",
        },
        {
          scope: "trial",
          scope_id: "active",
          metric: "workload_rps",
          statistic: "value",
          value: 12,
          unit: "req/s",
          availability: "available",
        },
        {
          scope: "trial",
          scope_id: "active",
          metric: "ttft",
          statistic: "p90",
          value: 0.14,
          unit: "s",
          availability: "available",
        },
      ],
    });
    await ready();
    const totals = screen.getByRole("region", { name: "关键性能指标" });
    expect(totals.textContent).toContain("12");
    expect(within(totals).getByText("140.00", { exact: true })).toBeTruthy();
    expect(within(totals).getByText("ms", { exact: true })).toBeTruthy();
    expect(totals.textContent).not.toContain("999");
    expect(totals.textContent).toContain("尚无记录");
    expect(totals.textContent).not.toContain("累计成功");
  });
  it("keeps raw Trial identity and real diagnostic navigation available", async () => {
    const view = app();
    await ready();
    const select = screen.getByRole("navigation", { name: "现场轮次" });
    expect(
      within(select)
        .getByRole("button", { name: /轮次 1 · 基准/ })
        .getAttribute("title"),
    ).toBe("first");
    fireEvent.click(
      within(select).getByRole("button", { name: /轮次 2 · 高负载/ }),
    );
    expect(view.onTrial).toHaveBeenCalledWith("active");
    expect(screen.getByRole("group", { name: "趋势时间范围" })).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: "查看服务与 GPU / NPU 监控 →" }),
    );
    expect(view.onDiagnostic).toHaveBeenCalledWith("diagnostic/run");
  });
  it("passes unavailable facts through to the plot without replacing them by zero", async () => {
    const fact = {
      metric: "itl",
      statistic: "am",
      availability: "unavailable",
      reason: "non_streaming_response",
      value: null,
      time: 100,
      unit: "ms",
    };
    app({
      seriesFetch: async (url) =>
        new Response(
          JSON.stringify({
            items: url.searchParams.get("metric") === "itl" ? [fact] : [],
          }),
        ),
    });
    await ready();
    const call = plot.mock.calls.find(
      ([props]) => props.title === metricLabel("itl"),
    );
    expect(call?.[0].rows).toEqual([fact]);
  });
  it("aborts a pending metric when its card is changed", async () => {
    let pending: AbortSignal | undefined;
    app({
      seriesFetch: (url, signal) => {
        if (url.searchParams.get("metric") !== "ttft")
          return Promise.resolve(new Response(JSON.stringify({ items: [] })));
        pending = signal;
        return new Promise((_resolve, reject) =>
          signal?.addEventListener(
            "abort",
            () => reject(new DOMException("aborted", "AbortError")),
            { once: true },
          ),
        );
      },
    });
    await waitFor(() => expect(pending).toBeTruthy());
    fireEvent.change(screen.getByRole("combobox", { name: "监控指标 1" }), {
      target: { value: "decode_throughput" },
    });
    await screen.findByRole("button", {
      name: "框选" + metricLabel("decode_throughput"),
    });
    expect(pending?.aborted).toBe(true);
  });
  it("bounds active reads to four and aborts them when the view unmounts", async () => {
    const signals: AbortSignal[] = [];
    const view = app({
      seriesFetch: (_url, signal) => {
        if (signal) signals.push(signal);
        return new Promise((_resolve, reject) =>
          signal?.addEventListener(
            "abort",
            () => reject(new DOMException("aborted", "AbortError")),
            { once: true },
          ),
        );
      },
    });
    await waitFor(() => expect(signals).toHaveLength(4));
    expect(view.read).toHaveBeenCalledTimes(4);
    view.unmount();
    await waitFor(() =>
      expect(signals.every((signal) => signal.aborted)).toBe(true),
    );
  });
  it("shares cached input-token reads across cards and sends value for workload metrics", async () => {
    const view = app();
    await ready();
    const metric = screen.getByRole("combobox", { name: "监控指标 1" });
    fireEvent.change(metric, { target: { value: "input_tokens" } });
    expect(
      new Set(urls(view.read).map((url) => url.searchParams.get("metric")))
        .size,
    ).toBe(6);
    expect(view.read).toHaveBeenCalledTimes(6);
    fireEvent.change(metric, { target: { value: "workload_total" } });
    await waitFor(() =>
      expect(
        urls(view.read).some(
          (url) =>
            url.searchParams.get("metric") === "workload_total" &&
            url.searchParams.get("statistics") === "value",
        ),
      ).toBe(true),
    );
  });
  it("preserves the auxiliary metric statistics selector and scalar semantics", async () => {
    const view = app({ preview: true });
    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: /^框选/ })).toHaveLength(7),
    );
    expect(
      new Set(urls(view.read).map((url) => url.searchParams.get("metric")))
        .size,
    ).toBe(6);
    expect(
      screen
        .getByRole("combobox", { name: "现场指标" })
        .getAttribute("aria-label"),
    ).toBe("现场指标");
    const region = screen.getByRole("region", { name: "更多性能趋势" });
    expect(region.getAttribute("data-metric")).toBe("input_tokens");
    fireEvent.change(
      within(region).getByRole("combobox", { name: "现场指标" }),
      { target: { value: "workload_total" } },
    );
    await waitFor(() =>
      expect(
        urls(view.read).some(
          (url) =>
            url.searchParams.get("metric") === "workload_total" &&
            url.searchParams.get("statistics") === "value",
        ),
      ).toBe(true),
    );
    expect(
      (
        within(region).getByRole("combobox", {
          name: "分布曲线",
        }) as HTMLSelectElement
      ).disabled,
    ).toBe(true);
  });
  it("starts only visible card reads and aborts a card when it leaves the viewport", async () => {
    const callbacks: IntersectionObserverCallback[] = [];
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        constructor(callback: IntersectionObserverCallback) {
          callbacks.push(callback);
        }
        observe() {}
        disconnect() {}
      },
    );
    const signals: AbortSignal[] = [];
    const view = app({
      seriesFetch: (_url, signal) => {
        if (signal) signals.push(signal);
        return new Promise((_resolve, reject) =>
          signal?.addEventListener(
            "abort",
            () => reject(new DOMException("aborted", "AbortError")),
            { once: true },
          ),
        );
      },
    });
    expect(view.read).not.toHaveBeenCalled();
    expect(plot).not.toHaveBeenCalled();
    act(() =>
      callbacks[0](
        [{ isIntersecting: true } as IntersectionObserverEntry],
        {} as IntersectionObserver,
      ),
    );
    await waitFor(() => expect(signals).toHaveLength(1));
    act(() =>
      callbacks[0](
        [{ isIntersecting: false } as IntersectionObserverEntry],
        {} as IntersectionObserver,
      ),
    );
    await waitFor(() => expect(signals[0].aborted).toBe(true));
    expect(view.read).toHaveBeenCalledTimes(1);
    expect(plot).not.toHaveBeenCalled();
  });
  it("displays time in milliseconds using copies while preserving zero and unavailable facts", async () => {
    const ttft = [
      {
        metric: "ttft",
        statistic: "am",
        availability: "available",
        value: 1.25,
        unit: "s",
        time: 100,
      },
      {
        metric: "ttft",
        statistic: "am",
        availability: "available",
        value: 0,
        unit: "s",
        time: 200,
      },
      {
        metric: "ttft",
        statistic: "am",
        availability: "unavailable",
        value: null,
        reason: "non_streaming_response",
        unit: "s",
        time: 300,
      },
    ];
    const tpot = [
      {
        metric: "tpot",
        statistic: "am",
        availability: "available",
        value: 2.3,
        unit: "ms",
        time: 100,
      },
    ];
    app({
      seriesFetch: async (url) =>
        new Response(
          JSON.stringify({
            items:
              url.searchParams.get("metric") === "ttft"
                ? ttft
                : url.searchParams.get("metric") === "tpot"
                  ? tpot
                  : [],
          }),
        ),
    });
    await ready();
    const timeRows = plot.mock.calls.find(
      ([props]) => props.title === metricLabel("ttft"),
    )?.[0].rows;
    expect(timeRows.map((row: Row) => [row.value, row.unit])).toEqual([
      [1250, "ms"],
      [0, "ms"],
      [null, "ms"],
    ]);
    expect(timeRows[2].reason).toBe("non_streaming_response");
    expect(
      plot.mock.calls.find(
        ([props]) => props.title === metricLabel("tpot"),
      )?.[0].rows,
    ).toEqual(tpot);
    expect(ttft[0].value).toBe(1.25);
    expect(ttft[0].unit).toBe("s");
  });
  it("keeps complete curves while showing only recorded current bucket values without extra requests", async () => {
    const facts = [
      {
        series: "first-am",
        scope_id: "first",
        metric: "ttft",
        statistic: "am",
        availability: "available",
        value: 1,
        unit: "s",
        time: 0,
        end_time: 10000,
      },
      {
        series: "first-am",
        scope_id: "first",
        metric: "ttft",
        statistic: "am",
        availability: "available",
        value: 0,
        unit: "s",
        time: 10000,
        end_time: 20000,
      },
      {
        series: "first-am",
        scope_id: "first",
        metric: "ttft",
        statistic: "am",
        availability: "unavailable",
        value: null,
        unit: "s",
        time: 30000,
        end_time: 40000,
        reason: "non_streaming_response",
      },
    ];
    const head: SceneObservation = {
      at: 5000,
      from: 0,
      to: 40000,
    };
    const view = app({
      observation: head,
      seriesFetch: async (url) =>
        new Response(
          JSON.stringify({
            items: url.searchParams.get("metric") === "ttft" ? facts : [],
          }),
        ),
    });
    await ready();
    const lastRows = () =>
      plot.mock.calls
        .filter(([props]) => props.title === metricLabel("ttft"))
        .at(-1)![0].rows;
    const first = lastRows();
    expect(first.map((row: Row) => row.time)).toEqual([0, 10000, 30000]);
    expect(
      screen.getByRole("group", { name: metricLabel("ttft") + "游标采样值" })
        .textContent,
    ).toContain("1,000");
    act(() => sampling.update?.({ ...head, at: 5200 }));
    expect(lastRows()).toBe(first);
    expect(view.read).toHaveBeenCalledTimes(6);
    act(() => sampling.update?.({ ...head, at: 15000 }));
    expect(lastRows()).toBe(first);
    const values = screen.getByRole("group", {
      name: metricLabel("ttft") + "游标采样值",
    });
    expect(values.textContent).toContain("0 ms");
    act(() => sampling.update?.({ ...head, at: 25000 }));
    expect(values.textContent).toContain("该 10 秒桶无记录");
    expect(lastRows()).toBe(first);
    act(() => sampling.update?.({ ...head, at: 35000 }));
    expect(within(values).getByText("N/A").getAttribute("title")).toBe(
      reasonLabel("non_streaming_response"),
    );
    expect(lastRows()).toHaveLength(3);
    expect(facts[0].value).toBe(1);
    expect(urls(view.read).every((url) => !url.searchParams.has("at"))).toBe(
      true,
    );
  });
  it("keeps live curves complete and restores the original view in full-curve mode", async () => {
    const facts = [
      {
        series: "first-am",
        scope_id: "first",
        metric: "ttft",
        statistic: "am",
        availability: "available",
        value: 1,
        unit: "s",
        time: 0,
        end_time: 10000,
      },
      {
        series: "first-am",
        scope_id: "first",
        metric: "ttft",
        statistic: "am",
        availability: "available",
        value: 2,
        unit: "s",
        time: 10000,
        end_time: 20000,
      },
    ];
    app({
      observation: { at: 5000, from: 0, to: 20000 },
      seriesFetch: async (url) =>
        new Response(
          JSON.stringify({
            items: url.searchParams.get("metric") === "ttft" ? facts : [],
          }),
        ),
    });
    await ready();
    const latest = () =>
      plot.mock.calls
        .filter(([props]) => props.title === metricLabel("ttft"))
        .at(-1)![0];
    expect(latest().rows).toHaveLength(2);
    const complete = latest().rows;
    act(() => sampling.update?.(undefined));
    expect(latest().rows).toBe(complete);
    expect(latest().observation).toBeUndefined();
    expect(
      screen.queryByRole("group", { name: metricLabel("ttft") + "游标采样值" }),
    ).toBeNull();
  });
});
