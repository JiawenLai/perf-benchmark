import { expect, test } from "@playwright/test";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";

for (const [width, height] of [
  [1440, 900],
  [1920, 1080],
  [1024, 768],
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

for (const width of [1440, 1024]) {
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
    await expect(page.locator(".function-heading h1")).toHaveText("Docs");
    await expect(page.locator("h1")).toHaveCount(1);
    await expect(
      page.getByRole("navigation", { name: "总目录" }),
    ).toBeVisible();
    await expect(page.locator(".menu-toggle, .sidebar-backdrop")).toHaveCount(
      0,
    );
    await page.getByRole("link", { name: "兼容数据集", exact: true }).click();
    await expect(
      page.getByRole("heading", { name: "兼容数据集" }),
    ).toBeVisible();
    await page.getByRole("link", { name: /^agentx / }).click();
    await expect(
      page.getByRole("heading", { name: "agentx", exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "输入与适配" }),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: "下载与版本说明" }),
    ).toHaveAttribute("href", "https://inferencex.semianalysis.com/datasets");
    await expect(
      page.getByRole("link", { name: "查看适配与配置说明" }),
    ).toHaveCount(0);
    await expect(
      page.getByRole("region", { name: "场景 YAML", exact: true }),
    ).toContainText("plugin: agentx");
    await page.getByRole("link", { name: "返回首页" }).click();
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
      await expect(page.locator(".function-heading h1")).toHaveText(title);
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

for (const width of [1440, 1024]) {
  test(`Platform workspace shares its Cobalt page header at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    const heading = page.locator(".function-heading");
    const back = heading.getByRole("link", { name: /返回/ });
    const title = heading.getByRole("heading", { level: 1 });
    const appearance = async () => {
      await page.evaluate(() => document.fonts.ready.then(() => undefined));
      return Promise.all([
        back.evaluate((el) => {
          const style = getComputedStyle(el);
          return {
            height: el.getBoundingClientRect().height,
            border: style.border,
            radius: style.borderRadius,
            shadow: style.boxShadow,
            background: style.backgroundColor,
            color: style.color,
            font: style.font,
          };
        }),
        title.evaluate((el) => {
          const style = getComputedStyle(el);
          return { font: style.font, color: style.color };
        }),
      ]);
    };
    await page.goto("/#/settings");
    const reference = await appearance();
    expect(reference[0]).toMatchObject({ height: width > 700 ? 40 : 44 });
    expect(reference[0]).not.toHaveProperty("shadow", "none");
    for (const [path, name] of [
      ["/#/control", "开始测试"],
      ["/#/runs", "任务中心"],
      ["/#/compare", "结果对比"],
      ["/#/settings?tab=scenarios", "设置"],
      ["/#/runs/edges-64?panel=scene", "测试详情"],
      ["/#/runs/edges-64?panel=results", "测试详情"],
      ["/#/runs/edges-64/results", "测试结果"],
      ["/#/runs/edges-64/requests", "请求明细"],
      ["/#/runs/edges-64/trace", "请求 Trace"],
      ["/#/runs/edges-64/diagnostics", "监控与诊断"],
      ["/docs", "Docs"],
    ]) {
      await test.step(path, async () => {
        await page.goto(path);
        await expect(title).toHaveText(name);
        await expect(back).toBeVisible();
        await expect(
          page.getByText("正在加载页面…", { exact: true }),
        ).toHaveCount(0);
        await expect(page.locator("h1")).toHaveCount(1);
        expect(await appearance()).toEqual(reference);
        await page.keyboard.press("Tab");
        await back.focus();
        await expect(back).toBeFocused();
        expect(
          await back.evaluate((el) => getComputedStyle(el).outlineStyle),
        ).toBe("solid");
        await page.keyboard.press("Enter");
        await expect(page).toHaveURL(
          path.startsWith("/#/runs/") ? /#\/runs$/ : /#\/dashboard$/,
        );
      });
    }
  });
}

test("Platform dashboard docs preserve the workbench subpath", async ({
  page,
}) => {
  await page.goto("/tools/#/dashboard");
  await page.getByRole("link", { name: "Docs", exact: true }).click();
  await expect(page).toHaveURL(/\/tools\/docs$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Docs");
  await expect(
    page.getByRole("heading", { level: 2, name: /工具高性能/ }),
  ).toContainText("工具高性能");
  await page.getByRole("link", { name: "兼容数据集", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "兼容数据集", exact: true }),
  ).toBeVisible();
  const descriptionOffsets = await page
    .locator(".doc-dataset-list a > span")
    .evaluateAll((descriptions) =>
      descriptions.map(
        (description) => description.getBoundingClientRect().left,
      ),
    );
  expect(descriptionOffsets).toHaveLength(57);
  expect(
    Math.max(...descriptionOffsets) - Math.min(...descriptionOffsets),
  ).toBeLessThan(1);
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
  await expect(
    page.getByText("8,792 个 Session · 8,792 个请求", { exact: false }),
  ).toBeVisible();
  const example = page.getByRole("region", { name: "可运行场景 YAML" });
  const yaml = example.getByRole("region", { name: "场景 YAML" });
  await expect(yaml).toContainText('base_url: "<| STR |>"');
  await expect(yaml).toContainText("group: dataset");
  await expect(yaml).toContainText("gsm8k");
  await expect(
    example.getByRole("button", { name: "导入场景" }),
  ).toBeDisabled();
  await expect(example).toContainText("只读");
  const downloaded = page.waitForEvent("download");
  await example.getByRole("link", { name: "下载 YAML" }).click();
  const download = await downloaded;
  expect(download.suggestedFilename()).toBe("01-fixed-concurrency.yaml");
  expect(await readFile(await download.path(), "utf8")).toBe(
    await yaml.textContent(),
  );
  await expect(page.getByRole("heading", { name: "输入与适配" })).toBeVisible();
  await expect(page).toHaveURL(/\/tools\/docs\?dataset=gsm8k$/);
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
  await expect(second.getByRole("cell").last()).toContainText("+305");
  await expect(second.getByRole("cell").last()).toContainText(
    "P95 +828 · 27,756 个会话",
  );
  await page.goto("/tools/docs?dataset=agentx");
  await expect(page.getByRole("link", { name: "准备 YAML" })).toHaveAttribute(
    "href",
    "./docs?page=examples%2Fagentx-prepare.yaml",
  );
  await expect(
    page.getByRole("region", { name: "场景 YAML", exact: true }),
  ).toContainText("data.parquet");
  await page.getByRole("link", { name: "离线数据准备" }).click();
  await expect(
    page.getByRole("heading", { name: "离线负载", exact: true }),
  ).toBeVisible();
  await page.getByRole("link", { name: "返回首页" }).click();
  await expect(page).toHaveURL(/\/tools\/#\/dashboard$/);
});

test("the local docs site keeps its navigation and search on the workbench origin", async ({
  page,
  baseURL,
}) => {
  const origin = new URL(baseURL!).origin;
  await page.route("**/*", (route) =>
    new URL(route.request().url()).origin === origin
      ? route.continue()
      : route.abort(),
  );
  await page.goto("/tools/docs");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Docs");
  await expect(
    page.getByRole("heading", { level: 2, name: /测试结果准确/ }),
  ).toBeVisible();
  await expect(page.locator('a[href*="#/roadmap"]')).toHaveCount(0);
  await page.getByRole("button", { name: "搜索文档" }).click();
  const search = page.getByRole("dialog");
  await search.getByRole("searchbox").fill("sharegpt");
  await search.getByRole("link", { name: /^sharegpt /i }).click();
  await expect(page).toHaveURL(/\/tools\/docs\?dataset=sharegpt$/);
  await expect(
    page.getByRole("heading", { name: "sharegpt", exact: true }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Docs", exact: true }).click();
  await expect(page).toHaveURL(/\/tools\/docs$/);
  await page.getByRole("link", { name: "完整配置与命令" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(
    "完整配置与启动命令",
  );
  const downloaded = page.waitForEvent("download");
  await page
    .getByRole("link", {
      name: "下载 01-sweep-single-openqa.yaml",
      exact: true,
    })
    .click();
  const template = await downloaded;
  expect(template.suggestedFilename()).toBe("01-sweep-single-openqa.yaml");
  expect(await readFile(await template.path(), "utf8")).toBe(
    await readFile(
      new URL(
        "../../../examples/workbench/01-sweep-single-openqa.yaml",
        import.meta.url,
      ),
      "utf8",
    ),
  );
  await page.getByRole("link", { name: "指标与测量", exact: true }).click();
  const schema = await readFile(
    new URL(
      "../../../perf_benchmark/plugins/saver/sqlite/schema.py",
      import.meta.url,
    ),
    "utf8",
  );
  const contract = schema.match(/^MEASUREMENT_CONTRACT = "([^"]+)"$/m)![1];
  const schemaVersion = schema.match(/^ARTIFACT_SCHEMA_VERSION = (\d+)$/m)![1];
  await expect(page.locator("main")).toContainText(contract);
  await expect(page.locator("main")).toContainText(
    `SQLite schema 为 ${schemaVersion}`,
  );
  await expect(page.locator("main")).toContainText("steady_occupancy");
  await page.getByRole("link", { name: "可观测性指南" }).click();
  const images = page.locator("main figure img");
  await expect(images).toHaveCount(3);
  for (const image of await images.all()) {
    await image.scrollIntoViewIfNeeded();
    await expect
      .poll(() =>
        image.evaluate((element) => (element as HTMLImageElement).naturalWidth),
      )
      .toBeGreaterThan(0);
  }
  await page.getByRole("link", { name: "放大工作台 Run 结果总览截图" }).click();
  await expect(
    page.getByRole("dialog", { name: "工作台 · Run 结果总览" }),
  ).toBeVisible();
});

test("Platform dashboard docs explain metrics and statistics by metric code", async ({
  page,
}) => {
  await page.goto("/tools/docs?page=docs%2Fsite%2Fmetrics.md");
  const article = page.getByRole("main");
  await expect(
    article.getByRole("row", { name: /steady_strip_10pct/ }),
  ).toContainText("floor(稳定区间长度 × 0.1)");
  await article
    .getByRole("link", { name: "指标计算公式", exact: true })
    .click();
  await expect(
    article.getByRole("row", { name: /首个输出耗时（TTFT） ttft/ }),
  ).toContainText("F − S");

  await page.getByRole("button", { name: "搜索文档" }).click();
  const search = page.getByRole("dialog");
  await search.getByRole("searchbox").fill("workload_completion_per_gpu");
  await search.getByRole("link", { name: /^指标计算公式/ }).click();
  await expect(
    article.getByRole("row", { name: /workload_completion_per_gpu/ }),
  ).toContainText("workload_completion / gpu_count");

  const sidebar = page.getByRole("navigation", { name: "总目录" });
  await sidebar
    .getByRole("link", { name: "统计值计算公式", exact: true })
    .click();
  await expect(article.getByRole("row", { name: /^p90 / })).toContainText(
    "x(ceil(0.90 × n))",
  );
  await sidebar.getByRole("link", { name: "AgentX 回放指标公式" }).click();
  await expect(
    article.getByRole("row", { name: /agentx_request_itl/ }),
  ).toContainText("(O − 1)");
});

test("local docs render the master navigation and keep Markdown headings linkable", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/tools/docs?page=docs%2Findex.md");
  const sidebar = page.getByRole("navigation", { name: "总目录" });
  await expect(
    sidebar.getByRole("link", { name: "文档总目录", exact: true }),
  ).toHaveAttribute("aria-current", "page");
  await sidebar.getByRole("link", { name: "使用手册", exact: true }).click();
  await expect(page).toHaveURL(/\/tools\/docs\?page=docs%2Fuser-guide\.md$/);
  const toc = page.getByRole("navigation", { name: "本页目录" });
  const result = toc.getByRole("link", { name: "5. 查看结果", exact: true });
  await expect(result).toBeVisible();
  const subsection = "对比两次压测结果";
  const anchor = toc.getByRole("link", { name: subsection, exact: true });
  const href = await anchor.getAttribute("href");
  expect(decodeURIComponent(href!)).toBe("#对比两次压测结果");
  await anchor.click();
  expect(new URL(page.url()).hash).toBe(href);
  await expect(anchor).toHaveAttribute("aria-current", "location");
  const target = page.getByRole("heading", { name: subsection, level: 4 });
  await expect(target).toBeInViewport();
  await expect(toc).toHaveCSS("position", "sticky");
  expect((await toc.boundingBox())!.y).toBeCloseTo(94, 0);
  await page.reload();
  await expect(target).toBeInViewport();
  await expect(anchor).toHaveAttribute("aria-current", "location");
});

test("Platform dashboard dataset docs keep a single desktop table of contents", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/tools/docs?dataset=gsm8k");
  const sidebar = page.getByRole("navigation", { name: "总目录" });
  const datasetLink = sidebar.getByRole("link", { name: "gsm8k", exact: true });
  await expect(datasetLink).toBeVisible();
  await expect(datasetLink).toHaveAttribute("aria-current", "page");
  expect(
    await datasetLink.evaluate((link) => link.closest("details")?.open),
  ).toBe(true);
  await expect(
    page
      .getByRole("navigation", { name: "本页目录" })
      .getByRole("link", { name: "可运行场景 YAML", exact: true }),
  ).toBeVisible();
  await page.setViewportSize({ width: 1024, height: 768 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(page.locator(".doc-toc-inline")).toHaveCount(0);
  const toc = page.getByRole("navigation", { name: "本页目录" });
  await expect(toc).toHaveCount(1);
  await toc.getByRole("link", { name: "输入与适配", exact: true }).click();
  expect(decodeURIComponent(new URL(page.url()).hash)).toBe("#输入与适配");
  await expect(
    page.getByRole("heading", { name: "输入与适配" }),
  ).toBeInViewport();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth - innerWidth,
    ),
  ).toBeLessThanOrEqual(1);
});

test("local dataset docs import the previewed YAML and select the saved scenario", async ({
  page,
}) => {
  await page.goto("/control-test/docs?dataset=openai-responses");
  const example = page.getByRole("region", { name: "可运行场景 YAML" });
  const yaml = example.getByRole("region", { name: "场景 YAML" });
  await expect(yaml).toContainText("plugin: openai-responses");
  const upload = page.waitForResponse((response) =>
    response.url().endsWith("/control-test/api/control/upload"),
  );
  await example.getByRole("button", { name: "导入场景" }).click();
  const response = await upload;
  expect(response.ok()).toBe(true);
  expect(response.request().postDataJSON()).toEqual({
    name: "dataset-openai-responses.yaml",
    content: await yaml.textContent(),
  });
  await expect(page).toHaveURL(
    /\/control-test\/docs\?dataset=openai-responses$/,
  );
  await example.getByRole("link", { name: "使用此场景" }).click();
  await expect(page).toHaveURL(
    /\/control-test\/#\/control\?config=dataset-openai-responses\.yaml$/,
  );
  await expect(page.getByLabel("测试方法")).toHaveValue(
    "dataset-openai-responses.yaml",
  );
  await expect(page.getByLabel("服务地址")).toBeVisible();
  await expect(page.getByLabel("模型名称")).toBeVisible();
  await expect(page.getByLabel("数据集路径")).toBeVisible();
});

test("local dataset docs show the original YAML and open a modified workbench preset", async ({
  page,
}) => {
  const filename = "03-request-rate.yaml";
  const name = "preset:03-request-rate";
  const update = "/control-test/api/control/update-scenario";
  const original = await page.request.get(
    "/control-test/api/control/template",
    { params: { name } },
  );
  expect(original.ok()).toBe(true);
  const yaml = await original.text();
  const editedTitle = "ShareGPT 保存后的场景";
  const edited = await page.request.post(update, {
    data: { name, content: yaml.replace(/^name: .+/m, `name: ${editedTitle}`) },
  });
  expect(edited.ok()).toBe(true);
  const uploads: string[] = [];
  page.on("request", (request) => {
    if (request.url().endsWith("/control-test/api/control/upload"))
      uploads.push(request.url());
  });
  try {
    await page.goto("/control-test/docs?dataset=sharegpt");
    const example = page.getByRole("region", { name: "可运行场景 YAML" });
    await example.getByLabel("内置场景").selectOption(filename);
    await expect(
      example.getByRole("region", { name: "场景 YAML" }),
    ).toContainText("plugin: session-open-loop");
    expect(
      await example.getByRole("region", { name: "场景 YAML" }).textContent(),
    ).toBe(yaml);
    await expect(
      example.getByRole("button", { name: "导入场景" }),
    ).toBeEnabled();
    await example.getByRole("link", { name: "打开工作台场景" }).click();
    const config = page.getByLabel("测试方法");
    await expect(config).toHaveValue(name);
    await expect(config.locator("option:checked")).toHaveText(editedTitle);
    await expect(
      page.getByRole("link", { name: "前往数据集管理" }),
    ).toBeVisible();
    expect(uploads).toEqual([]);
  } finally {
    expect(
      (await page.request.post(update, { data: { name, content: yaml } })).ok(),
    ).toBe(true);
  }
});

test("local dataset docs can import the original YAML when a preset has been removed", async ({
  page,
}) => {
  const catalog = "**/control-test/api/control/configs";
  await page.route(catalog, (route) =>
    route.fulfill({ json: { configs: ["run.yaml"] } }),
  );
  await page.goto("/control-test/docs?dataset=sharegpt");
  const example = page.getByRole("region", { name: "可运行场景 YAML" });
  const filename = "03-request-rate.yaml";
  await example.getByLabel("内置场景").selectOption(filename);
  const yaml = example.getByRole("region", { name: "场景 YAML" });
  await expect(yaml).toContainText("plugin: session-open-loop");
  const uploaded = page.waitForResponse((response) =>
    response.url().endsWith("/control-test/api/control/upload"),
  );
  await example.getByRole("button", { name: "导入场景" }).click();
  const response = await uploaded;
  expect(response.ok()).toBe(true);
  expect(response.request().postDataJSON()).toEqual({
    name: `dataset-${filename}`,
    content: await yaml.textContent(),
  });
  await page.unroute(catalog);
  await example.getByRole("link", { name: "使用此场景" }).click();
  await expect(page.getByLabel("测试方法")).toHaveValue(`dataset-${filename}`);
});

test("local dataset docs render upstream Markdown on demand without leaving the page", async ({
  page,
}) => {
  let upstreamRequests = 0;
  await page.route(
    "https://huggingface.co/datasets/openai/gsm8k/raw/main/README.md",
    async (route) => {
      upstreamRequests++;
      await route.fulfill({
        headers: {
          "access-control-allow-origin": "*",
          "content-type": "text/markdown",
        },
        body: "---\nlicense: mit\n---\n\n## Upstream dataset\n\n[Unsafe](javascript:alert(1))\n\n<script>throw new Error('upstream script')</script>",
      });
    },
  );
  await page.goto("/tools/docs?dataset=gsm8k");
  await expect(page.getByRole("heading", { name: "输入与适配" })).toBeVisible();
  expect(upstreamRequests).toBe(0);
  await page.getByText("在本页查看上游 Markdown").click();
  await expect(
    page.getByRole("heading", { name: "Upstream dataset" }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "Unsafe" })).toHaveCount(0);
  await expect(page).toHaveURL(/\/tools\/docs\?dataset=gsm8k$/);
  expect(upstreamRequests).toBe(1);
});

for (const [width, height] of [
  [1440, 900],
  [1280, 800],
  [1024, 768],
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
