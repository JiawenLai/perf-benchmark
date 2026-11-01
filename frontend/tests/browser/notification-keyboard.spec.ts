import { expect, test, type Page } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
});

async function exportNotices(page: Page, count: number) {
  await page.goto("/#/runs/demo-errors/results");
  const button = page
    .getByRole("button", { name: "导出 SVG", exact: true })
    .first();
  for (let index = 0; index < count; index += 1) await button.click();
  await expect(page.getByTestId("operation-toast")).toHaveCount(count);
  return button;
}

async function focusFirstClose(page: Page) {
  await expect(
    page.getByRole("button", { name: "关闭通知", exact: true }).first(),
  ).toBeVisible();
  await page.keyboard.press("Alt+KeyT");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await expect(
    page.getByRole("button", { name: "关闭通知", exact: true }).first(),
  ).toBeFocused();
}

async function expectFocusInVisibleNotice(page: Page) {
  await expect
    .poll(() =>
      page.evaluate(() => {
        const notice = document.activeElement?.closest<HTMLElement>(
          "[data-sonner-toast]",
        );
        return (
          !!notice &&
          notice.dataset.visible === "true" &&
          notice.dataset.removed !== "true"
        );
      }),
    )
    .toBe(true);
}

async function expectAccessibleCloseButtons(page: Page, count: number) {
  const session = await page.context().newCDPSession(page);
  try {
    await expect
      .poll(async () => {
        const { nodes } = await session.send("Accessibility.getFullAXTree");
        return nodes.filter(
          (node) =>
            !node.ignored &&
            node.role?.value === "button" &&
            node.name?.value === "关闭通知",
        ).length;
      })
      .toBe(count);
  } finally {
    await session.detach();
  }
}

for (const key of ["Enter", "Space"]) {
  test(`notification keyboard: ${key} keeps focus in the remaining notices`, async ({
    page,
  }) => {
    await exportNotices(page, 3);
    await focusFirstClose(page);
    await page.keyboard.press(key);
    await expect(page.getByTestId("operation-toast")).toHaveCount(2);
    await expectFocusInVisibleNotice(page);
  });
}

test("notification keyboard: overflow leaves the tab order and accessibility tree", async ({
  page,
}) => {
  await exportNotices(page, 4);
  await page.keyboard.press("Alt+KeyT");
  const overflow = page.locator('[data-sonner-toast][data-visible="false"]');
  await expect(overflow).toHaveCount(1);
  await expectAccessibleCloseButtons(page, 3);
  for (let index = 0; index < 6; index += 1) {
    await page.keyboard.press("Tab");
    await expectFocusInVisibleNotice(page);
  }
  await page.keyboard.press("Tab");
  expect(
    await overflow.evaluate((node) => node.contains(document.activeElement)),
  ).toBe(false);
});

test("notification keyboard: a new notice moves focus out of the displaced overflow", async ({
  page,
}) => {
  const exportButton = await exportNotices(page, 3);
  await page.keyboard.press("Alt+KeyT");
  for (let index = 0; index < 6; index += 1) await page.keyboard.press("Tab");
  const oldest = page.locator("[data-sonner-toast]").last();
  await expect(
    oldest.getByRole("button", { name: "关闭通知", exact: true }),
  ).toBeFocused();
  // Trigger the real export without moving focus, as when another operation completes.
  await exportButton.evaluate((button) =>
    (button as HTMLButtonElement).click(),
  );
  await expect(page.getByTestId("operation-toast")).toHaveCount(4);
  await expect(oldest).toHaveAttribute("data-visible", "false");
  expect(
    await oldest.evaluate((node) => node.contains(document.activeElement)),
  ).toBe(false);
  await expectAccessibleCloseButtons(page, 3);
  await expectFocusInVisibleNotice(page);
});

for (const index of [0, 2]) {
  test(`notification keyboard: closing visible notice ${index + 1} makes overflow accessible again`, async ({
    page,
  }) => {
    await exportNotices(page, 4);
    await page.keyboard.press("Alt+KeyT");
    for (let tab = 0; tab < (index + 1) * 2; tab += 1)
      await page.keyboard.press("Tab");
    await expect(
      page
        .locator("[data-sonner-toast]")
        .nth(index)
        .getByRole("button", { name: "关闭通知", exact: true }),
    ).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("operation-toast")).toHaveCount(3);
    await expect(
      page.locator('[data-sonner-toast][data-visible="false"]'),
    ).toHaveCount(0);
    await expectAccessibleCloseButtons(page, 3);
    await expectFocusInVisibleNotice(page);
  });
}

test("notification keyboard: the final notice restores Sonner's original control", async ({
  page,
}) => {
  await page.goto("/#/settings");
  const origin = page.getByRole("button", {
    name: "恢复当前视图默认",
    exact: true,
  });
  await origin.click();
  await focusFirstClose(page);
  await page.keyboard.press("Space");
  await expect(page.getByTestId("operation-toast")).toHaveCount(0);
  await expect(origin).toBeFocused();
});

test("notification keyboard: reduced motion keeps the close button still during Space", async ({
  page,
}) => {
  await page.goto("/#/settings");
  const origin = page.getByRole("button", {
    name: "恢复当前视图默认",
    exact: true,
  });
  await origin.click();
  await focusFirstClose(page);
  const close = page.getByRole("button", { name: "关闭通知", exact: true });
  await page.keyboard.down("Space");
  try {
    await expect(close).toHaveCSS("transform", "none");
    await expect(close).toBeFocused();
  } finally {
    await page.keyboard.up("Space");
  }
  await expect(page.getByTestId("operation-toast")).toHaveCount(0);
  await expect(origin).toBeFocused();
});
