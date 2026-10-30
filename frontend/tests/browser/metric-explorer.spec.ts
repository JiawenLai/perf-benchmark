import { expect, test } from "@playwright/test";

test("Trial scene isolates requests and diagnostics request the light theme", async ({
  page,
  request,
}) => {
  const response = await request.get("/api/runs/demo-baseline");
  test.skip(!response.ok(), "Requires the isolated demo fixture");
  const id = "demo-baseline";
  await page.goto(`/#/runs/${id}?panel=scene`);
  const select = page.getByRole("navigation", { name: "现场轮次" });
  await expect(select.getByRole("button", { name: /并发 4/ })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(select.getByRole("button")).toHaveCount(3);
  await expect(page.locator(".traffic-frame")).toHaveCount(1);
  await expect(page.locator(".traffic-frame")).toHaveAttribute(
    "data-scope",
    `${id}:c4`,
  );
  await select.getByRole("button", { name: /并发 8/ }).click();
  await expect(page.locator(".traffic-frame")).toHaveAttribute(
    "data-scope",
    `${id}:c8`,
  );
  await expect(page.locator(".traffic-frame")).toHaveCount(1);
  await page.reload();
  await expect(select.getByRole("button", { name: /并发 8/ })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await page.goto(`/#/runs/${id}/diagnostics?section=service&trial=${id}:c8`);
  const frame = page.locator("iframe.diagnostic-frame");
  await expect(frame).toHaveAttribute("src", /theme=light/);
  const embedded = page.frameLocator("iframe.diagnostic-frame");
  await expect(
    embedded.getByRole("heading", { name: "模拟监控" }),
  ).toBeVisible();
  expect(
    await embedded
      .locator("html")
      .evaluate((el) => getComputedStyle(el).backgroundColor),
  ).toBe("rgb(255, 255, 255)");
});

for (const width of [1440]) {
  test(`Throughput summary labels and source disclosure are not clipped at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/#/runs/demo-baseline?panel=results");
    const panel = page.locator(".desk-activity-panel");
    // Wait for the data-backed lazy figure before scrolling; the loading
    // skeleton can move out of view when the summary above it expands.
    await panel.locator(".result-figure").scrollIntoViewIfNeeded();
    await expect(panel.locator(".xtitle")).toBeVisible();
    await expect(
      panel.getByRole("heading", { name: "请求吞吐", exact: true }),
    ).toHaveCount(1);
    const clipped = () =>
      panel
        .locator(".xtitle, .xtick text, .result-chart-values summary")
        .evaluateAll((elements) =>
          elements.flatMap((el) => {
            const box = el.getBoundingClientRect();
            const failures: string[] = [];
            for (
              let parent = el.parentElement;
              parent;
              parent = parent.parentElement
            ) {
              if (
                !["hidden", "clip"].includes(getComputedStyle(parent).overflowY)
              )
                continue;
              const bounds = parent.getBoundingClientRect();
              if (box.bottom > bounds.bottom + 1 || box.top < bounds.top - 1)
                failures.push(parent.className.toString());
            }
            return failures;
          }),
        );
    await expect.poll(clipped).toEqual([]);
    await panel.locator(".result-chart-values summary").click();
    await expect(panel.getByRole("table")).toBeVisible();
    await expect.poll(clipped).toEqual([]);
  });
  test(`Metric explorer uses saved facts and restores editable axes at ${width}px`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 1000 });
    const list = await (await request.get("/api/runs?group=history")).json();
    let id = "";
    let rows: Record<string, unknown>[] = [];
    for (const run of list.items) {
      const candidate = await (
        await request.get(`/api/runs/${encodeURIComponent(run.id)}/metrics`)
      ).json();
      if (
        candidate.items?.some(
          (r: Record<string, unknown>) =>
            r.scope === "trial" &&
            r.metric === "ttft" &&
            r.statistic === "p95" &&
            r.availability === "available",
        )
      ) {
        id = run.id;
        rows = candidate.items;
        break;
      }
    }
    expect(id).not.toBe("");
    await page.goto(`/#/runs/${encodeURIComponent(id)}?panel=results`);
    const explorer = page.getByRole("region", { name: "自定义结果分析" });
    const tools = explorer.getByRole("button", {
      name: "图表工具",
      exact: true,
    });
    await expect(tools).toHaveAttribute("aria-pressed", "false");
    await expect(explorer.locator(".modebar")).toHaveCount(0);
    await tools.click();
    await expect(explorer.locator(".modebar")).toBeVisible();
    await tools.click();
    await expect(explorer.locator(".modebar")).toHaveCount(0);
    await explorer.scrollIntoViewIfNeeded();
    await page.getByLabel("纵轴指标", { exact: true }).selectOption("ttft");
    await expect(page.getByLabel("纵轴指标", { exact: true })).toHaveValue(
      "ttft",
    );
    await explorer
      .getByRole("checkbox", { name: "P95 分位值", exact: true })
      .click();
    await expect(
      explorer.getByRole("checkbox", { name: "P95 分位值", exact: true }),
    ).toBeChecked();
    await expect(page.getByLabel("横轴负载", { exact: true })).toBeDisabled();
    await explorer.getByRole("button", { name: "表格", exact: true }).click();
    await expect(explorer.getByRole("table")).toBeVisible();
    const chosen = rows.find(
      (r) =>
        r.scope === "trial" &&
        r.metric === "ttft" &&
        r.statistic === "p95" &&
        r.availability === "available",
    )!;
    const displayed = (
      Number(chosen.value) * (chosen.unit === "s" ? 1000 : 1)
    ).toLocaleString("zh-CN", { maximumSignificantDigits: 6 });
    await expect(explorer.getByRole("table")).toContainText(displayed);
    await page.reload();
    await expect(
      explorer.getByRole("checkbox", { name: "P95 分位值", exact: true }),
    ).toBeChecked();
    await expect(explorer.getByRole("table")).toBeVisible();
    await explorer.getByRole("button", { name: "图表", exact: true }).click();
    await expect(explorer.locator(".js-plotly-plot")).toBeVisible();
    await expect
      .poll(() =>
        explorer
          .locator(".js-plotly-plot")
          .evaluate((el: HTMLElement & { data?: { x?: unknown[] }[] }) =>
            el.data?.some((d) => d.x?.length),
          ),
      )
      .toBe(true);
    await explorer.getByLabel("搜索轮次").fill("no-such-trial-xyz");
    await expect(
      explorer.getByText("没有匹配且已记录目标负载的轮次。"),
    ).toBeVisible();
    await explorer.getByLabel("搜索轮次").fill("");
    await page.locator(".metric-column-editor > summary").click();
    await page.getByLabel("搜索指标", { exact: true }).fill("ttft:p95");
    const choice = page.getByRole("checkbox", {
      name: "首个输出耗时（TTFT） / P95 分位值",
      exact: true,
    });
    await expect(choice).toHaveCount(1);
    await choice.click();
    await expect(choice).toBeChecked();
    await page.reload();
    await expect(page.locator(".result-summary")).toContainText("P95");
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth > innerWidth,
      ),
    ).toBe(false);
  });
}
