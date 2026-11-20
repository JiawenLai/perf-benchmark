import { expect, test } from "@playwright/test";

for (const width of [1440, 768, 390]) {
  test(`Mock demo: compact workbench controls and data stay usable at ${width}px`, async ({
    page,
  }, testInfo) => {
    const height = width === 390 ? 844 : width === 768 ? 1024 : 900;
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
      await expect(page.locator("main h1")).toHaveCount(1);
      await page.evaluate(() => document.fonts.ready);
      await expect(page.locator(".workbench-masthead nav")).toHaveCount(0);
      expect(
        Number.parseFloat(
          await page
            .locator("main h1")
            .evaluate((el) => getComputedStyle(el).fontSize),
        ),
      ).toBeLessThanOrEqual(width === 390 ? 24 : 28);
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
            control.height >= (width === 390 ? 44 : 40) &&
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
      if (name === "requests" && width === 390) {
        const row = page.getByTestId("request-summary-row").first();
        await expect(row).toBeVisible();
        expect((await row.boundingBox())!.y).toBeLessThan(height * 0.6);
      }
      if (name === "scene") {
        const lifecycle = page
          .locator("details")
          .filter({ has: page.getByText("测试流程", { exact: true }) });
        await expect(lifecycle).toHaveJSProperty("open", false);
        await lifecycle.locator(":scope > summary").click();
        await expect(page.locator(".run-stages")).toBeVisible();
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
      await nav.getByRole("link", { name, exact: true }).click();
      await expect(
        nav.getByRole("link", { name, exact: true }),
      ).toHaveAttribute("aria-current", "page");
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
  await expect(tasks.getByRole("columnheader")).toHaveCount(6);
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
        await page
          .getByText("高级诊断：完整 Grafana 看板", { exact: true })
          .click();
        await expect(
          page.getByRole("button", { name: "重新加载监控页面" }),
        ).toBeVisible();
        await expect(
          page
            .frameLocator("iframe")
            .getByRole("heading", { name: "模拟监控" }),
        ).toBeVisible();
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
    const job = page
      .locator(".control-jobs li")
      .filter({ hasText: config })
      .first();
    await expect(job.getByRole("link", { name: "查看任务" })).toBeVisible({
      timeout: 40_000,
    });
    if (status === "cancelled") {
      await job.getByRole("button", { name: "停止测试" }).click();
      await expect(job.getByRole("button", { name: "继续运行" })).toBeFocused();
      await job.getByRole("button", { name: "确认停止", exact: true }).click();
    }
    await expect(job.getByRole("link", { name: "查看任务" })).toHaveAttribute(
      "href",
      `#/runs/${encodeURIComponent(runId)}`,
    );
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
      await job.getByRole("link", { name: "查看任务" }).click();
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
