import { expect, test, type Page, type Route } from "@playwright/test";

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

async function controlRoutes(
  page: Page,
  handlers: {
    start?: (route: Route) => Promise<unknown>;
    cancel?: (route: Route) => Promise<unknown>;
    jobs?: (route: Route) => Promise<unknown>;
  },
) {
  const writes: { endpoint: string; body: unknown }[] = [];
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === "/api/workbench")
      return route.fulfill({
        json: { control_enabled: true, grafana_url: null },
      });
    if (path === "/api/control/configs")
      return route.fulfill({ json: { configs: ["run.yaml"] } });
    if (path === "/api/control/config")
      return route.fulfill({
        json: {
          config: "run.yaml",
          items: [{ field: "model", value: "preview-model" }],
        },
      });
    if (path === "/api/control/jobs")
      return handlers.jobs
        ? handlers.jobs(route)
        : route.fulfill({
            json: {
              jobs: [
                {
                  id: "handle-1",
                  config: "run.yaml",
                  process_state: "running",
                  run_id: null,
                },
              ],
            },
          });
    if (path === "/api/control/start" || path === "/api/control/cancel") {
      const endpoint = path.endsWith("start") ? "start" : "cancel";
      writes.push({ endpoint, body: request.postDataJSON() });
      return handlers[endpoint]
        ? handlers[endpoint](route)
        : route.fulfill({
            json:
              endpoint === "start"
                ? { id: "handle-new" }
                : { cancel_requested: true },
          });
    }
    if (request.method() !== "GET") return route.abort("blockedbyclient");
    return route.continue();
  });
  return writes;
}

async function leaveAndReturn(page: Page) {
  await page.evaluate(() => {
    window.location.hash = "/settings?tab=scenarios";
  });
  await expect(page.locator('input[type="file"]')).toBeVisible();
  await page.evaluate(() => {
    window.location.hash = "/control?config=run.yaml";
  });
  await expect(page.getByText("preview-model", { exact: true })).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
});

test("accepted control POST releases the buttons before a stalled jobs refresh", async ({
  page,
}) => {
  const refresh = deferred();
  let reads = 0;
  const writes = await controlRoutes(page, {
    jobs: async (route) => {
      reads += 1;
      if (reads > 1) await refresh.promise;
      return route.fulfill({
        json: {
          jobs: [
            { id: "handle-1", config: "run.yaml", process_state: "running" },
          ],
        },
      });
    },
  });
  await page.goto("/#/control?config=run.yaml");
  await page.getByRole("button", { name: "启动测试", exact: true }).click();
  try {
    await expect.poll(() => reads).toBe(2);
    await expect(page.getByTestId("operation-toast")).toContainText(
      "启动请求已受理",
    );
    await expect(
      page.getByRole("button", { name: "启动测试", exact: true }),
    ).toBeEnabled();
    await expect(
      page.getByRole("button", { name: "取消测试", exact: true }),
    ).toBeEnabled();
    expect(writes).toEqual([
      { endpoint: "start", body: { config: "run.yaml" } },
    ]);
  } finally {
    refresh.resolve();
  }
});

test("a pending start survives route navigation without allowing a second POST", async ({
  page,
}) => {
  const response = deferred();
  const writes = await controlRoutes(page, {
    start: async (route) => {
      await response.promise;
      return route.fulfill({ json: { id: "handle-new" } });
    },
  });
  await page.goto("/#/control?config=run.yaml");
  await page.getByRole("button", { name: "启动测试", exact: true }).click();
  await expect.poll(() => writes.length).toBe(1);
  try {
    await leaveAndReturn(page);
    const button = page.getByRole("button", {
      name: "正在启动…",
      exact: true,
    });
    await expect(button).toBeDisabled();
    await expect(page.getByRole("status")).toContainText("run.yaml");
    await expect(
      page.getByRole("button", { name: "取消测试", exact: true }),
    ).toBeDisabled();
    await page.locator(".control-start-form").dispatchEvent("submit");
    expect(writes).toEqual([
      { endpoint: "start", body: { config: "run.yaml" } },
    ]);
  } finally {
    response.resolve();
  }
  await expect(page.getByTestId("operation-toast")).toHaveCount(1);
  await expect(page.getByTestId("operation-toast")).toContainText("handle-new");
  await expect(
    page.getByRole("button", { name: "启动测试", exact: true }),
  ).toBeEnabled();
});

test("a pending cancellation survives navigation and failure still requires a fresh confirmation", async ({
  page,
}) => {
  const response = deferred();
  let attempts = 0;
  const writes = await controlRoutes(page, {
    cancel: async (route) => {
      attempts += 1;
      if (attempts === 1) {
        await response.promise;
        return route.fulfill({
          status: 404,
          body: "process handle not owned by this service",
        });
      }
      return route.fulfill({ json: { cancel_requested: true } });
    },
  });
  await page.goto("/#/control?config=run.yaml");
  await page.getByRole("button", { name: "取消测试", exact: true }).click();
  await page.getByRole("button", { name: "确认取消", exact: true }).click();
  await expect.poll(() => writes.length).toBe(1);
  try {
    await leaveAndReturn(page);
    await expect(page.getByRole("status")).toContainText("handle-1");
    await expect(
      page.getByRole("button", { name: "等待操作确认…", exact: true }),
    ).toBeDisabled();
    await expect(
      page.getByRole("button", { name: "取消测试", exact: true }),
    ).toBeDisabled();
    await expect(
      page.getByRole("button", { name: "确认取消", exact: true }),
    ).toHaveCount(0);
  } finally {
    response.resolve();
  }
  await expect(page.getByTestId("operation-toast")).toContainText(
    "未能确认取消请求",
  );
  const cancel = page.getByRole("button", { name: "取消测试", exact: true });
  await expect(cancel).toBeEnabled();
  await cancel.click();
  expect(writes).toEqual([{ endpoint: "cancel", body: { id: "handle-1" } }]);
  await page.getByRole("button", { name: "确认取消", exact: true }).click();
  await expect(
    page.getByTestId("operation-toast").filter({ hasText: "取消请求已提交" }),
  ).toContainText("最终状态");
  await expect(cancel).toBeFocused();
  expect(writes).toEqual([
    { endpoint: "cancel", body: { id: "handle-1" } },
    { endpoint: "cancel", body: { id: "handle-1" } },
  ]);
});
