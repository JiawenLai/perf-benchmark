import { expect, test } from "@playwright/test";

test("Trial scene isolates requests and diagnostics request the light theme", async ({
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
  const frame = page.locator("iframe.diagnostic-frame");
  await expect(frame).toHaveAttribute("src", /theme=light/);
  const embedded = page.frameLocator("iframe.diagnostic-frame");
  await expect(
    embedded.getByRole("heading", { name: "模拟监控" }),
  ).toBeVisible();
  expect(
    await embedded
      .locator("html")
      .evaluate((el) => getComputedStyle(el).backgroundColor),
  ).toBe("rgb(255, 255, 255)");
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
  await expect(explorer.locator(".d3-chart")).toHaveCount(2);
  const fact = rows.find(
    (r: Record<string, unknown>) =>
      r.scope === "trial" &&
      r.metric === "ttft" &&
      r.statistic === "p95" &&
      r.availability === "available",
  );
  expect(fact).toBeTruthy();
  const value = (
    Number(fact.value) * (fact.unit === "s" ? 1000 : 1)
  ).toLocaleString("zh-CN", { maximumSignificantDigits: 6 });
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
  await explorer
    .getByText(/统计值（/)
    .first()
    .click();
  await explorer
    .getByRole("checkbox", { name: "P99 分位值", exact: true })
    .click();
  await expect(
    explorer.getByRole("checkbox", { name: "P99 分位值", exact: true }),
  ).toBeChecked();
  await expect(page).toHaveURL(/result_stats=.*p99/);
  await explorer.getByRole("button", { name: "表格", exact: true }).click();
  await expect(explorer.locator(".d3-chart")).toHaveCount(0);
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
  await explorer
    .getByRole("button", { name: "图表与表格", exact: true })
    .click();
  const download = page.waitForEvent("download");
  await explorer
    .getByRole("button", { name: "导出 SVG", exact: true })
    .first()
    .click();
  expect((await download).suggestedFilename()).toBe("请求吞吐.svg");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth > innerWidth,
    ),
  ).toBe(false);
  await page.screenshot({ path: "/tmp/d3-results-final.png", fullPage: true });
});
