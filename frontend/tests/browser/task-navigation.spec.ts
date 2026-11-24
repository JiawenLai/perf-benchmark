import { expect, test } from "@playwright/test";

for (const width of [320, 390, 700, 1440]) {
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
      ["请求明细", "/requests"],
      ["请求 Trace", "/trace"],
      ["资源诊断", "/diagnostics"],
    ]) {
      await expect(navigation).toBeVisible();
      await page.evaluate(() => document.fonts.ready);
      const bounds = await navigation.evaluate((nav) => {
        const container = nav.getBoundingClientRect();
        return [...nav.querySelectorAll("a")].map((link) => {
          const box = link.getBoundingClientRect();
          return {
            label: link.textContent,
            left: box.left,
            right: box.right,
            height: box.height,
            containerLeft: container.left,
            containerRight: container.right,
          };
        });
      });
      expect(bounds).toHaveLength(5);
      for (const bound of bounds) {
        expect(
          bound.left,
          `${label}: ${bound.label} left edge`,
        ).toBeGreaterThanOrEqual(Math.max(0, bound.containerLeft) - 1);
        expect(
          bound.right,
          `${label}: ${bound.label} right edge`,
        ).toBeLessThanOrEqual(Math.min(width, bound.containerRight) + 1);
        expect(bound.height).toBeGreaterThanOrEqual(width <= 700 ? 44 : 40);
      }
      const target = navigation.getByRole("link", { name: label, exact: true });
      await target.focus();
      await expect(target).toBeFocused();
      await target.press("Enter");
      expect(new URL(page.url()).hash.split("?")[0]).toBe(
        `#/runs/demo-baseline${suffix}`,
      );
      await expect(
        navigation.getByRole("link", { name: label, exact: true }),
      ).toHaveAttribute("aria-current", "page");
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

for (const width of [390, 1440]) {
  test(`Cross-function navigation goes through the home page at ${width}px`, async ({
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
      await expect(page.locator("main h1")).toHaveCount(1);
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
      await page.getByRole("link", { name: "返回首页", exact: true }).click();
      await expect(page).toHaveURL(/#\/dashboard$/);
    }
    await page
      .getByRole("region", { name: "功能入口", exact: true })
      .getByRole("link", { name: "任务中心", exact: true })
      .click();
    await expect(page).toHaveURL(/#\/runs$/);
  });
}
