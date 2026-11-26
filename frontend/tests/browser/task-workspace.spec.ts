import { expect, test } from "@playwright/test";

test("Platform workspace puts scoped performance figures and charts first", async ({
  page,
}) => {
  await page.goto("/#/runs/edges-64/results");
  const highlights = page.getByRole("region", { name: "关键性能指标" });
  const sidebar = page.getByRole("navigation", { name: "任务页面" });
  await expect(highlights).toBeInViewport({ ratio: 1 });
  await expect(highlights.getByText("TTFT", { exact: true })).toBeVisible();
  await expect(highlights.getByText("TPOT", { exact: true })).toBeVisible();
  const trial = highlights.getByRole("combobox", { name: "关键指标轮次" });
  await expect(trial).toBeVisible();
  const choices = await trial
    .locator("option")
    .evaluateAll((options) =>
      options
        .map((option) => (option as HTMLOptionElement).value)
        .filter(Boolean),
    );
  const selected = choices.at(-1)!;
  await trial.selectOption(selected);
  await expect(trial).toHaveValue(selected);
  await expect(page).toHaveURL(/trial=/);

  const tabs = page.getByRole("tablist", { name: "结果分析视图" });
  await tabs.getByRole("tab", { name: "图表总览" }).click();
  await expect(highlights.getByText("TTFT", { exact: true })).toBeVisible();
  const latency = page.getByRole("heading", { name: "请求延迟", exact: true });
  const throughput = page.getByRole("heading", {
    name: "负载与产出",
    exact: true,
  });
  await expect(latency).toBeInViewport();
  expect((await latency.boundingBox())!.y).toBeLessThan(
    (await throughput.boundingBox())!.y,
  );

  await sidebar.getByRole("link", { name: "压测现场" }).click();
  const stages = page.getByRole("region", { name: "运行阶段" });
  await expect(highlights).toBeInViewport({ ratio: 1 });
  await expect(stages).toBeVisible();
  expect((await highlights.boundingBox())!.y).toBeLessThan(
    (await stages.boundingBox())!.y,
  );
});

test("Platform workspace organizes task links, scoped tabs and the task list return", async ({
  page,
  request,
}, testInfo) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const list = "/#/runs?search=edges-64&status=failed&page=1";
  await page.goto(list);
  await page.locator('a.task-name[href*="/runs/edges-64"]').first().click();
  const sidebar = page.getByRole("navigation", { name: "任务页面" });
  const resultTabs = page.getByRole("tablist", { name: "结果分析视图" });
  const switchTask = page.getByRole("button", { name: "切换测试任务" });
  await expect(sidebar.getByRole("link")).toHaveText([
    "压测现场",
    "测试结果",
    "请求",
    "资源诊断",
  ]);
  await expect(
    resultTabs.getByRole("tab", { name: "轮次分析" }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(switchTask).toHaveCount(0);
  const results = page.getByRole("region", { name: "自定义结果分析" });
  await expect(results.locator(".analysis-charts .d3-chart")).toHaveCount(4);
  const mainBounds = await resultTabs.boundingBox();
  const navBounds = await sidebar.boundingBox();
  expect(navBounds!.x + navBounds!.width).toBeLessThan(mainBounds!.x);
  await page.screenshot({
    path: testInfo.outputPath("task-workspace-desktop.png"),
  });
  await resultTabs.getByRole("tab", { name: "轮次分析" }).focus();
  await page.keyboard.press("ArrowRight");
  const chartTab = resultTabs.getByRole("tab", { name: "图表总览" });
  await expect(chartTab).toBeFocused();
  await expect(chartTab).toHaveAttribute("aria-selected", "true");
  await expect(chartTab).toHaveCSS("box-shadow", "none");
  await expect(chartTab).toHaveCSS("transform", "none");
  await expect(page.locator(".result-dashboard")).toBeVisible();
  const chartIndex = page.getByRole("navigation", { name: "图表分组" });
  const chartUrl = page.url();
  await chartIndex.getByRole("button", { name: "请求延迟" }).focus();
  await page.keyboard.press("Enter");
  const latencyHeading = page.getByRole("heading", {
    name: "请求延迟",
    exact: true,
  });
  await expect(latencyHeading).toBeFocused();
  await expect(latencyHeading).toBeInViewport();
  await expect(sidebar).toBeInViewport({ ratio: 1 });
  await expect(chartIndex).toBeInViewport({ ratio: 1 });
  expect((await latencyHeading.boundingBox())!.y).toBeGreaterThanOrEqual(
    (await chartIndex.boundingBox())!.y +
      (await chartIndex.boundingBox())!.height,
  );
  expect(page.url()).toBe(chartUrl);
  await chartIndex.getByRole("button", { name: "负载与产出" }).click();
  await expect(
    page.getByRole("heading", { name: "负载与产出", exact: true }),
  ).toBeFocused();
  await page.goBack();
  await expect(results).toBeVisible();
  await results
    .getByRole("link", { name: "查看过程", exact: true })
    .first()
    .click();
  await expect(sidebar.getByRole("link", { name: "压测现场" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await expect(switchTask).toHaveCount(0);
  const sceneQuery = new URLSearchParams(
    new URL(page.url()).hash.split("?")[1],
  );
  expect(sceneQuery.get("trial")).toBeTruthy();
  await page.getByRole("link", { name: "查看失败请求" }).click();
  await expect(page).toHaveURL(/\/requests\?.*status=failed/);
  await expect(
    page.getByRole("navigation", { name: "请求视图" }),
  ).toBeVisible();
  await expect(switchTask).toHaveCount(0);
  const response = await request.get("/api/runs/edges-64/requests?page_size=1");
  expect(response.ok()).toBeTruthy();
  const chosen = (await response.json()).items[0];
  const query = new URLSearchParams({
    trial: chosen.trial_id,
    from: "0",
    to: "now",
    selected_turn: chosen.turn_id,
    page_size: "25",
    offset: "0",
  });
  const requestsUrl = `/#/runs/edges-64/requests?${query}`;
  await page.goto(requestsUrl);
  await page.getByRole("link", { name: "在 Trace 中查看" }).click();
  await expect(page).toHaveURL(/\/trace\?.*selected_turn=/);
  const requestTabs = page.getByRole("navigation", { name: "请求视图" });
  await expect(
    requestTabs.getByRole("link", { name: "请求 Trace" }),
  ).toHaveAttribute("aria-current", "page");
  await expect(switchTask).toHaveCount(0);
  await requestTabs.getByRole("link", { name: "请求明细" }).click();
  expect(new URL(page.url()).hash).toBe(requestsUrl.slice(1));
  await sidebar.getByRole("link", { name: "资源诊断" }).click();
  const diagnosticQuery = new URLSearchParams(
    new URL(page.url()).hash.split("?")[1],
  );
  expect(Object.fromEntries(diagnosticQuery)).toEqual({
    trial: chosen.trial_id,
    from: "0",
    to: "now",
  });
  const diagnosticTabs = page.getByRole("navigation", { name: "诊断分类" });
  await diagnosticTabs.getByRole("link", { name: "GPU / NPU" }).click();
  await page.reload();
  await expect(
    diagnosticTabs.getByRole("link", { name: "GPU / NPU" }),
  ).toHaveAttribute("aria-current", "page");
  await expect(switchTask).toHaveCount(0);
  await page.getByRole("link", { name: "返回任务中心" }).click();
  expect(new URL(page.url()).hash).toBe(list.slice(1));

  await page.setViewportSize({ width: 1024, height: 768 });
  await page.goto("/#/runs/edges-64/results");
  await expect(sidebar).toBeVisible();
  await expect(results).toBeVisible();
  await resultTabs.getByRole("tab", { name: "图表总览" }).click();
  await chartIndex.getByRole("button", { name: "请求组成与执行结果" }).click();
  await expect(
    page.getByRole("heading", { name: "请求组成与执行结果", exact: true }),
  ).toBeInViewport();
  await expect(sidebar).toBeInViewport({ ratio: 1 });
  await sidebar.getByRole("link", { name: "请求", exact: true }).click();
  await expect(
    requestTabs.getByRole("link", { name: "请求明细" }),
  ).toHaveAttribute("aria-current", "page");
  await expect(requestTabs).toBeInViewport({ ratio: 1 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth - innerWidth,
    ),
  ).toBeLessThanOrEqual(1);
});
