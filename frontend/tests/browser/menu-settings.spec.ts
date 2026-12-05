import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

test("Menu settings save independent scene and result layouts, persist and render", async ({
  page,
}) => {
  await page.goto("/#/settings");
  await page.getByRole("combobox", { name: "每页行数" }).selectOption("1");
  await page
    .getByRole("combobox", { name: "列数", exact: true })
    .selectOption("1");
  await page.getByRole("checkbox", { name: "负载过程", exact: true }).uncheck();
  await page.getByRole("checkbox", { name: "负载明细", exact: true }).uncheck();
  await page.getByRole("checkbox", { name: "P95 分位值", exact: true }).check();
  await page
    .getByRole("checkbox", { name: "算术平均值", exact: true })
    .uncheck();
  await page
    .getByRole("checkbox", { name: "P90 分位值", exact: true })
    .uncheck();
  await page.getByRole("button", { name: "保存设置" }).click();
  await expect(page.getByText("当前设置已应用", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "保存设置" })).toBeDisabled();
  await page.reload();
  await expect(page.getByRole("combobox", { name: "每页行数" })).toHaveValue(
    "1",
  );
  await page
    .getByRole("combobox", { name: "配置视图" })
    .selectOption("results");
  await expect(page.getByRole("combobox", { name: "每页行数" })).toHaveValue(
    "4",
  );
  await page.getByRole("combobox", { name: "每页行数" }).selectOption("1");
  await page
    .getByRole("combobox", { name: "列数", exact: true })
    .selectOption("1");
  await page.getByRole("button", { name: "保存设置" }).click();
  const tasks = await (await page.request.get("/api/runs?page_size=6")).json();
  const id =
    tasks.items.find((r: { status: string }) => r.status === "succeeded")?.id ??
    tasks.items[0].id;
  await page.goto(`/#/runs/${id}/results`);
  const layout = page.getByRole("region", { name: "结果图表布局" });
  await expect(layout.locator(".result-chart-card")).toHaveCount(1);
  await layout.getByRole("button", { name: "下一页图表" }).click();
  await expect(
    layout.getByRole("heading", { name: "Token 吞吐", exact: true }),
  ).toBeVisible();
  await page.goto(`/#/runs/${id}?panel=scene`);
  const scene = page.getByRole("region", { name: "现场图表布局" });
  await expect(scene.locator(".configured-chart-grid > *")).toHaveCount(1);
  await expect(scene.getByRole("button", { name: "下一页图表" })).toBeEnabled();
  await expect(
    page.getByRole("combobox", { name: "监控分布曲线" }),
  ).toHaveValue("p95");
});

test("Menu settings uploads consecutive validated YAML files into the launch catalog", async ({
  page,
}) => {
  const settings = await (await page.request.get("/api/workbench")).json();
  test.skip(
    !settings.control_enabled,
    "Read-only fixture; upload is covered against the enabled demo server.",
  );
  await page.goto("/#/settings");
  await page.getByRole("tab", { name: "场景管理", exact: true }).click();
  const content = readFileSync(
    "../examples/quickstart-openai.yaml",
    "utf8",
  ).replace(/api_keys:\s*\n\s*- env: PERF_TARGET_API_KEY/, "api_keys: []");
  const timestamp = Date.now();
  const files = [
    { name: `browser-scenario-${timestamp}-first.yaml`, content },
    {
      name: `browser-scenario-${timestamp}-second.yaml`,
      content: `${content}\n# Second consecutive upload\n`,
    },
  ];
  const input = page.getByLabel("场景 YAML", { exact: true });
  const upload = page.getByRole("button", { name: "校验并上传" });
  for (const file of files) {
    await input.setInputFiles({
      name: file.name,
      mimeType: "application/yaml",
      buffer: Buffer.from(file.content),
    });
    await expect
      .poll(() =>
        input.evaluate((element: HTMLInputElement) =>
          Array.from(element.files ?? [], (selected) => selected.name),
        ),
      )
      .toEqual([file.name]);
    await expect(upload).toBeEnabled();
    const submitted = page.waitForRequest(
      (request) =>
        request.method() === "POST" &&
        new URL(request.url()).pathname === "/api/control/upload",
    );
    await upload.click();
    expect((await submitted).postDataJSON()).toEqual(file);
    await expect(
      page.getByRole("status", { name: "场景导入完成", exact: true }),
    ).toContainText(`已导入 ${file.name}`);
    await expect(input).toHaveValue("");
    await expect(upload).toBeDisabled();
  }
  const name = files[1].name;
  await page.getByRole("link", { name: "返回首页", exact: true }).click();
  await page
    .getByRole("region", { name: "功能入口", exact: true })
    .getByRole("link", { name: "开始测试", exact: true })
    .click();
  await page.getByRole("combobox", { name: "测试方法" }).selectOption(name);
  await expect(page.getByRole("combobox", { name: "测试方法" })).toHaveValue(
    name,
  );
  await expect(
    page.getByRole("button", { name: "启动测试", exact: true }),
  ).toBeEnabled();
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain(
    "pipeline",
  );
});
