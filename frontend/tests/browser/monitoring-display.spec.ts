import { expect, test } from "@playwright/test";

const metrics = ["ttft", "tpot", "e2e", "itl", "input_tokens", "output_tokens"];
const scene = "/#/runs/edges-64?panel=scene&trial=edges-64%3Atrial";

for (const width of [1440, 1024]) {
  test(`Monitoring display uses six mean/P90 metrics and reachable pages at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 1000 });
    const reads: URL[] = [];
    page.on("request", (request) => {
      const url = new URL(request.url());
      if (url.pathname.endsWith("/series")) reads.push(url);
    });
    await page.goto(scene);
    await expect(
      page.getByRole("combobox", { name: "监控分布曲线" }),
    ).toHaveValue("am,p90");
    const monitoring = page.getByRole("region", {
      name: "测试过程监控",
      exact: true,
    });
    const seen: string[] = [];
    for (;;) {
      const cards = monitoring.locator(".scene-monitor-card");
      for (const card of await cards.all()) {
        await card.scrollIntoViewIfNeeded();
        const metric = (await card.getAttribute("data-metric"))!;
        seen.push(metric);
        await expect
          .poll(() =>
            reads.some(
              (url) =>
                url.searchParams.get("metric") === metric &&
                url.searchParams.get("statistics") === "am,p90",
            ),
          )
          .toBe(true);
        const response = await page.request.get(
          `/api/runs/edges-64/series?trial=edges-64%3Atrial&metric=${metric}&statistics=am,p90`,
        );
        expect(response.ok()).toBe(true);
        const { items } = await response.json();
        expect(
          new Set(items.map((row: { statistic: string }) => row.statistic)),
        ).toEqual(new Set(["am", "p90"]));
        const available = items.some(
          (row: { availability: string }) => row.availability === "available",
        );
        if (available) {
          await expect(card.locator(".d3-line")).toHaveCount(2);
          await expect(card).toContainText("算术平均值");
          await expect(card).toContainText("P90 分位值");
          const bounds = (await card.boundingBox())!;
          for (const button of await card
            .locator(".d3-chart-bar button")
            .all()) {
            const control = (await button.boundingBox())!;
            expect(control.x).toBeGreaterThanOrEqual(bounds.x);
            expect(control.x + control.width).toBeLessThanOrEqual(
              bounds.x + bounds.width + 1,
            );
          }
        } else {
          await expect(card.getByRole("status")).toContainText(
            "此指标没有可用数值",
          );
        }
      }
      const next = monitoring.getByRole("button", { name: "下一页图表" });
      if (!(await next.count()) || (await next.isDisabled())) break;
      await next.click();
    }
    expect(seen).toEqual(metrics);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth - innerWidth,
      ),
    ).toBeLessThanOrEqual(1);
    await monitoring.scrollIntoViewIfNeeded();
    await page.screenshot({
      path: testInfo.outputPath(`monitoring-${width}.png`),
      fullPage: true,
    });
  });
}

test("Monitoring display saves an independent custom preset and restores it after URL changes", async ({
  page,
}) => {
  await page.goto(scene);
  await page
    .getByRole("link", { name: "perf-benchmark 主页", exact: true })
    .click();
  await page
    .getByRole("region", { name: "功能入口", exact: true })
    .getByRole("link", { name: "设置", exact: true })
    .click();
  await expect(page.getByRole("combobox", { name: "配置视图" })).toHaveValue(
    "scene",
  );
  await expect(page.getByRole("button", { name: "保存设置" })).toBeDisabled();
  const common = page.locator(".settings-metric-options");
  for (const label of [
    "首个输出耗时（TTFT）",
    "每 token 输出耗时（TPOT）",
    "请求总耗时（E2E）",
    "输出间隔（ITL）",
    "输出 token 数",
  ]) {
    await common.getByRole("checkbox", { name: label, exact: true }).uncheck();
  }
  await page.getByRole("checkbox", { name: "P99 分位值", exact: true }).check();
  await page
    .getByRole("checkbox", { name: "算术平均值", exact: true })
    .uncheck();
  await page
    .getByRole("checkbox", { name: "P90 分位值", exact: true })
    .uncheck();
  await page.getByRole("button", { name: "保存设置" }).click();
  await expect(page.getByText("当前设置已应用", { exact: true })).toBeVisible();
  const saved = await page.evaluate(() =>
    JSON.parse(localStorage.getItem("perf-benchmark.display.v1")!),
  );
  expect(saved.scene.metrics).toEqual(["input_tokens"]);
  expect(saved.scene.statistics).toEqual(["p99"]);
  expect(saved.results.statistics).toEqual(["am", "p90", "p99"]);
  await page.goto(
    scene +
      "&scene_metrics=workload_completion&scene_statistics=am&status=succeeded",
  );
  await expect(page.getByRole("combobox", { name: "监控指标 1" })).toHaveValue(
    "workload_completion",
  );
  const failedHref = await page
    .getByRole("link", { name: "查看失败请求", exact: true })
    .getAttribute("href");
  expect(
    new URLSearchParams(failedHref!.split("?")[1]).getAll("status"),
  ).toEqual(["failed"]);
  await page.getByRole("button", { name: "恢复已保存配置" }).click();
  await expect(page.getByRole("combobox", { name: "监控指标 1" })).toHaveValue(
    "input_tokens",
  );
  await expect(
    page.getByRole("combobox", { name: "监控分布曲线" }),
  ).toHaveValue("p99");
  expect(new URLSearchParams(page.url().split("?")[1]).get("trial")).toBe(
    "edges-64:trial",
  );
  await page
    .getByRole("link", { name: "perf-benchmark 主页", exact: true })
    .click();
  await page
    .getByRole("region", { name: "功能入口", exact: true })
    .getByRole("link", { name: "设置", exact: true })
    .click();
  await page.getByRole("button", { name: "使用推荐配置" }).click();
  expect(
    await page.evaluate(
      () =>
        JSON.parse(localStorage.getItem("perf-benchmark.display.v1")!).scene
          .statistics,
    ),
  ).toEqual(["p99"]);
  await page.getByRole("button", { name: "保存设置" }).click();
  await page.goto(scene);
  await expect(page.locator(".scene-monitor-card")).toHaveCount(6);
  await expect(
    page.getByRole("combobox", { name: "监控分布曲线" }),
  ).toHaveValue("am,p90");
});
