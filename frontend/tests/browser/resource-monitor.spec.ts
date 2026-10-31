import { expect, test } from "@playwright/test";
import type { MonitorDocument } from "../../src/DeskDiagnostics";

test("resource monitoring preserves source identity, gaps and stale evidence", async ({
  page,
}, testInfo) => {
  const from = Date.now() - 60_000;
  const times = Array.from({ length: 7 }, (_, index) => from + index * 10_000);
  const monitorFixture: MonitorDocument = {
    from_ms: from,
    to_ms: times[6],
    step_ms: 10_000,
    evaluation_count: 7,
    items: [
      { group: "service", name: "推理服务", state: "no_samples", series: [] },
      {
        group: "gpu",
        name: "GPU",
        state: "available",
        series: ["host-a:9400", "host-b:9400"].map((instance, index) => {
          const values = index
            ? [null, 70, 80, 80, null, null, null]
            : [null, 10, null, 20, 0, null, 0];
          const labels: Record<string, string> = {
            instance,
            gpu: "0",
            ...(index ? {} : { UUID: "GPU-a" }),
          };
          return {
            series_id: instance,
            metric: "DCGM_FI_DEV_GPU_UTIL",
            name: "GPU 利用率",
            unit: "%",
            labels,
            identity: { ...labels, __name__: "DCGM_FI_DEV_GPU_UTIL" },
            value: index ? null : 0,
            state: index ? "stale" : "fresh",
            reason: index ? "stale" : null,
            sample_time_basis: "prometheus_sample",
            max_age_ms: 15_000,
            last_observation: {
              value: index ? 80 : 0,
              sample_at_ms: times[index ? 2 : 6],
              evaluated_at_ms: times[6],
            },
            points: times.map((at, position) => ({
              evaluated_at_ms: at,
              sample_at_ms:
                index && position >= 2
                  ? times[2]
                  : values[position] === null
                    ? null
                    : at,
              value: values[position],
              availability:
                values[position] === null ? "unavailable" : "available",
              reason:
                values[position] === null
                  ? index && position > 2
                    ? "stale"
                    : "missing"
                  : null,
              state:
                values[position] === null
                  ? index && position > 2
                    ? "stale"
                    : "unknown"
                  : "fresh",
            })),
          };
        }),
      },
      { group: "client", name: "工具自身", state: "no_samples", series: [] },
    ],
  };
  let failed = false;
  await page.route("**/api/runs/edges-64/monitor?*", (route) =>
    route.fulfill({
      status: failed ? 503 : 200,
      contentType: "application/json",
      body: JSON.stringify(
        failed ? { error: "monitor unavailable" } : monitorFixture,
      ),
    }),
  );
  await page.goto("/#/runs/edges-64?panel=scene&from=0&to=now");
  await page.getByText("请求与资源诊断", { exact: true }).click();
  const gpu = page.getByRole("region", { name: "GPU监控", exact: true });
  await gpu.scrollIntoViewIfNeeded();
  const rows = gpu.locator(".desk-resource-row");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toContainText("host-a:9400 · GPU 0");
  await expect(rows.nth(1)).toContainText("host-b:9400 · GPU 0");
  await expect(rows.nth(0).locator("strong")).toHaveText("0 %");
  await expect(rows.nth(1).locator("strong")).toHaveText("—");
  await expect(rows.nth(1)).toContainText("样本已过期；上次观测 80 %");
  await expect(rows.nth(0).locator("svg")).toHaveAttribute(
    "aria-label",
    /可用查询点 4\/7/,
  );
  await expect(rows.nth(0).locator("polyline")).toHaveCount(1);
  await expect(rows.nth(0).locator("circle")).toHaveCount(3);
  await expect(rows.nth(0).locator("circle").last()).toHaveAttribute(
    "cx",
    "117",
  );
  for (const [name, width, height] of [["desktop", 1440, 1000]] as const) {
    await page.setViewportSize({ width, height });
    await gpu.scrollIntoViewIfNeeded();
    await expect
      .poll(() =>
        page.evaluate(
          () => document.documentElement.scrollWidth - window.innerWidth,
        ),
      )
      .toBeLessThanOrEqual(1);
    await gpu.screenshot({
      path: testInfo.outputPath(`resource-monitor-${name}.png`),
    });
  }
  failed = true;
  const refresh = page.getByRole("button", { name: "刷新", exact: true });
  await refresh.focus();
  // Refresh only reads visible observers. Keep the cards in view while
  // activating the focused button so this actually issues a monitor request.
  await gpu.scrollIntoViewIfNeeded();
  await expect(gpu).toBeInViewport();
  await expect(refresh).toBeFocused();
  const failure = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname.endsWith("/monitor") &&
      response.status() === 503,
  );
  await page.keyboard.press("Enter");
  await failure;
  await expect(rows).toHaveCount(0);
  await expect(gpu.locator("svg")).toHaveCount(0);
  await expect(page.getByText(/^最后成功查询：/)).toBeVisible();
});
