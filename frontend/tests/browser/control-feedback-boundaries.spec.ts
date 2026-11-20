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
    upload?: (route: Route) => Promise<unknown>;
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
      return route.fulfill({
        json: { configs: ["run.yaml", "imported.yaml", "other.yaml"] },
      });
    if (path === "/api/control/config")
      return route.fulfill({
        json: {
          config: new URL(request.url()).searchParams.get("name"),
          items: [{ field: "model", value: "preview-model" }],
        },
      });
    if (path === "/api/control/jobs")
      return handlers.jobs
        ? handlers.jobs(route)
        : route.fulfill({
            json: {
              total: 1,
              page: 1,
              page_size: 10,
              jobs: [
                {
                  id: "run-1",
                  config: "run.yaml",
                  status: "running",
                  can_cancel: true,
                  process_state: "running",
                  run_id: "run-1",
                },
              ],
            },
          });
    if (
      path === "/api/control/start" ||
      path === "/api/control/cancel" ||
      path === "/api/control/upload"
    ) {
      const endpoint = path.endsWith("start")
        ? "start"
        : path.endsWith("upload")
          ? "upload"
          : "cancel";
      writes.push({ endpoint, body: request.postDataJSON() });
      return handlers[endpoint]
        ? handlers[endpoint](route)
        : route.fulfill({
            json:
              endpoint === "start"
                ? { id: "run-new" }
                : endpoint === "upload"
                  ? { config: "imported.yaml" }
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

test("accepted control POST opens the task before a stalled jobs refresh", async ({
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
          total: 1,
          page: 1,
          page_size: 10,
          jobs: [
            {
              id: "run-1",
              config: "run.yaml",
              status: "running",
              can_cancel: true,
              process_state: "running",
            },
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
    await expect(page).toHaveURL(/#\/runs\/run-new$/);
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
      return route.fulfill({ json: { id: "run-new" } });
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
      page.getByRole("button", { name: "停止测试", exact: true }),
    ).toBeDisabled();
    await page.locator(".control-start-form").dispatchEvent("submit");
    expect(writes).toEqual([
      { endpoint: "start", body: { config: "run.yaml" } },
    ]);
  } finally {
    response.resolve();
  }
  await expect(page.getByTestId("operation-toast")).toHaveCount(1);
  await expect(page.getByTestId("operation-toast")).toContainText("run-new");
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
  await page.getByRole("button", { name: "停止测试", exact: true }).click();
  await page.getByRole("button", { name: "确认停止", exact: true }).click();
  await expect.poll(() => writes.length).toBe(1);
  try {
    await leaveAndReturn(page);
    await expect(page.getByRole("status")).toContainText("run-1");
    await expect(
      page.getByRole("button", { name: "等待操作确认…", exact: true }),
    ).toBeDisabled();
    await expect(
      page.getByRole("button", { name: "停止测试", exact: true }),
    ).toBeDisabled();
    await expect(
      page.getByRole("button", { name: "确认停止", exact: true }),
    ).toHaveCount(0);
  } finally {
    response.resolve();
  }
  await expect(page.getByTestId("operation-toast")).toContainText(
    "未能确认停止请求",
  );
  const cancel = page.getByRole("button", { name: "停止测试", exact: true });
  await expect(cancel).toBeEnabled();
  await cancel.click();
  expect(writes).toEqual([{ endpoint: "cancel", body: { id: "run-1" } }]);
  await page.getByRole("button", { name: "确认停止", exact: true }).click();
  await expect(
    page.getByTestId("operation-toast").filter({ hasText: "任务已停止" }),
  ).toContainText("已写入的结果仍可查看");
  await expect(cancel).toBeFocused();
  expect(writes).toEqual([
    { endpoint: "cancel", body: { id: "run-1" } },
    { endpoint: "cancel", body: { id: "run-1" } },
  ]);
});

test("inline import stays local on a narrow screen and never starts the scenario automatically", async ({
  page,
}) => {
  const writes = await controlRoutes(page, {});
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/#/control");
  await page.getByLabel("场景 YAML").setInputFiles({
    name: "imported.yaml",
    mimeType: "text/yaml",
    buffer: Buffer.from("name: imported"),
  });
  await page.getByRole("button", { name: "校验并上传", exact: true }).click();
  await expect(page.getByRole("combobox", { name: "测试配置" })).toHaveValue(
    "imported.yaml",
  );
  await expect(page.getByText("preview-model", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "启动测试", exact: true }),
  ).toBeEnabled();
  expect(writes).toEqual([
    {
      endpoint: "upload",
      body: { name: "imported.yaml", content: "name: imported" },
    },
  ]);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
});

test("an inline upload remains locked across routes without replacing the returning selection", async ({
  page,
}) => {
  const response = deferred();
  const writes = await controlRoutes(page, {
    upload: async (route) => {
      await response.promise;
      return route.fulfill({ json: { config: "imported.yaml" } });
    },
  });
  await page.goto("/#/control?config=run.yaml");
  await page.getByLabel("场景 YAML").setInputFiles({
    name: "imported.yaml",
    mimeType: "text/yaml",
    buffer: Buffer.from("name: imported"),
  });
  await page.getByRole("button", { name: "校验并上传", exact: true }).click();
  await expect.poll(() => writes.length).toBe(1);
  try {
    await leaveAndReturn(page);
    await expect(page.getByLabel("场景 YAML")).toBeDisabled();
    await expect(
      page.getByRole("button", { name: "正在校验并上传…", exact: true }),
    ).toBeDisabled();
  } finally {
    response.resolve();
  }
  await expect(
    page.getByRole("button", { name: "使用此场景", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("combobox", { name: "测试配置" })).toHaveValue(
    "run.yaml",
  );
  expect(writes).toHaveLength(1);
});

test("changing the config before acceptance leaves the user in their selected config", async ({
  page,
}) => {
  const response = deferred();
  const writes = await controlRoutes(page, {
    start: async (route) => {
      await response.promise;
      return route.fulfill({ json: { id: "run-new" } });
    },
  });
  await page.goto("/#/control?config=run.yaml");
  await page.getByRole("button", { name: "启动测试", exact: true }).click();
  await expect.poll(() => writes.length).toBe(1);
  const config = page.getByRole("combobox", { name: "测试配置" });
  await config.selectOption("other.yaml");
  await config.focus();
  response.resolve();
  await expect(page.getByTestId("operation-toast")).toContainText(
    "启动请求已受理",
  );
  await expect(config).toBeFocused();
  await expect(page).toHaveURL(/#\/control\?config=other.yaml$/);
});

test("the accepted ID opens startup details and returns to the same job", async ({
  page,
}) => {
  const id = "run-0123456789abcdef";
  const name = "容量测试 · 2026-11-19 · 01234567";
  const writes = await controlRoutes(page, {
    start: (route) => route.fulfill({ json: { id } }),
    jobs: (route) =>
      route.fulfill({
        json: {
          total: 1,
          page: 1,
          page_size: 10,
          jobs: [
            {
              id,
              run_id: id,
              name,
              config: "run.yaml",
              status: "running",
              can_cancel: true,
              process_state: "running",
            },
          ],
        },
      }),
  });
  await page.route("**/api/runs/" + id, (route) =>
    route.fulfill({
      json: {
        items: [
          {
            id,
            run_id: id,
            name,
            status: "preparing",
            managed_task: true,
            results_ready: false,
          },
        ],
      },
    }),
  );
  await page.goto("/#/control?config=run.yaml");
  await page.getByRole("button", { name: "启动测试", exact: true }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "正在准备测试…" }),
  ).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("link", { name: "查看任务" })).toHaveAttribute(
    "href",
    "#/runs/" + id,
  );
  expect(writes).toEqual([{ endpoint: "start", body: { config: "run.yaml" } }]);
});

test("a failed task is deleted only after confirming its name, ID and permanent results", async ({
  page,
}) => {
  const id = "run-a1b2c3d4abcdefab";
  const name = "Demo 2026-11-19 a1b2c3d4";
  const writes: unknown[] = [];
  const task = {
    id,
    run_id: id,
    name,
    managed_task: true,
    results_ready: false,
    status: "failed",
    failure_reason: "启动进程异常退出",
  };
  await controlRoutes(page, {});
  await page.route("**/api/runs/" + id, (route) =>
    route.fulfill({ json: { items: [task] } }),
  );
  await page.route("**/api/runs?**", (route) =>
    route.fulfill({
      json: {
        items: writes.length ? [] : [task],
        total: writes.length ? 0 : 1,
      },
    }),
  );
  await page.route("**/api/control/delete", (route) => {
    writes.push(route.request().postDataJSON());
    return route.fulfill({ json: { deleted: true } });
  });
  await page.goto("/#/runs");
  await page.getByRole("link", { name }).click();
  await expect(
    page.getByRole("heading", { name: "任务启动失败" }),
  ).toBeVisible();
  await page.getByText("任务信息", { exact: true }).click();
  const remove = page.getByRole("button", { name: "删除整个任务" });
  await remove.click();
  const confirm = page.getByRole("dialog", { name: "永久删除任务？" });
  await expect(confirm).toContainText(name);
  await expect(confirm).toContainText("永久汇总、请求明细、日志和报告");
  await expect(confirm.getByRole("button", { name: "保留任务" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(remove).toBeFocused();
  expect(writes).toHaveLength(0);
  await remove.click();
  await confirm.getByRole("button", { name: "确认删除" }).click();
  await expect(page).toHaveURL(/#\/runs$/);
  await expect(page.getByRole("link", { name })).toHaveCount(0);
  await expect(
    page.getByRole("status", { name: "暂无测试任务" }),
  ).toBeVisible();
  expect(writes).toEqual([{ id }]);
});

test.describe("launch history", () => {
  test.use({ hasTouch: true });
  test("filters across pages and reads a failure on focus, hover and touch", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 393, height: 852 });
    const reason = "模型服务拒绝连接";
    const jobs = Array.from({ length: 11 }, (_, index) => ({
      id: `history-${index}`,
      name: `容量测试 #${index + 1}`,
      config: "run.yaml",
      can_cancel: false,
      process_state: "exited",
      status: index === 10 ? "failed" : "succeeded",
      failure_reason: index === 10 ? reason : null,
    }));
    await controlRoutes(page, {
      jobs: async (route) => {
        const params = new URL(route.request().url()).searchParams;
        const page = Number(params.get("page"));
        const size = Number(params.get("page_size"));
        const status = params.get("status");
        const filtered = jobs.filter((job) => !status || job.status === status);
        return route.fulfill({
          json: {
            jobs: filtered.slice((page - 1) * size, page * size),
            total: filtered.length,
            page_size: size,
            page,
          },
        });
      },
    });
    await page.goto("/#/control");
    await expect(page.getByText("11 项记录")).toBeVisible();
    await page.getByRole("button", { name: "下一页" }).tap();
    await expect(page.getByText("容量测试 #11", { exact: true })).toBeVisible();
    await page.getByRole("combobox", { name: "状态" }).selectOption("failed");
    await expect(page.getByText("1 项记录")).toBeVisible();
    await expect(page).not.toHaveURL(/page=2/);
    const badge = page.getByRole("button", { name: "失败，查看失败原因" });
    const tooltip = page.getByRole("tooltip");
    await badge.hover();
    await expect(tooltip).toHaveText(reason);
    await badge.press("Escape");
    await expect(tooltip).toHaveCount(0);
    await page.getByRole("combobox", { name: "状态" }).focus();
    await page.keyboard.press("Tab");
    await expect(badge).toBeFocused();
    await expect(badge).toHaveAccessibleDescription(reason);
    await page.keyboard.press("Escape");
    await badge.tap();
    await expect(tooltip).toBeVisible();
    await badge.tap();
    await expect(tooltip).toHaveCount(0);
  });
});

test("task center shows the failed Run reason at the badge and on its results page", async ({
  page,
}) => {
  const reason = "测试执行阶段失败，未能连接配置的推理服务。";
  const failed = {
    id: "history-failed",
    name: "失败记录",
    status: "failed",
    failure_reason: reason,
  };
  await page.route("**/api/runs?**", (route) =>
    route.fulfill({
      json: {
        items: [failed],
        total: 1,
        page: 1,
        counts: { total: 1, active: 0, history: 1 },
      },
    }),
  );
  await page.route("**/api/runs/history-failed", (route) =>
    route.fulfill({ json: { items: [failed] } }),
  );
  await page.route("**/api/runs/history-failed/**", (route) =>
    route.fulfill({ json: { items: [] } }),
  );
  await page.goto("/#/runs?status=failed");
  const badge = page.getByRole("button", { name: "失败，查看失败原因" });
  await badge.hover();
  await expect(page.getByRole("tooltip")).toHaveText(reason);
  await page.getByRole("heading", { name: "测试任务", exact: true }).hover();
  await expect(page.getByRole("tooltip")).toHaveCount(0);
  await page.getByRole("link", { name: "失败记录", exact: true }).click();
  await expect(page.getByText(reason)).toBeVisible();
});
