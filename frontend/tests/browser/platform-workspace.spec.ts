import { expect, test } from "@playwright/test";

for (const width of [1440]) {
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
      // Direct entry must load the same theme without visiting the homepage first.
      await expect(page.locator("html")).toHaveCSS("color-scheme", "light");
      await expect(page.locator(".workbench-page")).toHaveCSS(
        "background-color",
        "oklch(0.986 0.005 250)",
      );
      await expect(page.locator(".workbench-page")).toHaveCSS(
        "color",
        "oklch(0.21 0.028 262)",
      );
      expect(
        await page
          .locator(".workbench-page")
          .evaluate((element) => getComputedStyle(element).fontFamily),
      ).toContain("IBM Plex Sans Variable");
      await expect(
        page.getByRole("link", {
          name: path.startsWith("/runs/") ? "返回任务中心" : "返回首页",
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

      if (["runs", "control", "compare", "results", "requests"].includes(name))
        await page.screenshot({
          path: testInfo.outputPath(`${name}-${width}.png`),
          fullPage: true,
        });
    }
    expect(errors).toEqual([]);
  });
}
