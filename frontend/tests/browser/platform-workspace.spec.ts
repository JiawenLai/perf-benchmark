import { expect, test } from "@playwright/test";

for (const width of [1440, 390]) {
  test(`Platform workspace ${width}px keeps the design and navigation across operational pages`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 1000 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    for (const [path, name] of [
      ["/runs", "runs"],
      ["/control", "control"],
      ["/compare", "compare"],
      ["/runs/edges-64?trial=edges-64%3Atrial", "results"],
      ["/runs/edges-64/requests", "requests"],
      ["/runs/edges-64/trace", "trace"],
      ["/runs/edges-64/diagnostics", "diagnostics"],
    ]) {
      await page.goto(`/#${path}`);
      await expect(page.locator("h1").first()).toBeVisible();
      await expect(page.locator(".workbench-main")).toHaveCSS("opacity", "1");
      await expect(
        page.getByRole("link", {
          name: "perf-benchmark 平台概览",
          exact: true,
        }),
      ).toBeVisible();
      await expect
        .poll(() =>
          page.evaluate(
            () => document.documentElement.scrollWidth - innerWidth,
          ),
        )
        .toBeLessThanOrEqual(1);
      if (width === 390) {
        await page.getByRole("button", { name: "打开导航" }).click();
        const dialog = page.getByRole("dialog", {
          name: "平台导航",
          exact: true,
        });
        await expect(
          dialog.getByRole("link", { name: "测试中心", exact: true }),
        ).toBeVisible();
        await page.keyboard.press("Escape");
        await expect(
          page.getByRole("button", { name: "打开导航" }),
        ).toBeFocused();
      }
      if (["runs", "control", "compare", "results", "requests"].includes(name))
        await page.screenshot({
          path: testInfo.outputPath(`${name}-${width}.png`),
          fullPage: true,
        });
    }
    expect(errors).toEqual([]);
  });
}
