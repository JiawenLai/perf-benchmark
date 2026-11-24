import { expect, test } from "@playwright/test";

test("Secondary workflow: sole trials enter the URL, invalid choices survive history and comparisons stay explicit on mobile", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.route(
    /\/api\/runs\/demo-(baseline|candidate)\/trials(?:\?|$)/,
    async (route) => {
      const response = await route.fetch();
      const document = await response.json();
      await route.fulfill({
        json: {
          ...document,
          items: document.items.filter((trial: { trial_id: string }) =>
            trial.trial_id.endsWith(":c8"),
          ),
        },
      });
    },
  );
  const comparisons: unknown[] = [];
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      new URL(request.url()).pathname.endsWith("/api/compare")
    )
      comparisons.push(request.postDataJSON());
  });
  await page.goto("/#/compare?baseline=demo-baseline&candidate=demo-candidate");
  const baseline = page.getByRole("combobox", {
    name: "基准结果测试轮次",
    exact: true,
  });
  const candidate = page.getByRole("combobox", {
    name: "待比较结果测试轮次",
    exact: true,
  });
  await expect(baseline).toHaveValue("demo-baseline:c8");
  await expect(candidate).toHaveValue("demo-candidate:c8");
  await expect(page).toHaveURL(/baseline_trial=demo-baseline%3Ac8/);
  await expect(page).toHaveURL(/candidate_trial=demo-candidate%3Ac8/);
  const compare = page.getByRole("button", { name: "比较结果", exact: true });
  await expect(compare).toBeEnabled();
  await expect(page.locator(".compare-rules-disclosure")).not.toHaveAttribute(
    "open",
  );
  expect(comparisons).toHaveLength(0);
  await page.evaluate(() => {
    const [path, query] = window.location.hash.split("?");
    const params = new URLSearchParams(query);
    params.set("baseline_trial", "missing-trial");
    window.location.hash = `${path}?${params}`;
  });
  await expect(page.getByRole("alert", { name: "轮次选择无效" })).toContainText(
    "所选轮次不属于当前任务",
  );
  await expect(compare).toBeDisabled();
  await expect(page).toHaveURL(/baseline_trial=missing-trial/);
  await page.goBack();
  await expect(baseline).toHaveValue("demo-baseline:c8");
  await expect(compare).toBeEnabled();
  await page.goForward();
  await expect(compare).toBeDisabled();
  await page.goBack();
  await expect(compare).toBeEnabled();
  expect(comparisons).toHaveLength(0);
  await compare.focus();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("region", { name: "比较结论", exact: true }),
  ).toBeFocused();
  expect(comparisons).toHaveLength(1);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("Secondary workflow: a task returns through home after request navigation", async ({
  page,
}) => {
  const list = "/runs?search=基准&status=succeeded&page=1";
  await page.goto("/#" + list);
  await page
    .getByRole("table", { name: "测试任务列表" })
    .getByRole("link", { name: "基准 · 并发 4 / 8 / 16", exact: true })
    .click();
  await page
    .getByRole("navigation", { name: "任务页面" })
    .getByRole("link", { name: "请求明细", exact: true })
    .click();
  await expect(page.getByTestId("request-summary-row").first()).toBeVisible();
  await page.getByRole("link", { name: "返回首页", exact: true }).click();
  await page
    .getByRole("region", { name: "功能入口", exact: true })
    .getByRole("link", { name: "任务中心", exact: true })
    .click();
  await expect(page).toHaveURL(/#\/runs$/);
  await expect(page.getByRole("textbox", { name: "搜索任务" })).toHaveValue("");
});

test("Secondary workflow: configuration survives reload, upload stays in settings and scene management stays reachable", async ({
  page,
}) => {
  await page.goto("/#/control");
  const config = page.getByRole("combobox", { name: "测试配置", exact: true });
  await config.selectOption("01-快速完成.yaml");
  await expect(
    page.getByRole("button", { name: "启动测试", exact: true }),
  ).toBeEnabled();
  await page.reload();
  await expect(config).toHaveValue("01-快速完成.yaml");
  await expect(
    page.getByRole("button", { name: "启动测试", exact: true }),
  ).toBeEnabled();
  await expect(page.getByLabel("场景 YAML", { exact: true })).toHaveCount(0);
  await expect(page).toHaveURL(/#\/control\?config=/);
  await page.getByRole("link", { name: "返回首页", exact: true }).click();
  await page
    .getByRole("region", { name: "功能入口", exact: true })
    .getByRole("link", { name: "设置", exact: true })
    .click();
  await page.getByRole("tab", { name: "场景管理", exact: true }).click();
  await expect(
    page.getByRole("tab", { name: "场景管理", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(page.getByLabel("场景 YAML", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("场景 YAML", { exact: true })).toBeVisible();
});

test("Secondary workflow: display drafts survive leaving, reloading and category changes", async ({
  page,
}) => {
  await page.goto("/#/settings");
  const chart = page.getByRole("checkbox", { name: "负载过程", exact: true });
  const initial = await chart.isChecked();
  await chart.setChecked(!initial);
  await expect(page.getByText("有未保存的调整", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "返回首页", exact: true }).click();
  await page
    .getByRole("region", { name: "功能入口", exact: true })
    .getByRole("link", { name: "任务中心", exact: true })
    .click();
  await page.goto("/#/settings?tab=scenarios");
  await page.reload();
  await expect(page.getByText("有未保存的调整", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "保存设置", exact: true }),
  ).toBeEnabled();
  await page.getByRole("tab", { name: "图表", exact: true }).click();
  await expect(chart).toBeChecked({ checked: !initial });
  await page.getByRole("button", { name: "放弃调整", exact: true }).click();
  await expect(chart).toBeChecked({ checked: initial });
  await expect(
    page.getByRole("button", { name: "保存设置", exact: true }),
  ).toBeDisabled();
});

test("Secondary workflow: advanced request filters apply complete drafts and recover from empty results", async ({
  page,
}) => {
  await page.goto("/#/runs/demo-errors/requests");
  await expect(page.getByTestId("request-summary-row").first()).toBeVisible();
  const filters = page.getByRole("region", { name: "请求筛选", exact: true });
  await filters
    .getByText("时间、标识与列表位置（高级）", { exact: true })
    .click();
  const before = page.url();
  await filters
    .getByRole("textbox", { name: "开始时间", exact: true })
    .fill("200");
  await filters
    .getByRole("textbox", { name: "结束时间", exact: true })
    .fill("100");
  expect(page.url()).toBe(before);
  await filters
    .getByRole("button", { name: "应用高级筛选", exact: true })
    .click();
  await expect(filters.getByRole("alert")).toContainText("开始时间");
  expect(page.url()).toBe(before);
  await filters
    .getByRole("textbox", { name: "开始时间", exact: true })
    .fill("");
  await filters
    .getByRole("textbox", { name: "结束时间", exact: true })
    .fill("");
  await filters
    .getByRole("textbox", { name: "会话 ID", exact: true })
    .fill("missing-session");
  expect(page.url()).toBe(before);
  await filters
    .getByRole("button", { name: "应用高级筛选", exact: true })
    .click();
  await expect(page).toHaveURL(/session_id=missing-session/);
  await expect(
    page.getByRole("region", { name: "已应用的请求范围" }),
  ).toContainText("missing-session");
  await expect(page.getByTestId("request-summary-row")).toHaveCount(0);
  await filters.getByRole("button", { name: "清除筛选", exact: true }).click();
  await expect(page.getByTestId("request-summary-row").first()).toBeVisible();
  expect(page.url()).not.toContain("session_id=");
});

test("Secondary workflow: keyboard comparison passes focus from selection to the conclusion", async ({
  page,
}) => {
  await page.goto("/#/compare");
  const baseline = page.getByRole("region", {
    name: "选择基准任务",
    exact: true,
  });
  const baselineChoice = baseline.getByRole("button", {
    name: /选用 .*\(demo-baseline\)$/,
  });
  await expect(baselineChoice).toBeEnabled();
  await baselineChoice.focus();
  await page.keyboard.press("Enter");
  const candidate = page.getByRole("region", {
    name: "选择候选任务",
    exact: true,
  });
  await expect(candidate.getByRole("searchbox")).toBeFocused();
  const candidateChoice = candidate.getByRole("button", {
    name: /选用 .*\(demo-candidate\)$/,
  });
  await expect(candidateChoice).toBeEnabled();
  await candidateChoice.focus();
  await page.keyboard.press("Enter");
  const firstTrial = page.getByRole("combobox", {
    name: "基准结果测试轮次",
    exact: true,
  });
  await expect(firstTrial).toBeFocused();
  await firstTrial.selectOption("demo-baseline:c8");
  await page
    .getByRole("combobox", { name: "待比较结果测试轮次", exact: true })
    .selectOption("demo-candidate:c8");
  const compare = page.getByRole("button", { name: "比较结果", exact: true });
  await expect(compare).toBeEnabled();
  await compare.focus();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("region", { name: "比较结论", exact: true }),
  ).toBeFocused();
  await expect(
    page.getByRole("heading", { name: "指标差异与结论", exact: true }),
  ).toBeVisible();
});

for (const userContinues of [false, true]) {
  test(`Comparison focus: delayed trial responses ${userContinues ? "preserve the user's next focus" : "hand off after choices are ready"}`, async ({
    page,
  }) => {
    let release!: () => void;
    const trialResponses = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route(/\/api\/runs\/[^/]+\/trials(?:\?|$)/, async (route) => {
      await trialResponses;
      await route.continue();
    });
    try {
      await page.goto("/#/compare");
      const baselineChoice = page.getByRole("button", {
        name: /选用 .*\(demo-baseline\)$/,
      });
      await expect(baselineChoice).toBeEnabled();
      await baselineChoice.focus();
      await page.keyboard.press("Enter");
      const candidate = page.getByRole("region", {
        name: "选择候选任务",
        exact: true,
      });
      await expect(candidate.getByRole("searchbox")).toBeFocused();
      const candidateChoice = candidate.getByRole("button", {
        name: /选用 .*\(demo-candidate\)$/,
      });
      await expect(candidateChoice).toBeEnabled();
      await candidateChoice.focus();
      await page.keyboard.press("Enter");
      const baselineTrial = page.getByRole("combobox", {
        name: "基准结果测试轮次",
        exact: true,
      });
      await expect(
        page.getByRole("button", { name: "更换候选任务", exact: true }),
      ).toBeVisible();
      await expect(baselineTrial.locator("option")).toHaveCount(1);
      await expect(baselineTrial).not.toBeFocused();
      const nextFocus = page.getByRole("button", {
        name: "更换候选任务",
        exact: true,
      });
      if (userContinues) await nextFocus.focus();
      release();
      await expect(baselineTrial.locator("option")).toHaveCount(4);
      await expect(baselineTrial).toHaveAttribute("required", "");
      await expect(userContinues ? nextFocus : baselineTrial).toBeFocused();
    } finally {
      release();
    }
  });
}
