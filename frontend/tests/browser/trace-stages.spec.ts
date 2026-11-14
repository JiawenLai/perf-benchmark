import {
  expect,
  test,
  type APIRequestContext,
  type Page,
} from "@playwright/test";

type Row = Record<string, unknown>;
type Timeline = { items: Row[]; summary?: Row[]; coverage?: Row[] };
const runPath = "/api/runs/edges-64";
const scope = { trial: "edges-64:trial", from: "0", to: "now" };

test.afterEach(async ({ page }) => {
  // Finish intercepted refreshes before Playwright disposes their response bodies.
  await page.unrouteAll({ behavior: "wait" });
});

async function fixtureRequest(request: APIRequestContext, status?: string) {
  const query = new URLSearchParams({ ...scope, page_size: "6" });
  if (status) query.set("status", status);
  const response = await request.get(`${runPath}/requests?${query}`);
  expect(response.ok()).toBe(true);
  const rows = (await response.json()).items as Row[];
  expect(rows.length).toBeGreaterThan(0);
  return rows[0];
}

async function fixtureTimeline(request: APIRequestContext, turnId: string) {
  const query = new URLSearchParams({
    ...scope,
    detail: "1",
    selected_turn: turnId,
  });
  const response = await request.get(`${runPath}/timeline?${query}`);
  expect(response.ok()).toBe(true);
  return (await response.json()) as Timeline;
}

function traceUrl(turnId: string) {
  return `/#/runs/edges-64/trace?${new URLSearchParams({ ...scope, selected_turn: turnId, panel: "scene" })}`;
}

async function noPlayback(page: Page) {
  // Match app controls, not the chart's own unrelated toolbar buttons.
  await expect(page.getByRole("slider")).toHaveCount(0);
  await expect(page.getByRole("progressbar")).toHaveCount(0);
  await expect(
    page.getByRole("combobox", { name: /回放速度|倍速/ }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: /播放|回放|跟随|完整曲线/ }),
  ).toHaveCount(0);
}

async function enableLoadChart(page: Page) {
  await page.goto("/#/settings?tab=charts&view=scene");
  await page.getByRole("checkbox", { name: "负载过程", exact: true }).check();
  await page.getByRole("button", { name: "保存设置", exact: true }).click();
  await expect(page.getByText("当前设置已应用", { exact: true })).toBeVisible();
}

async function showLoadChart(page: Page) {
  // The six default metric cards fill the first page; the selected load chart
  // is on the next page and must enter the viewport before its data is read.
  await page
    .getByRole("region", { name: "现场图表布局", exact: true })
    .getByRole("button", { name: "下一页图表", exact: true })
    .click();
  await page.locator(".scene-traffic").scrollIntoViewIfNeeded();
}

test("Trace stages committed lifecycle and waterfall keep keyboard expansion and selection on refresh", async ({
  page,
  request,
}, testInfo) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const stagesResponse = await request.get(`${runPath}/stages`);
  const stagesDocument = await stagesResponse.json();
  expect(stagesDocument.state).toBe("recorded");
  expect(stagesDocument.items).toHaveLength(8);
  expect(
    stagesDocument.items.find((row: Row) => row.stage === "executor").status,
  ).toBe("failed");
  await enableLoadChart(page);
  await page.goto("/#/runs/edges-64?panel=scene&from=0&to=now");
  const stages = page.getByRole("region", { name: "运行阶段", exact: true });
  await expect(stages).toBeVisible();
  await expect(stages).toHaveAttribute("data-terminal", "true");
  const preparation = stages.getByRole("button", {
    name: "准备数据",
    exact: true,
  });
  await expect(preparation).toHaveAttribute("aria-expanded", "false");
  await preparation.focus();
  await page.keyboard.press("Enter");
  await expect(preparation).toHaveAttribute("aria-expanded", "true");
  await expect(preparation).toBeFocused();
  const preparationDetails = stages.getByRole("region", {
    name: "准备数据阶段详情",
  });
  await expect(preparationDetails).toBeVisible();
  await expect(preparationDetails).toContainText("加载数据");
  await expect(preparationDetails).toContainText("已完成");
  await expect(
    stages.getByRole("button", { name: "执行测试", exact: true }),
  ).toHaveAttribute("aria-expanded", "false");
  await stages.getByRole("button", { name: "执行测试", exact: true }).click();
  await expect(
    stages.getByRole("region", { name: "执行测试阶段详情" }),
  ).toContainText("失败");
  await page.getByRole("button", { name: "刷新", exact: true }).click();
  await expect(preparation).toHaveAttribute("aria-expanded", "true");
  await preparation.focus();
  await page.keyboard.press("Space");
  await expect(preparation).toHaveAttribute("aria-expanded", "false");
  await expect(preparation).toBeFocused();
  await showLoadChart(page);
  await expect(page.locator(".scene-traffic")).toHaveAttribute(
    "data-state",
    "complete",
  );
  await noPlayback(page);

  const requestRow = await fixtureRequest(request);
  const turnId = String(requestRow.turn_id);
  const timeline = await fixtureTimeline(request, turnId);
  expect(timeline.items.length).toBeGreaterThan(0);
  await page.goto(traceUrl(turnId));
  const viewport = page.getByTestId("trace-waterfall-viewport");
  await expect(viewport).toBeVisible();
  await expect(page.getByLabel("相对首个区间的时间刻度")).toBeVisible();
  const interval = viewport.locator("[data-interval-id]").first();
  const intervalId = await interval.getAttribute("data-interval-id");
  expect(timeline.items.some((item) => item.id === intervalId)).toBe(true);
  await interval.getByRole("button").click();
  await expect(interval).toHaveAttribute("data-selected", "true");
  const detail = page.getByRole("region", {
    name: "选中区间详情",
    exact: true,
  });
  await expect(detail).toBeVisible();
  const expected = timeline.items.find((item) => item.id === intervalId)!;
  await expect(detail).toContainText(String(expected.label));
  await expect(detail).toContainText("客户端观测");
  await page.getByRole("button", { name: "刷新", exact: true }).click();
  await expect(interval).toHaveAttribute("data-selected", "true");
  await expect(detail).toContainText(String(expected.label));
  const attempt = viewport.getByRole("button", { name: /^Attempt / }).first();
  await attempt.click();
  await expect(attempt).toHaveAttribute("aria-expanded", "false");
  await page.getByRole("button", { name: "刷新", exact: true }).click();
  await expect(attempt).toHaveAttribute("aria-expanded", "false");
  await attempt.focus();
  await page.keyboard.press("Enter");
  await expect(attempt).toHaveAttribute("aria-expanded", "true");
  await expect(interval).toHaveAttribute("data-selected", "true");
  await noPlayback(page);
  await page
    .locator(".trace-pane")
    .screenshot({ path: testInfo.outputPath("trace-waterfall-desktop.png") });
  expect(errors).toEqual([]);
});

test("Trace stages live lifecycle stays realtime and stops animation when paused, stale or terminal", async ({
  page,
  request,
}) => {
  // Only the lifecycle state is injected over real committed fixture results.
  // This exercises display behavior, not a live serving/performance claim.
  const initialStages = await (await request.get(`${runPath}/stages`)).json();
  const initialTrials = await (await request.get(`${runPath}/trials`)).json();
  await enableLoadChart(page);
  let terminal = false;
  let stageError = false;
  await page.route(
    (url) => url.pathname === `${runPath}/trials`,
    async (route) => {
      const items = initialTrials.items.map((row: Row) => ({
        ...row,
        status: terminal ? "cancelled" : "running",
        finished_at: terminal ? row.finished_at : null,
      }));
      await route.fulfill({ json: { ...initialTrials, items } });
    },
  );
  await page.route("**/api/runs/edges-64", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    data.items[0].status = terminal ? "cancelled" : "running";
    data.items[0].finished_at = terminal ? data.items[0].finished_at : null;
    await route.fulfill({ response, json: data });
  });
  // api.path() keeps a trailing '?' even when this endpoint has no filters.
  // Match the pathname so every initial read and periodic refresh is mocked.
  await page.route(
    (url) => url.pathname === `${runPath}/stages`,
    async (route) => {
      if (stageError) {
        await route.fulfill({
          status: 503,
          body: "synthetic stage refresh unavailable",
        });
        return;
      }
      const items = initialStages.items.map((row: Row) => {
        if (
          ["executor", "scheduler", "metrics", "saver"].includes(
            String(row.stage),
          )
        ) {
          return {
            ...row,
            status: terminal ? "cancelled" : "started",
            duration_s: terminal ? row.duration_s : null,
            end_ms: terminal ? row.end_ms : null,
            completed_ns: terminal ? row.completed_ns : null,
          };
        }
        return row.stage === "exporter"
          ? { ...row, status: "not_started", duration_s: null }
          : row;
      });
      await route.fulfill({ json: { ...initialStages, items } });
    },
  );
  await page.goto("/#/runs/edges-64?panel=scene&from=0&to=now");
  const stages = page.getByRole("region", { name: "运行阶段", exact: true });
  const current = stages.locator('[data-current="true"]');
  await expect(current).toHaveCount(1);
  const execution = stages.getByRole("button", {
    name: "执行测试",
    exact: true,
  });
  await expect(execution).toBeVisible();
  await expect(execution).toHaveAttribute("aria-expanded", "false");
  await expect(
    stages.getByRole("region", { name: "执行测试阶段详情", exact: true }),
  ).toBeHidden();
  await execution.focus();
  await execution.press("Enter");
  await expect(execution).toHaveAttribute("aria-expanded", "true");
  await expect(execution).toBeFocused();
  // Running Run metadata may arrive before stage facts. Wait for the intended
  // stage snapshot rather than measuring that transient initial placeholder.
  await expect(
    stages
      .getByRole("region", { name: "执行测试阶段详情", exact: true })
      .locator('.run-stage-record-status[title="started"]'),
  ).toHaveCount(2);
  const animationName = () =>
    current
      .locator(".run-stage-label")
      .evaluate(
        (element) => getComputedStyle(element, "::after").animationName,
      );
  expect(await animationName()).toBe("run-stage-pulse");
  await page.emulateMedia({ reducedMotion: "reduce" });
  expect(await animationName()).toBe("none");
  await page.emulateMedia({ reducedMotion: "no-preference" });
  expect(await animationName()).toBe("run-stage-pulse");
  await showLoadChart(page);
  await expect(page.locator(".scene-traffic")).toHaveAttribute(
    "data-state",
    "live",
  );
  await expect(page.locator(".scene-traffic")).toContainText("实时 · 1×");
  await noPlayback(page);
  await page.getByRole("button", { name: "暂停更新", exact: true }).click();
  await expect(stages).toHaveAttribute("data-paused", "true");
  expect(await animationName()).toBe("none");
  await page.getByRole("button", { name: "继续更新", exact: true }).click();
  await expect(stages).toHaveAttribute("data-paused", "false");
  stageError = true;
  await page.getByRole("button", { name: "刷新", exact: true }).click();
  await expect(stages).toHaveAttribute("data-stale", "true");
  await expect(execution).toHaveAttribute("aria-expanded", "true");
  expect(await animationName()).toBe("none");
  await expect(stages).toContainText("上次成功读取");
  stageError = false;
  terminal = true;
  await page.getByRole("button", { name: "刷新", exact: true }).click();
  await expect(stages).toHaveAttribute("data-terminal", "true");
  await expect(stages).toHaveAttribute("data-stale", "false");
  await expect(current).toHaveCount(0);
  await expect(execution).toHaveAttribute("aria-expanded", "true");
  await expect(stages).toContainText("已取消");
  await expect(page.locator(".scene-traffic")).toHaveAttribute(
    "data-state",
    "complete",
  );
  await expect(page.locator(".scene-traffic")).toContainText("完整曲线");
  await noPlayback(page);
});

test("Trace stages desktop reduced motion preserves failed, cancelled and missing evidence", async ({
  page,
  request,
}, testInfo) => {
  await page.setViewportSize({ width: 1440, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/#/runs/edges-64?panel=scene&from=0&to=now");
  const stages = page.getByRole("region", { name: "运行阶段", exact: true });
  await expect(stages).toBeVisible();
  const stageAnimation = await stages
    .locator(".run-stage-label")
    .evaluateAll((elements) =>
      elements.map(
        (element) => getComputedStyle(element, "::after").animationName,
      ),
    );
  expect(stageAnimation.every((name) => name === "none")).toBe(true);
  await stages.screenshot({
    path: testInfo.outputPath("run-stages-desktop-reduced-motion.png"),
  });
  for (const [status, label] of [
    ["failed", "失败"],
    ["cancelled", "已取消"],
  ]) {
    const row = await fixtureRequest(request, status);
    const turnId = String(row.turn_id);
    const timeline = await fixtureTimeline(request, turnId);
    expect(timeline.items.length).toBeGreaterThan(0);
    await page.goto(traceUrl(turnId));
    const viewport = page.getByTestId("trace-waterfall-viewport");
    await expect(viewport).toBeVisible();
    await expect(page.getByLabel("执行采集覆盖")).toContainText(label);
    await viewport
      .locator("[data-interval-id]")
      .first()
      .getByRole("button")
      .click();
    await expect(
      page.getByRole("region", { name: "选中区间详情" }),
    ).toContainText(label);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth + 1,
      ),
    ).toBe(true);
    const animations = await viewport.evaluate(
      (element) =>
        element
          .getAnimations({ subtree: true })
          .filter((animation) => animation.playState === "running").length,
    );
    expect(animations).toBe(0);
    await noPlayback(page);
  }
  await page.locator(".trace-pane").screenshot({
    path: testInfo.outputPath("trace-waterfall-desktop-reduced-motion.png"),
  });
  await page.route(
    (url) => url.pathname === `${runPath}/stages`,
    (route) => route.fulfill({ json: { items: [], state: "not_recorded" } }),
  );
  await page.goto("/#/runs/edges-64?panel=scene&from=0&to=now");
  // Hash navigation preserves the infinite-stale-time query cache. A new
  // mock response only becomes evidence after an explicit application read.
  await page.getByRole("button", { name: "刷新", exact: true }).click();
  await expect(stages).toContainText("阶段测量尚未记录");
  await expect(stages.locator('[data-current="true"]')).toHaveCount(0);
  const row = await fixtureRequest(request);
  await page.route("**/api/runs/edges-64/timeline?**", (route) =>
    route.fulfill({
      json: {
        items: [],
        coverage: [],
        summary: [{ state: "clock_not_observed" }],
      },
    }),
  );
  await page.goto(traceUrl(String(row.turn_id)));
  await expect(page.locator(".trace-pane")).toBeVisible();
  await page.getByRole("button", { name: "刷新", exact: true }).click();
  await expect(page.locator(".trace-pane")).toContainText(
    "未记录客户端时钟锚点",
  );
  await expect(page.getByTestId("trace-waterfall-viewport")).toHaveCount(0);
  await noPlayback(page);
});

function syntheticIntervals(count: number, turnId: string): Row[] {
  const phases = [
    "first_output_wait",
    "output_receive",
    "protocol_finish",
    "output_interval",
  ];
  return Array.from({ length: count }, (_, index) => {
    const attempt = Math.floor(index / 4) + 1;
    const phase = phases[index % phases.length];
    const start = 1_790_640_000_000 + (attempt - 1) * 12 + (index % 4) * 2;
    return {
      id: `synthetic:${turnId}:${index}`,
      turn_id: turnId,
      attempt,
      phase,
      label: `合成区间 ${index + 1}`,
      start,
      end: start + 8,
      duration_ms: 8,
      request: "合成渲染负载；不代表服务测量",
      status:
        index % 17 === 0
          ? "failed"
          : index % 23 === 0
            ? "cancelled"
            : "succeeded",
      source:
        phase === "output_interval" ? "diagnostic_trace" : "client_observed",
    };
  });
}

for (const count of [100, 1_000, 10_000]) {
  test(`Trace stages synthetic waterfall ${count} intervals records three fixed rendering rounds`, async ({
    page,
    request,
    browser,
  }, testInfo) => {
    test.setTimeout(90_000);
    const row = await fixtureRequest(request);
    const turnId = String(row.turn_id);
    const realDocument = await fixtureTimeline(request, turnId);
    const items = syntheticIntervals(count, turnId);
    await page.route("**/api/runs/edges-64/timeline?**", (route) =>
      route.fulfill({
        json: { ...realDocument, items, synthetic_rendering_fixture: true },
      }),
    );
    await page.goto(traceUrl(turnId));
    const viewport = page.getByTestId("trace-waterfall-viewport");
    await expect(viewport).toBeVisible();
    await viewport.scrollIntoViewIfNeeded();
    const environment = await page.evaluate(() => ({
      user_agent: navigator.userAgent,
      hardware_concurrency: navigator.hardwareConcurrency,
      device_pixel_ratio: devicePixelRatio,
      viewport: { width: innerWidth, height: innerHeight },
    }));
    const rounds = [];
    // Fixed before running: all three rounds are reported, never best-of-N.
    // Reload between rounds so every measured session starts fully expanded
    // and without a selected interval. Initial fetch/render is outside scope.
    // Browser-local RAF/PerformanceObserver avoids Playwright polling inside
    // each window. Scripted clicks measure DOM feedback observed on RAF;
    // they do not measure physical input-to-display latency.
    for (let round = 1; round <= 3; round++) {
      if (round > 1) await page.reload();
      await expect(viewport).toBeVisible();
      await viewport.scrollIntoViewIfNeeded();
      await expect(
        page.getByRole("region", { name: "选中区间详情", exact: true }),
      ).toHaveCount(0);
      await viewport.evaluate((element) => {
        element.scrollTop = 0;
      });
      const sample = await viewport.evaluate(async (element) => {
        const viewport = element as HTMLElement;
        const quantiles = (values: number[]) => {
          const sorted = [...values].sort((a, b) => a - b);
          const at = (p: number) =>
            sorted.length
              ? sorted[
                  Math.min(sorted.length - 1, Math.ceil(sorted.length * p) - 1)
                ]
              : null;
          return {
            count: sorted.length,
            p50_ms: at(0.5),
            p95_ms: at(0.95),
            max_ms: sorted.at(-1) ?? null,
          };
        };
        const idleIntervals: number[] = [];
        await new Promise<void>((resolve) => {
          let begin = 0,
            previous = 0;
          const frame = (now: number) => {
            if (!begin) begin = now;
            if (previous) idleIntervals.push(now - previous);
            previous = now;
            if (now - begin < 600) requestAnimationFrame(frame);
            else resolve();
          };
          requestAnimationFrame(frame);
        });
        const frames: number[] = [],
          scrollLatencies: number[] = [],
          selectionLatencies: number[] = [],
          expansionLatencies: number[] = [],
          longTasks: number[] = [];
        let scrollAt: number | null = null;
        const onScroll = () => {
          if (scrollAt === null) scrollAt = performance.now();
        };
        viewport.addEventListener("scroll", onScroll, { passive: true });
        const longTasksSupported =
          PerformanceObserver.supportedEntryTypes.includes("longtask");
        const observer = longTasksSupported
          ? new PerformanceObserver((entries) =>
              longTasks.push(
                ...entries.getEntries().map((entry) => entry.duration),
              ),
            )
          : null;
        observer?.observe({ type: "longtask" });
        let maxRows = 0,
          maxElements = 0,
          actions = 0,
          completedActions = 0;
        let pending: {
          started: number;
          kind: "selection" | "expansion";
          button: HTMLButtonElement;
          expected: string;
        } | null = null;
        const actionTimes = [200, 400, 650, 900, 1150, 1400, 1650, 1900];
        const logicalRows = () =>
          Number(
            viewport
              .querySelector("[aria-setsize]")
              ?.getAttribute("aria-setsize") ?? 0,
          );
        const initialLogicalRows = logicalRows();
        const begin = performance.now();
        await new Promise<void>((resolve) => {
          let previous = 0;
          const frame = (now: number) => {
            if (previous) frames.push(now - previous);
            previous = now;
            if (scrollAt !== null) {
              scrollLatencies.push(performance.now() - scrollAt);
              scrollAt = null;
            }
            if (pending) {
              const done =
                pending.kind === "selection"
                  ? document.querySelector(
                      '[aria-label="选中区间详情"] header strong',
                    )?.textContent === pending.expected
                  : pending.button.getAttribute("aria-expanded") ===
                    pending.expected;
              if (done) {
                (pending.kind === "selection"
                  ? selectionLatencies
                  : expansionLatencies
                ).push(performance.now() - pending.started);
                completedActions++;
                pending = null;
              }
            }
            const elapsed = now - begin;
            if (!pending) {
              if (
                actions < actionTimes.length &&
                elapsed >= actionTimes[actions]
              ) {
                const expanding = actions % 3 === 1;
                const selector = expanding
                  ? "button[aria-expanded]"
                  : "[data-interval-id] button";
                const button =
                  viewport.querySelector<HTMLButtonElement>(selector);
                if (button) {
                  const expected = expanding
                    ? String(button.getAttribute("aria-expanded") !== "true")
                    : button
                        .getAttribute("aria-label")!
                        .split(" · ")
                        .slice(1)
                        .join(" · ");
                  pending = {
                    started: performance.now(),
                    kind: expanding ? "expansion" : "selection",
                    button,
                    expected,
                  };
                  button.click();
                  actions++;
                }
              }
              if (!pending) {
                const position = (elapsed % 2_400) / 1_200;
                viewport.scrollTop =
                  (viewport.scrollHeight - viewport.clientHeight) *
                  (position <= 1 ? position : 2 - position);
              }
            }
            maxRows = Math.max(
              maxRows,
              viewport.querySelectorAll('[data-testid="trace-waterfall-row"]')
                .length,
            );
            // Sample document size at low cadence, not on every frame.
            if (frames.length % 30 === 0)
              maxElements = Math.max(
                maxElements,
                document.getElementsByTagName("*").length,
              );
            if (elapsed < 2_400) requestAnimationFrame(frame);
            else resolve();
          };
          requestAnimationFrame(frame);
        });
        longTasks.push(
          ...(observer?.takeRecords().map((entry) => entry.duration) ?? []),
        );
        observer?.disconnect();
        viewport.removeEventListener("scroll", onScroll);
        const rowHeight =
          viewport
            .querySelector('[data-testid="trace-waterfall-row"]')
            ?.getBoundingClientRect().height ?? 38;
        return {
          duration_ms: performance.now() - begin,
          baseline_frames: quantiles(idleIntervals),
          frames: quantiles(frames),
          scroll_event_to_frame: quantiles(scrollLatencies),
          selection_feedback: quantiles(selectionLatencies),
          expansion_feedback: quantiles(expansionLatencies),
          long_tasks_supported: longTasksSupported,
          long_tasks: {
            count: longTasks.length,
            total_ms: longTasks.reduce((sum, value) => sum + value, 0),
            max_ms: Math.max(0, ...longTasks),
          },
          max_rows: maxRows,
          initial_logical_rows: initialLogicalRows,
          final_logical_rows: logicalRows(),
          max_document_elements: maxElements,
          viewport_height: viewport.clientHeight,
          row_height: rowHeight,
          attempted_actions: actions,
          completed_actions: completedActions,
        };
      });
      rounds.push({ round, ...sample });
    }
    const goals = {
      frame_p95_ms: 33.4,
      interaction_feedback_p95_ms: 100,
      note: "60 Hz development-browser reference goals, not cross-machine CI acceptance. Feedback means scripted event-to-DOM/RAF observation, not physical input-to-display latency. All fixed rounds are retained.",
    };
    const report = {
      kind: "synthetic-rendering-only",
      interval_count: count,
      browser: browser.version(),
      environment,
      measurement_scope: {
        round_reset:
          "Full page reload restores expanded groups and clears interval selection; initial data fetch, parsing and initial rendering are excluded.",
        baseline:
          "600 ms idle RAF cadence is an approximate scheduling baseline, not display refresh-rate calibration.",
        activity:
          "2400 ms scripted scroll with 5 interval selections and 3 group toggles per round. Group state may change during a round and is reset before the next.",
        frames:
          "Main-thread requestAnimationFrame intervals; not compositor frame presentation or GPU FPS.",
        selection_and_expansion:
          "button.click dispatch until expected DOM state is observed by a subsequent RAF callback.",
        scrolling:
          "Programmatic scroll event until the next RAF callback; not wheel/touch input-to-paint latency.",
        quantiles:
          "Nearest-rank quantiles within each round; p95 of 5 selections or 3 toggles equals the slowest sample.",
        long_tasks:
          "PerformanceObserver longtask entries within the active window, when supported.",
      },
      reference_goals: goals,
      rounds: rounds.map((sample) => ({
        ...sample,
        reference_met: {
          frames: (sample.frames.p95_ms ?? Infinity) <= goals.frame_p95_ms,
          selection:
            (sample.selection_feedback.p95_ms ?? Infinity) <=
            goals.interaction_feedback_p95_ms,
          expansion:
            (sample.expansion_feedback.p95_ms ?? Infinity) <=
            goals.interaction_feedback_p95_ms,
        },
      })),
    };
    await testInfo.attach(`waterfall-${count}-rendering.json`, {
      body: JSON.stringify(report, null, 2),
      contentType: "application/json",
    });
    console.log("Trace waterfall synthetic rendering", JSON.stringify(report));
    for (const sample of rounds) {
      expect(sample.duration_ms).toBeGreaterThanOrEqual(2_400);
      expect(sample.initial_logical_rows).toBe(count + Math.ceil(count / 4));
      expect(sample.max_rows).toBeLessThanOrEqual(
        Math.ceil(sample.viewport_height / sample.row_height) + 16,
      );
      expect(sample.completed_actions).toBe(8);
      expect(sample.selection_feedback.count).toBeGreaterThanOrEqual(5);
      expect(sample.expansion_feedback.count).toBeGreaterThanOrEqual(2);
    }
    await noPlayback(page);
  });
}
