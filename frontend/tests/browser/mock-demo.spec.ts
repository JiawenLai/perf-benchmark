import { expect, test } from "@playwright/test";

for (const width of [1440, 1024]) {
  test(`Mock demo: compact workbench controls and data stay usable at ${width}px`, async ({
    page,
  }, testInfo) => {
    const height = width === 1024 ? 768 : 900;
    await page.setViewportSize({ width, height });
    await page.emulateMedia({ reducedMotion: "reduce" });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    for (const [name, route] of [
      ["settings", "/settings"],
      ["control", "/control"],
      ["runs", "/runs"],
      [
        "compare",
        "/compare?baseline=demo-baseline&candidate=demo-candidate&baseline_trial=demo-baseline%3Ac8&candidate_trial=demo-candidate%3Ac8",
      ],
      ["scene", "/runs/demo-baseline?panel=scene&trial=demo-baseline%3Ac8"],
      ["results", "/runs/demo-baseline/results?trial=demo-baseline%3Ac8"],
      ["requests", "/runs/demo-errors/requests"],
      ["trace", "/runs/demo-baseline/trace"],
      ["diagnostics", "/runs/demo-baseline/diagnostics"],
    ]) {
      await page.goto("/#" + route);
      const heading = page.getByRole("heading", { level: 1 });
      await expect(heading).toHaveCount(1);
      await page.evaluate(() => document.fonts.ready);
      await expect(page.locator(".workbench-masthead nav")).toHaveCount(0);
      expect(
        Number.parseFloat(
          await heading.evaluate((el) => getComputedStyle(el).fontSize),
        ),
      ).toBeLessThanOrEqual(30);
      const controls = await page
        .locator("main select")
        .evaluateAll((elements) =>
          elements
            .filter((el) => el.getClientRects().length > 0)
            .map((el) => ({
              appearance: getComputedStyle(el).appearance,
              height: el.getBoundingClientRect().height,
              chevron: getComputedStyle(el).backgroundImage,
            })),
        );
      expect(
        controls.every(
          (control) =>
            control.appearance === "none" &&
            control.height >= 40 &&
            control.height <= 48 &&
            control.chevron !== "none",
        ),
        `${name} aligned native selectors`,
      ).toBe(true);
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth - innerWidth,
        ),
        `${name} page overflow`,
      ).toBeLessThanOrEqual(1);
      if (name === "settings" && width === 1440) {
        for (const view of ["scene", "results"]) {
          await page
            .getByRole("combobox", { name: "配置视图", exact: true })
            .selectOption(view);
          const save = await page
            .getByRole("button", { name: "保存设置", exact: true })
            .boundingBox();
          expect(
            save!.y + save!.height,
            `${view} complete setting workspace`,
          ).toBeLessThanOrEqual(height);
        }
      }
      if (name === "scene") {
        await expect(page.locator(".run-stages")).toBeVisible();
        await expect(
          page.getByRole("region", { name: "准备数据阶段详情" }),
        ).toBeVisible();
      }
      await page.screenshot({
        path: testInfo.outputPath(`compact-${name}-${width}.png`),
        fullPage: true,
      });
    }
    expect(errors).toEqual([]);
  });
}

test("Mock demo: helpers stay collapsed until the demo menu is opened", async ({
  page,
}) => {
  await page.goto("/#/settings");
  await page.getByRole("tab", { name: "演示", exact: true }).click();
  const status = page.getByRole("complementary", { name: "模拟环境" });
  await expect(status).toBeVisible();
  await expect(
    status.getByRole("combobox", { name: "查看状态" }),
  ).not.toBeVisible();
  await expect(
    status.getByText("返回首页，进入对应功能查看模拟数据或启动模拟测试。"),
  ).not.toBeVisible();
  const summary = status.locator("summary");
  await summary.focus();
  await page.keyboard.press("Enter");
  await expect(
    status.getByRole("combobox", { name: "查看状态" }),
  ).toBeVisible();
  await expect(
    status.getByText("返回首页，进入对应功能查看模拟数据或启动模拟测试。"),
  ).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(
    status.getByRole("combobox", { name: "查看状态" }),
  ).not.toBeVisible();
});

for (const width of [1440]) {
  test(`Result workflow: readable metrics and scoped request navigation at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(
      "/#/runs/demo-baseline/results?result_view=analysis&window=last30s",
    );
    const summary = page.getByRole("region", { name: "自定义结果分析" });
    const row = summary.getByRole("row").filter({
      has: page.getByRole("button", { name: "并发 8" }),
    });
    await row.scrollIntoViewIfNeeded();
    const bounds = await row.evaluate((element) =>
      [...element.querySelectorAll("td")].map((cell) => ({
        label: cell.dataset.label,
        left: cell.getBoundingClientRect().left,
        right: cell.getBoundingClientRect().right,
        overflow: cell.scrollWidth > cell.clientWidth + 1,
      })),
    );
    expect(bounds.length).toBeGreaterThanOrEqual(5);
    for (const cell of bounds) {
      expect(cell.overflow).toBeFalsy();
      expect(cell.left).toBeGreaterThanOrEqual(0);
      expect(cell.right).toBeLessThanOrEqual(width);
    }
    await row.getByRole("button").focus();
    await page.keyboard.press("Enter");
    const drawer = page.getByRole("dialog", { name: "选中轮次" });
    await expect(drawer).toBeVisible();
    await expect(page).toHaveURL(/window=last30s/);
    const requests = page
      .getByRole("dialog", { name: "选中轮次" })
      .getByRole("link", { name: "查看本轮全部请求" });
    await expect(requests).toHaveAttribute(
      "href",
      "#/runs/demo-baseline/requests?trial=demo-baseline%3Ac8",
    );
    await requests.click();
    await expect(page).toHaveURL(/\/requests\?trial=demo-baseline%3Ac8$/);
  });

  test(`Workbench pages: keep navigation aligned and preserve scope at ${width}px`, async ({
    page,
  }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.setViewportSize({ width, height: 900 });
    await page.goto(
      "/#/runs/demo-baseline/results?result_view=analysis&trial=demo-baseline%3Ac8&window=last30s",
    );
    const nav = page.getByRole("navigation", { name: "任务页面", exact: true });
    await expect(
      page.getByRole("region", { name: "自定义结果分析" }),
    ).toBeVisible();
    const initial = await nav.boundingBox();
    expect(initial).not.toBeNull();
    for (const name of ["压测现场", "测试结果", "压测现场", "测试结果"]) {
      const link = nav.getByRole("link", { name, exact: true });
      await link.click();
      await expect(link).toHaveAttribute("aria-current", "page");
      await expect(page).toHaveURL(
        name === "测试结果" ? /\/results\?/ : /\/demo-baseline\?/,
      );
      await expect(page).toHaveURL(/trial=demo-baseline%3Ac8/);
      await expect(page).toHaveURL(/window=last30s/);
      await expect(page.locator(".run-stages")).toHaveCount(
        name === "压测现场" ? 1 : 0,
      );
      await expect(
        page.getByRole("region", { name: "自定义结果分析" }),
      ).toHaveCount(name === "测试结果" ? 1 : 0);
      if (name === "压测现场")
        await expect(page.locator(".run-scene")).toBeVisible();
      await page.evaluate(() => window.scrollTo(0, 0));
      const current = await nav.boundingBox();
      expect(current).not.toBeNull();
      expect(Math.abs(current!.y - initial!.y)).toBeLessThan(2);
      expect(Math.abs(current!.x - initial!.x)).toBeLessThan(2);
    }
  });
}

test("Mock demo: task center stays focused and comparison selects its own tasks", async ({
  page,
}) => {
  await page.goto("/#/runs");
  const tasks = page.getByRole("table", { name: "测试任务列表", exact: true });
  await expect(tasks).toBeVisible();
  await expect(tasks.getByRole("checkbox")).toHaveCount(0);
  await expect(tasks.getByRole("columnheader")).toHaveText([
    "任务名称",
    "状态",
    "开始时间",
    "成功请求",
    "失败请求",
    "取消请求",
    "操作",
  ]);
  await expect(
    page.locator("main").getByRole("link", { name: "开始测试", exact: true }),
  ).toHaveCount(0);
  await page.getByRole("link", { name: "返回首页", exact: true }).click();
  await page
    .getByRole("region", { name: "功能入口", exact: true })
    .getByRole("link", { name: "结果对比", exact: true })
    .click();
  await page
    .getByRole("region", { name: "选择基准任务", exact: true })
    .getByRole("button", { name: /选用 .*\(demo-baseline\)$/ })
    .click();
  await page
    .getByRole("region", { name: "选择候选任务", exact: true })
    .getByRole("button", { name: /选用 .*\(demo-candidate\)$/ })
    .click();
  const selection = new URLSearchParams(page.url().split("?")[1]);
  expect(selection.get("baseline")).toBe("demo-baseline");
  expect(selection.get("candidate")).toBe("demo-candidate");
  const pair = page.getByRole("region", { name: "对比任务", exact: true });
  await expect(pair.getByRole("article")).toHaveCount(2);
  await expect(
    pair.getByRole("article").filter({ hasText: "基准任务" }).getByRole("link"),
  ).toHaveAttribute("href", "#/runs/demo-baseline");
  await expect(
    pair.getByRole("article").filter({ hasText: "候选任务" }).getByRole("link"),
  ).toHaveAttribute("href", "#/runs/demo-candidate");
  await expect(page.getByRole("button", { name: /添加测试/ })).toHaveCount(0);
  await page
    .getByRole("button", { name: "交换基准与候选", exact: true })
    .click();
  await expect(
    pair.getByRole("article").filter({ hasText: "基准任务" }).getByRole("link"),
  ).toHaveAttribute("href", "#/runs/demo-candidate");
});

test("Mock demo: populated results, metric search and both comparison scopes", async ({
  page,
}) => {
  await page.goto("/#/runs/demo-baseline");
  await expect(
    page.getByText("模拟环境 · 仅供界面体验", { exact: true }),
  ).toBeVisible();
  const summary = page.getByRole("region", { name: "自定义结果分析" });
  await expect(summary.getByRole("button", { name: "并发 16" })).toBeVisible();
  await expect(summary.getByRole("row")).toHaveCount(4);
  await expect(summary.getByText("不可用", { exact: true })).toHaveCount(0);
  await page.goto("/#/compare?baseline=demo-baseline&candidate=demo-candidate");
  const pair = page.getByRole("region", { name: "对比任务", exact: true });
  await expect(pair.getByRole("article")).toHaveCount(2);
  await expect(pair.getByText("基准任务", { exact: true })).toBeVisible();
  await expect(pair.getByText("候选任务", { exact: true })).toBeVisible();
  await page.getByText("按目标负载查看轮次分布", { exact: true }).click();
  const chart = page.getByRole("region", { name: "跨 Run 负载对照" });
  await expect(chart.locator(".d3-chart")).toBeVisible();
  const metric = chart.getByRole("combobox", {
    name: "对照图指标",
    exact: true,
  });
  await chart.getByRole("searchbox").fill("WORKLOAD_RPS");
  await expect(metric).toHaveValue("ttft");
  await expect(metric.locator("option")).toHaveCount(2);
  await metric.selectOption("workload_rps");
  await expect(
    chart.getByRole("combobox", { name: "对照图统计值" }),
  ).toHaveValue("value");
  await page
    .getByRole("combobox", { name: "基准结果测试轮次", exact: true })
    .selectOption("demo-baseline:c8");
  await page
    .getByRole("combobox", { name: "待比较结果测试轮次", exact: true })
    .selectOption("demo-candidate:c8");
  const rules = page.getByRole("group", { name: "比较指标 1" });
  await expect(rules.getByRole("searchbox")).toHaveCount(0);
  await page.getByText("高级比较规则", { exact: false }).click();
  await expect(rules.getByRole("searchbox")).toBeVisible();
  await rules.getByRole("searchbox").fill("不存在");
  await expect(rules.getByRole("status")).toContainText("保留当前选择");
  await rules.getByRole("button", { name: "清除搜索" }).click();
  await page.getByRole("button", { name: "比较结果", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "指标差异与结论" }),
  ).toBeVisible();
});

test("Mock demo: recover from empty, unavailable and resource gaps", async ({
  page,
  context,
}) => {
  await page.goto("/#/runs");
  await expect(
    page.getByRole("link", { name: "基准 · 并发 4 / 8 / 16", exact: true }),
  ).toBeVisible();
  const scenario = async (value: string) => {
    await page.goto("/#/settings");
    await page.getByRole("tab", { name: "演示", exact: true }).click();
    await page.getByText("演示菜单", { exact: true }).click();
    await page.getByRole("combobox", { name: "查看状态" }).selectOption(value);
    await expect(page.getByRole("combobox", { name: "查看状态" })).toHaveValue(
      value,
    );
  };
  await scenario("empty");
  await page.goto("/#/runs");
  const empty = page.getByRole("status", { name: "暂无测试任务", exact: true });
  await expect(empty).toBeVisible();
  await expect(empty).toContainText("返回首页，进入“开始测试”");
  await expect(empty.getByRole("link")).toHaveCount(0);
  await scenario("error");
  await page.goto("/#/runs");
  await expect(
    page.getByText("查询服务暂时繁忙，请稍后重试。").first(),
  ).toBeVisible();
  await scenario("gaps");
  await page.goto("/#/runs/demo-baseline");
  await page.getByRole("link", { name: "压测现场", exact: true }).click();
  await page.getByText("请求与资源诊断", { exact: true }).click();
  const monitoring = page.getByRole("region", { name: "请求与资源诊断摘要" });
  await monitoring.scrollIntoViewIfNeeded();
  await expect(monitoring.getByText("没有来源样本").first()).toBeVisible();
  const data = await context.request.get("/api/runs/demo-baseline/monitor");
  const monitor = await data.json();
  expect(
    monitor.items[0].series[0].points.some(
      (p: { value: unknown }) => p.value === null,
    ),
  ).toBeTruthy();
  await scenario("full");
  await expect(page.getByRole("combobox", { name: "查看状态" })).toHaveValue(
    "full",
  );
});

for (const width of [1440]) {
  test(`Mock demo: all populated pages at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 1000 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    for (const route of [
      "dashboard",
      "runs",
      "control",
      "compare?baseline=demo-baseline&candidate=demo-candidate",
      "runs/demo-baseline",
      "runs/demo-baseline/results",
      "runs/demo-errors/requests",
      "runs/demo-baseline/trace",
      "runs/demo-baseline/diagnostics",
      "runs/demo-expired/requests",
    ]) {
      await page.goto(`/#/${route}`);
      await expect(
        page.getByText(/模拟环境 · (仅供界面体验|数据仅用于界面体验)/),
      ).toBeVisible();
      await expect(page.locator("h1").first()).toBeVisible();
      await page.waitForTimeout(500);
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBeTruthy();
      if (route.endsWith("/trace")) {
        await page
          .getByRole("list", { name: "请求切片" })
          .getByRole("button")
          .first()
          .click();
        await expect(
          page.getByRole("list", { name: "客户端终态区间" }),
        ).toBeVisible();
      }
      if (route.endsWith("/diagnostics")) {
        await expect(page.locator("iframe")).toHaveCount(0);
        await expect(
          page.getByRole("region", { name: "推理服务监控", exact: true }),
        ).toBeVisible();
        const [grafana] = await Promise.all([
          page.waitForEvent("popup"),
          page.getByRole("link", { name: "打开完整 Grafana 看板 ↗" }).click(),
        ]);
        await expect(
          grafana.getByRole("heading", { name: "模拟监控" }),
        ).toBeVisible();
        await grafana.close();
        await expect(page.locator("iframe")).toHaveCount(0);
      }
      await page.screenshot({
        path: testInfo.outputPath(
          `demo-${width}-${route.replace(/[^a-z0-9-]/g, "_")}.png`,
        ),
        fullPage: true,
      });
    }
    expect(errors).toEqual([]);
  });
}

test("Task detail walkthrough uses result controls, chart tools and test records", async ({
  page,
}) => {
  await page.goto("/#/runs/demo-baseline/results?trial=demo-baseline%3Ac8");
  const highlights = page.getByRole("region", { name: "关键性能指标" });
  await expect(highlights.locator('[data-metric="ttft"] dd')).toHaveText(
    "169.00ms",
  );
  await expect(highlights.locator('[data-metric="tpot"] dd')).toHaveText(
    "8.08ms",
  );
  const trial = highlights.getByRole("combobox", { name: "关键指标轮次" });
  await trial.selectOption("demo-baseline:c16");
  await expect(page).toHaveURL(/trial=demo-baseline%3Ac16/);
  const window = highlights.getByRole("combobox", { name: "统计范围" });
  await window.selectOption("last30s");
  await expect(page).toHaveURL(/window=last30s/);
  await window.selectOption("overall");

  const analysis = page.getByRole("region", { name: "自定义结果分析" });
  const chart = analysis.locator(".d3-chart").first();
  const series = chart.getByRole("button", { name: /^显示系列/ }).first();
  await series.click();
  await expect(series).toHaveAttribute("aria-pressed", "false");
  await series.click();
  await expect(series).toHaveAttribute("aria-pressed", "true");
  await chart.getByRole("button", { name: "放大" }).click();
  await chart.getByRole("button", { name: "缩小" }).click();
  await chart.getByRole("button", { name: "重置视图" }).click();
  const svg = page.waitForEvent("download");
  await chart.getByRole("button", { name: "导出 SVG" }).click();
  expect((await svg).suggestedFilename()).toMatch(/\.svg$/);

  const columns = analysis.getByText(/^配置列（/);
  await columns.click();
  await analysis.getByRole("textbox", { name: "搜索结果列" }).fill("TTFT");
  const selectedColumn = analysis.getByRole("checkbox", { name: /TTFT.*P90/ });
  await selectedColumn.click();
  await expect(selectedColumn).not.toBeChecked();
  await selectedColumn.click();
  await expect(selectedColumn).toBeChecked();
  await columns.click();
  const csv = page.waitForEvent("download");
  await analysis.getByRole("button", { name: "导出表格" }).click();
  expect((await csv).suggestedFilename()).toMatch(/\.csv$/);
  const table = analysis.getByRole("table", { name: "Trial 正式结果" });
  const sort = table.getByRole("button", { name: /目标并发/ });
  await sort.click();
  await expect(table.locator('[aria-sort="descending"]')).toBeVisible();
  await sort.click();
  await analysis.getByRole("searchbox", { name: "搜索轮次" }).fill("并发 8");
  await table.getByRole("button", { name: "并发 8", exact: true }).click();
  const drawer = page.getByRole("dialog", { name: "选中轮次" });
  await expect(
    drawer.getByRole("link", { name: "查看本轮全部请求" }),
  ).toBeVisible();
  await drawer.getByRole("button", { name: "关闭详情" }).click();
  await expect(drawer).toBeHidden();

  const tabs = page.getByRole("tablist", { name: "结果分析视图" });
  await tabs.getByRole("tab", { name: "图表总览" }).click();
  const groups = page.getByRole("navigation", { name: "图表分组" });
  for (const name of ["请求延迟", "负载与产出", "请求组成与执行结果"]) {
    await groups.getByRole("button", { name, exact: true }).click();
    await expect(
      page.getByRole("heading", { name, exact: true }),
    ).toBeFocused();
  }
  const dashboard = page.locator(".result-dashboard");
  await dashboard
    .getByRole("combobox", { name: "负载横轴" })
    .selectOption("trial");
  await dashboard
    .getByRole("combobox", { name: "延迟统计" })
    .selectOption("p90");
  await dashboard
    .getByText(/^查看数值与来源/)
    .first()
    .click();
  await expect(
    dashboard.getByRole("region", { name: "TTFT数值，可横向滚动" }),
  ).toBeVisible();

  await tabs.getByRole("tab", { name: "指标统计" }).click();
  const group = page.getByRole("combobox", { name: "指标分组" });
  for (const option of await group.locator("option").all()) {
    const value = (await option.getAttribute("value"))!;
    await group.selectOption(value);
    await expect(group).toHaveValue(value);
  }
  const summary = page.getByRole("region", { name: "关键结果" });
  await summary.getByText(/^显示指标（/).click();
  await summary.getByRole("searchbox", { name: "搜索指标" }).fill("TPOT");
  await expect(
    summary.getByRole("checkbox", { name: /TPOT/ }).first(),
  ).toBeVisible();
  await summary.getByRole("button", { name: "恢复默认指标" }).click();

  await tabs.getByRole("tab", { name: "测试记录" }).click();
  for (const title of [
    "查看完整统计数据（高级）",
    "查看测试条件与结果可信度",
    "查看各执行阶段的状态与耗时",
    "按请求特征查看分组结果",
  ]) {
    const disclosure = page.getByText(title, { exact: true });
    await disclosure.click();
    await expect(disclosure.locator("..")).toHaveJSProperty("open", true);
    if (title === "查看完整统计数据（高级）")
      await page
        .getByRole("combobox", { name: "统计内容" })
        .selectOption("means");
    await disclosure.click();
    await expect(disclosure.locator("..")).toHaveJSProperty("open", false);
  }
});

test("Task detail walkthrough follows live charts, requests, Trace and diagnostics", async ({
  page,
}) => {
  await page.goto("/#/runs/demo-baseline?panel=scene&trial=demo-baseline%3Ac8");
  const sidebar = page.getByRole("navigation", { name: "任务页面" });
  const trials = page.getByRole("navigation", { name: "现场轮次" });
  for (const name of ["并发 4", "并发 16", "并发 8"]) {
    const button = trials.getByRole("button", { name: new RegExp(name) });
    await button.click();
    await expect(button).toHaveAttribute("aria-pressed", "true");
  }
  const monitoring = page.getByRole("region", { name: "测试过程监控" });
  const distribution = monitoring.getByRole("combobox", {
    name: "监控分布曲线",
  });
  await distribution.selectOption("p90");
  await expect(page).toHaveURL(/scene_statistics=p90/);
  const firstMetric = monitoring.getByRole("combobox", { name: "监控指标 1" });
  await firstMetric.selectOption("itl");
  await expect(firstMetric).toHaveValue("itl");
  await monitoring.getByRole("button", { name: "恢复已保存配置" }).click();
  await expect(firstMetric).toHaveValue("ttft");
  await monitoring
    .locator(".scene-monitor-card .d3-interaction")
    .first()
    .hover();
  await expect(monitoring.getByRole("tooltip")).toHaveCount(1);
  await monitoring
    .getByLabel("首个输出耗时（TTFT）口径", { exact: true })
    .click();
  await expect(
    monitoring.getByText("请求开始时间 · 10 秒桶").first(),
  ).toBeVisible();
  await monitoring.getByText("设置精确时段", { exact: true }).click();
  const start = monitoring.getByRole("textbox", { name: "开始时间" });
  await start.fill("0");
  await monitoring.getByRole("textbox", { name: "结束时间" }).fill("now");
  await monitoring.getByRole("button", { name: "应用时段" }).click();
  await expect(page).toHaveURL(/from=0.*to=now/);
  await monitoring
    .getByRole("group", { name: "当前曲线时段" })
    .getByRole("button", { name: "查看整个测试过程" })
    .click();
  await expect(page).not.toHaveURL(/from=0/);

  await sidebar.getByRole("link", { name: "请求", exact: true }).click();
  const requests = page.getByRole("table", { name: "请求", exact: true });
  await requests
    .getByRole("button", { name: /^展开请求详情/ })
    .first()
    .click();
  await page.getByRole("link", { name: "在 Trace 中查看" }).click();
  await expect(page).toHaveURL(/\/trace\?.*selected_turn=/);
  const trace = page.locator(".trace-pane");
  await expect(
    trace.getByText("客户端终态区间", { exact: true }),
  ).toBeVisible();
  await trace.locator(".trace-request-card").nth(1).click();
  await expect(trace.locator(".trace-request-card").nth(1)).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await page.getByRole("link", { name: "请求明细", exact: true }).click();
  await expect(requests).toBeVisible();

  await sidebar.getByRole("link", { name: "资源诊断", exact: true }).click();
  const categories = page.getByRole("navigation", { name: "诊断分类" });
  for (const name of [
    "推理服务",
    "GPU / NPU",
    "工具自身",
    "日志",
    "CPU 分析",
  ]) {
    const category = categories.getByRole("link", { name, exact: true });
    await category.click();
    await expect(category).toHaveAttribute("aria-current", "page");
  }
  await categories.getByRole("link", { name: "推理服务", exact: true }).click();
  await expect(
    page.getByRole("link", { name: "打开完整 Grafana 看板 ↗" }),
  ).toHaveAttribute("target", "_blank");
  await expect(page.locator("iframe")).toHaveCount(0);
  await expect(
    page.locator("#main-content").getByRole("link", { name: /返回工作台/ }),
  ).toHaveCount(0);
  await expect(page.getByRole("link", { name: "返回任务中心" })).toBeVisible();
  await expect(
    categories.locator("..").getByRole("button", { name: "刷新", exact: true }),
  ).toBeVisible();
  await page.getByText("任务信息", { exact: true }).click();
  const information = page.getByRole("region", { name: "任务信息" });
  await expect(
    information.getByText("demo-baseline", { exact: true }),
  ).toBeVisible();
  await information.getByRole("button", { name: "复制任务编号" }).focus();
  await page.keyboard.press("Escape");
  await expect(information).toBeHidden();
});

test("Mock demo: actual local start, completion, cancellation and failure", async ({
  page,
}) => {
  await page.goto("/#/control");
  for (const [config, status] of [
    ["01-快速完成.yaml", "succeeded"],
    ["02-运行与取消.yaml", "cancelled"],
    ["03-模拟服务失败.yaml", "failed"],
  ]) {
    await page.goto("/#/control");
    await page.getByRole("combobox", { name: "测试配置" }).selectOption(config);
    await page.getByRole("button", { name: "启动测试", exact: true }).click();
    await expect(page).toHaveURL(/#\/runs\/[^/?]+(?:\?.*)?$/, {
      timeout: 40_000,
    });
    const runId = decodeURIComponent(
      page.url().split("/runs/")[1].split("?")[0],
    );
    await page.goBack();
    await page.getByRole("link", { name: "查看任务列表" }).click();
    await page.getByPlaceholder("任务名称或 ID").fill(runId);
    const taskLink = page.locator(
      `a.task-name[href^="#/runs/${encodeURIComponent(runId)}"]`,
    );
    const job = page.getByRole("row").filter({ has: taskLink });
    await expect(job).toBeVisible({ timeout: 40_000 });
    if (status === "cancelled") {
      await job.getByRole("button", { name: "停止", exact: true }).click();
      await page
        .getByRole("dialog", { name: "停止测试任务？" })
        .getByRole("button", { name: "确认停止" })
        .click();
    }
    await expect
      .poll(
        async () => {
          const response = await page.request.get(`/api/runs/${runId}`);
          return response.ok()
            ? (await response.json()).items?.[0]?.status
            : `waiting-${response.status()}`;
        },
        { timeout: 40_000 },
      )
      .toBe(status);
    if (status === "succeeded") {
      await expect
        .poll(async () => {
          const jobs = await (
            await page.request.get("/api/control/jobs")
          ).json();
          return jobs.jobs.find((item: { id: string }) => item.id === runId)
            ?.process_state;
        })
        .toBe("exited");
      await taskLink.first().click();
      await expect(
        page.getByRole("region", { name: "关键性能指标" }),
      ).toBeVisible();
      await expect(
        page.getByText("正在刷新…", {
          exact: true,
        }),
      ).toHaveCount(0);
      await page.getByText("任务信息", { exact: true }).click();
      const downloading = page.waitForEvent("download");
      await page.getByRole("link", { name: "下载诊断日志" }).click();
      const log = await downloading;
      expect(log.suggestedFilename()).toBe("task.log");
      expect(await log.failure()).toBeNull();
      await page.getByRole("button", { name: "删除整个任务" }).click();
      const confirm = page.getByRole("dialog", { name: "永久删除任务？" });
      await expect(confirm).toContainText(runId.slice(4, 12));
      await confirm.getByRole("button", { name: "确认删除" }).click();
      await expect(page).toHaveURL(/#\/runs$/);
      expect((await page.request.get(`/api/runs/${runId}`)).status()).toBe(404);
      const listed = await (
        await page.request.get("/api/runs?search=" + runId)
      ).json();
      expect(listed.total).toBe(0);
    }
  }
});
