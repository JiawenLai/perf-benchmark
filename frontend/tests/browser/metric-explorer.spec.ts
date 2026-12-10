import { expect, test } from "@playwright/test";

test("Trial scene isolates requests and opens the scoped Grafana dashboard", async ({
  page,
  request,
}) => {
  const response = await request.get("/api/runs/demo-baseline");
  test.skip(!response.ok(), "Requires the isolated demo fixture");
  const id = "demo-baseline";
  await page.goto(`/#/runs/${id}?panel=scene`);
  const select = page.getByRole("navigation", { name: "现场轮次" });
  await expect(select.getByRole("button", { name: /并发 4/ })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(select.getByRole("button")).toHaveCount(3);
  await expect(page.locator(".traffic-frame")).toHaveCount(1);
  await expect(page.locator(".traffic-frame")).toHaveAttribute(
    "data-scope",
    `${id}:c4`,
  );
  await select.getByRole("button", { name: /并发 8/ }).click();
  await expect(page.locator(".traffic-frame")).toHaveAttribute(
    "data-scope",
    `${id}:c8`,
  );
  await expect(page.locator(".traffic-frame")).toHaveCount(1);
  await page.reload();
  await expect(select.getByRole("button", { name: /并发 8/ })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await page.goto(`/#/runs/${id}/diagnostics?section=service&trial=${id}:c8`);
  const dashboard = page.getByRole("link", { name: "打开完整 Grafana 看板 ↗" });
  await expect(dashboard).toHaveAttribute("target", "_blank");
  await expect(dashboard).toHaveAttribute(
    "href",
    /var-trial=demo-baseline%3Ac8/,
  );
  await expect(page.locator("iframe")).toHaveCount(0);
});

test("D3 workbench links charts, precise Trial facts, columns, zoom and export", async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const response = await request.get("/api/runs/demo-baseline/metrics");
  expect(response.ok()).toBe(true);
  const rows = (await response.json()).items;
  await page.goto("/#/runs/demo-baseline?panel=results");
  const explorer = page.getByRole("region", { name: "自定义结果分析" });
  const table = explorer.getByRole("table", { name: "Trial 正式结果" });
  await expect(table).toBeVisible();
  await expect(explorer.locator(".d3-chart")).toHaveCount(4);
  await expect(
    explorer.getByRole("group", { name: "分析展示方式" }),
  ).toHaveCount(0);
  const fact = rows.find(
    (r: Record<string, unknown>) =>
      r.scope === "trial" &&
      r.metric === "ttft" &&
      r.statistic === "p90" &&
      r.availability === "available",
  );
  expect(fact).toBeTruthy();
  const value = (
    Number(fact.value) * (fact.unit === "s" ? 1000 : 1)
  ).toLocaleString("zh-CN", { maximumFractionDigits: 2 });
  await expect(table).toContainText(value);
  const charts = explorer.locator(".d3-canvas");
  const original = await charts.first().getAttribute("data-domain");
  await explorer
    .getByRole("button", { name: "放大", exact: true })
    .first()
    .click();
  await expect(charts.first()).not.toHaveAttribute("data-domain", original!);
  await expect(charts.nth(1)).toHaveAttribute(
    "data-domain",
    (await charts.first().getAttribute("data-domain"))!,
  );
  await explorer
    .getByRole("button", { name: "重置视图", exact: true })
    .first()
    .click();
  await expect(charts.first()).toHaveAttribute("data-domain", original!);
  await charts.first().focus();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Enter");
  const drawer = page.getByRole("dialog", { name: "选中轮次" });
  await expect(drawer).toBeVisible();
  await expect(
    drawer.getByRole("link", { name: "查看这个 Trial 的过程" }),
  ).toHaveAttribute("href", /panel=scene&trial=/);
  await page.keyboard.press("Escape");
  await expect(drawer).not.toBeVisible();
  await page.goto("/#/settings?view=results");
  await page
    .getByRole("combobox", { name: "图表 1", exact: true })
    .selectOption("workload_rps:value");
  await page.getByRole("button", { name: "保存设置" }).click();
  await page.goto("/#/runs/demo-baseline?panel=results");
  await expect(
    explorer.getByRole("region", { name: "请求处理速率", exact: true }),
  ).toBeVisible();
  await page.reload();
  await expect(table).toBeVisible();
  await explorer.getByLabel("搜索轮次").fill("no-such-trial-xyz");
  await expect(table).toContainText("没有匹配的轮次");
  await explorer.getByLabel("搜索轮次").fill("");
  await explorer.getByText(/配置列（/).click();
  await explorer.getByLabel("搜索结果列").fill("e2e:p95");
  await explorer.getByRole("checkbox").filter({ visible: true }).last().click();
  await expect(
    explorer.getByRole("checkbox").filter({ visible: true }).last(),
  ).toBeChecked();
  await expect(page).toHaveURL(/columns=/);
  const download = page.waitForEvent("download");
  await explorer
    .getByRole("button", { name: "导出 SVG", exact: true })
    .first()
    .click();
  expect((await download).suggestedFilename()).toBe("请求处理速率.svg");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth > innerWidth,
    ),
  ).toBe(false);
  await page.screenshot({ path: "/tmp/d3-results-final.png", fullPage: true });
});

test("Trial name opens the right drawer from the result table", async ({
  page,
}) => {
  await page.goto("/#/runs/demo-baseline?panel=results");
  const table = page.getByRole("table", { name: "Trial 正式结果" });
  const name = table.getByRole("button", { name: "并发 8", exact: true });
  const nameCell = table.getByRole("rowheader", {
    name: "并发 8",
    exact: true,
  });
  await expect(nameCell).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
  await expect(name).toHaveAttribute("aria-haspopup", "dialog");

  const resultsUrl = page.url();
  await name.click();
  const drawer = page.getByRole("dialog", { name: "选中轮次" });
  await expect(drawer.getByRole("heading", { name: "并发 8" })).toBeVisible();
  const bounds = (await drawer.boundingBox())!;
  expect(bounds.x + bounds.width).toBe(page.viewportSize()!.width);
  await expect(page).toHaveURL(resultsUrl);

  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  await expect(name).toBeFocused();
});

test("D3 result hover stays inside the chart at both edges", async ({
  page,
}) => {
  await page.goto("/#/runs/demo-baseline?panel=results");
  const explorer = page.getByRole("region", { name: "自定义结果分析" });
  const charts = explorer.locator(".d3-canvas");
  const chart = charts.first();
  const surface = chart.locator(".d3-interaction");
  await expect(surface).toBeVisible();

  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await surface.scrollIntoViewIfNeeded();
    for (const edge of ["left", "right"]) {
      const plot = (await surface.boundingBox())!;
      await surface.hover({
        position: {
          x: edge === "left" ? 2 : plot.width - 2,
          y: plot.height / 2,
        },
      });
      const tooltip = chart.getByRole("tooltip");
      await expect(tooltip).toContainText("目标并发");
      await expect(tooltip).toContainText("ms");
      await expect(tooltip.getByRole("button")).toHaveCount(0);
      await expect(tooltip).toHaveCSS("pointer-events", "none");
      await expect(explorer.getByRole("tooltip")).toHaveCount(1);
      await expect(charts.nth(1).locator(".d3-cursor")).toHaveCount(1);
      const box = (await tooltip.boundingBox())!;
      const canvas = (await chart.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(canvas.x);
      expect(box.x + box.width).toBeLessThanOrEqual(canvas.x + canvas.width);
      expect(
        await tooltip.evaluate((el) => el.scrollWidth),
      ).toBeLessThanOrEqual(Math.ceil(box.width));
    }
    await page.mouse.move(0, 0);
    await expect(explorer.getByRole("tooltip")).toHaveCount(0);
    await expect(explorer.locator(".d3-cursor")).toHaveCount(0);
  }
});
