import { expect, test } from "@playwright/test";

for (const outcome of ["success", "error"] as const) {
  test(`Copy keyboard: ${outcome} keeps the origin available through clipboard feedback`, async ({
    page,
  }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.addInitScript(() => {
      let calls = 0;
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: {
          writeText: () => {
            calls += 1;
            return new Promise<void>((resolve, reject) => {
              Object.assign(window, {
                finishClipboard: resolve,
                failClipboard: () => reject(new Error("clipboard denied")),
              });
            });
          },
        },
      });
      Object.assign(window, { clipboardCalls: () => calls });
    });
    await page.goto("/#/runs/demo-baseline");
    await page.getByText("任务信息", { exact: true }).click();
    const copy = page.getByRole("button", {
      name: "复制任务编号",
      exact: true,
    });
    await page.evaluate(() => document.fonts.ready);
    const original = (await copy.boundingBox())!;
    await copy.focus();
    await page.keyboard.press("Enter");
    const notice = page.getByTestId("operation-toast");
    await expect(notice).toHaveAttribute("data-kind", "loading");
    await expect(copy).toBeFocused();
    await expect(copy).toHaveAttribute("aria-disabled", "true");
    await expect(copy).toHaveAttribute("aria-busy", "true");
    await expect
      .poll(async () => {
        const box = (await copy.boundingBox())!;
        return { width: box.width, height: box.height };
      })
      .toEqual({ width: original.width, height: original.height });
    await page.keyboard.press("Enter");
    await page.keyboard.press("Space");
    expect(
      await page.evaluate(() => Reflect.get(window, "clipboardCalls")()),
    ).toBe(1);
    await page.evaluate((result) => {
      Reflect.get(
        window,
        result === "success" ? "finishClipboard" : "failClipboard",
      )();
    }, outcome);
    await expect(notice).toHaveAttribute("data-kind", outcome);
    await expect(copy).toHaveAttribute("aria-disabled", "false");
    await expect(copy).toBeFocused();
    expect(await copy.boundingBox()).toMatchObject({
      width: original.width,
      height: original.height,
    });
    await page.keyboard.press("Alt+KeyT");
    await page.keyboard.press("Tab");
    await page.keyboard.press("Tab");
    await expect(
      notice.getByRole("button", { name: "关闭通知", exact: true }),
    ).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(notice).toHaveCount(0);
    await expect(copy).toBeFocused();
    if (outcome === "error")
      await expect(page.getByRole("alert")).toContainText("手动选择编号");
  });
}
