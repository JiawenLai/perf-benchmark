import { expect, test } from "@playwright/test";
test("Platform workspace uses direct home navigation on direct links", async ({
  page,
}) => {
  await page.setViewportSize({ width: 900, height: 900 });
  for (const route of ["/runs/edges-64/results", "/runs/edges-64", "/runs"]) {
    await page.goto("/#" + route);
    await page.getByRole("link", { name: "返回首页", exact: true }).click();
    await expect(page).toHaveURL(/#\/dashboard$/);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    900,
  );
});
