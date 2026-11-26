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
      expect(crossFunctionLinks, route).toEqual([]);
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
