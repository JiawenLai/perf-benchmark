import { expect, test } from "@playwright/test";

test("Mock demo: helpers stay collapsed until the demo menu is opened", async ({
  page,
}) => {
  await page.goto("/#/dashboard");
  const status = page.getByRole("complementary", { name: "模拟环境" });
  await expect(status).toBeVisible();
  await expect(
    status.getByRole("combobox", { name: "查看状态" }),
  ).not.toBeVisible();
  await expect(
    status.getByRole("navigation", { name: "模拟场景" }),
  ).not.toBeVisible();
  const summary = status.locator("summary");
  await summary.focus();
  await page.keyboard.press("Enter");
  await expect(
    status.getByRole("combobox", { name: "查看状态" }),
  ).toBeVisible();
  await expect(
    status.getByRole("navigation", { name: "模拟场景" }),
  ).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(
    status.getByRole("combobox", { name: "查看状态" }),
  ).not.toBeVisible();
});

for (const width of [1440, 390]) {
  test(`Result workflow: readable metrics and scoped request navigation at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/#/runs/demo-baseline?panel=results&window=last30s");
    const summary = page.getByRole("region", { name: "关键结果" });
    const scope = summary.getByRole("combobox", {
      name: "测试轮次",
      exact: true,
    });
    await expect(
      scope.getByRole("option", { name: "轮次 2 · 并发 8", exact: true }),
    ).toHaveAttribute("value", "demo-baseline:c8");
    const row = summary.getByRole("row").filter({
      has: page.getByRole("button", { name: "查看 并发 8 的指标" }),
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
    expect(bounds.map((cell) => cell.label)).toEqual([
      "请求吞吐",
      "E2E · P99",
      "TTFT · P99",
      "TPOT · P99",
    ]);
    for (const cell of bounds) {
      expect(cell.overflow).toBeFalsy();
      expect(cell.left).toBeGreaterThanOrEqual(0);
      expect(cell.right).toBeLessThanOrEqual(width);
    }
    await row.getByRole("button").focus();
    await page.keyboard.press("Enter");
    await expect(scope).toHaveValue("demo-baseline:c8");
    await expect(scope).toBeFocused();
    await expect(page).toHaveURL(/window=last30s/);
    const requests = summary.getByRole("link", { name: "查看本轮全部请求" });
    await expect(requests).toHaveAttribute(
      "href",
      "#/runs/demo-baseline/requests?trial=demo-baseline%3Ac8",
    );
    await requests.click();
    await expect(page).toHaveURL(/\/requests\?trial=demo-baseline%3Ac8$/);
  });

  test(`Workbench tabs: keep the tab strip in place at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(
      "/#/runs/demo-baseline?panel=results&trial=demo-baseline%3Ac8",
    );
    await expect(page.getByRole("region", { name: "关键结果" })).toBeVisible();
    const tabs = page.getByRole("tablist", { name: "主舞台视图" });
    const stages = page.locator(".run-stages");
    const panel = page.getByRole("tabpanel");
    await expect(panel.getByRole("region", { name: "关键结果" })).toBeVisible();
    const order = await page.evaluate(() => {
      const stage = document.querySelector(".run-stages")!;
      const tabs = document.querySelector('[aria-label="主舞台视图"]')!;
      const summary = document.querySelector(".result-summary")!;
      return (
        stage.getBoundingClientRect().top < tabs.getBoundingClientRect().top &&
        tabs.getBoundingClientRect().top < summary.getBoundingClientRect().top
      );
    });
    expect(
      order,
      "Lifecycle stages should precede the tabs and result content",
    ).toBeTruthy();
    await tabs.evaluate((element) =>
      window.scrollTo({
        top: window.scrollY + element.getBoundingClientRect().top - 180,
        behavior: "instant",
      }),
    );
    for (const name of ["压测现场", "测试结果", "压测现场", "测试结果"]) {
      const before = await tabs.boundingBox();
      const positions = await page.evaluate(() => {
        const state = { tops: [] as number[], active: true };
        (
          window as unknown as { tabPositionProbe: typeof state }
        ).tabPositionProbe = state;
        const sample = () => {
          state.tops.push(
            document
              .querySelector('[aria-label="主舞台视图"]')!
              .getBoundingClientRect().top,
          );
          if (state.active) requestAnimationFrame(sample);
        };
        sample();
        return state.tops[0];
      });
      expect(Math.abs(positions - before!.y)).toBeLessThan(2);
      await page.getByRole("tab", { name, exact: true }).click();
      await expect(
        page.getByRole("tab", { name, exact: true }),
      ).toHaveAttribute("aria-selected", "true");
      await expect(stages).toBeVisible();
      await expect(panel.getByRole("region", { name: "关键结果" })).toHaveCount(
        name === "测试结果" ? 1 : 0,
      );
      await page.waitForTimeout(800);
      const shift = await page.evaluate(() => {
        const state = (
          window as unknown as {
            tabPositionProbe: { tops: number[]; active: boolean };
          }
        ).tabPositionProbe;
        state.active = false;
        return Math.max(...state.tops) - Math.min(...state.tops);
      });
      expect(shift, `${name} should not move the tab strip`).toBeLessThan(2);
    }
  });
}

test("Mock demo: populated results, metric search and both comparison scopes", async ({
  page,
}) => {
  await page.goto("/#/runs/demo-baseline");
  await expect(
    page.getByRole("complementary", { name: "模拟环境" }),
  ).toBeVisible();
  const summary = page.getByRole("region", { name: "关键结果" });
  await expect(
    summary.getByRole("button", { name: "查看 并发 16 的指标" }),
  ).toBeVisible();
  await expect(summary.getByRole("row")).toHaveCount(4);
  await expect(summary.getByText("不可用", { exact: true })).toHaveCount(0);
  await page.goto("/#/compare?baseline=demo-baseline&candidate=demo-candidate");
  const chart = page.getByRole("region", { name: "跨 Run 负载对照" });
  await expect(chart.locator(".js-plotly-plot")).toBeVisible();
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
    .getByRole("combobox", { name: "测试轮次", exact: true })
    .nth(0)
    .selectOption("demo-baseline:c8");
  await page
    .getByRole("combobox", { name: "测试轮次", exact: true })
    .nth(1)
    .selectOption("demo-candidate:c8");
  const rules = page.getByRole("group", { name: "比较指标 1" });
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
  await page.getByText("演示菜单", { exact: true }).click();
  await page.getByRole("combobox", { name: "查看状态" }).selectOption("empty");
  await expect(page.getByText(/暂无符合条件的历史结果/)).toBeVisible();
  await page.getByRole("combobox", { name: "查看状态" }).selectOption("error");
  await expect(
    page.getByText("查询服务暂时繁忙，请稍后重试。").first(),
  ).toBeVisible();
  await page.getByRole("combobox", { name: "查看状态" }).selectOption("gaps");
  await page.goto("/#/runs/demo-baseline");
  if (!(await page.getByRole("combobox", { name: "查看状态" }).isVisible()))
    await page.getByText("演示菜单", { exact: true }).click();
  await page.getByRole("tab", { name: "压测现场", exact: true }).click();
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
  await page.getByRole("combobox", { name: "查看状态" }).selectOption("full");
  await expect(page.getByRole("combobox", { name: "查看状态" })).toHaveValue(
    "full",
  );
});

for (const width of [1440, 390]) {
  test(`Mock demo: all populated pages at ${width}px`, async ({ page }) => {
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
        page.getByRole("complementary", { name: "模拟环境" }),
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
        path: `../qa-artifacts/demo-${width}-${route.replace(/[^a-z0-9-]/g, "_")}.png`,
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
    await page.getByRole("combobox", { name: "测试配置" }).selectOption(config);
    await page.getByRole("button", { name: "启动测试", exact: true }).click();
    const job = page
      .locator(".control-jobs li")
      .filter({ hasText: config })
      .first();
    await expect(job.getByRole("link", { name: "查看测试结果" })).toBeVisible({
      timeout: 40_000,
    });
    if (status === "cancelled")
      await job.getByRole("button", { name: "取消测试" }).click();
    const href = await job
      .getByRole("link", { name: "查看测试结果" })
      .getAttribute("href");
    const runId = href!.split("/").pop();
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
  }
});
