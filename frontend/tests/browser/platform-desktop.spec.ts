import { expect, test } from "@playwright/test";
test("Platform workspace uses deterministic parent navigation on direct links", async ({
  page,
}) => {
  await page.setViewportSize({ width: 900, height: 900 });
  await page.goto("/#/runs/edges-64/results");
  await page.getByRole("link", { name: "返回上一级", exact: true }).click();
  await expect(page).toHaveURL(/#\/runs\/edges-64(?:\?|$)/);
  await page.getByRole("link", { name: "返回上一级", exact: true }).click();
  await expect(page).toHaveURL(/#\/runs$/);
  await page.getByRole("link", { name: "返回主页", exact: true }).click();
  await expect(page).toHaveURL(/#\/dashboard$/);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    900,
  );
});
