import { expect, test } from "@playwright/test";

test("Operation review dashboard covers every demo scenario and metric and resumes updates", async ({
  page,
}) => {
  await page.goto("/#/dashboard");
  await expect(page.locator(".demo-panel .main-svg").first()).toBeVisible();
  await page.getByRole("button", { name: "暂停演示", exact: true }).click();
  for (const scenario of ["steady", "ramp", "burst"]) {
    await page
      .getByRole("combobox", { name: "演示负载场景", exact: true })
      .selectOption(scenario);
    for (const [name, unit] of [
      ["吞吐量", "req/s"],
      ["首字延迟", "ms"],
      ["端到端延迟", "ms"],
    ]) {
      await page.getByRole("button", { name, exact: true }).click();
      await expect(
        page.getByRole("button", { name, exact: true }),
      ).toHaveAttribute("aria-pressed", "true");
      await expect(page.locator(".demo-panel .ytitle")).toHaveText(unit);
    }
  }
  await page.getByText("查看最近 5 个示例采样", { exact: true }).click();
  const table = page.getByRole("table");
  const before = await table.textContent();
  await page.getByRole("button", { name: "继续演示", exact: true }).click();
  await expect.poll(() => table.textContent()).not.toBe(before);
  await page.getByRole("button", { name: "暂停演示", exact: true }).click();
});

test("Operation review comparison updates statistics when the chosen metric changes", async ({
  page,
}) => {
  await page.goto("/#/compare?runs=edges-64");
  const metric = page.getByRole("combobox", {
    name: "对照图指标",
    exact: true,
  });
  const statistic = page.getByRole("combobox", {
    name: "对照图统计值",
    exact: true,
  });
  await metric.selectOption("workload_rps");
  await expect(statistic).toHaveValue("value");
  await metric.selectOption("e2e");
  await expect(statistic).toHaveValue("p90");
  await statistic.selectOption("p99");
  await expect(statistic).toHaveValue("p99");
  await page
    .getByRole("button", { name: "移除测试 edges-64", exact: true })
    .click();
  await expect(metric).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "选择测试", exact: true }),
  ).toBeVisible();
});

test("Operation review clipboard denial gives feedback and can be retried", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.setViewportSize({ width: 1440, height: 844 });
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: () =>
          Promise.reject(
            new DOMException("Permission denied", "NotAllowedError"),
          ),
      },
    });
  });
  await page.goto("/#/runs/edges-64/requests");
  await page.getByRole("button", { name: "复制任务编号", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText(
    "未能复制，请手动选择编号",
  );
  expect(errors).toEqual([]);
  await page.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: async () => {} },
    });
  });
  await page.getByRole("button", { name: "复制任务编号", exact: true }).click();
  await expect(
    page.getByRole("status").filter({ hasText: "已复制" }),
  ).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    1440,
  );
});

test("Operation review task menu copies the selected task ID with success feedback", async ({
  page,
}) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: async (value: string) => {
          document.documentElement.dataset.copied = value;
        },
      },
    });
  });
  await page.goto("/#/runs/edges-64");
  await page.getByText("任务信息", { exact: true }).click();
  await page.getByRole("button", { name: "复制任务编号", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("data-copied", "edges-64");
  await expect(
    page.getByRole("status").filter({ hasText: "已复制" }),
  ).toBeVisible();
});

test("Operation review request copy handles unavailable clipboard without leaking into another request", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 844 });
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: undefined,
    });
  });
  await page.goto("/#/runs/edges-64/requests");
  await page
    .getByRole("button", {
      name: "展开请求详情 edges-64:trial:turn-0-0",
      exact: true,
    })
    .click();
  await page
    .getByText("查看请求信息与数据来源（高级）", { exact: true })
    .click();
  await page.getByRole("button", { name: "复制请求 ID", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText(
    "未能复制，请手动选择编号",
  );
  await page
    .getByRole("button", {
      name: "展开请求详情 edges-64:trial:turn-1-0",
      exact: true,
    })
    .click();
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(errors).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    1440,
  );
});

test("Operation review result groups and detail filters remain usable with browser history", async ({
  page,
}) => {
  await page.goto("/#/runs/edges-64/results?trial=edges-64%3Atrial");
  await page.getByRole("tab", { name: "指标统计", exact: true }).click();
  for (const name of [
    "吞吐与速率",
    "Token 数量",
    "并发与队列",
    "请求与会话",
    "Token 缓存",
    "其他指标",
    "时间与延迟",
  ]) {
    await page.getByRole("button", { name, exact: true }).click();
    await expect(
      page.getByRole("heading", { name, exact: true }).first(),
    ).toBeVisible();
  }
  await page.getByRole("tab", { name: "测试信息", exact: true }).click();
  await expect(
    page.getByRole("tab", { name: "测试信息", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await page.goBack();
  await expect(
    page.getByRole("tab", { name: "指标统计", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await page.goto("/#/runs/edges-64/diagnostics");
  await page.getByText("轮次与精确时段", { exact: true }).click();
  await page
    .getByRole("textbox", { name: "开始时间", exact: true })
    .fill("not-a-time");
  await page.getByRole("button", { name: "应用时段", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("请输入整数毫秒时间戳");
  expect(page.url()).not.toContain("not-a-time");
  await page
    .getByRole("button", { name: "查看整个测试过程", exact: true })
    .click();
  await expect(
    page.getByRole("textbox", { name: "开始时间", exact: true }),
  ).toHaveValue("");
});

test("Operation review history clears filters while preserving selected tests", async ({
  page,
}) => {
  await page.goto(
    "/#/runs?run=edges-64&search=not-found&status=cancelled&page=2",
  );
  await page.getByRole("button", { name: "清除筛选", exact: true }).click();
  await expect(
    page.getByRole("textbox", { name: "搜索", exact: true }),
  ).toHaveValue("");
  await expect(
    page.getByRole("combobox", { name: "状态", exact: true }),
  ).toHaveValue("");
  const params = new URLSearchParams(page.url().split("?")[1]);
  expect(params.has("page")).toBe(false);
  expect(params.getAll("run")).toEqual(["edges-64"]);
  await expect(
    page
      .getByRole("table", { name: "历史测试记录", exact: true })
      .getByRole("checkbox"),
  ).toBeChecked();
});
