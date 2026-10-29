import { expect, test } from "@playwright/test";
import { createHash } from "node:crypto";
import content from "../../src/platform/homepage.config.json" with { type: "json" };

for (const width of [1440, 768, 390]) {
  test(`Platform dashboard ${width}px provides responsive demo controls and real navigation`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 1000 });
    const errors: string[] = [];
    const apiCalls: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => {
      if (request.url().includes("/api/")) apiCalls.push(request.url());
    });
    await page.goto("/");
    await expect(page).toHaveURL(/#\/dashboard$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(
      content.hero.titleLines.join(""),
    );
    const field = page.locator(".inference-field");
    await expect(field).toHaveAttribute("data-motion", "running");
    await expect(field.getByRole("listitem")).toHaveText(content.terms);
    await expect(
      page.locator(".inference-lane-label, .cobalt-knowledge-grid"),
    ).toHaveCount(0);
    await expect(
      page.getByText("推理测试的四类条件", { exact: true }),
    ).toHaveCount(0);
    const canvasHash = async () =>
      createHash("sha256")
        .update(
          await field
            .locator("canvas")
            .evaluate((element) => (element as HTMLCanvasElement).toDataURL()),
        )
        .digest("hex");
    const moving = await canvasHash();
    await expect.poll(canvasHash).not.toBe(moving);
    await page.getByRole("button", { name: "暂停背景动效" }).click();
    await expect(field).toHaveAttribute("data-motion", "paused");
    const stopped = await canvasHash();
    await page.waitForTimeout(250);
    expect(await canvasHash()).toBe(stopped);
    await page.getByRole("button", { name: "继续背景动效" }).click();
    await expect(field).toHaveAttribute("data-motion", "running");
    await expect.poll(canvasHash).not.toBe(stopped);
    await expect(page.locator(".cobalt-copy > p").first()).toHaveText(
      content.hero.description,
    );
    await expect(page).toHaveURL(/#\/dashboard$/);
    await expect(page.locator(".cobalt-workflow h2")).toHaveText(
      content.workflow.title,
    );
    await expect(
      page.locator(
        ".cobalt-preview-jump, .cobalt-pipeline, .cobalt-hero-note, #faq, .cobalt-start",
      ),
    ).toHaveCount(0);
    await expect(
      page
        .locator("main")
        .getByRole("link", { name: content.hero.primaryAction.label }),
    ).toHaveCount(1);
    await expect(page.locator(".stage-pipeline code")).toHaveText([
      "loader",
      "normalization",
      "selector",
      "executor",
      "scheduler",
      "metrics",
      "saver",
      "exporter",
    ]);
    await expect(page.locator(".stage-connector")).toHaveCount(7);
    const nodes = await page.locator(".stage-node").evaluateAll((elements) =>
      elements.map((element) => {
        const { x, y } = element.getBoundingClientRect();
        return { x, y };
      }),
    );
    for (let index = 1; index < nodes.length; index++) {
      if (width < 700)
        expect(nodes[index].y).toBeGreaterThan(nodes[index - 1].y);
      else if (width < 1200 && index === 4) {
        expect(nodes[index].y).toBeGreaterThan(nodes[index - 1].y);
        expect(nodes[index].x).toBeCloseTo(nodes[index - 1].x, 0);
      } else if (width < 1200 && index > 4)
        expect(nodes[index].x).toBeLessThan(nodes[index - 1].x);
      else expect(nodes[index].x).toBeGreaterThan(nodes[index - 1].x);
    }
    const documentation = page.getByRole("link", {
      name: content.documentation.label,
      exact: true,
    });
    await expect(documentation).toHaveAttribute(
      "href",
      "https://perf-benchmark-docs.peachyslug2.chatgpt.site",
    );
    await expect(documentation).toHaveAttribute("target", "_blank");
    await expect(page.locator(".demo-panel .main-svg").first()).toBeVisible();
    await expect(page.getByText("演示数据", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "暂停演示" }).click();
    await page.getByRole("button", { name: "首字延迟", exact: true }).click();
    await expect(
      page.getByRole("button", { name: "首字延迟", exact: true }),
    ).toHaveAttribute("aria-pressed", "true");
    await page
      .getByRole("combobox", { name: "演示负载场景" })
      .selectOption("burst");
    await page.getByText("查看最近 5 个示例采样").click();
    await expect(page.getByRole("table")).toContainText(
      "合成示例，不代表任何模型实测性能",
    );
    const before = await page.getByRole("table").textContent();
    await page.waitForTimeout(2200);
    expect(await page.getByRole("table").textContent()).toBe(before);
    expect(apiCalls).toEqual([]);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(width);
    await page.getByText("查看最近 5 个示例采样").click();
    await expect(field).toHaveAttribute("data-motion", "paused");
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({
      path: testInfo.outputPath(`platform-${width}.png`),
      fullPage: true,
    });
    if (width < 768) {
      await page.getByRole("button", { name: "打开导航" }).click();
      await expect(page.getByRole("dialog")).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(page.getByRole("dialog")).not.toBeVisible();
      await expect(
        page.getByRole("button", { name: "打开导航" }),
      ).toBeFocused();
    }
    await page.getByRole("link", { name: "开始性能测试" }).first().click();
    await expect(page).toHaveURL(/#\/control$/);
    await expect(
      page.getByRole("heading", { name: "启动测试", exact: true }),
    ).toBeVisible();
    expect(errors).toEqual([]);
  });
}

test("Platform dashboard respects reduced motion and keyboard access", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/#/dashboard");
  await expect(page.locator(".inference-field")).toHaveAttribute(
    "data-motion",
    "reduced",
  );
  await expect(
    page.getByRole("button", { name: "系统已减少背景动态" }),
  ).toBeDisabled();
  await expect(page.getByRole("button", { name: "继续演示" })).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "跳到主要内容" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("#platform-main")).toBeFocused();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
});
