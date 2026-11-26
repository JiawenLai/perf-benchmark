import { expect, test } from "@playwright/test";

test("Platform recovery keeps result charts within a resized parent", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/#/runs/edges-64/results?result_view=charts");
  await expect(
    page.locator(".result-dashboard .d3-canvas svg").first(),
  ).toBeVisible();
  await page
    .locator(".result-chart-card")
    .first()
    .evaluate((element) => {
      element.style.width = "280px";
    });
  await expect
    .poll(() =>
      page.evaluate(() => {
        const graph = document.querySelector(".result-dashboard .d3-chart")!;
        const svg = graph.querySelector(".d3-canvas svg")!;
        return Math.abs(Number(svg.getAttribute("width")) - graph.clientWidth);
      }),
    )
    .toBeLessThanOrEqual(1);
  await page
    .locator(".result-chart-card")
    .first()
    .evaluate((element) => {
      element.style.width = "";
    });
  await expect
    .poll(() =>
      page.evaluate(() => {
        const graph = document.querySelector(".result-dashboard .d3-chart")!;
        const svg = graph.querySelector(".d3-canvas svg")!;
        return Math.abs(Number(svg.getAttribute("width")) - graph.clientWidth);
      }),
    )
    .toBeLessThanOrEqual(1);
});

test("Platform recovery reconnects settings after a service failure without starting a test", async ({
  page,
}) => {
  let unavailable = true;
  const starts: string[] = [];
  page.on("request", (request) => {
    if (request.url().endsWith("/api/control/start"))
      starts.push(request.url());
  });
  await page.route("**/api/workbench", (route) =>
    unavailable
      ? route.fulfill({
          status: 503,
          headers: { "Retry-After": "0" },
          json: { reason: "fixture_unavailable" },
        })
      : route.continue(),
  );
  await page.goto("/control-test/#/control");
  await expect(page.getByRole("alert")).toContainText("查询服务暂时繁忙");
  unavailable = false;
  await page.getByRole("button", { name: "重新连接服务", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveCount(0);
  const configs = page.getByRole("combobox", { name: "测试配置", exact: true });
  await expect(configs).toBeVisible();
  await configs.selectOption("run.yaml");
  await expect(page.getByRole("region", { name: "配置摘要" })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "启动测试", exact: true }),
  ).toBeEnabled();
  expect(starts).toEqual([]);
});
