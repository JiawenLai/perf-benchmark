import { expect, test } from "@playwright/test";

for (const width of [320, 390, 700]) {
  test(`Platform workspace menu ${width}px is compact and supports dismissal and navigation`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/#/dashboard");
    const trigger = page.getByRole("button", { name: "打开导航", exact: true });
    const drawer = page.getByRole("dialog", { name: "平台导航", exact: true });
    await trigger.click();
    await expect(trigger).toHaveAttribute("aria-expanded", "true");
    const box = (await drawer.boundingBox())!;
    expect(box.width).toBeLessThanOrEqual(320);
    expect(box.x).toBeGreaterThanOrEqual(24);
    const selected = drawer.getByRole("link", {
      name: "平台概览",
      exact: true,
    });
    await expect(selected).toHaveAttribute("aria-current", "page");
    await page.screenshot({
      path: testInfo.outputPath(`navigation-${width}.png`),
    });
    await page.mouse.click(8, 240);
    await expect(drawer).not.toBeVisible();
    await expect(trigger).toBeFocused();
    await expect(trigger).toHaveAttribute("aria-expanded", "false");
    await trigger.click();
    await drawer.getByRole("link", { name: "测试中心", exact: true }).click();
    await expect(page).toHaveURL(/#\/runs$/);
    await expect(drawer).not.toBeVisible();
    await trigger.click();
    await page.keyboard.press("Escape");
    await expect(trigger).toBeFocused();
    await trigger.click();
    await page.setViewportSize({ width: 1024, height: 844 });
    await expect(drawer).not.toBeVisible();
    await expect(
      page.getByRole("navigation", { name: "主导航", exact: true }),
    ).toBeVisible();
  });
}
