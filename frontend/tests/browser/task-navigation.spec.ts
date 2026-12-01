import { expect, test } from "@playwright/test";

for (const width of [1024, 1440]) {
  test(`Task views keep every navigation target fully visible at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 1000 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/#/runs/demo-baseline");
    const navigation = page.getByRole("navigation", {
      name: "任务页面",
      exact: true,
    });
    for (const [label, suffix] of [
      ["压测现场", ""],
      ["测试结果", "/results"],
      ["请求", "/requests"],
      ["资源诊断", "/diagnostics"],
    ]) {
      await expect(navigation.getByRole("link")).toHaveCount(4);
      const link = navigation.getByRole("link", { name: label, exact: true });
      const box = (await link.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width);
      expect(box.height).toBeGreaterThanOrEqual(40);
      await link.focus();
      await link.press("Enter");
      await expect(link).toHaveAttribute("aria-current", "page");
      expect(new URL(page.url()).hash.split("?")[0]).toBe(
        `#/runs/demo-baseline${suffix}`,
      );
      if (suffix === "/requests") {
        const requestTabs = page.getByRole("navigation", { name: "请求视图" });
        await requestTabs.getByRole("link", { name: "请求 Trace" }).click();
        await expect(
          requestTabs.getByRole("link", { name: "请求 Trace" }),
        ).toHaveAttribute("aria-current", "page");
      }
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth - innerWidth,
        ),
      ).toBeLessThanOrEqual(1);
    }
    await page.screenshot({
      path: testInfo.outputPath(`task-navigation-${width}.png`),
    });
  });
}

for (const width of [1024, 1440]) {
  test(`Cross-function navigation returns to the parent page at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 1000 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    for (const route of [
      "/runs",
      "/control",
      "/compare?baseline=demo-baseline&candidate=demo-candidate",
      "/settings?tab=scenarios",
      "/settings?tab=demo",
      "/runs/demo-baseline",
      "/runs/demo-baseline/results",
      "/runs/demo-errors/requests",
      "/runs/demo-baseline/trace",
      "/runs/demo-baseline/diagnostics",
    ]) {
      await page.goto(`/#${route}`);
      await expect(page.locator("h1")).toHaveCount(1);
      if (route.startsWith("/settings?tab=")) {
        await page
          .getByRole("tab", {
            name: route.endsWith("scenarios") ? "场景管理" : "演示",
            exact: true,
          })
          .click();
      }
      const openForm = page.getByRole("link", { name: "查看启动表单" });
      if (route === "/settings?tab=scenarios")
        await expect(openForm).toHaveAttribute(
          "href",
          /^#\/control\?config=.+/,
        );
      // Inspect collapsed details too: old list/compare shortcuts lived there.
      const crossFunctionLinks = await page
        .locator("main a[href]")
        .evaluateAll((links) =>
          links
            .map((link) => link.getAttribute("href") ?? "")
            .filter((href) =>
              /^#\/(?:runs|control|compare|settings|dashboard)\/?(?:[?#]|$)/.test(
                href,
              ),
            ),
        );
      if (route === "/settings?tab=scenarios") {
        expect(crossFunctionLinks, route).toEqual([
          await openForm.getAttribute("href"),
        ]);
      } else expect(crossFunctionLinks, route).toEqual([]);
      const task = route.startsWith("/runs/");
      await page
        .getByRole("link", {
          name: task ? "返回任务中心" : "返回首页",
          exact: true,
        })
        .click();
      await expect(page).toHaveURL(task ? /#\/runs$/ : /#\/dashboard$/);
    }
    await page
      .getByRole("link", { name: "perf-benchmark 主页", exact: true })
      .click();
    await page
      .getByRole("region", { name: "功能入口", exact: true })
      .getByRole("link", { name: "任务中心", exact: true })
      .click();
    await expect(page).toHaveURL(/#\/runs$/);
  });
}

test("An unconfigured monitor opens browser defaults and returns to the selected resource", async ({
  page,
}) => {
  await page.route(/\/api\/runs\/[^/]+\/monitor(?:\?|$)/, async (request) => {
    await request.fulfill({
      json: {
        items: [{ group: "gpu", state: "not_configured", series: [] }],
        from_ms: 1000,
        to_ms: 2000,
        step_ms: 1000,
        evaluation_count: 2,
      },
    });
  });
  const source = "/runs/demo-baseline/diagnostics?section=gpu";
  await page.goto("/#" + source);
  await page.getByRole("link", { name: "为后续测试设置监控" }).click();
  await expect(page.getByRole("tab", { name: "监控配置" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await page
    .getByLabel("GPU/NPU Exporter 地址")
    .fill("http://npu.test:9400/metrics");
  await page.getByRole("button", { name: "保存默认采集地址" }).click();
  await expect(page.getByText("默认采集地址已保存")).toBeVisible();
  await page.getByRole("link", { name: "返回任务监控" }).click();
  expect(new URL(page.url()).hash).toBe("#" + source);
  await expect(
    page.getByRole("link", { name: "为后续测试设置监控" }),
  ).toBeVisible();
});

test("Settings keep navigation above the monitor form in a narrow window", async ({
  page,
}) => {
  await page.setViewportSize({ width: 480, height: 800 });
  await page.goto("/#/settings?tab=monitoring");
  const tabs = page.getByRole("tablist", { name: "设置分类" });
  await expect(tabs).toHaveAttribute("aria-orientation", "horizontal");
  const panel = page.getByRole("tabpanel", { name: "监控配置" });
  await expect(panel).toBeVisible();
  const rail = await tabs.boundingBox();
  const form = await panel.boundingBox();
  expect(rail!.y + rail!.height).toBeLessThanOrEqual(form!.y);
  expect(form!.x + form!.width).toBeLessThanOrEqual(480);
});

for (const width of [480, 1280]) {
  test(`Settings tab icons keep their size and labels at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/#/settings?tab=tokenizers");
    const tabs = page.getByRole("tablist", { name: "设置分类" });
    await expect(
      tabs.getByRole("tab", { name: "Tokenizer 管理" }),
    ).toHaveAttribute("aria-selected", "true");
    await page.evaluate(() => document.fonts.ready);
    const geometry = await tabs.getByRole("tab").evaluateAll((buttons) =>
      buttons.map((button) => {
        const icon = button.querySelector("svg")!.getBoundingClientRect();
        const text = document.createRange();
        text.selectNodeContents(button.lastChild!);
        const label = text.getBoundingClientRect();
        return {
          width: icon.width,
          gap: label.left - icon.right,
          margin: button.getBoundingClientRect().right - label.right,
        };
      }),
    );
    for (const { width, gap, margin } of geometry) {
      expect(width).toBe(17);
      expect(gap).toBe(8);
      expect(margin).toBeGreaterThan(0);
    }
  });
}
