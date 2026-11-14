import { expect, test } from "@playwright/test";

for (const width of [1440]) {
  test(`Design upgrade ${width}px puts lifecycle stages before scoped results and preserves keyboard access`, async ({
    page,
    request,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 1000 });
    const response = await request.get(
      "/api/runs/edges-64/metrics?trial=edges-64%3Atrial&window=overall",
    );
    expect(response.ok()).toBe(true);
    const document = await response.json();
    await page.goto("/#/runs/edges-64?trial=edges-64%3Atrial");
    const summary = page.getByRole("region", {
      name: "自定义结果分析",
      exact: true,
    });
    await expect(summary).toBeVisible();
    await expect(
      summary.getByRole("combobox", { name: "统计范围" }),
    ).toHaveValue("overall");
    await expect(
      summary.getByRole("table", { name: "Trial 正式结果" }),
    ).toBeVisible();
    await expect(summary).toContainText("部分结果");
    await expect(page.locator(".notice.error")).toContainText("测试失败");
    const fact = document.items.find(
      (r: Record<string, unknown>) =>
        r.metric === "workload_rps" &&
        r.statistic === "value" &&
        r.scope === "trial",
    );
    const table = summary.getByRole("table", { name: "Trial 正式结果" });
    if (fact?.availability === "available")
      await expect(table).toContainText(
        Number(fact.value).toLocaleString("zh-CN", {
          maximumFractionDigits: 2,
        }),
      );
    else await expect(table).toContainText("不可用");
    const bounds = await summary.boundingBox();
    const stages = page.getByRole("region", { name: "运行阶段", exact: true });
    const tabs = page.getByRole("navigation", { name: "任务页面" });
    const stageBounds = (await stages.boundingBox())!;
    const tabBounds = (await tabs.boundingBox())!;
    expect(tabBounds.y + tabBounds.height).toBeLessThan(stageBounds.y);
    expect(stageBounds.y + stageBounds.height).toBeLessThan(bounds!.y);
    await expect(
      page
        .getByRole("region", { name: "轮次分析内容" })
        .getByRole("region", { name: "自定义结果分析" }),
    ).toBeVisible();
    const fontSizes = await summary
      .locator("dt, p, label")
      .evaluateAll((elements) =>
        elements.map((element) =>
          parseFloat(getComputedStyle(element).fontSize),
        ),
      );
    expect(Math.min(...fontSizes)).toBeGreaterThanOrEqual(12);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(width);
    await page.screenshot({
      path: testInfo.outputPath(`results-${width}.png`),
    });
    const failed = stages.getByRole("button", {
      name: "执行测试",
      exact: true,
    });
    await expect(failed).toHaveAttribute("aria-expanded", "false");
    await failed.focus();
    await page.keyboard.press("Enter");
    await expect(
      stages.getByRole("region", { name: "执行测试阶段详情" }),
    ).toBeVisible();
    await page.keyboard.press("Enter");
    await expect(failed).toHaveAttribute("aria-expanded", "false");
    await page.goto("/#/runs");
    await page.reload();
    await expect(
      page.getByRole("heading", { name: "测试任务", exact: true }),
    ).toBeVisible();
    await page.keyboard.press("Tab");
    await expect(
      page.getByRole("link", { name: "跳到主要内容" }),
    ).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.locator("main")).toBeFocused();
  });
}

test("Design upgrade launch preview and two actual cancelled CLI Runs keep formal comparison indeterminate", async ({
  page,
  request,
}, testInfo) => {
  test.setTimeout(90_000);
  const handles: string[] = [];
  const runs: string[] = [];
  try {
    for (let i = 0; i < 2; i++) {
      // A started Run opens its detail page once its ID is available. Establish
      // a fresh launch scope before each independent CLI Run.
      await page.goto("/control-test/#/control");
      const start = page.getByRole("button", { name: "启动测试", exact: true });
      await expect(start).toBeDisabled();
      await page
        .getByRole("combobox", { name: "测试配置" })
        .selectOption("run.yaml");
      const preview = page.getByRole("region", { name: "配置摘要" });
      await expect(preview).toContainText("fixture");
      await expect(preview).toContainText("openai-chat");
      await expect(preview).toContainText("turn-closed-loop");
      await expect(start).toBeEnabled();
      await page.screenshot({
        path: testInfo.outputPath(`launch-preview-${i + 1}.png`),
      });
      const started = page.waitForResponse(
        (response) =>
          response.url().endsWith("/api/control/start") &&
          response.request().method() === "POST",
      );
      await start.click();
      const response = await started;
      expect(response.ok()).toBe(true);
      const { id } = await response.json();
      handles.push(id);
      let runId: string | undefined;
      await expect
        .poll(
          async () => {
            const jobs = await (
              await request.get("/control-test/api/control/jobs")
            ).json();
            runId = jobs.jobs.find(
              (job: { id: string }) => job.id === id,
            )?.run_id;
            return !!runId;
          },
          { timeout: 30_000 },
        )
        .toBe(true);
      expect(runId).not.toBe(id);
      runs.push(runId!);
      expect(
        (
          await request.post("/control-test/api/control/cancel", {
            data: { id },
          })
        ).ok(),
      ).toBe(true);
      await expect
        .poll(
          async () => {
            const response = await request.get(
              `/control-test/api/runs/${runId}`,
            );
            if (response.status() === 404) return "waiting_for_catalog";
            expect(response.ok()).toBe(true);
            const run = await response.json();
            return run.items[0]?.status;
          },
          { timeout: 30_000 },
        )
        .toBe("cancelled");
    }
    await page.goto(`/control-test/#/compare?runs=${runs.join(",")}`);
    const compare = page.getByRole("button", { name: "比较结果", exact: true });
    for (const name of ["基准结果测试轮次", "待比较结果测试轮次"]) {
      const selector = page.getByRole("combobox", { name, exact: true });
      await expect(selector.locator("option")).toHaveCount(2);
      await expect(selector).toHaveValue(
        (await selector.locator("option").nth(1).getAttribute("value"))!,
      );
    }
    await expect(compare).toBeEnabled();
    const rule = page.getByRole("group", { name: "比较指标 1" });
    await expect(page.locator(".compare-rules-disclosure")).not.toHaveAttribute(
      "open",
    );
    await page.getByText("高级比较规则", { exact: false }).click();
    await expect(
      rule.getByRole("combobox", { name: "指标", exact: true }),
    ).toBeVisible();
    await expect(rule.getByRole("textbox")).toHaveCount(0);
    await rule.getByRole("spinbutton").fill("0.05");
    const compared = page.waitForResponse(
      (response) =>
        response.url().endsWith("/api/compare") &&
        response.request().method() === "POST",
    );
    await compare.click();
    const response = await compared;
    expect(response.ok()).toBe(true);
    const result = await response.json();
    expect(result.load_qualified).toEqual([false, false]);
    expect(result.metrics[0].decision).toBe("indeterminate");
    await expect(
      page.getByText("证据不足，无法判定", { exact: true }),
    ).toBeVisible();
    await expect(page.locator(".notice.warning")).toContainText(
      "测试条件尚未满足直接比较要求",
    );
    await page.screenshot({
      path: testInfo.outputPath("formal-comparison.png"),
    });
    await page.setViewportSize({ width: 1440, height: 844 });
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(1440);
    await page.screenshot({
      path: testInfo.outputPath("comparison-desktop.png"),
    });
    await rule.screenshot({
      path: testInfo.outputPath("comparison-rule-desktop.png"),
    });
    await page.goto("/control-test/#/runs/" + runs[0]);
    await expect(page.locator(".notice.warning")).toContainText("测试已取消");
    await expect(page.locator(".notice.error")).toHaveCount(0);
  } finally {
    for (const id of handles)
      await request.post("/control-test/api/control/cancel", { data: { id } });
  }
});
