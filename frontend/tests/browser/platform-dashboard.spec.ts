import { expect, test } from "@playwright/test";
import { createHash } from "node:crypto";

for (const [width, height] of [
  [1440, 900],
  [1920, 1080],
  [768, 1024],
  [390, 844],
] as const) {
  test(`Platform dashboard sections follow their content at ${width}x${height}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/#/dashboard");
    await expect(page.locator(".launch-footnote")).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const gap = await page.evaluate(() => {
      const menu = document
        .querySelector(".launch-menu")!
        .getBoundingClientRect();
      const heading = document
        .querySelector(".cobalt-workflow-heading")!
        .getBoundingClientRect();
      return heading.top - menu.bottom;
    });
    expect(
      gap,
      "home actions and workflow should form adjacent sections",
    ).toBeGreaterThanOrEqual(48);
    expect(
      gap,
      "avoid an empty viewport between home actions and workflow",
    ).toBeLessThanOrEqual(160);
  });
}

test("Platform dashboard preserves the original animated field and supporting homepage sections", async ({
  page,
}) => {
  await page.goto("/#/dashboard");
  const field = page.locator(".inference-field");
  await expect(field).toHaveAttribute("data-motion", "running");
  await expect(
    page.getByRole("heading", { name: /LLM inference\s*性能测试/ }),
  ).toBeVisible();
  const snapshot = async () =>
    createHash("sha256")
      .update(
        await field
          .locator("canvas")
          .evaluate((el) => (el as HTMLCanvasElement).toDataURL()),
      )
      .digest("hex");
  const before = await snapshot();
  await expect.poll(snapshot).not.toBe(before);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(field).toHaveAttribute("data-motion", "reduced");
  const paused = await snapshot();
  await page.waitForTimeout(200);
  expect(await snapshot()).toBe(paused);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await expect(field).toHaveAttribute("data-motion", "running");
  await expect(
    page.getByRole("tablist", { name: "测试流水线环节" }).getByRole("tab"),
  ).toHaveCount(8);
  await expect(page.locator(".cobalt-preview-section")).toHaveCount(0);
});

for (const width of [1440, 900, 390]) {
  test(`Platform dashboard menu at ${width}px opens every feature and returns home`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 1000 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto("/#/dashboard");
    await expect(page.locator(".launch-start")).toBeVisible();
    await expect(page.getByRole("heading", { name: "测试动态" })).toHaveCount(
      0,
    );
    const docs = page
      .getByRole("region", { name: "功能入口" })
      .getByRole("link", { name: "Docs", exact: true });
    await expect(docs).toHaveAttribute("href", "./docs");
    await docs.click();
    await expect(page).toHaveURL(/\/docs$/);
    await expect(
      page.getByRole("heading", { name: "兼容数据集" }),
    ).toBeVisible();
    await page.getByRole("link", { name: /^agentx / }).click();
    await expect(
      page.getByRole("heading", { name: "agentx", exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("list", { name: "输入 tokens分布" }),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: "下载与版本说明" }),
    ).toHaveAttribute("href", "https://inferencex.semianalysis.com/datasets");
    await page.getByRole("link", { name: "查看适配与配置说明" }).click();
    await expect(
      page.getByRole("heading", { name: "AgentX 正文与 Chat 快照" }),
    ).toBeVisible();
    await page.getByRole("link", { name: "返回工作台" }).click();
    await expect(page).toHaveURL(/#\/dashboard$/);
    await expect(
      page.locator(".launch-pair").last().getByRole("link"),
    ).toHaveText(["Docs", "设置"]);
    await expect(
      page.getByRole("navigation", { name: "主导航", exact: true }),
    ).toHaveCount(0);
    await expect
      .poll(() =>
        page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
      )
      .toBeLessThanOrEqual(1);
    for (const [name, path, title] of [
      ["开始测试", "control", "开始测试"],
      ["任务中心", "runs", "任务中心"],
      ["结果对比", "compare", "结果对比"],
      ["设置", "settings", "设置"],
    ]) {
      await page
        .getByRole("region", { name: "功能入口" })
        .getByRole("link", { name: new RegExp(name) })
        .click();
      await expect(page).toHaveURL(new RegExp("#/" + path + "$"));
      await expect(page.locator(".function-name")).toHaveText(title);
      await expect(page.locator(".workbench-masthead nav")).toHaveCount(0);
      await expect(page.locator("h1")).toHaveCount(1);
      if (path === "settings") {
        await expect(page.locator(".function-heading h1")).toHaveText(title);
        await expect(page.locator(".setup-page-head")).toHaveCount(0);
      }
      await page.getByRole("link", { name: "返回首页", exact: true }).click();
      await expect(page).toHaveURL(/#\/dashboard$/);
    }
    await expect(page.locator(".launch-start")).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`menu-${width}.png`),
      fullPage: true,
    });
    expect(errors).toEqual([]);
  });
}

test("Platform dashboard docs preserve the workbench subpath", async ({
  page,
}) => {
  await page.goto("/tools/#/dashboard");
  await page.getByRole("link", { name: "Docs", exact: true }).click();
  await expect(page).toHaveURL(/\/tools\/docs$/);
  await page.getByRole("link", { name: /^gsm8k / }).click();
  await expect(
    page.getByRole("heading", { name: "gsm8k", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "AI-ModelScope/gsm8k" }),
  ).toHaveAttribute(
    "href",
    "https://www.modelscope.cn/datasets/AI-ModelScope/gsm8k",
  );
  await expect(page.getByText("1,319 个 Session · 1,319 个请求")).toBeVisible();
  await expect(page.getByRole("table", { name: "逐轮输入与增长" })).toHaveCount(
    0,
  );
  await page.goto("/tools/docs?dataset=sharegpt");
  const turns = page.getByRole("table", { name: "逐轮输入与增长" });
  const first = turns
    .getByRole("row")
    .filter({ has: page.getByRole("rowheader", { name: "1", exact: true }) });
  await expect(first.getByRole("cell").last()).toHaveText("—");
  const second = turns
    .getByRole("row")
    .filter({ has: page.getByRole("rowheader", { name: "2", exact: true }) });
  await expect(second.getByRole("cell").last()).toContainText("+300");
  await expect(second.getByRole("cell").last()).toContainText(
    "P95 +789 · 128 个会话",
  );
  await page.getByRole("link", { name: "离线数据准备" }).click();
  await expect(
    page.getByRole("heading", { name: "离线负载", exact: true }),
  ).toBeVisible();
  await page.getByRole("link", { name: "返回工作台" }).click();
  await expect(page).toHaveURL(/\/tools\/#\/dashboard$/);
});

for (const [width, height] of [
  [1440, 900],
  [1280, 800],
  [1024, 768],
  [390, 844],
  [375, 667],
] as const) {
  test(`Cobalt workflow fits all eight Stages within ${width}x${height}`, async ({
    page,
  }, testInfo) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.setViewportSize({ width, height });
    await page.goto("/#/dashboard");
    const tabs = page
      .getByRole("tablist", { name: "测试流水线环节" })
      .getByRole("tab");
    await expect(tabs).toHaveCount(8);
    const section = page.locator(".cobalt-workflow");
    for (const [index, id] of [
      "loader",
      "normalization",
      "selector",
      "executor",
      "scheduler",
      "metrics",
      "saver",
      "exporter",
    ].entries()) {
      await tabs.nth(index).click();
      await expect(tabs.nth(index)).toHaveAttribute("aria-selected", "true");
      await section.evaluate((element) =>
        element.scrollIntoView({ block: "start", behavior: "instant" }),
      );
      await expect(
        page.getByRole("tabpanel").locator(".stage-demo"),
      ).toHaveAttribute("data-demo", id);
      await expect(
        page.getByRole("tabpanel").locator(".workflow-stage-heading code"),
      ).toHaveText(id);
      await expect(page.getByRole("tabpanel").locator("table")).toHaveCount(0);
      await expect(section.getByRole("button", { name: /重播/ })).toHaveCount(
        0,
      );
      const bounds = await section.boundingBox();
      expect(
        bounds!.height,
        `${id} complete section height`,
      ).toBeLessThanOrEqual(height + 1);
      expect(bounds!.y).toBeGreaterThanOrEqual(-1);
      expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(height + 1);
      const diagram = page.getByRole("tabpanel").getByRole("img");
      const contentBounds = await diagram.evaluate((element) => {
        const frame = element.getBoundingClientRect();
        return [...element.querySelectorAll<HTMLElement>(".stage-layout *")]
          .filter((node) => node.getClientRects().length > 0)
          .map((node) => node.getBoundingClientRect())
          .every(
            (rect) =>
              rect.left >= frame.left - 1 &&
              rect.right <= frame.right + 1 &&
              rect.top >= frame.top - 1 &&
              rect.bottom <= frame.bottom + 1,
          );
      });
      expect(contentBounds, `${id} complete diagram contents`).toBe(true);
      await section.screenshot({
        path: testInfo.outputPath(`workflow-${width}-${id}.png`),
      });
    }
    await page.keyboard.press("Home");
    await expect(tabs.first()).toBeFocused();
    await expect(tabs.first()).toHaveAttribute("aria-selected", "true");
    await expect
      .poll(() =>
        page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
      )
      .toBeLessThanOrEqual(1);
    await page
      .locator(".cobalt-workflow")
      .screenshot({ path: testInfo.outputPath(`workflow-${width}.png`) });
  });
}
test("Workflow diagrams animate only in view and respect reduced motion without sending requests", async ({
  page,
}) => {
  // The content-led sections can both be visible on tall screens. Use a laptop
  // viewport so the diagram can genuinely leave view when returning to the top.
  await page.setViewportSize({ width: 1440, height: 700 });
  const mutations: string[] = [];
  page.on("request", (request) => {
    if (request.method() !== "GET" && request.url().includes("/api/"))
      mutations.push(request.url());
  });
  await page.goto("/#/dashboard");
  const tab = page.getByRole("tab", { name: "metrics 计算指标", exact: true });
  await tab.click();
  const demo = page.locator('[data-demo="metrics"]');
  await demo.scrollIntoViewIfNeeded();
  await expect(demo).toHaveAttribute("data-playing", "true");
  await expect
    .poll(() =>
      demo.evaluate((el) =>
        el
          .getAnimations({ subtree: true })
          .some((animation) => animation.playState === "running"),
      ),
    )
    .toBe(true);
  await page.evaluate(() => window.scrollTo(0, 0));
  await expect
    .poll(() =>
      demo.evaluate((element) => {
        const rect = element.getBoundingClientRect();
        return rect.top >= innerHeight || rect.bottom <= 0;
      }),
    )
    .toBe(true);
  await expect(demo).toHaveAttribute("data-playing", "false");
  await expect
    .poll(() =>
      demo.evaluate((el) =>
        el
          .getAnimations({ subtree: true })
          .every((animation) => animation.playState !== "running"),
      ),
    )
    .toBe(true);
  await demo.scrollIntoViewIfNeeded();
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect
    .poll(() =>
      demo.evaluate((el) => el.getAnimations({ subtree: true }).length),
    )
    .toBe(0);
  await expect(demo.getByText("不可用原因", { exact: true })).toBeVisible();
  await expect(demo.getByRole("button")).toHaveCount(0);
  expect(mutations).toEqual([]);
});
test("Platform dashboard respects reduced motion and keyboard access", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/#/dashboard");
  await expect(page.locator(".launch-start")).toBeVisible();
  await expect(page.locator(".inference-field")).toHaveAttribute(
    "data-motion",
    "reduced",
  );
  await page.locator(".launch-start").focus();
  await page.keyboard.press("ArrowDown");
  await expect(
    page
      .getByRole("region", { name: "功能入口" })
      .getByRole("link", { name: "任务中心", exact: true }),
  ).toBeFocused();
  await page.keyboard.press("Home");
  await expect(page.locator(".launch-start")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/#\/control$/);
  await page.getByRole("link", { name: "返回首页" }).focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/#\/dashboard$/);
});
