import { expect, test } from "@playwright/test";

test("Platform workspace retains desktop navigation and layout in a narrow window", async ({
  page,
}) => {
  await page.setViewportSize({ width: 900, height: 900 });
  await page.goto("/#/dashboard");
  const nav = page.getByRole("navigation", { name: "主导航", exact: true });
  await expect(nav).toBeVisible();
  await expect(nav.getByRole("link")).toHaveCount(4);
  await expect(page.getByRole("button", { name: "打开导航" })).toHaveCount(0);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(
    await page
      .locator("body")
      .evaluate((el) => el.getBoundingClientRect().width),
  ).toBeGreaterThanOrEqual(1200);
  await nav.getByRole("link", { name: "测试中心", exact: true }).click();
  await expect(page).toHaveURL(/#\/runs$/);
  await expect(
    page.getByRole("heading", { name: "测试中心", exact: true }),
  ).toBeVisible();
});
