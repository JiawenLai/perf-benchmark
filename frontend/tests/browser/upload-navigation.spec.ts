import { expect, test, type Page, type Route } from "@playwright/test";

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

async function selectFile(page: Page, name = "navigation-upload.yaml") {
  await page.getByLabel("场景 YAML", { exact: true }).setInputFiles({
    name,
    mimeType: "text/yaml",
    buffer: Buffer.from("name: navigation\n"),
  });
}

async function leave(page: Page, kind: "tab" | "route") {
  if (kind === "tab")
    await page.getByRole("tab", { name: "图表", exact: true }).click();
  else {
    await page.evaluate(() => {
      window.location.hash = "/runs";
    });
    await expect(
      page.getByRole("heading", { name: "测试任务", exact: true }),
    ).toBeVisible();
  }
}

async function returnToScenarios(page: Page, kind: "tab" | "route") {
  if (kind === "tab")
    await page.getByRole("tab", { name: "场景", exact: true }).click();
  else
    await page.evaluate(() => {
      window.location.hash = "/settings?tab=scenarios";
    });
  await expect(page.getByLabel("场景 YAML", { exact: true })).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
});

for (const kind of ["tab", "route"] as const) {
  test(`upload keeps its pending state and confirmed next step across a ${kind} change`, async ({
    page,
  }) => {
    const response = deferred();
    let attempts = 0;
    await page.route("**/api/control/upload", async (route) => {
      attempts += 1;
      await response.promise;
      await route.fulfill({ json: { config: "navigation-upload.yaml" } });
    });
    await page.goto("/#/settings?tab=scenarios");
    await selectFile(page);
    await page.getByRole("button", { name: "校验并上传", exact: true }).click();
    await expect.poll(() => attempts).toBe(1);
    try {
      await leave(page, kind);
      await returnToScenarios(page, kind);
      await expect(
        page.getByLabel("场景 YAML", { exact: true }),
      ).toBeDisabled();
      await expect(
        page.getByRole("button", { name: "正在校验并上传…", exact: true }),
      ).toBeDisabled();
      await expect(
        page.getByRole("status").filter({ hasText: "正在等待场景导入确认" }),
      ).toContainText("navigation-upload.yaml");
      await page.locator(".scenario-upload-row form").dispatchEvent("submit");
      expect(attempts).toBe(1);
      await leave(page, kind);
      response.resolve();
      await expect(page.getByTestId("operation-toast")).toContainText(
        "场景已导入",
      );
      await returnToScenarios(page, kind);
      await expect(
        page.getByRole("link", { name: "使用此场景开始测试", exact: true }),
      ).toHaveAttribute("href", "#/control?config=navigation-upload.yaml");
      await selectFile(page, "next-upload.yaml");
      await expect(
        page.getByRole("link", { name: "使用此场景开始测试", exact: true }),
      ).toHaveCount(0);
      await expect(
        page.getByRole("button", { name: "校验并上传", exact: true }),
      ).toBeEnabled();
      expect(attempts).toBe(1);
    } finally {
      response.resolve();
    }
  });
}

test("a failed import explains file reselection after navigation and retry updates one notice", async ({
  page,
}) => {
  const response = deferred();
  let attempts = 0;
  await page.route("**/api/control/upload", async (route) => {
    attempts += 1;
    if (attempts === 1) {
      await response.promise;
      await route.fulfill({
        status: 409,
        json: { message: "场景文件已存在，请重命名后上传。" },
      });
    } else await route.fulfill({ json: { config: "renamed-upload.yaml" } });
  });
  await page.goto("/#/settings?tab=scenarios");
  await selectFile(page);
  await page.getByRole("button", { name: "校验并上传", exact: true }).click();
  await expect.poll(() => attempts).toBe(1);
  try {
    await leave(page, "route");
    response.resolve();
    await expect(page.getByTestId("operation-toast")).toContainText(
      "场景上传失败",
    );
    await returnToScenarios(page, "route");
    await expect(page.getByRole("alert")).toContainText("场景文件已存在");
    await expect(page.getByRole("alert")).toContainText(
      "请重新选择该场景文件后重试上传。",
    );
    await expect(
      page.getByRole("button", { name: "校验并上传", exact: true }),
    ).toBeDisabled();
    await selectFile(page, "renamed-upload.yaml");
    await expect(page.getByRole("alert")).toHaveCount(0);
    await page.getByRole("button", { name: "校验并上传", exact: true }).click();
    await expect(page.getByTestId("operation-toast")).toHaveCount(1);
    await expect(page.getByTestId("operation-toast")).toContainText(
      "场景已导入",
    );
    await expect(
      page.getByRole("link", { name: "使用此场景开始测试", exact: true }),
    ).toHaveAttribute("href", "#/control?config=renamed-upload.yaml");
    expect(attempts).toBe(2);
  } finally {
    response.resolve();
  }
});

test("confirmed import does not wait for a stalled catalog refresh", async ({
  page,
}) => {
  const refresh = deferred();
  let reads = 0;
  await page.route("**/api/control/configs", async (route: Route) => {
    reads += 1;
    if (reads > 1) await refresh.promise;
    await route.fulfill({ json: { configs: ["navigation-upload.yaml"] } });
  });
  await page.route("**/api/control/upload", (route) =>
    route.fulfill({ json: { config: "navigation-upload.yaml" } }),
  );
  await page.goto("/#/settings?tab=scenarios");
  await expect.poll(() => reads).toBe(1);
  await selectFile(page);
  await page.getByRole("button", { name: "校验并上传", exact: true }).click();
  try {
    await expect.poll(() => reads).toBe(2);
    await expect(page.getByTestId("operation-toast")).toContainText(
      "场景已导入",
    );
    await expect(page.getByLabel("场景 YAML", { exact: true })).toBeEnabled();
    await expect(
      page.getByRole("link", { name: "使用此场景开始测试", exact: true }),
    ).toBeVisible();
    await selectFile(page, "next-upload.yaml");
    await expect(
      page.getByRole("button", { name: "校验并上传", exact: true }),
    ).toBeEnabled();
  } finally {
    refresh.resolve();
  }
});
