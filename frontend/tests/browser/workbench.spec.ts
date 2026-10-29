import {
  expect,
  test,
  type FrameLocator,
  type Locator,
  type Page,
} from "@playwright/test";
import type { Layout } from "plotly.js";

type AxisRangeUpdate = Partial<Layout> & {
  "xaxis.range": [string, string];
};

const metricNames: Record<string, string> = {
  ttft: "首个输出耗时（TTFT）",
  tpot: "每 token 输出耗时（TPOT）",
  workload_completion: "整体输出吞吐",
  actual_in_flight_concurrency: "同时执行的请求数",
  itl: "输出间隔（ITL）",
  e2e: "请求总耗时（E2E）",
  input_tokens: "输入 token 数",
  output_tokens: "输出 token 数",
  workload_prompt: "整体输入吞吐",
  workload_total: "整体 token 吞吐",
  prefill_throughput: "输入阶段吞吐",
  decode_throughput: "输出阶段吞吐",
  output_tokens_per_event_estimate: "每次输出的 token 数（估算）",
  speculative_acceptance_proxy: "推测解码接受率（代理估算）",
};
const defaultSceneMetrics = [
  "ttft",
  "tpot",
  "itl",
  "e2e",
  "workload_completion",
  "actual_in_flight_concurrency",
  "input_tokens",
];
const loadSceneMetrics = [
  "actual_in_flight_concurrency",
  "workload_completion",
  "offered_rps",
  "pre_output_concurrency",
  "output_concurrency",
  "completed_rps",
];
const defaultSceneRequests = [
  ...new Set([...defaultSceneMetrics, ...loadSceneMetrics]),
];
const scalarMetrics = new Set([
  "workload_prompt",
  "workload_completion",
  "workload_total",
  "actual_in_flight_concurrency",
]);

async function assertSceneCharts(page: Page, mainMetric = "ttft", prefix = "") {
  const panels = page.locator(".scene-monitor-card, .scene-metric-preview");
  await expect(page.locator(".scene-monitor-card")).toHaveCount(6);
  await expect(page.locator(".scene-metric-preview")).toHaveCount(1);
  await expect(panels).toHaveCount(7);
  let plots = 0;
  let points = 0;
  const current = new URLSearchParams(page.url().split("?")[1]);
  const mainStatistics = await page
    .getByRole("combobox", { name: "监控分布曲线", exact: true })
    .inputValue();
  const extraStatistics = await page
    .getByRole("combobox", { name: "分布曲线", exact: true })
    .inputValue();
  const metrics = [mainMetric, ...defaultSceneMetrics.slice(1)];
  for (const [index, metric] of metrics.entries()) {
    const preview = index === 6;
    const statistics = preview ? extraStatistics : mainStatistics;
    const query = new URLSearchParams({
      metric,
      statistics: scalarMetrics.has(metric) ? "value" : statistics,
    });
    for (const key of ["trial", "from", "to"])
      if (current.has(key)) query.set(key, current.get(key)!);
    const response = await page.request.get(
      `${prefix}/api/runs/edges-64/series?${query}`,
    );
    expect(response.ok()).toBe(true);
    const result = await response.json();
    const rows: {
      availability: string;
      time: number | null;
      value: number | null;
      reason?: string;
      unavailable_reason?: string;
    }[] = result.items;
    const drawable = rows.some(
      (row) =>
        row.availability === "available" &&
        typeof row.time === "number" &&
        Number.isFinite(row.time) &&
        typeof row.value === "number" &&
        Number.isFinite(row.value),
    );
    const panel = preview
      ? page.locator(".scene-metric-preview")
      : page.locator(".scene-monitor-card").nth(index);
    await expect(panel).toHaveAttribute("data-metric", metric);
    await expect(panel).toHaveAttribute(
      "aria-label",
      preview ? "更多性能趋势" : `${metricNames[metric]}监控`,
    );
    await panel.scrollIntoViewIfNeeded();
    await expect(panel.locator(".js-plotly-plot")).toHaveCount(
      drawable ? 1 : 0,
    );
    if (drawable) {
      plots++;
      points += rows.length;
    } else {
      const empty = panel.getByRole("status");
      await expect(empty).toBeVisible();
      await expect(empty).toHaveAttribute("aria-label", metricNames[metric]);
      await expect(empty).toContainText(
        rows.length
          ? "此指标没有可用数值。"
          : "所选时段内还没有这项指标的数据。",
      );
      for (const reason of new Set(
        rows.map((row) => row.reason ?? row.unavailable_reason).filter(Boolean),
      ))
        expect(await empty.locator("p[title]").getAttribute("title")).toContain(
          reason!,
        );
    }
  }
  return { plots, points, panels: 7 };
}

async function assertResultCharts(page: Page) {
  const fullResults = new URL(page.url()).hash
    .split("?")[0]
    .endsWith("/results");
  const dashboard = page.locator(
    fullResults ? ".result-dashboard" : ".result-dashboard-focus",
  );
  await expect(dashboard).toBeVisible();
  // The shared load panel precedes this lazy chart region; scroll it into view
  // just as a user does before checking the actual Plotly data.
  await dashboard.scrollIntoViewIfNeeded();
  await expect(
    dashboard.getByRole("combobox", {
      name: fullResults ? "负载横轴" : "主图",
      exact: true,
    }),
  ).toBeVisible();
  if (fullResults) {
    await expect(dashboard.locator(".result-chart-card")).toHaveCount(12);
  } else {
    await expect(dashboard.locator(".result-chart-card")).toHaveCount(1);
    await expect(
      page.locator(".result-dashboard-support .result-chart-card"),
    ).toHaveCount(1);
  }
  let plots: { x: string; y: string; points: number }[] = [];
  await expect
    .poll(async () => {
      const snapshot = await dashboard
        .locator(".js-plotly-plot")
        .evaluateAll((elements) =>
          elements.map((element) => {
            const graph = element as HTMLElement & {
              _fullLayout?: {
                xaxis?: { type: string };
                yaxis?: { type: string };
              };
              data?: { y?: unknown[] }[];
            };
            const layout = graph._fullLayout;
            if (!layout?.xaxis || !layout.yaxis || !graph.data) return null;
            return {
              x: layout.xaxis.type,
              y: layout.yaxis.type,
              points: graph.data.reduce(
                (count, trace) => count + (trace.y?.length ?? 0),
                0,
              ),
            };
          }),
        );
      if (!snapshot.length || snapshot.some((plot) => plot === null))
        return false;
      plots = snapshot.filter((plot) => plot !== null);
      return true;
    })
    .toBe(true);
  expect(plots.every((plot) => plot.x !== "date" && plot.y !== "date")).toBe(
    true,
  );
  return {
    plots: plots.length,
    points: plots.reduce((count, plot) => count + plot.points, 0),
  };
}

async function diagnosticLogin(diagnostic: FrameLocator, ready: Locator) {
  const login = diagnostic.locator('input[name="user"]');
  await expect
    .poll(async () => (await login.count()) + (await ready.count()), {
      timeout: 30_000,
    })
    .toBeGreaterThan(0);
  if (await login.count()) {
    const user = process.env.GRAFANA_TEST_USER;
    const password = process.env.GRAFANA_TEST_PASSWORD;
    if (!user || !password)
      throw new Error(
        "Explicit GRAFANA_TEST_USER and GRAFANA_TEST_PASSWORD are required for the authenticated diagnostic stack",
      );
    await login.fill(user);
    await diagnostic.locator('input[name="password"]').fill(password);
    await diagnostic.locator('button[type="submit"]').click();
  }
  await expect(ready).toBeVisible({ timeout: 30_000 });
}

function serviceMonitorLink(page: Page) {
  return page
    .getByRole("region", { name: "推理服务监控", exact: true })
    .getByRole("link", { name: "展开 ↗", exact: true });
}

test("terminal Desk defaults to results and keeps real Trial and request selection across detail routes", async ({
  page,
  request,
}, testInfo) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  let active = 0,
    peak = 0,
    completed = 0;
  const pending = new Set<object>();
  const onRequest = (r: { url: () => string }) => {
    if (new URL(r.url()).pathname.startsWith("/api/")) {
      pending.add(r);
      active++;
      peak = Math.max(peak, active);
    }
  };
  const finish = (r: object) => {
    if (pending.delete(r)) {
      active--;
      completed++;
    }
  };
  page.on("request", onRequest);
  page.on("requestfinished", finish);
  page.on("requestfailed", finish);
  await page.goto("/#/runs/edges-64?from=0&to=now");
  await expect(
    page
      .getByRole("tablist", { name: "主舞台视图", exact: true })
      .getByRole("tab"),
  ).toHaveCount(2);
  await expect(
    page.getByRole("tab", { name: "测试结果", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(
    page.getByRole("heading", { name: "负载与响应", exact: true }),
  ).toBeVisible();
  const load = page.locator(".traffic-frame").first();
  await expect(page.locator(".scene-traffic")).toHaveAttribute(
    "data-state",
    "complete",
  );
  await expect(page.getByRole("slider")).toHaveCount(0);
  await expect(
    page.getByRole("combobox", { name: /回放速度|倍速/ }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: /播放|回放|跟随|完整曲线/ }),
  ).toHaveCount(0);
  await expect(load.locator(".traffic-trend .js-plotly-plot")).toBeVisible();
  await expect(page.locator(".traffic-stream, .traffic-profile")).toHaveCount(
    0,
  );
  const phases = load.locator(".traffic-phase-details");
  await expect(phases).toHaveJSProperty("open", false);
  await phases.getByText("请求阶段明细", { exact: true }).click();
  await expect(phases.getByText("首输出前", { exact: true })).toBeVisible();
  await phases.getByText("请求阶段明细", { exact: true }).click();
  await expect(phases).toHaveJSProperty("open", false);
  await assertResultCharts(page);
  const sceneTab = page.getByRole("tab", { name: "压测现场", exact: true });
  const scene = page.locator(".run-scene");
  const evidence = page.locator(".trace-pane");
  await sceneTab.click();
  await expect(sceneTab).toHaveAttribute("aria-selected", "true");
  await expect(
    scene.getByRole("region", { name: "当前范围性能指标", exact: true }),
  ).toBeVisible();
  await expect(page.locator(".results-workspace")).toHaveCount(0);
  await expect(page.locator("iframe")).toHaveCount(0);
  await expect(evidence).toHaveCount(0);
  await expect(
    page.getByRole("region", { name: "请求与资源诊断摘要", exact: true }),
  ).toBeVisible();
  await expect.poll(() => active).toBe(0);
  const beforeRefresh = completed;
  await page.getByRole("button", { name: "刷新", exact: true }).click();
  await expect.poll(() => completed).toBeGreaterThan(beforeRefresh);
  await expect.poll(() => active).toBe(0);
  expect(peak).toBeLessThanOrEqual(4);
  console.log(
    "Desk initial load, scene selection and refresh",
    JSON.stringify({ peak, completed }),
  );
  page.off("request", onRequest);
  page.off("requestfinished", finish);
  page.off("requestfailed", finish);

  const trialResponse = await request.get("/api/runs/edges-64/trials");
  expect(trialResponse.ok()).toBe(true);
  const trial = (await trialResponse.json()).items[0];
  const trialChoice = scene.getByRole("combobox", {
    name: "现场轮次",
    exact: true,
  });
  await trialChoice.selectOption(trial.trial_id);
  await expect(trialChoice).toHaveValue(trial.trial_id);
  await expect(page).toHaveURL(
    new RegExp(`trial=${encodeURIComponent(trial.trial_id)}`),
  );
  await page.screenshot({
    path: testInfo.outputPath("scene-desktop.png"),
    fullPage: true,
  });
  await page.getByRole("link", { name: "完整 Trace ↗", exact: true }).click();
  await expect(page).toHaveURL(/\/trace\?/);

  const query = new URLSearchParams({
    from: "0",
    to: "now",
    trial: trial.trial_id,
    page_size: "6",
  });
  const requestsResponse = await request.get(
    `/api/runs/edges-64/requests?${query}`,
  );
  expect(requestsResponse.ok()).toBe(true);
  const requests = (await requestsResponse.json()).items;
  expect(requests.length).toBeGreaterThan(0);
  const cards = evidence.locator(".trace-request-card");
  await expect(cards).toHaveCount(requests.length);
  await cards.first().click();
  await expect(page).toHaveURL(
    new RegExp(`selected_turn=${encodeURIComponent(requests[0].turn_id)}`),
  );
  await expect(cards.first()).toHaveAttribute("aria-pressed", "true");
  await expect(
    evidence.getByRole("heading", { name: "客户端终态区间", exact: true }),
  ).toBeVisible();
  await expect(
    evidence.getByText("正在展开执行证据…", { exact: true }),
  ).toHaveCount(0);
  await expect(evidence.getByRole("alert")).toHaveCount(0);
  const timelineQuery = new URLSearchParams({
    from: "0",
    to: "now",
    trial: trial.trial_id,
    detail: "1",
    selected_turn: requests[0].turn_id,
  });
  const timelineResponse = await request.get(
    `/api/runs/edges-64/timeline?${timelineQuery}`,
  );
  expect(timelineResponse.ok()).toBe(true);
  const timeline = await timelineResponse.json();
  const intervals = evidence.getByTestId("trace-waterfall-viewport");
  if (timeline.items.length) {
    await expect(intervals).toBeVisible();
    const rendered = intervals.locator("[data-interval-id]");
    expect(await rendered.count()).toBeGreaterThan(0);
    expect(await rendered.count()).toBeLessThanOrEqual(timeline.items.length);
    const ids = await rendered.evaluateAll((rows) =>
      rows.map((row) => row.getAttribute("data-interval-id")),
    );
    expect(
      ids.every((id) =>
        timeline.items.some((item: { id: string }) => item.id === id),
      ),
    ).toBe(true);
  } else {
    await expect(intervals).toHaveCount(0);
  }
  if (timeline.summary?.[0]?.state === "trace_disabled")
    await expect(evidence).toContainText(
      "本次测试未开启 Trace，正式请求指标仍可查看。",
    );
  await evidence.screenshot({
    path: testInfo.outputPath("scene-request.png"),
  });

  await page.getByRole("link", { name: "← 返回工作台", exact: true }).click();
  await expect(sceneTab).toHaveAttribute("aria-selected", "true");
  const original = page.url();
  const pages = page.context().pages().length;
  const runResponse = await request.get("/api/runs/edges-64");
  expect(runResponse.ok()).toBe(true);
  const runRecord = (await runResponse.json()).items[0];
  const diagnosticExpired = runRecord.trend_status === "超出 7 天诊断保留期";
  await scene
    .getByRole("button", { name: "查看服务与 GPU 监控 →", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "监控与排查", exact: true }),
  ).toBeVisible();
  await expect(page).toHaveURL(/\/diagnostics\?/);
  if (diagnosticExpired) {
    await expect(page.locator("iframe")).toHaveCount(0);
    await expect(page.getByRole("status")).toContainText(
      "已超出七天诊断保留期，正式汇总仍可查看。",
    );
  } else {
    await expect(page.locator("iframe")).toHaveAttribute(
      "src",
      /\/d\/perf-run\?.*var-run=edges-64/,
    );
  }
  const diagnosticScope = new URLSearchParams(page.url().split("?")[1]);
  expect(diagnosticScope.get("source")).toBe(runRecord.run_url || null);
  diagnosticScope.delete("source");
  expect(Object.fromEntries(diagnosticScope)).toEqual(
    Object.fromEntries(new URLSearchParams(original.split("?")[1])),
  );
  expect(page.context().pages()).toHaveLength(pages);
  await page.getByRole("link", { name: "← 返回工作台", exact: true }).click();
  expect(page.url()).toBe(original);
  await expect(page.locator("iframe")).toHaveCount(0);
  await expect(sceneTab).toHaveAttribute("aria-selected", "true");
  expect(
    new URLSearchParams(page.url().split("?")[1]).get("selected_turn"),
  ).toBe(requests[0].turn_id);

  await page.getByRole("tab", { name: "测试结果", exact: true }).click();
  await assertResultCharts(page);
  await page
    .getByRole("link", { name: "全部图表与统计 ↗", exact: true })
    .click();
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  await expect(
    page.getByRole("table", { name: "请求延迟 · 分布", exact: true }).first(),
  ).toBeVisible();
  await expect(scene).toHaveCount(0);
  await page.getByRole("link", { name: "← 返回工作台", exact: true }).click();
  await sceneTab.click();
  await expect(trialChoice).toHaveValue(trial.trial_id);
  await page.getByRole("link", { name: "完整 Trace ↗", exact: true }).click();
  await expect(cards.first()).toHaveAttribute("aria-pressed", "true");
  expect(errors).toEqual([]);
});

test("mobile scene and selected request stay within the page width", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/tools/#/runs/edges-64?panel=scene&from=0&to=now");
  await page.getByRole("button", { name: "打开导航" }).click();
  const navigation = page.getByRole("navigation", {
    name: "移动端平台导航",
    exact: true,
  });
  for (const label of ["测试中心", "结果对比", "开始性能测试"]) {
    await expect(
      navigation.getByRole("link", { name: label, exact: true }),
    ).toBeVisible();
  }
  await page.keyboard.press("Escape");
  const scene = page.locator(".run-scene");
  const cards = page.locator(".trace-request-card");
  await expect(scene).toBeVisible();
  const overflow = () =>
    page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
  await expect.poll(overflow).toBeLessThanOrEqual(1);
  const trialChoice = scene.getByRole("combobox", {
    name: "现场轮次",
    exact: true,
  });
  const firstTrial = await trialChoice
    .locator("option")
    .nth(1)
    .getAttribute("value");
  expect(firstTrial).toBeTruthy();
  await trialChoice.selectOption(firstTrial!);
  await expect(trialChoice).toHaveValue(firstTrial!);
  await page.getByRole("link", { name: "完整 Trace ↗", exact: true }).click();
  await expect(cards.first()).toBeVisible();
  await cards.first().click();
  await expect(cards.first()).toHaveAttribute("aria-pressed", "true");
  expect(
    await cards.first().evaluate((element) => ({
      transition: getComputedStyle(element).transitionDuration,
      animation: getComputedStyle(element).animationName,
    })),
  ).toEqual({ transition: "0s", animation: "none" });
  await expect(
    page.locator(".trace-pane").getByText("正在展开执行证据…", { exact: true }),
  ).toHaveCount(0);
  await expect.poll(overflow).toBeLessThanOrEqual(1);
  await page.screenshot({
    path: testInfo.outputPath("scene-mobile.png"),
    fullPage: true,
  });
  await page.getByRole("link", { name: "← 返回工作台", exact: true }).click();
  await page.getByRole("tab", { name: "测试结果", exact: true }).click();
  await assertResultCharts(page);
  await expect.poll(overflow).toBeLessThanOrEqual(1);
  await page.screenshot({
    path: testInfo.outputPath("results-dashboard-mobile.png"),
    fullPage: false,
  });
  await page
    .getByRole("link", { name: "全部图表与统计 ↗", exact: true })
    .click();
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  await expect(
    page.getByRole("table", { name: "请求延迟 · 分布", exact: true }).first(),
  ).toBeVisible();
  await expect.poll(overflow).toBeLessThanOrEqual(1);
  const meanHeader = page
    .getByRole("table", { name: "请求延迟 · 分布", exact: true })
    .first()
    .getByRole("rowheader", { name: "Mean", exact: true });
  await meanHeader.scrollIntoViewIfNeeded();
  await meanHeader.evaluate((element) => {
    const scroll = element.closest(".table-scroll");
    if (scroll) scroll.scrollLeft = scroll.scrollWidth;
  });
  await expect(
    page
      .getByRole("table", { name: "请求延迟 · 分布", exact: true })
      .first()
      .getByRole("rowheader", { name: "Mean", exact: true }),
  ).toBeInViewport({ ratio: 1 });
  await page.screenshot({
    path: testInfo.outputPath("results-matrix-mobile.png"),
    fullPage: true,
  });
  await page.getByRole("link", { name: "← 返回工作台", exact: true }).click();
  await page.getByRole("tab", { name: "压测现场", exact: true }).click();
  await page.getByRole("link", { name: "完整 Trace ↗", exact: true }).click();
  await expect(cards.first()).toHaveAttribute("aria-pressed", "true");
  await expect.poll(overflow).toBeLessThanOrEqual(1);
});

test("scene controls stay with their data across desktop and mobile layouts", async ({
  page,
}) => {
  await page.goto(
    "/#/runs/edges-64?panel=scene&trial=edges-64%3Atrial&from=0&to=now",
  );
  const scene = page.getByRole("region", {
    name: "性能测试工作区",
    exact: true,
  });
  const overview = scene.locator(".scene-overview");
  const monitoring = scene.getByRole("region", {
    name: "测试过程监控",
    exact: true,
  });
  const summary = page.getByRole("region", {
    name: "请求与资源诊断摘要",
    exact: true,
  });
  const trends = summary.getByRole("region", {
    name: "更多性能趋势",
    exact: true,
  });
  await expect(page.locator(".run-filters, .run-jumps")).toHaveCount(0);
  await expect(
    overview
      .getByRole("group", { name: "指标统计口径", exact: true })
      .getByRole("combobox", { name: "统计范围", exact: true }),
  ).toBeVisible();
  await expect(
    overview
      .getByRole("group", { name: "趋势时间范围", exact: true })
      .getByLabel("当前曲线时段"),
  ).toBeVisible();
  await expect(scene.locator(".trace-pane")).toHaveCount(0);
  await expect(
    overview.getByRole("combobox", { name: "现场轮次", exact: true }),
  ).toBeVisible();
  await expect(monitoring.locator(".scene-monitor-card")).toHaveCount(6);
  for (const [index, metric] of defaultSceneMetrics.slice(0, 6).entries()) {
    const select = monitoring.getByRole("combobox", {
      name: `监控指标 ${index + 1}`,
      exact: true,
    });
    await expect(select).toHaveValue(metric);
    await expect(select.locator("option")).toHaveCount(19);
  }
  await expect(
    monitoring.getByRole("combobox", { name: "监控分布曲线", exact: true }),
  ).toHaveValue("am,p99");
  await expect(
    trends.getByRole("combobox", { name: "现场指标", exact: true }),
  ).toHaveValue("input_tokens");
  await expect(trends).toBeVisible();
  for (const width of [1440, 1280, 375]) {
    await page.setViewportSize({ width, height: 900 });
    const bounds = await Promise.all(
      [overview, monitoring, summary].map((element) => element.boundingBox()),
    );
    expect(bounds.every(Boolean)).toBe(true);
    for (let i = 1; i < bounds.length; i++)
      expect(bounds[i - 1]!.y + bounds[i - 1]!.height).toBeLessThanOrEqual(
        bounds[i]!.y,
      );
    await expect
      .poll(() =>
        page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
      )
      .toBeLessThanOrEqual(1);
    await expect(
      summary.getByRole("link", { name: "完整 Trace ↗", exact: true }),
    ).toBeVisible();
  }
  await page.getByRole("link", { name: "完整 Trace ↗", exact: true }).click();
  const evidence = page.locator(".trace-pane");
  await expect(
    evidence.getByRole("combobox", { name: "请求状态", exact: true }),
  ).toBeVisible();
  for (const width of [1440, 1280, 375]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(evidence.locator(".trace-request-card").first()).toBeVisible();
    await expect
      .poll(() =>
        page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
      )
      .toBeLessThanOrEqual(1);
  }
});

test("Trace request pages retain selected evidence and Desk filters reset the slice", async ({
  page,
  request,
}) => {
  const scope = new URLSearchParams({
    trial: "edges-64:trial",
    from: "0",
    to: "now",
    page_size: "6",
  });
  const rows = async (extra: Record<string, string>) => {
    const query = new URLSearchParams(scope);
    for (const [key, value] of Object.entries(extra)) query.set(key, value);
    const response = await request.get(`/api/runs/edges-64/requests?${query}`);
    expect(response.ok()).toBe(true);
    return (await response.json()).items as {
      turn_id: string;
      request: string;
      status: string;
    }[];
  };
  const [first, next, failed] = await Promise.all([
    rows({ offset: "0" }),
    rows({ offset: "6" }),
    rows({ offset: "0", status: "failed" }),
  ]);
  expect(first).toHaveLength(6);
  expect(next).toHaveLength(6);
  expect(failed.length).toBeGreaterThan(0);
  await page.goto(`/#/runs/edges-64/trace?panel=scene&${scope}`);
  const evidence = page.locator(".trace-pane");
  const cards = evidence.locator(".trace-request-card");
  const titles = evidence.locator(".trace-request-title strong");
  await expect(titles).toHaveText(first.map((row) => row.request));
  await cards.first().click();
  await expect(cards.first()).toHaveAttribute("aria-pressed", "true");
  await expect(
    evidence.getByText("正在展开执行证据…", { exact: true }),
  ).toHaveCount(0);
  const selectedUrl = page.url();
  let detailReads = 0;
  const countDetail = (r: { url: () => string }) => {
    if (/\/api\/runs\/edges-64\/(timeline|turn)\?/.test(r.url())) detailReads++;
  };
  page.on("request", countDetail);
  const requestList = evidence.getByRole("list", {
    name: "请求切片",
    exact: true,
  });
  await requestList.scrollIntoViewIfNeeded();
  const listBounds = await requestList.boundingBox();
  expect(listBounds).not.toBeNull();
  await page.mouse.move(
    listBounds!.x + listBounds!.width / 2,
    listBounds!.y + listBounds!.height / 2,
  );
  await page.mouse.wheel(0, 800);
  await expect
    .poll(() => requestList.evaluate((element) => element.scrollTop))
    .toBeGreaterThan(0);
  await evidence
    .getByRole("navigation", { name: "请求切片分页", exact: true })
    .getByRole("button", { name: "下一页", exact: true })
    .click();
  await expect(titles).toHaveText(next.map((row) => row.request));
  await expect
    .poll(() => requestList.evaluate((element) => element.scrollTop))
    .toBe(0);
  expect(page.url()).toBe(selectedUrl);
  await expect(evidence.getByLabel("当前选择的请求")).toContainText(
    "当前分页不含此请求",
  );
  expect(detailReads).toBe(0);
  page.off("request", countDetail);

  await evidence
    .getByRole("combobox", { name: "请求状态", exact: true })
    .selectOption("failed");
  await expect(titles).toHaveText(failed.map((row) => row.request));
  await expect(evidence.getByLabel("当前选择的请求")).toHaveCount(0);
  expect(
    new URLSearchParams(page.url().split("?")[1]).has("selected_turn"),
  ).toBe(false);
  await expect(cards.locator(".trace-status")).toHaveText(
    failed.map(() => "失败"),
  );
  const fullList = await evidence
    .getByRole("link", { name: "完整请求列表", exact: true })
    .getAttribute("href");
  const fullListScope = new URLSearchParams(fullList!.split("?")[1]);
  expect(fullListScope.get("trial")).toBe("edges-64:trial");
  expect(fullListScope.get("status")).toBe("failed");
  expect(fullListScope.get("from")).toBe("0");
  expect(fullListScope.get("to")).toBe("now");
  await evidence
    .getByRole("combobox", { name: "请求状态", exact: true })
    .selectOption("");
  await expect(titles).toHaveText(first.map((row) => row.request));
  await cards.first().click();
  await page.getByRole("link", { name: "← 返回工作台", exact: true }).click();
  const latency = page.getByRole("region", {
    name: "首个输出耗时（TTFT）监控",
    exact: true,
  });
  await latency.scrollIntoViewIfNeeded();
  const plot = latency.locator(".js-plotly-plot");
  await expect(plot).toBeVisible();
  const point = plot.locator(".scatterlayer .point").first();
  await point.scrollIntoViewIfNeeded();
  const pointBounds = await point.boundingBox();
  expect(pointBounds).not.toBeNull();
  await point.hover({
    force: true,
    position: {
      x: Math.max(1, pointBounds!.width - 1),
      y: pointBounds!.height / 2,
    },
  });
  await expect(plot.locator(".hovertext")).toContainText(
    "2026-09-28 23:59:59.000 UTC",
  );
  await plot.evaluate(async (element) => {
    if (!(element instanceof HTMLElement))
      throw new Error("Plotly graph is missing");
    const update: AxisRangeUpdate = {
      "xaxis.range": ["2026-09-28 23:59:58", "2026-09-29 00:00:01"],
    };
    await window.Plotly.relayout(element, update);
  });
  await expect(page).toHaveURL(/from=1790639998000/);
  await expect(page).toHaveURL(/to=1790640001000/);
  expect(
    new URLSearchParams(page.url().split("?")[1]).has("selected_turn"),
  ).toBe(false);
  await expect(page.getByLabel("当前曲线时段")).toBeVisible();
  await page
    .getByRole("button", { name: "查看整个测试过程", exact: true })
    .click();
  const reset = new URLSearchParams(page.url().split("?")[1]);
  expect(reset.has("from")).toBe(false);
  expect(reset.has("to")).toBe(false);
  expect(reset.get("trial")).toBe("edges-64:trial");
});

test("real frozen SQLite and Parquet: runs, million pages, Turn and all Attempts", async ({
  page,
  request,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/#/runs");
  await expect(
    page.getByRole("table", { name: "历史测试记录", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("link", { name: "standard-1000000", exact: true })
    .click();
  await page.getByRole("tab", { name: "测试结果", exact: true }).click();
  await assertResultCharts(page);
  await page
    .getByRole("link", { name: "全部图表与统计 ↗", exact: true })
    .click();
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  await expect(
    page.getByRole("table", { name: "请求延迟 · 分布", exact: true }).first(),
  ).toBeVisible();
  await page.getByRole("link", { name: "← 返回工作台", exact: true }).click();
  await expect(serviceMonitorLink(page)).toBeVisible();
  await expect(page.locator("iframe")).toHaveCount(0);
  for (const offset of [0, 500000, 999950]) {
    await page.goto(
      `/#/runs/standard-1000000/requests?from=0&to=now&offset=${offset}`,
    );
    const response = await request.get(
      `/api/runs/standard-1000000/requests?from=0&to=now&offset=${offset}&page_size=50`,
    );
    const expected = await response.json();
    expect(expected.total).toBe(1000000);
    await expect(
      page
        .getByRole("table", { name: "请求", exact: true })
        .getByTestId("request-summary-row"),
    ).toHaveCount(50);
    await page
      .getByRole("button", { name: /^展开请求详情 / })
      .first()
      .click();
    await page
      .getByText("查看请求信息与数据来源（高级）", { exact: true })
      .click();
    await expect(
      page.locator("pre").filter({ hasText: '"request"' }).first(),
    ).toContainText(expected.items[0].turn_id);
    await expect(page.getByText("1,000,000", { exact: true })).toBeVisible();
  }
  await expect(
    page.getByRole("heading", { name: "全部执行记录" }),
  ).toBeVisible();
  await expect(
    page.getByRole("table", { name: "执行记录", exact: true }),
  ).toBeVisible();
  await page.getByText("查看精确计时与执行指标").click();
  await expect(page.locator("pre").last()).toContainText("monotonic_ns");
  expect(errors).toEqual([]);
});

test("results workspace compares typed load points with only shared load sampling and preserves the matrix", async ({
  page,
}, testInfo) => {
  const pending = new Set<object>();
  const reads: URL[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/")) {
      pending.add(request);
      reads.push(url);
    }
  });
  const finish = (request: object) => pending.delete(request);
  page.on("requestfinished", finish);
  page.on("requestfailed", finish);
  await page.goto(
    "/#/runs/edges-64/results?panel=results&trial=edges-64%3Atrial&from=0&to=now&view=means",
  );
  await assertResultCharts(page);
  await expect.poll(() => pending.size).toBe(0);
  await expect(
    page.getByRole("tab", { name: "图表总览", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(page.locator(".run-scene")).toHaveCount(0);
  await expect(page.getByLabel("开始时间", { exact: true })).toHaveCount(0);
  await expect(
    page.getByRole("tab", { name: "趋势分析", exact: true }),
  ).toHaveCount(0);
  expect(
    new Set(
      reads
        .filter((url) => url.pathname.endsWith("/series"))
        .map((url) => url.searchParams.get("metric")),
    ),
  ).toEqual(new Set(loadSceneMetrics));
  expect(
    reads
      .filter((url) => url.pathname.endsWith("/metrics"))
      .every((url) => !url.searchParams.has("trial")),
  ).toBe(true);
  const trialResponse = await page.request.get("/api/runs/edges-64/trials");
  expect(trialResponse.ok()).toBe(true);
  const trials = (await trialResponse.json()).items;
  const axis = page.getByRole("combobox", { name: "负载横轴", exact: true });
  const availableAxis = trials.some(
    (trial: {
      load_profile?: { target_concurrency?: number };
      comparison?: {
        axis_name?: string;
        axis_unit?: string;
        axis_value?: unknown;
      };
    }) =>
      typeof trial.load_profile?.target_concurrency === "number" ||
      (trial.comparison?.axis_name === "max_concurrency" &&
        trial.comparison.axis_unit === "requests" &&
        typeof trial.comparison.axis_value === "number"),
  );
  if (availableAxis) await expect(axis).toHaveValue("concurrency");
  else {
    const selectedAxis = await axis.inputValue();
    expect(["request_rate", "session_rate", "trial"]).toContain(selectedAxis);
  }
  await expect(
    page
      .getByRole("region", { name: "关键结果", exact: true })
      .getByRole("combobox", { name: "测试轮次", exact: true }),
  ).toHaveValue("edges-64:trial");
  await page
    .getByRole("combobox", { name: "统计范围", exact: true })
    .selectOption("last30s");
  await expect
    .poll(() =>
      reads.some(
        (url) =>
          url.pathname.endsWith("/metrics") &&
          !url.searchParams.has("trial") &&
          url.searchParams.get("window") === "last30s",
      ),
    )
    .toBe(true);
  await expect.poll(() => pending.size).toBe(0);
  await page.screenshot({
    path: testInfo.outputPath("results-dashboard.png"),
    fullPage: false,
  });

  const beforeMatrix = reads.length;
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  const matrix = page.getByRole("table", {
    name: "请求延迟 · 分布",
    exact: true,
  });
  await expect(matrix).toBeVisible();
  await expect
    .poll(() =>
      reads.some(
        (url) =>
          url.pathname.endsWith("/metrics") &&
          url.searchParams.get("trial") === "edges-64:trial" &&
          url.searchParams.get("window") === "last30s",
      ),
    )
    .toBe(true);
  await expect.poll(() => pending.size).toBe(0);
  await expect(
    matrix.getByRole("columnheader").filter({ hasText: "TTFT" }),
  ).toBeVisible();
  await expect(
    matrix.getByRole("rowheader", { name: "P99", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: /^查看.*趋势/ })).toHaveCount(
    0,
  );
  const groups = page.getByRole("group", { name: "指标分组", exact: true });
  await groups.getByRole("button", { name: "吞吐与速率", exact: true }).click();
  await expect(
    page.getByRole("table", { name: "整体吞吐 · 汇总", exact: true }),
  ).toBeVisible();
  await groups.getByRole("button", { name: "Token 缓存", exact: true }).click();
  await expect(
    page.getByRole("table", { name: "缓存用量 · 汇总", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("table", { name: "缓存命中 · 汇总", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("table", { name: "缓存覆盖 · 汇总", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("region", { name: "输出事件估算", exact: true }),
  ).toHaveCount(0);
  await groups.getByRole("button", { name: "时间与延迟", exact: true }).click();
  const cell = matrix.getByRole("button", { name: /^TTFT · P99：/ });
  const value = await cell.innerText();
  await cell.click();
  const explanation = page.getByRole("complementary", {
    name: "指标数据说明",
    exact: true,
  });
  await expect(explanation).toContainText("protocol_output_event");
  await page.getByRole("button", { name: "关闭数据说明", exact: true }).click();
  await page.screenshot({
    path: testInfo.outputPath("results-matrix.png"),
    fullPage: false,
  });
  expect(
    reads.slice(beforeMatrix).some((url) => url.pathname.endsWith("/series")),
  ).toBe(false);

  await page.getByRole("link", { name: "← 返回工作台", exact: true }).click();
  await page.getByRole("tab", { name: "压测现场", exact: true }).click();
  await assertSceneCharts(page);
  const beforeRange = reads.length;
  await page
    .locator('.scene-monitor-card[data-metric="ttft"]')
    .scrollIntoViewIfNeeded();
  await expect(
    page.locator('.scene-monitor-card[data-metric="ttft"] .js-plotly-plot'),
  ).toBeVisible();
  await page
    .locator('.scene-monitor-card[data-metric="ttft"] .js-plotly-plot')
    .evaluate(async (element) => {
      if (!(element instanceof HTMLElement))
        throw new Error("Plotly graph is missing");
      const update: AxisRangeUpdate = {
        "xaxis.range": ["2026-09-28 23:59:58", "2026-09-29 00:00:01"],
      };
      await window.Plotly.relayout(element, update);
    });
  await expect(page).toHaveURL(/from=1790639998000.*to=1790640001000/);
  await expect.poll(() => pending.size).toBe(0);
  expect(
    reads.slice(beforeRange).some((url) => url.pathname.endsWith("/metrics")),
  ).toBe(false);
  await page.getByRole("tab", { name: "测试结果", exact: true }).click();
  await page
    .getByRole("link", { name: "全部图表与统计 ↗", exact: true })
    .click();
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  await expect(matrix).toBeVisible();
  await expect(cell).toHaveText(value);
  await expect(page.locator(".scene-metric-preview")).toHaveCount(0);
  expect(
    reads
      .filter((url) => url.pathname.endsWith("/metrics"))
      .every(
        (url) => !url.searchParams.has("from") && !url.searchParams.has("to"),
      ),
  ).toBe(true);

  const currentScope = () => {
    const params = new URLSearchParams(page.url().split("?")[1]);
    return Object.fromEntries(
      [
        "trial",
        "window",
        "from",
        "to",
        "view",
        "result_view",
        "metric_group",
      ].map((key) => [key, params.get(key)]),
    );
  };
  await groups.getByRole("button", { name: "Token 数量", exact: true }).click();
  await expect(
    groups.getByRole("button", { name: "Token 数量", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await expect(
    page.getByRole("table", { name: "每请求 Token · 分布", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("table", { name: "Token 汇总 · 汇总", exact: true }),
  ).toBeVisible();
  const matrixValues = await page.getByRole("table").allTextContents();
  expect(matrixValues.length).toBeGreaterThan(0);
  const scope = currentScope();
  expect(scope.result_view).toBe("metrics");
  expect(scope.metric_group).toBe("tokens");
  const beforeReload = reads.length;
  await page.reload();
  await expect(
    page.getByRole("tab", { name: "指标统计", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(
    groups.getByRole("button", { name: "Token 数量", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("table")).toHaveText(matrixValues);
  await expect(page.locator(".result-dashboard")).toHaveCount(0);
  expect(currentScope()).toEqual(scope);
  expect(
    reads.slice(beforeReload).some((url) => url.pathname.endsWith("/series")),
  ).toBe(false);
  await page.getByRole("link", { name: "← 返回工作台", exact: true }).click();
  await serviceMonitorLink(page).click();
  await expect(page).toHaveURL(/\/diagnostics\?/);
  expect(currentScope()).toEqual(scope);
  await page.goBack();
  await expect(page).toHaveURL(/\/runs\/edges-64\?panel=results/);
  await assertResultCharts(page);
  expect(currentScope()).toEqual(scope);
  await expect(page.locator("iframe")).toHaveCount(0);
  await serviceMonitorLink(page).click();
  await page.getByRole("link", { name: "← 返回工作台", exact: true }).click();
  await assertResultCharts(page);
  await page.getByRole("tab", { name: "压测现场", exact: true }).click();
  await expect(page.locator(".run-scene")).toBeVisible();
  expect(currentScope()).toEqual(scope);
  await page.getByRole("tab", { name: "测试结果", exact: true }).click();
  await assertResultCharts(page);
  expect(currentScope()).toEqual(scope);
});

test("real series charts, fixed range URL, read-only mode and formal comparison", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/#/runs/edges-64?panel=scene&from=0&to=now");
  await assertSceneCharts(page);
  const metricSelector = page.getByRole("combobox", {
    name: "监控指标 1",
    exact: true,
  });
  for (const category of [
    "请求延迟",
    "Token 与吞吐",
    "执行速度与并发",
    "缓存与投机 · 代理估算",
  ])
    await expect(
      metricSelector.locator(`optgroup[label="${category}"]`),
    ).toHaveCount(1);
  for (const metric of Object.keys(metricNames)) {
    await metricSelector.selectOption(metric);
    await assertSceneCharts(page, metric);
  }
  await metricSelector.selectOption("ttft");
  await page
    .getByRole("combobox", { name: "监控分布曲线", exact: true })
    .selectOption("p99");
  await assertSceneCharts(page);
  await page
    .getByRole("combobox", { name: "监控分布曲线", exact: true })
    .selectOption("am,p99");
  await assertSceneCharts(page);
  await expect(
    page.getByRole("button", { name: "Share chart..." }),
  ).toHaveCount(0);
  const downloaded = page.waitForEvent("download");
  await page
    .getByRole("button", { name: "Download plot as a PNG" })
    .first()
    .click();
  expect((await downloaded).suggestedFilename()).toMatch(/\.png$/);
  await page
    .locator('.scene-monitor-card[data-metric="ttft"]')
    .scrollIntoViewIfNeeded();
  await expect(
    page.locator('.scene-monitor-card[data-metric="ttft"] .js-plotly-plot'),
  ).toBeVisible();
  await page
    .locator('.scene-monitor-card[data-metric="ttft"] .js-plotly-plot')
    .evaluate(async (element) => {
      if (!(element instanceof HTMLElement))
        throw new Error("Plotly graph is missing");
      const update: AxisRangeUpdate = {
        "xaxis.range": ["2026-09-29 07:59:59", "2026-09-29 08:00:01"],
      };
      await window.Plotly.relayout(element, update);
    });
  await expect
    .poll(() => new URLSearchParams(page.url().split("?")[1]).get("from"))
    .toBe(String(Date.parse("2026-09-29T07:59:59Z")));
  await page.getByText("设置精确时段", { exact: true }).click();
  await page.getByLabel("开始时间", { exact: true }).fill("1790639999000");
  await page.getByRole("button", { name: "应用时段", exact: true }).click();
  await expect(page).toHaveURL(/from=1790639999000/);
  await page.getByRole("tab", { name: "测试结果", exact: true }).click();
  await assertResultCharts(page);
  await page
    .getByRole("link", { name: "全部图表与统计 ↗", exact: true })
    .click();
  await page.getByRole("tab", { name: "测试信息", exact: true }).click();
  await page.getByText("查看完整统计数据（高级）", { exact: true }).click();
  await expect(
    page.locator("pre").filter({ hasText: "distribution" }).first(),
  ).toBeVisible();
  await page.getByText("查看各执行阶段的状态与耗时", { exact: true }).click();
  await expect(
    page.getByRole("table").filter({ hasText: "loader" }).first(),
  ).toBeVisible();
  await page.getByRole("link", { name: "启动测试" }).click();
  await expect(
    page.getByRole("heading", { name: "当前为只读查看" }),
  ).toBeVisible();
  await page.goto("/#/compare?baseline=edges-64&candidate=varied-100000");
  await page.getByRole("button", { name: "比较结果" }).click();
  await expect(
    page.getByRole("heading", { name: "指标差异与结论" }),
  ).toBeVisible();
  await expect(page.getByRole("table").last()).toContainText(
    "仅展示差异（未设阈值）",
  );
  expect(errors).toEqual([]);
});

test("manual time drafts stay local and Apply or Enter commits both bounds together", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1800 });
  const pending = new Set<object>();
  const reads: string[] = [];
  const track = (r: { url: () => string }) => {
    if (new URL(r.url()).pathname.startsWith("/api/")) {
      pending.add(r);
      reads.push(r.url());
    }
  };
  const finish = (r: object) => pending.delete(r);
  page.on("request", track);
  page.on("requestfinished", finish);
  page.on("requestfailed", finish);
  await page.goto(
    "/#/runs/edges-64/trace?panel=scene&trial=edges-64%3Atrial&from=0&to=now&selected_turn=edges-64%3Atrial%3Aturn-0-0",
  );
  await expect(page.locator(".trace-request-card").first()).toBeVisible();
  await page.getByRole("link", { name: "← 返回工作台", exact: true }).click();
  await assertSceneCharts(page);
  await page.getByText("设置精确时段", { exact: true }).click();
  await expect.poll(() => pending.size).toBe(0);
  reads.length = 0;

  const original = page.url();
  const start = page.getByLabel("开始时间", { exact: true });
  const end = page.getByLabel("结束时间", { exact: true });
  const apply = page.getByRole("button", { name: "应用时段", exact: true });
  await expect(apply).toBeDisabled();
  await start.fill("");
  await start.pressSequentially("1790639998000");
  await end.fill("");
  await end.pressSequentially("1790640001000");
  await expect(page.getByText("时段尚未应用", { exact: true })).toBeVisible();
  await expect(apply).toBeEnabled();
  expect(page.url()).toBe(original);
  expect(reads).toEqual([]);

  await apply.click();
  await expect(page).toHaveURL(/from=1790639998000.*to=1790640001000/);
  await expect
    .poll(
      () =>
        reads.filter((url) => new URL(url).pathname.endsWith("/series")).length,
    )
    .toBe(defaultSceneRequests.length);
  await expect.poll(() => pending.size).toBe(0);
  const appliedSeries = reads
    .map((url) => new URL(url))
    .filter((url) => url.pathname.endsWith("/series"));
  expect(new Set(appliedSeries.map((url) => url.href)).size).toBe(
    defaultSceneRequests.length,
  );
  for (const url of appliedSeries) {
    expect(url.searchParams.get("from")).toBe("1790639998000");
    expect(url.searchParams.get("to")).toBe("1790640001000");
  }
  const applied = new URLSearchParams(page.url().split("?")[1]);
  expect(applied.has("selected_turn")).toBe(false);
  expect(applied.get("trial")).toBe("edges-64:trial");
  await expect(apply).toBeDisabled();
  await expect(page.getByText("时段尚未应用", { exact: true })).toHaveCount(0);

  reads.length = 0;
  const beforeEnter = page.url();
  await start.fill("1790639998500");
  expect(page.url()).toBe(beforeEnter);
  expect(reads).toEqual([]);
  await start.press("Enter");
  await expect(page).toHaveURL(/from=1790639998500.*to=1790640001000/);
  await expect
    .poll(
      () =>
        reads.filter((url) => new URL(url).pathname.endsWith("/series")).length,
    )
    .toBe(defaultSceneRequests.length);
  await expect.poll(() => pending.size).toBe(0);
  for (const url of reads
    .map((value) => new URL(value))
    .filter((value) => value.pathname.endsWith("/series"))) {
    expect(url.searchParams.get("from")).toBe("1790639998500");
    expect(url.searchParams.get("to")).toBe("1790640001000");
  }
  await page
    .locator(".scene-time-editor")
    .getByRole("button", { name: "查看整个测试过程", exact: true })
    .click();
  const reset = new URLSearchParams(page.url().split("?")[1]);
  expect(reset.has("from")).toBe(false);
  expect(reset.has("to")).toBe(false);
  expect(reset.get("trial")).toBe("edges-64:trial");
  await expect(start).toHaveValue("");
  await expect(end).toHaveValue("");
  await expect(apply).toBeDisabled();
  page.off("request", track);
  page.off("requestfinished", finish);
  page.off("requestfailed", finish);
});

test("expiration and late responses do not display cached details or overwrite a new filter", async ({
  page,
}) => {
  await page.goto("/#/runs/edges-64/requests?from=0&to=now");
  await expect(
    page.getByRole("table", { name: "请求", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: /^展开请求详情 / })
    .first()
    .click();
  await expect(
    page.getByRole("table", { name: "执行记录", exact: true }),
  ).toBeVisible();
  // Explicit HTTP fault injection for UI handling; real data path covered above.
  await page.route("**/api/runs/edges-64/requests?**", (route) =>
    route.fulfill({
      status: 410,
      contentType: "application/json",
      body: '{"reason":"detail_expired"}',
    }),
  );
  await page.getByRole("button", { name: "刷新本页" }).click();
  await expect(page.getByRole("alert")).toContainText("detail_expired");
  await expect(
    page.getByRole("table", { name: "请求", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("table", { name: "执行记录", exact: true }),
  ).toHaveCount(0);
  await page.goto("/#/runs/edges-64");
  await page.getByRole("tab", { name: "测试结果", exact: true }).click();
  await assertResultCharts(page);
  await page
    .getByRole("link", { name: "全部图表与统计 ↗", exact: true })
    .click();
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  await expect(
    page.getByRole("table", { name: "请求延迟 · 分布", exact: true }).first(),
  ).toBeVisible();
});

test("comparison history cannot display another identity, including a late response", async ({
  page,
}) => {
  await page.goto("/#/compare?baseline=edges-64&candidate=varied-100000");
  await page.getByRole("button", { name: "比较结果" }).click();
  await expect(
    page.getByRole("heading", { name: "指标差异与结论" }),
  ).toBeVisible();
  await page.evaluate(() => {
    window.location.hash =
      "/compare?baseline=edges-64&candidate=standard-1000000";
  });
  await expect(
    page.getByRole("heading", { name: "指标差异与结论" }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "比较结果" }).click();
  await expect(
    page.getByRole("heading", { name: "指标差异与结论" }),
  ).toBeVisible();
  await page.goBack();
  await expect(
    page.getByRole("heading", { name: "指标差异与结论" }),
  ).toHaveCount(0);
  await expect(page.getByLabel("待比较结果测试任务")).toHaveValue(
    "varied-100000",
  );
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  let ready!: () => void, done!: () => void;
  const received = new Promise<void>((resolve) => {
    ready = resolve;
  });
  const completed = new Promise<void>((resolve) => {
    done = resolve;
  });
  await page.route("**/api/compare", async (route) => {
    const response = await route.fetch();
    ready();
    await held;
    await route.fulfill({ response });
    done();
  });
  await page.getByRole("button", { name: "比较结果" }).click();
  await received;
  await page.evaluate(() => {
    window.location.hash =
      "/compare?baseline=edges-64&candidate=standard-1000000";
  });
  release();
  await completed;
  await page.unrouteAll({ behavior: "wait" });
  await expect(
    page.getByRole("heading", { name: "指标差异与结论" }),
  ).toHaveCount(0);
});

test("terminal manual refresh covers visible queries and Compare keeps the selected Trial", async ({
  page,
  request,
}) => {
  await page.goto("/#/runs/edges-64?from=0&to=now");
  await page.getByRole("tab", { name: "测试结果", exact: true }).click();
  await page
    .getByRole("link", { name: "全部图表与统计 ↗", exact: true })
    .click();
  await page.getByRole("tab", { name: /^测试信息/ }).click();
  await page.getByText("查看完整统计数据（高级）", { exact: true }).click();
  await expect(
    page.locator("pre").filter({ hasText: "distribution" }).first(),
  ).toBeVisible();
  const refreshed = new Set<string>();
  page.on("response", (r) => {
    const url = new URL(r.url());
    if (url.pathname.startsWith("/api/runs/edges-64"))
      refreshed.add(url.pathname);
  });
  await page.getByRole("button", { name: "刷新", exact: true }).click();
  await expect
    .poll(() =>
      [
        "/api/runs/edges-64",
        "/api/runs/edges-64/windows",
        "/api/runs/edges-64/statistics",
      ].every((p) => refreshed.has(p)),
    )
    .toBe(true);
  expect(refreshed.has("/api/runs/edges-64/series")).toBe(false);
  await page.getByRole("link", { name: "← 返回工作台", exact: true }).click();
  await page.getByRole("tab", { name: "压测现场", exact: true }).click();
  await assertSceneCharts(page);
  refreshed.clear();
  await page.getByRole("button", { name: "刷新", exact: true }).click();
  await expect
    .poll(() => refreshed.has("/api/runs/edges-64/series"))
    .toBe(true);
  expect(refreshed.has("/api/runs/edges-64/statistics")).toBe(false);
  const response = await request.get("/api/runs/edges-64/trials");
  const trial = (await response.json()).items[0].trial_id;
  await page.getByRole("tab", { name: "测试结果", exact: true }).click();
  await page
    .getByRole("link", { name: "全部图表与统计 ↗", exact: true })
    .click();
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  await page
    .getByRole("combobox", { name: "测试轮次", exact: true })
    .selectOption(trial);
  await page.getByText("任务信息", { exact: true }).click();
  await page.getByRole("link", { name: "比较结果 ↗", exact: true }).click();
  await expect(page).toHaveURL(
    new RegExp(`baseline_trial=${encodeURIComponent(trial)}`),
  );
  await expect(page).toHaveURL(/from=0.*to=now/);
});

test("subpath deployment, actual Plotly values and stable repeated navigation", async ({
  page,
  request,
}, testInfo) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/tools/#/runs/edges-64?panel=results&from=0&to=now");
  await assertResultCharts(page);
  const response = await request.get(
    "/api/runs/edges-64/metrics?window=overall",
  );
  const data = await response.json();
  const throughput = page
    .locator(".result-dashboard-support")
    .getByRole("region", { name: "请求吞吐", exact: true });
  await throughput.scrollIntoViewIfNeeded();
  await expect(throughput.locator(".js-plotly-plot")).toBeVisible();
  const actual = () =>
    throughput.locator(".js-plotly-plot").evaluate((element) => {
      const graph = element as HTMLElement & {
        data: { y: (number | null)[] }[];
      };
      return graph.data
        .flatMap((trace) => trace.y)
        .filter((value) => value !== null)
        .sort((a, b) => a! - b!);
    });
  await expect.poll(actual).toEqual(
    data.items
      .filter(
        (r: {
          scope: string;
          metric: string;
          statistic: string;
          availability: string;
        }) =>
          r.scope === "trial" &&
          r.metric === "workload_rps" &&
          r.statistic === "value" &&
          r.availability === "available",
      )
      .map((r: { value: number }) => r.value)
      .sort((a: number, b: number) => a - b),
  );
  await page.screenshot({
    path: testInfo.outputPath("preview.png"),
    fullPage: false,
  });
  for (let i = 0; i < 10; i++) {
    await page.goto("/tools/#/runs/edges-64/requests?from=0&to=now&offset=50");
    await expect(
      page.getByRole("table", { name: "请求", exact: true }),
    ).toBeVisible();
    await page.goto("/tools/#/runs/edges-64?panel=results&from=0&to=now");
    await assertResultCharts(page);
    await expect(page.locator(".scene-metric-preview")).toHaveCount(0);
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            document.querySelectorAll(".js-plotly-plot").length -
            document.querySelectorAll(".result-dashboard .js-plotly-plot")
              .length -
            document.querySelectorAll(".traffic-trend .js-plotly-plot").length,
        ),
      )
      .toBe(0);
  }
  const memory = await page.evaluate(() => {
    const perf = performance as Performance & {
      memory?: { usedJSHeapSize: number };
    };
    return {
      heap: perf.memory?.usedJSHeapSize,
      plots: document.querySelectorAll(".js-plotly-plot").length,
    };
  });
  console.log("Repeated navigation memory", JSON.stringify(memory));
  expect(errors).toEqual([]);
});

test("fixed Grafana opens in the same page and is unloaded when returning to results", async ({
  page,
}) => {
  test.skip(
    !process.env.GRAFANA_TEST_URL,
    "explicit fixed-version diagnostic stack required",
  );
  await page.goto("/#/runs/edges-64?from=0&to=now");
  const original = page.url();
  const pages = page.context().pages().length;
  await expect(page.locator("iframe")).toHaveCount(0);
  await serviceMonitorLink(page).click();
  await expect(page).toHaveURL(/\/diagnostics\?/);
  await expect(page.locator("iframe")).toHaveAttribute(
    "src",
    /\/d\/perf-run\?.*var-run=edges-64/,
  );
  const diagnostic = page.frameLocator("iframe");
  const runPanel = diagnostic.getByText("Run · 时间与状态", { exact: true });
  await diagnosticLogin(diagnostic, runPanel);
  expect(page.context().pages()).toHaveLength(pages);
  const diagnosticScope = new URLSearchParams(page.url().split("?")[1]);
  expect(diagnosticScope.get("section")).toBe("service");
  diagnosticScope.delete("section");
  expect(Object.fromEntries(diagnosticScope)).toEqual(
    Object.fromEntries(new URLSearchParams(original.split("?")[1])),
  );
  await page.getByRole("link", { name: "← 返回工作台", exact: true }).click();
  expect(page.url()).toBe(original);
  await expect(page.locator("iframe")).toHaveCount(0);
  await assertResultCharts(page);
  await page
    .getByRole("link", { name: "全部图表与统计 ↗", exact: true })
    .click();
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  await expect(
    page.getByRole("table", { name: "请求延迟 · 分布", exact: true }).first(),
  ).toBeVisible();
  await expect(
    page.locator(".js-plotly-plot:not(.traffic-trend .js-plotly-plot)"),
  ).toHaveCount(0);
});

test("real committed Trace opens its actual Attempt and output spans in the same page", async ({
  page,
}) => {
  const runId = process.env.WORKBENCH_TRACE_TEST_RUN_ID;
  test.skip(
    !runId ||
      !process.env.WORKBENCH_TEST_URL ||
      !process.env.GRAFANA_TEST_USER ||
      !process.env.GRAFANA_TEST_PASSWORD,
    "requires an explicit committed traced Run, WORKBENCH_TEST_URL and authenticated Grafana test credentials",
  );
  await page.goto(`/#/runs/${encodeURIComponent(runId!)}/requests`);
  await expect(
    page.getByRole("table", { name: "请求", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: /^展开请求详情 / })
    .first()
    .click();
  const original = page.url();
  const tabs = page.context().pages().length;
  expect(tabs).toBe(1);
  await expect(page.locator("iframe")).toHaveCount(0);
  await page.getByRole("button", { name: "查看请求链路", exact: true }).click();
  const diagnostic = page.frameLocator("iframe");
  await diagnosticLogin(
    diagnostic,
    diagnostic.getByText("benchmark.attempt", { exact: true }).first(),
  );
  await expect(
    diagnostic.getByText("benchmark.output_events", { exact: true }).first(),
  ).toBeVisible();
  expect(page.context().pages()).toHaveLength(tabs);
  expect(page.url()).toBe(original);
  await page.getByRole("button", { name: "返回请求详情" }).click();
  await expect(page.locator("iframe")).toHaveCount(0);
  await expect(
    page.getByRole("table", { name: "执行记录", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "查看本次执行链路" }).first().click();
  await diagnosticLogin(
    diagnostic,
    diagnostic.getByText("benchmark.attempt", { exact: true }).first(),
  );
  await expect(
    diagnostic.getByText("benchmark.output_events", { exact: true }).first(),
  ).toBeVisible();
  expect(page.context().pages()).toHaveLength(tabs);
  expect(page.url()).toBe(original);
  await page.getByRole("button", { name: "返回请求详情" }).click();
  await expect(page.locator("iframe")).toHaveCount(0);
});

test("browser starts an actual CLI child, links its formal 测试任务编号 and cancels it", async ({
  page,
  request,
}) => {
  await page.goto("/control-test/#/control");
  await page
    .getByRole("combobox", { name: "测试配置" })
    .selectOption("run.yaml");
  await page.getByRole("button", { name: "启动测试" }).click();
  await expect
    .poll(
      async () =>
        (await (await request.get("/control-test/fixture-state")).json())
          .received,
      { timeout: 30_000 },
    )
    .toBe(true);
  await expect(page.getByRole("link", { name: "查看测试结果" })).toBeVisible();
  const response = await request.get("/control-test/api/control/jobs");
  const job = (await response.json()).jobs[0];
  expect(job.run_id).toBeTruthy();
  expect(job.run_id).not.toBe(job.id);
  await page.getByRole("button", { name: "取消测试" }).click();
  await expect
    .poll(
      async () =>
        (await (await request.get("/control-test/api/control/jobs")).json())
          .jobs[0].process_state,
    )
    .toBe("exited");
  const run = await request.get(`/control-test/api/runs/${job.run_id}`);
  expect((await run.json()).items[0].status).toBe("cancelled");
  await page.getByRole("link", { name: "查看测试结果" }).click();
  await expect(page.locator(".desk-title .state")).toContainText("已取消");
});

test("five-minute multi-chart scene refresh remains bounded, pauses when hidden and stops at terminal", async ({
  page,
  request,
}) => {
  test.setTimeout(360_000);
  await page.setViewportSize({ width: 1440, height: 1800 });
  let terminal = false;
  // Only lifecycle state is injected to exercise polling over real frozen points.
  // This does not claim live serving/backfill correctness from synthetic status.
  await page.route("**/api/runs/edges-64", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    data.items[0].status = terminal ? "succeeded" : "running";
    await route.fulfill({ response, json: data });
  });
  let active = 0,
    peak = 0,
    startupPeak = 0,
    completed = 0,
    bytes = 0,
    lastActivity = Date.now();
  let measuring = false;
  const pending = new Set<object>();
  page.on("request", (r) => {
    if (new URL(r.url()).pathname.startsWith("/api/")) {
      pending.add(r);
      lastActivity = Date.now();
      active++;
      if (measuring) peak = Math.max(peak, active);
      else startupPeak = Math.max(startupPeak, active);
    }
  });
  const finish = (r: object) => {
    if (pending.delete(r)) {
      active--;
      if (measuring) completed++;
      lastActivity = Date.now();
    }
  };
  page.on("requestfinished", finish);
  page.on("requestfailed", finish);
  page.on("response", async (r) => {
    if (measuring && r.url().includes("/series?"))
      bytes += (await r.body()).byteLength;
  });
  await page.goto("/#/runs/edges-64?from=0&to=now");
  await expect(
    page.getByRole("tab", { name: "压测现场", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  const expected = await assertSceneCharts(page);
  const cdp = await page.context().newCDPSession(page);
  const memory: {
    elapsed_seconds: number;
    heap: number;
    nodes: number;
    plots: number;
    points: number;
  }[] = [];
  const sample = async (elapsed_seconds: number) => {
    await cdp.send("HeapProfiler.collectGarbage");
    const heap = (await cdp.send("Runtime.getHeapUsage")).usedSize;
    const dom = await cdp.send("Memory.getDOMCounters");
    const chart = await page.evaluate(() => ({
      plots: document.querySelectorAll(
        ".scene-monitor-card .js-plotly-plot, .scene-metric-preview .js-plotly-plot",
      ).length,
      points: [
        ...document.querySelectorAll(
          ".scene-monitor-card .js-plotly-plot, .scene-metric-preview .js-plotly-plot",
        ),
      ].reduce(
        (count, e) =>
          count +
          (e as HTMLElement & { data: { y: unknown[] }[] }).data.reduce(
            (n, t) => n + t.y.length,
            0,
          ),
        0,
      ),
    }));
    memory.push({ elapsed_seconds, heap, nodes: dom.nodes, ...chart });
  };
  await expect.poll(() => active).toBe(0);
  // Unavailable metrics legitimately return no points. Wait for the exact API
  // point count, rather than requiring every chart to manufacture a series.
  await page.waitForFunction(
    (expected) =>
      [
        ...document.querySelectorAll(
          ".scene-monitor-card .js-plotly-plot, .scene-metric-preview .js-plotly-plot",
        ),
      ].reduce(
        (n, e) =>
          n +
          (e as HTMLElement & { data: { y: unknown[] }[] }).data.reduce(
            (count, t) => count + t.y.length,
            0,
          ),
        0,
      ) === expected,
    expected.points,
  );
  // Record startup separately from steady polling; both share the same API gate.
  console.log("Scene startup", JSON.stringify({ startupPeak }));
  expect(startupPeak).toBeLessThanOrEqual(4);
  measuring = true;
  lastActivity = Date.now();
  await sample(0);
  for (let i = 1; i <= 5; i++) {
    await page.waitForTimeout(60_000);
    await sample(i * 60);
  }
  console.log("Five-minute samples", JSON.stringify({ peak, memory }));
  expect(peak).toBeLessThanOrEqual(4);
  expect(
    memory.every(
      (s) => s.plots === expected.plots && s.points === expected.points,
    ),
  ).toBe(true);
  await expect.poll(() => active).toBe(0);
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", {
      configurable: true,
      value: true,
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  const beforeHidden = completed;
  await page.waitForTimeout(6000);
  expect(completed).toBe(beforeHidden);
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", {
      configurable: true,
      value: false,
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect.poll(() => completed).toBeGreaterThan(beforeHidden);
  terminal = true;
  await page.getByRole("button", { name: "刷新", exact: true }).click();
  await expect(page.locator(".desk-title .state")).toContainText("已完成", {
    timeout: 15_000,
  });
  await expect(
    page.getByRole("tab", { name: "测试结果", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(page.locator(".run-scene")).toHaveCount(0);
  await expect
    .poll(() => active === 0 && Date.now() - lastActivity > 1000)
    .toBe(true);
  const atTerminal = completed;
  await page.waitForTimeout(6000);
  expect(completed).toBe(atTerminal);
  console.log(
    "Five-minute browser evidence",
    JSON.stringify({ peak, completed, series_response_bytes: bytes, memory }),
  );
  await cdp.detach();
});
