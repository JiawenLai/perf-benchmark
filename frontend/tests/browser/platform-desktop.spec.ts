import { expect, test } from "@playwright/test";
test("Platform workspace returns direct links to their parent workspace", async ({
  page,
}) => {
  await page.setViewportSize({ width: 900, height: 900 });
  for (const route of ["/runs/edges-64/results", "/runs/edges-64", "/runs"]) {
    await page.goto("/#" + route);
    const task = route.startsWith("/runs/");
    await page
      .getByRole("link", {
        name: task ? "返回任务中心" : "返回首页",
        exact: true,
      })
      .click();
    await expect(page).toHaveURL(task ? /#\/runs$/ : /#\/dashboard$/);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    900,
  );
});
