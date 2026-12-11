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
    if (path === "/api/control/scenario-source")
      return route.fulfill({
        json: { content: "name: preview", revision: "r1" },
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

test("the launch form does not request the task list", async ({ page }) => {
  let historyRequests = 0;
  await controlRoutes(page, {
    jobs: (route) => {
      historyRequests++;
      return route.fulfill({ json: { jobs: [] } });
    },
  });
  await page.goto("/#/control?config=run.yaml");
  await expect(
    page.getByRole("button", { name: "启动测试", exact: true }),
  ).toBeEnabled();
  await expect(page.getByText("已启动的测试")).toHaveCount(0);
  await page.getByRole("link", { name: "查看任务列表" }).click();
  await expect(page).toHaveURL(/#\/runs$/);
  expect(historyRequests).toBe(0);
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
    ).toHaveCount(0);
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
  const config = page.getByRole("combobox", { name: "测试方法" });
  await config.selectOption("other.yaml");
  await config.focus();
  response.resolve();
  await expect(page.getByTestId("operation-toast")).toContainText(
    "启动请求已受理",
  );
  await expect(config).toBeFocused();
  await expect(page).toHaveURL(/#\/control\?config=other.yaml$/);
});

test("the accepted ID opens startup details and back returns to the launch form", async ({
  page,
}) => {
  const id = "run-0123456789abcdef";
  const name = "容量测试 · 2026-11-19 · 01234567";
  const writes = await controlRoutes(page, {
    start: (route) => route.fulfill({ json: { id } }),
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
  await expect(
    page.getByRole("link", { name: "查看任务列表" }),
  ).toHaveAttribute("href", "#/runs");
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

test.describe("task list", () => {
  test.use({ hasTouch: true });
  test("filters across pages and reads a failure on focus, hover and touch", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 393, height: 852 });
    const reason = "模型服务拒绝连接";
    const jobs = Array.from({ length: 51 }, (_, index) => ({
      id: `history-${index}`,
      name: `容量测试 #${index + 1}`,
      config: "run.yaml",
      can_cancel: false,
      process_state: "exited",
      status: index === 50 ? "failed" : "succeeded",
      failure_reason: index === 50 ? reason : null,
    }));
    await page.route("**/api/runs?**", async (route) => {
      const params = new URL(route.request().url()).searchParams;
      const page = Number(params.get("page"));
      const size = Number(params.get("page_size"));
      const status = params.get("status");
      const filtered = jobs.filter((job) => !status || job.status === status);
      return route.fulfill({
        json: {
          items: filtered.slice((page - 1) * size, page * size),
          total: filtered.length,
          page_size: size,
          page,
        },
      });
    });
    await page.goto("/#/runs");
    await expect(
      page.getByRole("link", { name: "容量测试 #1", exact: true }),
    ).toBeVisible();
    await page.getByRole("button", { name: "下一页" }).tap();
    await expect(page.getByText("容量测试 #51", { exact: true })).toBeVisible();
    await page.getByRole("combobox", { name: "状态" }).selectOption("failed");
    await expect(page.locator("tbody tr")).toHaveCount(1);
    await expect(page).not.toHaveURL(/page=2/);
    const badge = page.getByRole("button", { name: "失败，查看失败原因" });
    const tooltip = page.getByRole("tooltip");
    const row = page.locator("tbody tr");
    const beforeHeight = (await row.boundingBox())!.height;
    await badge.hover();
    await expect(tooltip).toHaveText(reason);
    await expect(tooltip).toBeInViewport({ ratio: 1 });
    expect((await row.boundingBox())!.height).toBe(beforeHeight);
    await expect(tooltip).toHaveCSS("position", "fixed");
    await badge.press("Escape");
    await expect(tooltip).toHaveCount(0);
    await page.getByRole("link", { name: "容量测试 #51", exact: true }).focus();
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

test("running and stopped tasks have distinct badge colors", async ({
  page,
}) => {
  await page.route("**/api/runs?**", (route) =>
    route.fulfill({
      json: {
        items: ["running", "cancelled"].map((status) => ({
          id: status,
          name: status,
          status,
        })),
        total: 2,
        page: 1,
      },
    }),
  );
  await page.goto("/#/runs");
  await expect(page.locator(".task-table .state")).toHaveCount(2);
  const colors = await page
    .locator(".task-table .state")
    .evaluateAll((nodes) =>
      nodes.map((node) => getComputedStyle(node).backgroundColor),
    );
  expect(new Set(colors).size).toBe(2);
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
  const running = { id: "active", name: "运行记录", status: "running" };
  const stopped = {
    id: "stopped",
    name: "停止记录",
    status: "cancelled",
    succeeded_turns: 12,
    failed_turns: 2,
    cancelled_turns: 1,
  };
  await page.route("**/api/runs?**", (route) =>
    route.fulfill({
      json: {
        items: [running, stopped, failed],
        total: 3,
        page: 1,
        counts: { total: 3, active: 1, history: 2 },
      },
    }),
  );
  await page.route("**/api/runs/history-failed", (route) =>
    route.fulfill({ json: { items: [failed] } }),
  );
  await page.route("**/api/runs/history-failed/**", (route) =>
    route.fulfill({ json: { items: [] } }),
  );
  await page.goto("/#/runs");
  const runningBadge = page
    .getByRole("row")
    .filter({ hasText: "运行记录" })
    .getByText("运行中", { exact: true });
  const stoppedRow = page.getByRole("row").filter({ hasText: "停止记录" });
  const stoppedBadge = stoppedRow.getByText("已停止", { exact: true });
  const color = (node: Element) => getComputedStyle(node).backgroundColor;
  expect(await runningBadge.evaluate(color)).not.toBe(
    await stoppedBadge.evaluate(color),
  );
  await expect(
    stoppedRow.getByRole("cell", { name: "12", exact: true }),
  ).toBeVisible();
  await expect(
    stoppedRow.getByRole("cell", { name: "2", exact: true }),
  ).toBeVisible();
  await expect(
    stoppedRow.getByRole("cell", { name: "1", exact: true }),
  ).toBeVisible();
  const badge = page.getByRole("button", { name: "失败，查看失败原因" });
  const row = page.getByRole("row").filter({ hasText: "失败记录" });
  const bounds = await row.boundingBox();
  await badge.hover();
  const tooltip = page.getByRole("tooltip");
  await expect(tooltip).toHaveText(reason);
  await expect(tooltip).toHaveCSS("position", "fixed");
  expect(await row.boundingBox()).toEqual(bounds);
  await page.getByRole("heading", { name: "任务中心", exact: true }).hover();
  await expect(page.getByRole("tooltip")).toHaveCount(0);
  await page.getByRole("link", { name: "失败记录", exact: true }).click();
  await expect(page.getByText(reason)).toBeVisible();
});
