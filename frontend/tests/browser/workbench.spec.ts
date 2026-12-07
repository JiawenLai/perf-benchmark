import { readFile } from "node:fs/promises";
import { expect, test, type Locator, type Page } from "@playwright/test";

async function openDiagnostics(page: Page) {
  const disclosure = page.locator(".analysis-diagnostics");
  await expect(disclosure).toBeVisible();
  if (
    (await disclosure.count()) &&
    !((await disclosure.getAttribute("open")) !== null)
  )
    await disclosure.locator(":scope > summary").click();
}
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
  "e2e",
  "itl",
  "input_tokens",
  "output_tokens",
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
  await expect(page.locator(".scene-metric-preview")).toHaveCount(0);
  await expect(panels).toHaveCount(6);
  let plots = 0;
  let points = 0;
  const current = new URLSearchParams(page.url().split("?")[1]);
  const mainStatistics = await page
    .getByRole("combobox", { name: "监控分布曲线", exact: true })
    .inputValue();
  const metrics = [mainMetric, ...defaultSceneMetrics.slice(1)];
  for (const [index, metric] of metrics.entries()) {
    const statistics = mainStatistics;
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
    const panel = page.locator(".scene-monitor-card").nth(index);
    await expect(panel).toHaveAttribute("data-metric", metric);
    await expect(panel).toHaveAttribute(
      "aria-label",
      `${metricNames[metric]}监控`,
    );
    await panel.scrollIntoViewIfNeeded();
    await expect(panel.locator(".d3-chart")).toHaveCount(drawable ? 1 : 0);
    if (drawable) {
      plots++;
      points += rows.filter(
        (row) =>
          row.availability === "available" &&
          typeof row.time === "number" &&
          Number.isFinite(row.time) &&
          typeof row.value === "number" &&
          Number.isFinite(row.value),
      ).length;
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
  if (fullResults) await page.getByRole("tab", { name: "图表总览" }).click();
  const dashboard = page.locator(
    fullResults ? ".result-dashboard" : ".metric-explorer",
  );
  await expect(dashboard).toBeVisible();
  // Read actual rendered D3 data after bringing the grouped results into view.
  await dashboard.scrollIntoViewIfNeeded();
  await expect(
    dashboard.getByRole("combobox", {
      name: fullResults ? "负载横轴" : "横轴负载",
      exact: true,
    }),
  ).toBeVisible();
  if (fullResults) {
    await expect(dashboard.locator(".result-chart-card")).toHaveCount(12);
  } else {
    await expect(dashboard.locator(".d3-chart")).toHaveCount(4);
    await expect(
      page.locator(".result-dashboard-support .result-chart-card"),
    ).toHaveCount(0);
  }
  let plots: { x: string; y: string; points: number }[] = [];
  await expect
    .poll(async () => {
      const snapshot = await dashboard
        .locator(".d3-chart")
        .evaluateAll((elements) =>
          elements.map((element) => {
            return {
              x: element.getAttribute("data-x-type") ?? "number",
              y: "linear",
              points: element.querySelectorAll(".d3-point").length,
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

async function returnToScene(page: Page) {
  const back = page.getByRole("link", { name: "返回压测现场", exact: true });
  const href = (await back.isVisible())
    ? await back.getAttribute("href")
    : null;
  if (href && /^#\/runs\/[^/?]+(?:\?|$)/.test(href)) await back.click();
  else await page.getByRole("link", { name: "压测现场", exact: true }).click();
}

async function diagnosticLogin(diagnostic: Page, ready: Locator) {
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
  page.on("pageerror", (error) => errors.push(error.stack ?? error.message));
  // Browser failure notifications may lag an aborted fetch's rejection. Measure
  // the API fetch/body lifetime, retaining browser pending counts as diagnostics.
  await page.addInitScript(() => {
    const activity = { active: 0, peak: 0, settled: 0 };
    (
      window as typeof window & { __apiFetchBody: typeof activity }
    ).__apiFetchBody = activity;
    const nativeFetch = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const url = new URL(
        input instanceof Request ? input.url : input,
        window.location.href,
      );
      if (!url.pathname.startsWith("/api/")) return nativeFetch(input, init);
      activity.active++;
      activity.peak = Math.max(activity.peak, activity.active);
      let settled = false;
      const finish = () => {
        if (settled) return;
        settled = true;
        activity.active--;
        activity.settled++;
      };
      try {
        const response = await nativeFetch(input, init);
        const json = response.json.bind(response);
        const text = response.text.bind(response);
        response.json = async () => {
          try {
            return await json();
          } finally {
            finish();
          }
        };
        response.text = async () => {
          try {
            return await text();
          } finally {
            finish();
          }
        };
        return response;
      } catch (error) {
        finish();
        throw error;
      }
    };
  });
  // Register instrumentation before the first document; later routes only change
  // the hash. Workload inspection is optional in the default monitoring preset.
  await page.goto("/#/settings?tab=charts&view=scene");
  await page.getByRole("checkbox", { name: "负载过程", exact: true }).check();
  await page.getByRole("button", { name: "保存设置", exact: true }).click();
  await expect(page.getByText("当前设置已应用", { exact: true })).toBeVisible();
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
      .getByRole("navigation", { name: "任务页面", exact: true })
      .getByRole("link"),
  ).toHaveCount(4);
  await expect(
    page.getByRole("link", { name: "测试结果", exact: true }),
  ).toHaveAttribute("aria-current", "page");
  await page.getByRole("link", { name: "压测现场", exact: true }).click();
  await expect(
    page.getByRole("region", { name: "测试过程监控", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("region", { name: "现场图表布局", exact: true })
    .getByRole("button", { name: "下一页图表", exact: true })
    .click();
  const load = page.locator(".traffic-frame").first();
  await load.scrollIntoViewIfNeeded();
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
  await expect(load.locator(".traffic-trend .d3-chart")).toBeVisible();
  await expect(page.locator(".traffic-stream, .traffic-profile")).toHaveCount(
    0,
  );
  const phases = load.locator(".traffic-phase-details");
  await expect(phases).toHaveJSProperty("open", false);
  await phases.getByText("请求阶段明细", { exact: true }).click();
  await expect(phases.getByText("首输出前", { exact: true })).toBeVisible();
  await phases.getByText("请求阶段明细", { exact: true }).click();
  await expect(phases).toHaveJSProperty("open", false);
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  await assertResultCharts(page);
  const sceneTab = page.getByRole("link", { name: "压测现场", exact: true });
  const scene = page.locator(".run-scene");
  const evidence = page.locator(".trace-pane");
  await sceneTab.click();
  await expect(sceneTab).toHaveAttribute("aria-current", "page");
  await expect(
    scene.getByRole("region", { name: "关键性能指标", exact: true }),
  ).toBeVisible();
  await expect(page.locator(".results-workspace")).toHaveCount(0);
  await expect(page.locator("iframe")).toHaveCount(0);
  await expect(evidence).toHaveCount(0);
  await openDiagnostics(page);
  await expect(
    page.getByRole("region", { name: "请求与资源诊断摘要", exact: true }),
  ).toBeVisible();
  await expect.poll(() => active).toBe(0);
  const beforeRefresh = completed;
  await page.getByRole("button", { name: "刷新", exact: true }).click();
  await expect.poll(() => completed).toBeGreaterThan(beforeRefresh);
  await expect.poll(() => active).toBe(0);
  const apiActivity = () =>
    page.evaluate(
      () =>
        (
          window as typeof window & {
            __apiFetchBody: { active: number; peak: number; settled: number };
          }
        ).__apiFetchBody,
    );
  await expect.poll(async () => (await apiActivity()).active).toBe(0);
  const apiCounts = await apiActivity();
  expect(apiCounts.settled).toBeGreaterThan(0);
  expect(apiCounts.peak).toBeLessThanOrEqual(4);
  console.log(
    "Desk initial load, scene selection and refresh: API fetch/body lifetimes",
    JSON.stringify({
      ...apiCounts,
      browserPendingPeak: peak,
      browserCompleted: completed,
    }),
  );
  page.off("request", onRequest);
  page.off("requestfinished", finish);
  page.off("requestfailed", finish);

  const trialResponse = await request.get("/api/runs/edges-64/trials");
  expect(trialResponse.ok()).toBe(true);
  const trial = (await trialResponse.json()).items[0];
  const trialChoice = scene.getByRole("navigation", {
    name: "现场轮次",
    exact: true,
  });
  await trialChoice.getByTitle(trial.trial_id, { exact: true }).click();
  await expect(
    trialChoice.getByTitle(trial.trial_id, { exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await expect(page).toHaveURL(
    new RegExp(`trial=${encodeURIComponent(trial.trial_id)}`),
  );
  await page.screenshot({
    path: testInfo.outputPath("scene-desktop.png"),
    fullPage: true,
  });
  await openDiagnostics(page);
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

  await returnToScene(page);
  await expect(sceneTab).toHaveAttribute("aria-current", "page");
  const original = page.url();
  const pages = page.context().pages().length;
  const runResponse = await request.get("/api/runs/edges-64");
  expect(runResponse.ok()).toBe(true);
  const runRecord = (await runResponse.json()).items[0];
  const diagnosticExpired = runRecord.trend_status === "超出 7 天诊断保留期";
  await scene
    .getByRole("button", { name: "查看服务与 GPU / NPU 监控 →", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "监控与诊断", exact: true }),
  ).toBeVisible();
  await expect(page).toHaveURL(/\/diagnostics\?/);
  if (diagnosticExpired) {
    await expect(page.locator("iframe")).toHaveCount(0);
    await expect(page.getByRole("status")).toContainText(
      "已超出七天诊断保留期，正式汇总仍可查看。",
    );
  } else {
    await expect(
      page.getByRole("link", { name: "打开完整 Grafana 看板 ↗" }),
    ).toHaveAttribute("href", /\/d\/perf-run\?.*var-run=edges-64/);
    await expect(page.locator("iframe")).toHaveCount(0);
  }
  const diagnosticScope = new URLSearchParams(page.url().split("?")[1]);
  expect(diagnosticScope.get("source")).toBe(runRecord.run_url || null);
  diagnosticScope.delete("source");
  const originalScope = new URLSearchParams(original.split("?")[1]);
  expect(Object.fromEntries(diagnosticScope)).toEqual({
    from: originalScope.get("from"),
    to: originalScope.get("to"),
    trial: originalScope.get("trial"),
  });
  expect(page.context().pages()).toHaveLength(pages);
  await returnToScene(page);
  expect(page.url()).toBe(original);
  await expect(page.locator("iframe")).toHaveCount(0);
  await expect(sceneTab).toHaveAttribute("aria-current", "page");
  expect(
    new URLSearchParams(page.url().split("?")[1]).get("selected_turn"),
  ).toBeNull();

  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  await assertResultCharts(page);
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  await expect(
    page.getByRole("table", { name: "请求延迟 · 分布", exact: true }).first(),
  ).toBeVisible();
  await expect(scene).toHaveCount(0);
  await returnToScene(page);
  await sceneTab.click();
  await expect(
    trialChoice.getByTitle(trial.trial_id, { exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await openDiagnostics(page);
  await page.getByRole("link", { name: "完整 Trace ↗", exact: true }).click();
  await expect(page).toHaveURL(/\/trace\?/);
  expect(new URLSearchParams(page.url().split("?")[1]).get("trial")).toBe(
    trial.trial_id,
  );
  await expect(cards.first()).toHaveAttribute("aria-pressed", "false");
  expect(errors).toEqual([]);
});

test("scene controls stay with their data across desktop layouts", async ({
  page,
}) => {
  await page.goto(
    "/#/runs/edges-64?panel=scene&trial=edges-64%3Atrial&from=0&to=now",
  );
  const scene = page.getByRole("region", {
    name: "性能测试工作区",
    exact: true,
  });
  const overview = scene.getByRole("region", { name: "关键性能指标" });
  const monitoring = scene.getByRole("region", {
    name: "测试过程监控",
    exact: true,
  });
  await openDiagnostics(page);
  const summary = page.getByRole("region", {
    name: "请求与资源诊断摘要",
    exact: true,
  });

  await expect(page.locator(".run-filters, .run-jumps")).toHaveCount(0);
  await expect(
    overview.getByRole("combobox", { name: "统计范围", exact: true }),
  ).toBeVisible();
  await expect(
    monitoring
      .getByRole("group", { name: "趋势时间范围", exact: true })
      .getByLabel("当前曲线时段"),
  ).toBeVisible();
  await expect(scene.locator(".trace-pane")).toHaveCount(0);
  await expect(
    scene.getByRole("navigation", { name: "现场轮次", exact: true }),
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
  ).toHaveValue("am,p90");

  for (const width of [1440, 1280]) {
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
  await openDiagnostics(page);
  await page.getByRole("link", { name: "完整 Trace ↗", exact: true }).click();
  const evidence = page.locator(".trace-pane");
  await expect(
    evidence.getByRole("combobox", { name: "请求状态", exact: true }),
  ).toBeVisible();
  for (const width of [1440, 1280]) {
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
  await returnToScene(page);
  const latency = page.getByRole("region", {
    name: "首个输出耗时（TTFT）监控",
    exact: true,
  });
  await latency.scrollIntoViewIfNeeded();
  const plot = latency.locator(".d3-chart");
  await expect(plot).toBeVisible();
  const point = plot.locator(".d3-point").first();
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
  await expect(plot.locator(".d3-tooltip")).toContainText(
    "2026-09-28T23:59:59.000Z",
  );
  await page.getByText("设置精确时段", { exact: true }).click();
  await page.getByLabel("开始时间", { exact: true }).fill("1790639998000");
  await page.getByLabel("结束时间", { exact: true }).fill("1790640001000");
  await page.getByRole("button", { name: "应用时段", exact: true }).click();
  await expect(page).toHaveURL(/from=1790639998000/);
  await expect(page).toHaveURL(/to=1790640001000/);
  expect(
    new URLSearchParams(page.url().split("?")[1]).has("selected_turn"),
  ).toBe(false);
  await expect(page.getByLabel("当前曲线时段")).toBeVisible();
  await page
    .getByRole("group", { name: "当前曲线时段" })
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
    page.getByRole("table", { name: "测试任务列表", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("link", { name: "standard-1000000", exact: true })
    .click();
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  await assertResultCharts(page);
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  await expect(
    page.getByRole("table", { name: "请求延迟 · 分布", exact: true }).first(),
  ).toBeVisible();
  await returnToScene(page);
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

test("results workspace compares typed load points without timeline reads and preserves the matrix", async ({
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
  ).toEqual(new Set());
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
  await expect(page).toHaveURL(/trial=edges-64%3Atrial/);
  await expect(
    page.getByRole("combobox", { name: "统计范围", exact: true }),
  ).toBeVisible();
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  await page
    .getByRole("combobox", { name: "统计范围", exact: true })
    .selectOption("last30s");
  await page.getByRole("tab", { name: "图表总览", exact: true }).click();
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
  const groups = page.getByRole("combobox", { name: "指标分组", exact: true });
  await groups.selectOption({ label: "吞吐与速率" });
  await expect(
    page.getByRole("table", { name: "整体吞吐 · 汇总", exact: true }),
  ).toBeVisible();
  await groups.selectOption({ label: "Token 缓存" });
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
  await groups.selectOption({ label: "时间与延迟" });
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

  await returnToScene(page);
  await page.getByRole("link", { name: "压测现场", exact: true }).click();
  await assertSceneCharts(page);
  const beforeRange = reads.length;
  await page
    .locator('.scene-monitor-card[data-metric="ttft"]')
    .scrollIntoViewIfNeeded();
  await expect(
    page.locator('.scene-monitor-card[data-metric="ttft"] .d3-chart'),
  ).toBeVisible();
  await page.getByText("设置精确时段", { exact: true }).click();
  await page.getByLabel("开始时间", { exact: true }).fill("1790639998000");
  await page.getByLabel("结束时间", { exact: true }).fill("1790640001000");
  await page.getByRole("button", { name: "应用时段", exact: true }).click();
  await expect(page).toHaveURL(/from=1790639998000.*to=1790640001000/);
  await expect.poll(() => pending.size).toBe(0);
  expect(
    reads.slice(beforeRange).some((url) => url.pathname.endsWith("/metrics")),
  ).toBe(false);
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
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
  await groups.selectOption({ label: "Token 数量" });
  await expect(groups).toHaveValue("tokens");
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
  await expect(groups).toHaveValue("tokens");
  await expect(page.getByRole("table")).toHaveText(matrixValues);
  await expect(page.locator(".result-dashboard")).toHaveCount(0);
  expect(currentScope()).toEqual(scope);
  expect(
    reads.slice(beforeReload).some((url) => url.pathname.endsWith("/series")),
  ).toBe(false);
  const metricsUrl = page.url();
  await returnToScene(page);
  const sceneScope = currentScope();
  expect(sceneScope).toMatchObject({
    trial: scope.trial,
    from: scope.from,
    to: scope.to,
  });
  await openDiagnostics(page);
  await serviceMonitorLink(page).click();
  await expect(page).toHaveURL(/\/diagnostics\?/);
  expect(currentScope()).toEqual({
    trial: scope.trial,
    from: scope.from,
    to: scope.to,
    window: null,
    view: null,
    result_view: null,
    metric_group: null,
  });
  await page.goBack();
  await expect(page.locator(".run-scene")).toBeVisible();
  expect(currentScope()).toEqual(sceneScope);
  await expect(page.locator("iframe")).toHaveCount(0);
  await openDiagnostics(page);
  await serviceMonitorLink(page).click();
  await expect(page).toHaveURL(/\/diagnostics\?/);
  const back = page.getByRole("link", { name: "返回压测现场", exact: true });
  await expect(back).toHaveAttribute("href", /[?&]window=last30s(?:&|$)/);
  await back.click();
  await expect(page.locator(".run-scene")).toBeVisible();
  expect(currentScope()).toEqual(sceneScope);
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  await expect(
    page.getByRole("tab", { name: "轮次分析", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await page.goto(metricsUrl);
  await expect(
    page.getByRole("tab", { name: "指标统计", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("table")).toHaveText(matrixValues);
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
    .getByRole("button", { name: "导出 SVG", exact: true })
    .first()
    .click();
  expect((await downloaded).suggestedFilename()).toMatch(/\.svg$/);
  await page
    .locator('.scene-monitor-card[data-metric="ttft"]')
    .scrollIntoViewIfNeeded();
  await expect(
    page.locator('.scene-monitor-card[data-metric="ttft"] .d3-chart'),
  ).toBeVisible();
  await page.getByText("设置精确时段", { exact: true }).click();
  await page.getByLabel("开始时间", { exact: true }).fill("1790668799000");
  await page.getByLabel("结束时间", { exact: true }).fill("1790668801000");
  await page.getByRole("button", { name: "应用时段", exact: true }).click();
  await expect
    .poll(() => new URLSearchParams(page.url().split("?")[1]).get("from"))
    .toBe(String(Date.parse("2026-09-29T07:59:59Z")));
  // Applying the URL remounts the time form. Wait for the applied draft before
  // editing again so a pending remount cannot replace the second edit.
  await expect(
    page.getByRole("button", { name: "应用时段", exact: true }),
  ).toBeDisabled();
  await expect(page.locator(".scene-time-editor")).toHaveJSProperty(
    "open",
    true,
  );
  await page.getByLabel("开始时间", { exact: true }).fill("1790639999000");
  await expect(
    page.getByRole("button", { name: "应用时段", exact: true }),
  ).toBeEnabled();
  await page.getByRole("button", { name: "应用时段", exact: true }).click();
  await expect(page).toHaveURL(/from=1790639999000/);
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  await assertResultCharts(page);
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  await page.getByRole("tab", { name: "测试记录", exact: true }).click();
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
  await expect(
    page.getByRole("table", { name: "时延对比", exact: true }),
  ).toContainText("仅展示差异（未设阈值）");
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
  await returnToScene(page);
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
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  await assertResultCharts(page);
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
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
  const pair = page.getByRole("region", { name: "对比任务", exact: true });
  await expect(pair.getByRole("article")).toHaveCount(2);
  await expect(
    pair.getByRole("article").filter({ hasText: "候选任务" }).getByRole("link"),
  ).toHaveAttribute("href", "#/runs/varied-100000");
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

test("terminal manual refresh covers visible queries and comparison starts through home", async ({
  page,
  request,
}) => {
  await page.goto("/#/runs/edges-64?from=0&to=now");
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  await page.getByRole("tab", { name: /^测试记录/ }).click();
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
  await returnToScene(page);
  await page.getByRole("link", { name: "压测现场", exact: true }).click();
  await assertSceneCharts(page);
  refreshed.clear();
  await page.getByRole("button", { name: "刷新", exact: true }).click();
  await expect
    .poll(() => refreshed.has("/api/runs/edges-64/series"))
    .toBe(true);
  expect(refreshed.has("/api/runs/edges-64/statistics")).toBe(false);
  const response = await request.get("/api/runs/edges-64/trials");
  const trial = (await response.json()).items[0].trial_id;
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  await page
    .getByRole("combobox", { name: "测试轮次", exact: true })
    .selectOption(trial);
  await page
    .getByRole("link", { name: "perf-benchmark 主页", exact: true })
    .click();
  await page
    .getByRole("region", { name: "功能入口", exact: true })
    .getByRole("link", { name: "结果对比", exact: true })
    .click();
  await expect(page).toHaveURL(/#\/compare$/);
  await page
    .getByRole("region", { name: "选择基准任务", exact: true })
    .getByRole("button", { name: /选用 .*\(edges-64\)$/ })
    .click();
  await expect(
    page.getByRole("region", { name: "对比任务", exact: true }),
  ).toContainText("基准任务");
  await expect(
    page.getByRole("region", { name: "选择候选任务", exact: true }),
  ).toBeVisible();
});

test("subpath deployment, actual D3 values and stable repeated navigation", async ({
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
  const ttft = page.getByRole("region", {
    name: /TTFT.*P90/,
  });
  await ttft.scrollIntoViewIfNeeded();
  await expect(ttft.locator(".d3-chart")).toBeVisible();
  const actual = () =>
    ttft.locator(".d3-chart").evaluate((element) => {
      return [...element.querySelectorAll("[data-point-y]")]
        .map((p) => Number(p.getAttribute("data-point-y")))
        .sort((a, b) => a - b);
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
          r.metric === "ttft" &&
          r.statistic === "p90" &&
          r.availability === "available",
      )
      .map((r: { value: number; unit: string }) =>
        r.unit === "s" ? r.value * 1000 : r.value,
      )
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
            document.querySelectorAll(".d3-chart").length -
            document.querySelectorAll(
              ".result-dashboard .d3-chart, .metric-explorer .d3-chart",
            ).length -
            document.querySelectorAll(".traffic-trend .d3-chart").length,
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
      plots: document.querySelectorAll(".d3-chart").length,
    };
  });
  console.log("Repeated navigation memory", JSON.stringify(memory));
  expect(errors).toEqual([]);
});

test("fixed Grafana opens in a separate tab and preserves the workbench scope", async ({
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
  await openDiagnostics(page);
  await serviceMonitorLink(page).click();
  await expect(page).toHaveURL(/\/diagnostics\?/);
  const [diagnostic] = await Promise.all([
    page.waitForEvent("popup"),
    page.getByRole("link", { name: "打开完整 Grafana 看板 ↗" }).click(),
  ]);
  await expect(diagnostic).toHaveURL(/\/d\/perf-run\?.*var-run=edges-64/);
  await expect(page.locator("iframe")).toHaveCount(0);
  const runPanel = diagnostic.getByText("Run · 时间与状态", { exact: true });
  await diagnosticLogin(diagnostic, runPanel);
  await diagnostic.close();
  expect(page.context().pages()).toHaveLength(pages);
  const diagnosticScope = new URLSearchParams(page.url().split("?")[1]);
  expect(diagnosticScope.get("section")).toBe("service");
  diagnosticScope.delete("section");
  const originalScope = new URLSearchParams(original.split("?")[1]);
  expect(Object.fromEntries(diagnosticScope)).toEqual({
    from: originalScope.get("from"),
    to: originalScope.get("to"),
    trial: originalScope.get("trial"),
  });
  await returnToScene(page);
  expect(page.url()).toBe(original);
  await expect(page.locator("iframe")).toHaveCount(0);
  await assertResultCharts(page);
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  await expect(
    page.getByRole("table", { name: "请求延迟 · 分布", exact: true }).first(),
  ).toBeVisible();
  await expect(
    page.locator(".d3-chart:not(.traffic-trend .d3-chart)"),
  ).toHaveCount(0);
});

test("real committed Trace opens its actual Attempt and output spans in Grafana", async ({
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
  for (const name of ["查看请求链路 ↗", "查看本次执行链路 ↗"]) {
    const [diagnostic] = await Promise.all([
      page.waitForEvent("popup"),
      page.getByRole("link", { name, exact: true }).first().click(),
    ]);
    await diagnosticLogin(
      diagnostic,
      diagnostic.getByText("benchmark.attempt", { exact: true }).first(),
    );
    await expect(
      diagnostic.getByText("benchmark.output_events", { exact: true }).first(),
    ).toBeVisible();
    await diagnostic.close();
    expect(page.context().pages()).toHaveLength(tabs);
    expect(page.url()).toBe(original);
    await expect(
      page.getByRole("table", { name: "执行记录", exact: true }),
    ).toBeVisible();
    await expect(page.locator("iframe")).toHaveCount(0);
  }
});

test("subpath deployment starts an actual CLI child, opens its stable task ID and cancels it", async ({
  page,
  request,
}) => {
  await page.goto("/control-test/#/control");
  await page
    .getByRole("combobox", { name: "测试方法" })
    .selectOption("run.yaml");
  const accepted = page.waitForResponse(
    (response) =>
      response.url().endsWith("/api/control/start") &&
      response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "启动测试" }).click();
  const { id } = await (await accepted).json();
  await expect
    .poll(
      async () =>
        (await (await request.get("/control-test/fixture-state")).json())
          .received,
      { timeout: 30_000 },
    )
    .toBe(true);
  await expect(page).toHaveURL(/#\/runs\//);
  await page.goBack();
  await page.getByRole("link", { name: "查看任务列表" }).click();
  const response = await request.get("/control-test/api/control/jobs");
  const job = (await response.json()).jobs.find(
    (item: { id: string }) => item.id === id,
  );
  expect(job.run_id).toBeTruthy();
  expect(job.run_id).toBe(job.id);
  await page.getByPlaceholder("任务名称或 ID").fill(id);
  const jobRow = page.getByRole("row").filter({
    has: page.locator(`a[href*="${id}"]`),
  });
  await jobRow.getByRole("button", { name: "停止", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "停止测试任务？" });
  await dialog.getByRole("button", { name: "继续运行" }).click();
  await expect(dialog).toBeHidden();
  await jobRow.getByRole("button", { name: "停止", exact: true }).click();
  await dialog.getByRole("button", { name: "确认停止" }).click();
  await expect(jobRow.getByText("已停止", { exact: true })).toBeVisible({
    timeout: 15_000,
  });
  expect(
    (await (await request.get(`/control-test/api/runs/${id}`)).json()).items[0]
      .status,
  ).toBe("cancelled");
  await jobRow.getByRole("link").click();
  await expect(page.locator(".desk-title .state")).toContainText("已停止");
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  for (const name of ["轮次分析", "图表总览", "指标统计", "测试记录"]) {
    await expect(page.getByRole("tab", { name, exact: true })).toBeVisible();
  }
  await page.getByRole("tab", { name: "测试记录", exact: true }).click();
  const record = page.getByRole("region", { name: "任务配置与结果导出" });
  await record.getByText("预览本次启动参数").click();
  const yaml = record.getByLabel("启动 YAML 内容");
  await expect(yaml).toContainText("model: fixture");
  await expect(yaml).toContainText("base_url");
  await expect(yaml).toContainText("workbench_replay");
  for (const [name, file, content] of [
    ["下载启动 YAML", "launch.yaml", "model: fixture"],
    ["下载轮次指标 CSV", "trial-metrics.csv", "公式版本"],
    ["下载 HTML 报告", "report.html", "initializeReport();"],
  ]) {
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      record
        .getByRole(file === "launch.yaml" ? "button" : "link", {
          name,
          exact: true,
        })
        .click(),
    ]);
    expect(download.suggestedFilename()).toBe(file);
    expect(await readFile((await download.path())!, "utf8")).toContain(content);
  }
  await page.goBack();
  await expect(page.getByRole("tab", { name: "轮次分析" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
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
    page.getByRole("link", { name: "压测现场", exact: true }),
  ).toHaveAttribute("aria-current", "page");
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
        ".scene-monitor-card .d3-chart, .scene-metric-preview .d3-chart",
      ).length,
      points: [
        ...document.querySelectorAll(
          ".scene-monitor-card .d3-chart, .scene-metric-preview .d3-chart",
        ),
      ].reduce((count, e) => count + e.querySelectorAll(".d3-point").length, 0),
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
          ".scene-monitor-card .d3-chart, .scene-metric-preview .d3-chart",
        ),
      ].reduce((n, e) => n + e.querySelectorAll(".d3-point").length, 0) ===
      expected,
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
    page.getByRole("link", { name: "测试结果", exact: true }),
  ).toHaveAttribute("aria-current", "page");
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

test("subpath deployment resolves a method against a registered dataset and switches to generated multi-turn traffic", async ({
  page,
}, testInfo) => {
  const assets = "/control-test/api/control/assets/datasets";
  const asset = "method-test-" + Date.now();
  const upload = await page.request.post(assets + "/upload", {
    multipart: {
      manifest: JSON.stringify({ name: asset, files: ["rows.jsonl"] }),
      files: {
        name: "rows.jsonl",
        mimeType: "application/octet-stream",
        buffer: Buffer.from(
          '{"id":"one","question":"hello","chatgpt_answers":["world"],"human_answers":[]}\n',
        ),
      },
    },
  });
  expect(upload.ok(), await upload.text()).toBe(true);
  try {
    const saved = await page.request.post(
      "/control-test/api/control/datasets/save",
      {
        data: {
          asset,
          display_name: "浏览器问答集",
          normalization: { plugin: "openqa", settings: {} },
          default_source: "train",
          sources: {
            train: {
              dataset: "json",
              data_files: "rows.jsonl",
              split: "train",
            },
          },
        },
      },
    );
    expect(saved.ok(), await saved.text()).toBe(true);
    await page.goto("/control-test/#/settings?tab=scenarios");
    await page
      .getByRole("searchbox", { name: "搜索场景" })
      .fill("02-concurrency-sweep");
    await page.getByRole("link", { name: "查看启动表单" }).click();
    const method = page.getByRole("combobox", { name: "测试方法" });
    await expect(method).toHaveValue("preset:02-concurrency-sweep");
    const dataset = page.getByRole("combobox", { name: "数据集", exact: true });
    await expect(page.getByLabel("并发档位", { exact: true })).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "启动测试", exact: true }),
    ).toBeDisabled();
    await dataset.fill("浏览器问答集");
    await dataset.press("ArrowDown");
    await dataset.press("Enter");
    const points = page.getByLabel("并发档位", { exact: true });
    await points.fill("2,8");
    await page.getByLabel("结束条件").selectOption({ label: "各档分别填写" });
    await page.getByLabel("各档会话数").fill("10,40");
    await expect(page.getByRole("row", { name: "2 10" })).toBeVisible();
    await expect(page.getByRole("row", { name: "8 40" })).toBeVisible();
    await page
      .getByRole("combobox", { name: "输出长度", exact: true })
      .selectOption({ label: "统一设置" });
    await expect(page.getByLabel("每条输出长度")).toHaveValue("1K");
    await expect(points).toHaveValue("2,8");
    await expect(dataset).toHaveValue("浏览器问答集");
    await page.screenshot({
      path: testInfo.outputPath("method-dataset.png"),
      fullPage: true,
    });
    await method.selectOption("preset:06-random-multiturn");
    await expect(dataset).toHaveCount(0);
    await expect(page.getByLabel("首轮完整输入长度")).toHaveValue("4K");
    await expect(page.getByLabel("后续每轮输入增量")).toHaveValue("2K");
    const generated = page
      .getByRole("group", { name: "生成数据", exact: true })
      .first();
    const rowSizes = () =>
      generated.locator(":scope > div").evaluateAll((fields) => {
        const rows = new Map<number, number>();
        for (const field of fields) {
          const top = Math.round(field.getBoundingClientRect().top);
          rows.set(top, (rows.get(top) ?? 0) + 1);
        }
        return [...rows.values()];
      });
    expect(await rowSizes()).toEqual([3, 3]);
    const width = await page
      .getByLabel("并发会话数")
      .evaluate((field) => field.getBoundingClientRect().width);
    expect(width).toBeLessThan(500);
    await page.screenshot({
      path: testInfo.outputPath("generated-desktop.png"),
      fullPage: true,
    });
    await expect(page.getByLabel("随机种子")).toBeHidden();
    await page.getByText("高级参数", { exact: true }).click();
    await expect(page.getByLabel("随机种子")).toHaveValue("2026");
    await page.getByText("高级参数", { exact: true }).click();
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await rowSizes()).toEqual([1, 1, 1, 1, 1, 1]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth - innerWidth,
      ),
    ).toBeLessThanOrEqual(1);
    await page.screenshot({
      path: testInfo.outputPath("generated-mobile.png"),
      fullPage: true,
    });
    await page.getByRole("link", { name: "返回场景管理" }).click();
    await expect(page.locator(".yaml-filename")).toContainText(
      "02-concurrency-sweep",
    );
  } finally {
    const deleted = await page.request.post(assets + "/delete", {
      data: { name: asset },
    });
    expect(deleted.ok(), await deleted.text()).toBe(true);
  }
});

test("subpath deployment manages custom scenarios only in settings", async ({
  page,
}, testInfo) => {
  const base = "/control-test/#";
  await page.goto(base + "/control?config=preset%3A05-random-single");
  const configs = page.getByRole("combobox", { name: "测试方法" });
  await expect(configs).toBeVisible();
  await expect(page.getByLabel("每条输入长度", { exact: true })).toBeVisible();
  const initialPresetCount = await configs
    .locator('option[value^="preset:"]')
    .count();
  expect(initialPresetCount).toBeGreaterThan(0);
  await expect(page.getByRole("link", { name: "下载场景模板" })).toHaveCount(0);
  await expect(page.locator("input[type=file]")).toHaveCount(0);
  await page.screenshot({
    path: testInfo.outputPath("create.png"),
    fullPage: true,
  });
  await page.goto(base + "/settings?tab=scenarios");
  const name = "qa-场景模板.yaml";
  const preset = await page.request.get(
    "/control-test/api/control/template?name=preset%3A05-random-single",
  );
  expect(preset.ok()).toBeTruthy();
  const content = await preset.text();
  const builtin = page
    .locator(".scenario-list li")
    .filter({ hasText: "随机单轮" });
  const [builtinDownload] = await Promise.all([
    page.waitForEvent("download"),
    builtin.getByRole("link", { name: /下载.*场景模板/ }).click(),
  ]);
  expect(builtinDownload.suggestedFilename()).toBe("05-random-single.yaml");
  expect(await readFile(await builtinDownload.path(), "utf8")).toBe(content);
  const file = (data: string) => ({
    name,
    mimeType: "application/yaml",
    buffer: Buffer.from(data),
  });
  await page
    .getByLabel("场景 YAML", { exact: true })
    .setInputFiles(file(content));
  await page.getByRole("button", { name: "校验并上传" }).click();
  await page.getByRole("searchbox", { name: "搜索场景" }).fill(name);
  const scene = page.locator(".scenario-list li").filter({ hasText: name });
  await scene.getByRole("button").click();
  const pane = page.getByRole("region", { name: "场景 YAML 编辑器" });
  await pane.getByRole("button", { name: "编辑" }).click();
  const yaml = pane.getByRole("textbox", { name: "编辑 YAML" });
  await expect(yaml).toHaveValue(content);
  const revised = content.replace(
    'model: {$field: "<| STR? |>", label: 模型}',
    'model: "managed-model"',
  );
  expect(revised).not.toBe(content);
  await yaml.fill(revised);
  await pane.getByRole("button", { name: "校验并保存" }).click();
  await expect(pane.getByRole("button", { name: "编辑" })).toBeVisible();
  const [customDownload] = await Promise.all([
    page.waitForEvent("download"),
    scene.getByRole("link", { name: /下载.*场景模板/ }).click(),
  ]);
  expect(customDownload.suggestedFilename()).toBe(name);
  expect(await readFile(await customDownload.path(), "utf8")).toBe(revised);
  await page.screenshot({
    path: testInfo.outputPath("settings.png"),
    fullPage: true,
  });
  await page.goto(base + "/control");
  const picker = page.getByRole("combobox", { name: "测试方法" });
  await picker.selectOption(name);
  await expect(page.getByLabel("每条输入长度", { exact: true })).toBeVisible();
  await expect(page.getByLabel("模型", { exact: true })).toHaveCount(0);
  await page.goto(base + "/settings?tab=scenarios");
  await scene.getByRole("button").click();
  await pane.getByRole("button", { name: "删除", exact: true }).click();
  await pane.getByRole("button", { name: "取消", exact: true }).click();
  await expect(scene).toBeVisible();
  await pane.getByRole("button", { name: "删除", exact: true }).click();
  await pane.getByRole("button", { name: "确认删除" }).click();
  await expect(scene).toHaveCount(0);
  await page.goto(base + "/control");
  await expect(picker.locator('option[value^="preset:"]')).toHaveCount(
    initialPresetCount,
  );
  await expect(picker.locator('option[value="' + name + '"]')).toHaveCount(0);
});
