import {
  expect,
  test,
  type CDPSession,
  type Locator,
  type Page,
} from "@playwright/test";

const RUN = "edges-64";
const TRIAL = RUN + ":trial";
const METRIC = "decode_throughput";
const START = Date.UTC(2026, 8, 29);
const BUCKET_MS = 10_000;
const BUCKETS = 8_641;
const STATISTICS = "am,hm,p50,p90,p95,p99,min,max";
const LATE_BUCKET = BUCKETS - 16;
const LATE_VALUE = 200 / 11;
const UNIT_CONVERSION_VALUE = 0.12345678901234566;

function scene(statistic: string) {
  return (
    `/#/runs/${RUN}?panel=scene&trial=${encodeURIComponent(TRIAL)}` +
    `&scene_metrics=${METRIC}&scene_statistics=${encodeURIComponent(statistic)}`
  );
}

function metricCard(page: Page) {
  return page.locator(`.scene-monitor-card[data-metric="${METRIC}"]`);
}

async function routeTimeline(page: Page, live = false) {
  const calls: {
    statistics: string;
    from: string | null;
    to: string | null;
    points: number;
    bytes: number;
    sentAt: number;
  }[] = [];
  let revision = 0;
  if (live) {
    await page.route(`**/api/runs/${RUN}`, async (route) => {
      const response = await route.fetch();
      const data = await response.json();
      await route.fulfill({
        response,
        json: {
          ...data,
          items: [{ ...data.items[0], status: "running", end_ms: null }],
        },
      });
    });
  }
  await page.route(`**/api/runs/${RUN}/series?**`, async (route) => {
    const params = new URL(route.request().url()).searchParams;
    const metric = params.get("metric");
    const unit =
      metric === "ttft"
        ? "s"
        : metric === "speculative_acceptance_proxy"
          ? "ratio"
          : "tok/s";
    if (metric !== METRIC && (live || unit === "tok/s")) {
      await route.continue();
      return;
    }
    const statistics = params.get("statistics") ?? "am";
    const from = params.get("from");
    const to = params.get("to");
    const items = [];
    for (let index = 0; index < BUCKETS; index += 1) {
      const time = START + index * BUCKET_MS;
      const end_time = time + BUCKET_MS;
      if (
        (from !== null && end_time <= Number(from)) ||
        (to && to !== "now" && time >= Number(to))
      )
        continue;
      for (const statistic of statistics.split(",")) {
        const gap = index === 123 || (index === LATE_BUCKET && revision === 0);
        const value = gap
          ? null
          : unit !== "tok/s"
            ? UNIT_CONVERSION_VALUE
            : statistic === "hm"
              ? LATE_VALUE + (index === LATE_BUCKET ? revision - 1 : 0)
              : statistic === "p99"
                ? 91.25
                : 55.75;
        items.push({
          metric,
          statistic,
          scope_id: TRIAL,
          series: `${metric} · ${TRIAL} · ${statistic}`,
          time,
          end_time,
          value,
          value_text: value === null ? "不可用" : String(value),
          availability: gap ? "unavailable" : "available",
          unavailable_reason: gap ? "missing_token_usage" : null,
          unit,
        });
      }
    }
    const body = JSON.stringify({
      items,
      total: items.length,
      truncated: false,
      state: live ? "in_progress" : "final",
    });
    if (metric === METRIC)
      calls.push({
        statistics,
        from,
        to,
        points: items.length,
        bytes: Buffer.byteLength(body),
        sentAt: performance.now(),
      });
    await route.fulfill({ body, contentType: "application/json" });
  });
  return {
    calls,
    setRevision: (value: number) => {
      revision = value;
    },
  };
}

async function pathCommands(lines: Locator) {
  return await lines.evaluateAll((elements) =>
    elements.map((element) => {
      const path = element.getAttribute("d") ?? "";
      return {
        points: (path.match(/[ML]/g) ?? []).length,
        segments: (path.match(/M/g) ?? []).length,
        chars: path.length,
      };
    }),
  );
}

async function browserSample(cdp: CDPSession, card: Locator) {
  const { metrics } = await cdp.send("Performance.getMetrics");
  const heap = Object.fromEntries(
    metrics
      .filter(
        ({ name }) => name === "JSHeapUsedSize" || name === "JSHeapTotalSize",
      )
      .map(({ name, value }) => [name, value]),
  );
  return {
    ...heap,
    ...(await cdp.send("Memory.getDOMCounters")),
    chartElements: await card.locator("*").count(),
    markers: await card.locator("circle.d3-point").count(),
    paths: await pathCommands(card.locator("path.d3-line")),
  };
}

test("full-day eight-statistic series keeps exact points with bounded markers", async ({
  page,
  context,
}, testInfo) => {
  const { calls } = await routeTimeline(page);
  const cdp = await context.newCDPSession(page);
  await cdp.send("Performance.enable");
  await page.goto(scene(STATISTICS));
  const card = metricCard(page);
  const lines = card.locator("path.d3-line");
  await card.scrollIntoViewIfNeeded();
  await expect(lines).toHaveCount(8);
  await expect
    .poll(async () => (await pathCommands(lines)).map(({ points }) => points))
    .toEqual(Array(8).fill(BUCKETS - 2));
  const sample = await browserSample(cdp, card);
  expect(sample.markers).toBeLessThan(64);
  expect(sample.paths.every(({ segments }) => segments === 3)).toBe(true);
  const full = calls.find(({ statistics }) => statistics === STATISTICS)!;
  expect(full).toMatchObject({ from: null, to: null, points: BUCKETS * 8 });

  const ranges = page.getByRole("group", { name: "趋势时间范围" });
  await ranges.getByText("设置精确时段").click();
  const recentStart = START + (BUCKETS - 30) * BUCKET_MS;
  await ranges.getByLabel("开始时间").fill(String(recentStart));
  await ranges.getByLabel("结束时间").fill(String(START + BUCKETS * BUCKET_MS));
  await ranges.getByRole("button", { name: "应用时段" }).click();
  await expect.poll(() => calls.at(-1)?.points).toBe(30 * 8);
  await expect
    .poll(async () => (await pathCommands(lines)).map(({ points }) => points))
    .toEqual(Array(8).fill(29));
  const selector = page.getByRole("combobox", { name: "监控分布曲线" });
  const hoverValue = async (currentCard: Locator, expected: string) => {
    const surface = currentCard.locator(".d3-interaction");
    await surface.scrollIntoViewIfNeeded();
    const bounds = (await surface.boundingBox())!;
    await page.mouse.move(
      bounds.x + (bounds.width * 13) / 29,
      bounds.y + bounds.height / 2,
    );
    const tooltip = currentCard.getByRole("tooltip");
    await expect(tooltip).toContainText(
      new Date(recentStart + 13 * BUCKET_MS).toISOString(),
    );
    await expect(tooltip.locator("b")).toHaveText(expected);
  };
  for (const [statistic, displayed] of [
    ["am", "55.75"],
    ["p99", "91.25"],
    ["hm", String(LATE_VALUE)],
  ]) {
    await selector.selectOption(statistic);
    await expect.poll(() => calls.at(-1)?.statistics).toBe(statistic);
    await expect(lines).toHaveCount(1);
    await hoverValue(card, `${displayed} tok/s`);
  }
  const metricSelector = page.getByRole("combobox", { name: "监控指标 1" });
  for (const [metric, expected] of [
    ["ttft", "123.45678901234566 ms"],
    ["speculative_acceptance_proxy", "12.345678901234566 %"],
  ]) {
    await metricSelector.selectOption(metric);
    await hoverValue(
      page.locator(`.scene-monitor-card[data-metric="${metric}"]`),
      expected,
    );
  }
  await metricSelector.selectOption(METRIC);
  await ranges
    .getByRole("group", { name: "当前曲线时段" })
    .getByRole("button", { name: "查看整个测试过程" })
    .click();
  await expect
    .poll(() => calls.at(-1))
    .toMatchObject({ statistics: "hm", from: null, to: null, points: BUCKETS });
  await expect
    .poll(async () => (await pathCommands(lines))[0]?.points)
    .toBe(BUCKETS - 2);
  await testInfo.attach("full-day-browser-sample", {
    body: JSON.stringify(
      { responseBytes: full.bytes, points: full.points, ...sample },
      null,
      2,
    ),
    contentType: "application/json",
  });
});

test("live refresh replaces an old bucket and pauses for document visibility", async ({
  page,
  context,
}, testInfo) => {
  const timeline = await routeTimeline(page, true);
  const cdp = await context.newCDPSession(page);
  await cdp.send("Performance.enable");
  await page.goto(scene("hm"));
  const card = metricCard(page);
  const lines = card.locator("path.d3-line");
  await card.scrollIntoViewIfNeeded();
  await expect
    .poll(async () => (await pathCommands(lines))[0]?.points)
    .toBe(BUCKETS - 2);
  const lateTime = new Date(START + LATE_BUCKET * BUCKET_MS).toISOString();
  const assertLateBucket = async (revision: number) => {
    // Adjacent buckets on the full-day chart are less than one CSS pixel apart.
    await card.locator(".d3-interaction").evaluate(
      (node, fraction) => {
        const rect = node as unknown as SVGRectElement;
        const point = rect.ownerSVGElement!.createSVGPoint();
        point.x = rect.width.baseVal.value * fraction;
        point.y = rect.height.baseVal.value / 2;
        const screen = point.matrixTransform(rect.getScreenCTM()!);
        rect.dispatchEvent(
          new PointerEvent("pointermove", {
            bubbles: true,
            clientX: screen.x,
            clientY: screen.y,
            pointerType: "mouse",
          }),
        );
      },
      LATE_BUCKET / (BUCKETS - 1),
    );
    const tooltip = card.getByRole("tooltip");
    await expect(tooltip.locator("strong")).toHaveText(lateTime);
    await expect(tooltip.locator("b")).toHaveText(
      revision ? `${LATE_VALUE + (revision - 1)} tok/s` : "不可用",
    );
  };
  const initialPath = await lines.getAttribute("d");
  const initial = await browserSample(cdp, card);
  await assertLateBucket(0);

  const samples = [];
  for (const revision of [1, 2]) {
    timeline.setRevision(revision);
    const before = timeline.calls.length;
    const previousPath = await lines.getAttribute("d");
    await expect
      .poll(() => timeline.calls.length, { timeout: 8_000 })
      .toBe(before + 1);
    await expect(lines).not.toHaveAttribute("d", previousPath!);
    const call = timeline.calls[before];
    const responseToPathMs = performance.now() - call.sentAt;
    const sample = await browserSample(cdp, card);
    expect(
      sample.paths.map(({ points, segments }) => ({ points, segments })),
    ).toEqual([{ points: BUCKETS - 1, segments: 2 }]);
    expect(sample.markers).toBeLessThan(12);
    await assertLateBucket(revision);
    samples.push({
      revision,
      responseToPathMs,
      responseBytes: call.bytes,
      ...sample,
    });
  }

  const setHidden = async (value: boolean) => {
    await page.evaluate((hidden) => {
      Object.defineProperty(document, "hidden", {
        configurable: true,
        value: hidden,
      });
      Object.defineProperty(document, "visibilityState", {
        configurable: true,
        value: hidden ? "hidden" : "visible",
      });
      document.dispatchEvent(new Event("visibilitychange"));
    }, value);
  };
  await setHidden(true);
  const hiddenCount = timeline.calls.length;
  const hiddenPath = await lines.getAttribute("d");
  timeline.setRevision(3);
  // The production interval is 5 seconds. Observe an entire interval hidden.
  await new Promise((resolve) => setTimeout(resolve, 5_500));
  expect(timeline.calls).toHaveLength(hiddenCount);
  await expect(lines).toHaveAttribute("d", hiddenPath!);
  await setHidden(false);
  await expect
    .poll(() => timeline.calls.length, { timeout: 4_000 })
    .toBe(hiddenCount + 1);
  await expect(lines).not.toHaveAttribute("d", hiddenPath!);
  await expect(lines).not.toHaveAttribute("d", initialPath!);
  const resumed = await browserSample(cdp, card);
  expect(resumed.paths[0]).toMatchObject({ points: BUCKETS - 1, segments: 2 });
  expect(resumed.markers).toBeLessThan(12);
  await assertLateBucket(3);
  await testInfo.attach("live-browser-samples", {
    body: JSON.stringify(
      { intervalMs: 5_000, hiddenForMs: 5_500, initial, samples, resumed },
      null,
      2,
    ),
    contentType: "application/json",
  });
});
