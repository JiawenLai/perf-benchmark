import { expect, test } from "@playwright/test";

test("scene preferences survive view changes and reload", async ({
  page,
  request,
}) => {
  test.skip(
    !(await request.get("/api/runs/demo-baseline")).ok(),
    "Requires demo fixture",
  );
  await page.goto("/#/runs/demo-baseline?panel=scene");
  await expect(page.locator(".scene-monitor-card")).toHaveCount(6);
  const metric = page.getByRole("combobox", {
    name: "监控指标 1",
    exact: true,
  });
  await metric.selectOption("e2e");
  await page
    .getByRole("combobox", { name: "监控分布曲线", exact: true })
    .selectOption("p90");
  await expect(page.locator(".scene-monitor-card")).toHaveCount(6);
  await page.getByRole("link", { name: "测试结果", exact: true }).click();
  await page.getByRole("link", { name: "压测现场", exact: true }).click();
  await expect(metric).toHaveValue("e2e");
  await page.reload();
  await expect(metric).toHaveValue("e2e");
  await expect(
    page.getByRole("combobox", { name: "监控分布曲线", exact: true }),
  ).toHaveValue("p90");
  await expect(page.locator(".scene-monitor-card")).toHaveCount(6);
  await page.getByRole("button", { name: "恢复已保存配置" }).click();
  await expect(metric).toHaveValue("ttft");
  await expect(page.locator(".scene-monitor-card")).toHaveCount(6);
});

test("mock lifecycle navigation stays on the chosen Trial", async ({
  page,
  request,
}) => {
  test.skip(
    !(await request.get("/api/runs/demo-lifecycle")).ok(),
    "Requires demo fixture",
  );
  await page.setViewportSize({ width: 1440, height: 844 });
  await page.goto("/#/settings?tab=charts&view=scene");
  await page.getByRole("checkbox", { name: "负载过程", exact: true }).check();
  await page.getByRole("checkbox", { name: "指标曲线", exact: true }).uncheck();
  await page.getByRole("button", { name: "保存设置", exact: true }).click();
  await expect(page.getByText("当前设置已应用", { exact: true })).toBeVisible();
  await page.goto("/#/runs/demo-lifecycle?panel=scene");
  const bar = page.getByRole("navigation", { name: "现场轮次" });
  const active = bar.getByRole("button", { name: /并发 8/ });
  await expect(active).toHaveAttribute("aria-pressed", "true");
  await bar.getByRole("button", { name: /并发 4/ }).click();
  await expect(page.locator(".traffic-frame")).toHaveAttribute(
    "data-scope",
    "demo-lifecycle:c4",
  );
  await page.reload();
  await expect(bar.getByRole("button", { name: /并发 4/ })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await bar.getByRole("button", { name: /并发 16/ }).click();
  await expect(
    page.getByText("此轮次尚未开始，开始后显示负载与响应数据。"),
  ).toBeVisible();
  await expect(page.locator(".traffic-frame")).toHaveCount(0);
  await bar.getByRole("button", { name: "返回运行中轮次" }).click();
  await expect(active).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator(".traffic-frame")).toHaveAttribute(
    "data-scope",
    "demo-lifecycle:c8",
  );
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});
