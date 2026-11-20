import { expect, test } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
});

test("Sonner feedback: one root container survives navigation and save notifications can close", async ({
  page,
}) => {
  await page.goto("/#/settings");
  await expect(
    page.getByRole("region", { name: "操作反馈", exact: true }),
  ).toHaveCount(1);
  await expect(page.getByTestId("operation-toast")).toHaveCount(0);
  await page
    .getByRole("combobox", { name: "每页行数", exact: true })
    .selectOption("1");
  await page.getByRole("button", { name: "保存设置", exact: true }).click();
  const notice = page.getByTestId("operation-toast");
  await expect(notice).toHaveAttribute("data-kind", "success");
  await expect(notice).toContainText("设置已保存");
  await expect(notice).toHaveCSS("font-family", /IBM Plex Sans/);
  await notice.getByRole("button", { name: "关闭通知", exact: true }).click();
  await expect(notice).toHaveCount(0);
  await page.getByRole("link", { name: "返回首页", exact: true }).click();
  await page
    .getByRole("region", { name: "功能入口", exact: true })
    .getByRole("link", { name: "任务中心", exact: true })
    .click();
  await expect(
    page.getByRole("region", { name: "操作反馈", exact: true }),
  ).toHaveCount(1);
  await page.getByRole("link", { name: "返回首页", exact: true }).click();
  await expect(page.locator(".cobalt-platform")).toBeVisible();
  await expect(page.getByTestId("operation-toast")).toHaveCount(0);
});

test("Sonner feedback: save failure keeps the draft and local error after closing the notice", async ({
  page,
}, testInfo) => {
  await page.addInitScript(() => {
    const original = Storage.prototype.setItem;
    let fail = true;
    Storage.prototype.setItem = function (key: string, value: string) {
      if (this === localStorage && key === "perf-benchmark.display.v1" && fail)
        throw new DOMException("模拟存储权限不足", "QuotaExceededError");
      return original.call(this, key, value);
    };
    Object.assign(window, {
      allowDisplaySave: () => {
        fail = false;
      },
    });
  });
  await page.goto("/#/settings");
  const rows = page.getByRole("combobox", { name: "每页行数", exact: true });
  await rows.selectOption("1");
  const save = page.getByRole("button", { name: "保存设置", exact: true });
  await save.click();
  const notice = page.getByTestId("operation-toast");
  await expect(notice).toHaveAttribute("data-kind", "error");
  await expect(notice).toContainText("设置保存失败");
  await expect(page.getByText("有未保存的调整", { exact: true })).toBeVisible();
  await expect(rows).toHaveValue("1");
  const noticeBox = (await notice.boundingBox())!;
  const saveBox = (await save.boundingBox())!;
  expect(
    noticeBox.x + noticeBox.width <= saveBox.x ||
      noticeBox.x >= saveBox.x + saveBox.width ||
      noticeBox.y + noticeBox.height <= saveBox.y ||
      noticeBox.y >= saveBox.y + saveBox.height,
    "保存反馈不遮挡保存操作",
  ).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("save-failed-1440.png") });
  await notice.getByRole("button", { name: "关闭通知", exact: true }).click();
  await expect(notice).toHaveCount(0);
  await expect(page.locator(".settings-save").getByRole("alert")).toContainText(
    "浏览器无法保存设置",
  );
  await page.evaluate(() => Reflect.get(window, "allowDisplaySave")());
  await save.click();
  await expect(notice).toHaveAttribute("data-kind", "success");
  await expect(notice).toContainText("设置已保存");
  await expect(save).toBeDisabled();
  await expect(page.locator(".settings-save").getByRole("alert")).toHaveCount(
    0,
  );
});

test("Sonner feedback: mobile clipboard loading, denial and retry stay within the screen", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: () =>
          new Promise<void>((resolve, reject) => {
            Object.assign(window, {
              finishClipboard: resolve,
              failClipboard: () =>
                reject(new Error("private clipboard detail")),
            });
          }),
      },
    });
  });
  await page.goto("/#/runs/demo-baseline");
  await page.getByText("任务信息", { exact: true }).click();
  const copy = page.getByRole("button", { name: "复制任务编号", exact: true });
  await copy.click();
  const notice = page.getByTestId("operation-toast");
  await expect(notice).toHaveAttribute("data-kind", "loading");
  await expect(copy).toBeDisabled();
  await expect(notice.locator(".operation-notice-icon")).toHaveCSS(
    "animation-name",
    "none",
  );
  const box = (await notice.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(390);
  await page.screenshot({
    path: testInfo.outputPath("clipboard-loading-390.png"),
  });
  await page.evaluate(() => Reflect.get(window, "failClipboard")());
  await expect(notice).toHaveAttribute("data-kind", "error");
  await expect(page.getByRole("alert")).toContainText("手动选择编号");
  await expect(notice).not.toContainText("private clipboard detail");
  await copy.click();
  await expect(page.getByTestId("operation-toast")).toHaveCount(1);
  await expect(notice).toHaveAttribute("data-kind", "loading");
  await page.evaluate(() => Reflect.get(window, "finishClipboard")());
  await expect(notice).toHaveAttribute("data-kind", "success");
  const close = notice.getByRole("button", { name: "关闭通知", exact: true });
  const closeBox = (await close.boundingBox())!;
  expect(closeBox.width).toBeGreaterThanOrEqual(44);
  expect(closeBox.x + closeBox.width).toBeLessThanOrEqual(390);
  await page.screenshot({
    path: testInfo.outputPath("clipboard-success-390.png"),
  });
  await close.click();
  await expect(notice).toHaveCount(0);
});

test("Sonner feedback: upload updates in place, retains a rejected file and retries", async ({
  page,
}, testInfo) => {
  let rejectUpload!: () => void;
  let attempts = 0;
  await page.route("**/api/control/upload", async (route) => {
    attempts += 1;
    if (attempts === 1) {
      await new Promise<void>((resolve) => {
        rejectUpload = resolve;
      });
      await route.fulfill({ status: 409, json: { message: "模拟文件已存在" } });
    } else await route.fulfill({ json: { config: "feedback-upload.yaml" } });
  });
  await page.goto("/#/settings?tab=scenarios");
  const file = page.getByLabel("场景 YAML", { exact: true });
  await file.setInputFiles({
    name: "feedback-upload.yaml",
    mimeType: "text/yaml",
    buffer: Buffer.from("name: feedback\n"),
  });
  await expect(page.getByTestId("operation-toast")).toHaveCount(0);
  const upload = page.getByRole("button", { name: "校验并上传", exact: true });
  await upload.click();
  const notice = page.getByTestId("operation-toast");
  await expect(notice).toHaveAttribute("data-kind", "loading");
  await expect(
    page.getByRole("button", { name: "正在校验并上传…", exact: true }),
  ).toBeDisabled();
  await expect.poll(() => typeof rejectUpload).toBe("function");
  rejectUpload();
  await expect(notice).toHaveAttribute("data-kind", "error");
  await expect(file).toHaveValue(/feedback-upload.yaml$/);
  await upload.click();
  await expect(notice).toHaveCount(1);
  await expect(notice).toHaveAttribute("data-kind", "success");
  await expect(
    page.getByRole("status", { name: "场景导入完成", exact: true }),
  ).toContainText("已导入 feedback-upload.yaml。返回首页");
  expect(attempts).toBe(2);
  await page.screenshot({
    path: testInfo.outputPath("upload-success-1440.png"),
  });
});

test("Sonner feedback: start reports request acceptance and preserves failure recovery", async ({
  page,
}, testInfo) => {
  let release!: () => void;
  let attempts = 0;
  await page.route("**/api/control/start", async (route) => {
    attempts += 1;
    if (attempts === 1) {
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      await route.fulfill({
        status: 503,
        json: { message: "模拟启动读取失败" },
      });
    } else await route.fulfill({ json: { id: "feedback-start-handle" } });
  });
  await page.goto("/#/control?config=01-快速完成.yaml");
  const start = page.getByRole("button", { name: "启动测试", exact: true });
  await expect(start).toBeEnabled();
  await start.click();
  const notice = page.getByTestId("operation-toast");
  await expect(notice).toHaveAttribute("data-kind", "loading");
  await expect(
    page.getByRole("button", { name: "正在启动…", exact: true }),
  ).toBeDisabled();
  await expect.poll(() => typeof release).toBe("function");
  release();
  await expect(notice).toContainText("未能确认启动请求");
  await expect(notice).toHaveAttribute("data-kind", "error");
  await start.click();
  await expect(notice).toHaveCount(1);
  await expect(notice).toHaveAttribute("data-kind", "success");
  await expect(notice).toContainText("启动请求已受理");
  await expect(notice).not.toContainText("测试已完成");
  expect(attempts).toBe(2);
  await page.screenshot({
    path: testInfo.outputPath("start-accepted-1440.png"),
  });
});

test("Sonner feedback: cancellation only sends after confirmation and reports submission", async ({
  page,
}, testInfo) => {
  let submitted = 0;
  let release!: () => void;
  await page.route("**/api/control/jobs?**", (route) =>
    route.fulfill({
      json: {
        total: 1,
        page: 1,
        page_size: 10,
        jobs: [
          {
            id: "feedback-job",
            config: "02-运行与取消.yaml",
            status: "running",
            can_cancel: true,
            process_state: "running",
            run_id: null,
          },
        ],
      },
    }),
  );
  await page.route("**/api/control/cancel", async (route) => {
    submitted += 1;
    await new Promise<void>((resolve) => {
      release = resolve;
    });
    await route.fulfill({ json: { cancel_requested: true } });
  });
  await page.goto("/#/control");
  const cancel = page.getByRole("button", { name: "停止测试", exact: true });
  await cancel.click();
  await expect(
    page.getByRole("button", { name: "继续运行", exact: true }),
  ).toBeFocused();
  expect(submitted).toBe(0);
  await expect(page.getByTestId("operation-toast")).toHaveCount(0);
  await page.getByRole("button", { name: "继续运行", exact: true }).click();
  expect(submitted).toBe(0);
  await cancel.click();
  await page.getByRole("button", { name: "确认停止", exact: true }).click();
  const notice = page.getByTestId("operation-toast");
  await expect(notice).toHaveAttribute("data-kind", "loading");
  await expect(cancel).toBeDisabled();
  await expect.poll(() => typeof release).toBe("function");
  release();
  await expect(notice).toHaveAttribute("data-kind", "success");
  await expect(notice).toContainText("任务已停止");
  await expect(notice).toContainText("已写入的结果仍可查看");
  expect(submitted).toBe(1);
  await page.screenshot({
    path: testInfo.outputPath("cancel-submitted-1440.png"),
  });
});
