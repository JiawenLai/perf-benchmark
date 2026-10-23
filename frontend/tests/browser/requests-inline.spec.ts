import {
  expect,
  test,
  type APIRequestContext,
  type Page,
} from "@playwright/test";

type Row = Record<string, unknown>;
type ApiDocument = Record<string, unknown> & { items: Row[]; total?: number };
const runPath = "/api/runs/edges-64";
const defaultScope = { trial: "edges-64:trial", from: "0", to: "now" };

async function readDocument(
  request: APIRequestContext,
  operation: string,
  query: Record<string, string> = {},
) {
  const response = await request.get(
    `${runPath}/${operation}?${new URLSearchParams(query)}`,
  );
  expect(response.ok()).toBe(true);
  return (await response.json()) as ApiDocument;
}

function requestsUrl(query: Record<string, string> = {}) {
  return `/#/runs/edges-64/requests?${new URLSearchParams({ ...defaultScope, ...query })}`;
}

function summaryRow(page: Page, turnId: string) {
  return page.locator(
    `[data-testid="request-summary-row"][data-turn-id=${JSON.stringify(turnId)}]`,
  );
}

function requestDetail(page: Page, turnId: string) {
  return page.getByRole("region", { name: `请求详情 ${turnId}`, exact: true });
}

function expandButton(page: Page, turnId: string) {
  return page.getByRole("button", {
    name: `展开请求详情 ${turnId}`,
    exact: true,
  });
}

async function assertInlineAndInViewport(page: Page, turnId: string) {
  const detailRow = page.getByTestId("request-detail-row");
  await expect(detailRow).toHaveCount(1);
  await expect(detailRow).toHaveAttribute("data-turn-id", turnId);
  expect(
    await detailRow.evaluate(
      (element) =>
        (element.previousElementSibling as HTMLElement | null)?.dataset.turnId,
    ),
  ).toBe(turnId);
  const detail = requestDetail(page, turnId);
  await expect(detail).toBeVisible();
  // Visibility alone ignores viewport clipping; verify the expansion actually
  // reveals its heading, including clearance from the sticky table header.
  const heading = detail.getByRole("heading", {
    name: "请求详情",
    exact: true,
  });
  await expect
    .poll(() =>
      heading.evaluate((element) => {
        const rect = element.getBoundingClientRect();
        const hit = document.elementFromPoint(
          rect.left + Math.min(rect.width / 2, 40),
          rect.top + rect.height / 2,
        );
        return {
          top: rect.top,
          bottom: rect.bottom,
          inViewport: rect.top >= 0 && rect.bottom <= innerHeight,
          unobscured: !!hit && element.contains(hit),
        };
      }),
    )
    .toMatchObject({ inViewport: true, unobscured: true });
}

async function assertMetricUnits(page: Page, row: Row) {
  const summary = summaryRow(page, String(row.turn_id));
  for (const metric of ["ttft", "tpot", "e2e"]) {
    expect(typeof row[metric]).toBe("number");
    const value = new Intl.NumberFormat("zh-CN", {
      maximumSignificantDigits: 6,
    }).format(Number(row[metric]));
    await expect(
      summary.locator(`[data-metric="${metric}"] strong`),
    ).toHaveText(`${value} ${String(row[`${metric}_unit`])}`);
  }
}

for (const width of [1440, 390]) {
  test(`Requests inline ${width}px keeps detail nearby, units, keyboard focus and history`, async ({
    page,
    request,
  }, testInfo) => {
    const fixture = await readDocument(request, "requests", {
      ...defaultScope,
      page_size: "50",
    });
    const [first, second] = fixture.items;
    const firstId = String(first.turn_id),
      secondId = String(second.turn_id);
    expect({
      ttft: first.ttft,
      ttft_unit: first.ttft_unit,
      tpot: first.tpot,
      tpot_unit: first.tpot_unit,
      e2e: first.e2e,
      e2e_unit: first.e2e_unit,
    }).toEqual({
      ttft: 0.05,
      ttft_unit: "s",
      tpot: 50,
      tpot_unit: "ms",
      e2e: 0.2,
      e2e_unit: "s",
    });
    await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(requestsUrl());
    await expect(page.getByTestId("request-summary-row")).toHaveCount(
      fixture.items.length,
    );
    const requestTable = page.getByRole("table", {
      name: "请求",
      exact: true,
    });
    await expect(requestTable).toHaveCount(1);
    await expect(requestTable.getByRole("columnheader")).toHaveCount(6);
    await expect(requestTable.getByRole("row")).toHaveCount(
      fixture.items.length + 1,
    );
    await assertMetricUnits(page, first);
    const unavailable = fixture.items.find(
      (row) => row.ttft === null && typeof row.ttft_reason === "string",
    )!;
    expect(unavailable).toBeTruthy();
    const unavailableMetric = summaryRow(
      page,
      String(unavailable.turn_id),
    ).locator('[data-metric="ttft"]');
    await expect(unavailableMetric).toContainText("不可用");
    await expect(unavailableMetric.locator("strong")).toHaveCount(0);
    await expect(unavailableMetric.locator("small")).toHaveAttribute(
      "title",
      String(unavailable.ttft_reason),
    );

    const firstButton = expandButton(page, firstId);
    // Move vertically only. Scrolling the button into view would silently
    // scroll an old horizontal table and hide a mobile discoverability defect.
    const rowLayout = await summaryRow(page, firstId).evaluate((element) => {
      window.scrollBy({
        top: element.getBoundingClientRect().top - innerHeight / 3,
        left: 0,
        behavior: "instant",
      });
      const overflowingAncestors: string[] = [];
      for (
        let node = element.parentElement;
        node && node !== document.body;
        node = node.parentElement
      ) {
        if (
          /(auto|scroll)/.test(getComputedStyle(node).overflowX) &&
          node.scrollWidth > node.clientWidth + 1
        )
          overflowingAncestors.push(node.className);
      }
      return {
        width: element.clientWidth,
        scrollWidth: element.scrollWidth,
        overflowingAncestors,
      };
    });
    if (width === 390) {
      // Begin with the trigger fully visible near the bottom. The product must
      // reveal the opened detail; locator auto-scrolling must not mask this.
      await firstButton.evaluate((element) => {
        window.scrollBy({
          top: element.getBoundingClientRect().bottom - (innerHeight - 12),
          left: 0,
          behavior: "instant",
        });
      });
    }
    const buttonBounds = await firstButton.boundingBox();
    expect(buttonBounds).not.toBeNull();
    expect(buttonBounds!.x).toBeGreaterThanOrEqual(0);
    expect(buttonBounds!.x + buttonBounds!.width).toBeLessThanOrEqual(
      width + 1,
    );
    if (width === 390) {
      expect(buttonBounds!.y).toBeGreaterThan(844 * 0.6);
      expect(buttonBounds!.y + buttonBounds!.height).toBeLessThanOrEqual(844);
      expect(rowLayout.scrollWidth).toBeLessThanOrEqual(rowLayout.width + 1);
      expect(rowLayout.overflowingAncestors).toEqual([]);
    }
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth + 1,
      ),
    ).toBe(true);

    await firstButton.focus();
    await page.keyboard.press("Enter");
    await assertInlineAndInViewport(page, firstId);
    if (width === 390) {
      const metricsTable = requestDetail(page, firstId).getByRole("table", {
        name: "请求指标",
        exact: true,
      });
      await expect(metricsTable).toBeVisible();
      const metricsLayout = await metricsTable.evaluate((element) => {
        const scroller = element.closest<HTMLElement>(".table-scroll");
        if (!scroller)
          throw new Error("Request metrics need a local table scroller");
        const tableRect = element.getBoundingClientRect();
        const scrollRect = scroller.getBoundingClientRect();
        const previousLeft = scroller.scrollLeft;
        scroller.scrollLeft = scroller.scrollWidth - scroller.clientWidth;
        const reachableScrollLeft = scroller.scrollLeft;
        scroller.scrollLeft = previousLeft;
        return {
          tableWidth: tableRect.width,
          firstColumnWidth: element
            .querySelector("tbody tr td")
            ?.getBoundingClientRect().width,
          scrollerWidth: scroller.clientWidth,
          scrollWidth: scroller.scrollWidth,
          overflowX: getComputedStyle(scroller).overflowX,
          left: scrollRect.left,
          right: scrollRect.right,
          reachableScrollLeft,
          pageWidth: document.documentElement.scrollWidth,
        };
      });
      expect(metricsLayout.tableWidth).toBeGreaterThanOrEqual(600);
      expect(metricsLayout.firstColumnWidth).toBeGreaterThanOrEqual(100);
      expect(metricsLayout.scrollWidth).toBeGreaterThan(
        metricsLayout.scrollerWidth,
      );
      expect(metricsLayout.overflowX).toMatch(/^(auto|scroll)$/);
      expect(metricsLayout.reachableScrollLeft).toBeGreaterThan(0);
      expect(metricsLayout.left).toBeGreaterThanOrEqual(0);
      expect(metricsLayout.right).toBeLessThanOrEqual(width + 1);
      expect(metricsLayout.pageWidth).toBeLessThanOrEqual(width + 1);
    }
    expect(
      new URLSearchParams(page.url().split("?")[1]).get("selected_turn"),
    ).toBe(firstId);
    await requestDetail(page, firstId)
      .getByRole("button", { name: "关闭详情", exact: true })
      .click();
    await expect(page.getByTestId("request-detail-row")).toHaveCount(0);
    await expect(firstButton).toBeFocused();
    await page.keyboard.press("Space");
    await assertInlineAndInViewport(page, firstId);
    await expandButton(page, secondId).click();
    await assertInlineAndInViewport(page, secondId);
    await expect(requestDetail(page, firstId)).toHaveCount(0);
    await page.goBack();
    await assertInlineAndInViewport(page, firstId);
    await page.goForward();
    await assertInlineAndInViewport(page, secondId);
    await expect(summaryRow(page, firstId).getByRole("button")).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    await expect(
      summaryRow(page, secondId).getByRole("button"),
    ).toHaveAttribute("aria-expanded", "true");
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth + 1,
      ),
    ).toBe(true);
    const activeMotion = await page
      .getByRole("table", { name: "请求", exact: true })
      .evaluate(
        (element) =>
          element
            .getAnimations({ subtree: true })
            .filter((animation) => animation.playState === "running").length,
      );
    expect(activeMotion).toBe(0);
    await page.screenshot({
      path: testInfo.outputPath(`requests-inline-${width}.png`),
      fullPage: true,
    });
    expect(errors).toEqual([]);
  });
}

test("Requests inline pagination and filters retain scope and explain an off-page selection", async ({
  page,
  request,
}) => {
  const firstPage = await readDocument(request, "requests", {
    ...defaultScope,
    page_size: "50",
  });
  const selected = String(firstPage.items[0].turn_id);
  await page.goto(requestsUrl());
  await expandButton(page, selected).click();
  await assertInlineAndInViewport(page, selected);
  await page
    .getByRole("navigation", { name: "请求列表分页", exact: true })
    .getByRole("button", { name: "下一页", exact: true })
    .click();
  const offPage = page.getByRole("region", {
    name: "当前页外的所选请求",
    exact: true,
  });
  await expect(offPage).toContainText("所选请求不在当前分页或筛选结果中");
  await expect(requestDetail(page, selected)).toBeVisible();
  await expect(page.getByTestId("request-detail-row")).toHaveCount(0);
  let query = new URLSearchParams(page.url().split("?")[1]);
  expect(query.get("offset")).toBe("50");
  for (const [key, value] of Object.entries({
    ...defaultScope,
    selected_turn: selected,
  }))
    expect(query.get(key)).toBe(value);
  await page
    .getByRole("combobox", { name: "状态", exact: true })
    .selectOption("failed");
  await expect(offPage).toContainText("所选请求不在当前分页或筛选结果中");
  query = new URLSearchParams(page.url().split("?")[1]);
  expect(query.get("offset")).toBe("0");
  expect(query.get("status")).toBe("failed");
  for (const [key, value] of Object.entries({
    ...defaultScope,
    selected_turn: selected,
  }))
    expect(query.get(key)).toBe(value);
  const failedPage = await readDocument(request, "requests", {
    ...defaultScope,
    status: "failed",
    page_size: "50",
  });
  await expect(page.getByTestId("request-summary-row")).toHaveCount(
    failedPage.items.length,
  );
  await expect(
    page.getByTestId("request-summary-row").locator('.state[title="failed"]'),
  ).toHaveCount(failedPage.items.length);
  await offPage.getByRole("button", { name: "关闭详情", exact: true }).click();
  await expect(offPage).toHaveCount(0);
  expect(
    new URLSearchParams(page.url().split("?")[1]).has("selected_turn"),
  ).toBe(false);
  const back = await page
    .getByRole("link", { name: "← 返回工作台（保留筛选）", exact: true })
    .getAttribute("href");
  expect(new URLSearchParams(back!.split("?")[1]).get("status")).toBe("failed");
});

test("Requests inline deep link shows an existing selected request outside the current page", async ({
  page,
  request,
}, testInfo) => {
  const secondPage = await readDocument(request, "requests", {
    ...defaultScope,
    offset: "50",
    page_size: "50",
  });
  const selected = String(secondPage.items[0].turn_id);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(requestsUrl({ selected_turn: selected }));
  const offPage = page.getByRole("region", {
    name: "当前页外的所选请求",
    exact: true,
  });
  await expect(offPage).toContainText("所选请求不在当前分页或筛选结果中");
  await expect(requestDetail(page, selected)).toBeVisible();
  await expect(page.getByTestId("request-detail-row")).toHaveCount(0);
  await expect(page.getByRole("region", { name: /^请求详情 / })).toHaveCount(1);
  await page.screenshot({
    path: testInfo.outputPath("requests-inline-off-page-mobile.png"),
    fullPage: true,
  });
});

test("Requests inline mobile embedded trace hides other row groups without empty gaps", async ({
  page,
  request,
}, testInfo) => {
  const fixture = await readDocument(request, "requests", {
    ...defaultScope,
    page_size: "50",
  });
  const selected = String(fixture.items[0].turn_id);
  const detailDocument = await readDocument(request, "turn", {
    turn_id: selected,
  });
  testInfo.annotations.push({
    type: "synthetic-trace-link",
    description:
      "The real first Turn is given a synthetic valid Grafana route; its iframe is stubbed only to exercise the Requests embedded-trace layout.",
  });
  await page.route(
    (url) =>
      url.pathname === `${runPath}/turn` &&
      url.searchParams.get("turn_id") === selected,
    (route) =>
      route.fulfill({
        json: {
          ...detailDocument,
          items: detailDocument.items.map((row) => ({
            ...row,
            trace_url: "/d/perf-run?var-run=edges-64",
          })),
        },
      }),
  );
  await page.route(
    (url) => url.pathname === "/d/perf-run",
    (route) =>
      route.fulfill({
        contentType: "text/html",
        body: "<!doctype html><title>Synthetic trace layout fixture</title><p>Trace layout fixture</p>",
      }),
  );
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(requestsUrl());
  await expandButton(page, selected).click();
  await requestDetail(page, selected)
    .getByRole("button", { name: "查看请求链路", exact: true })
    .click();
  const returnButton = requestDetail(page, selected).getByRole("button", {
    name: "返回请求详情",
    exact: true,
  });
  await expect(returnButton).toBeVisible();
  const groups = page
    .getByRole("table", { name: "请求", exact: true })
    .locator(":scope > tbody");
  await expect(groups).toHaveCount(fixture.items.length);
  const groupLayout = await groups.evaluateAll((elements) =>
    elements.map((element) => ({
      turnId: element.querySelector<HTMLElement>(
        '[data-testid="request-summary-row"]',
      )?.dataset.turnId,
      hidden: (element as HTMLElement).hidden,
      height: element.getBoundingClientRect().height,
    })),
  );
  expect(groupLayout.find((group) => group.turnId === selected)?.hidden).toBe(
    false,
  );
  expect(
    groupLayout
      .filter((group) => group.turnId !== selected)
      .every((group) => group.hidden && group.height === 0),
  ).toBe(true);
  await returnButton.click();
  await expect(
    page
      .getByRole("table", { name: "请求", exact: true })
      .locator(":scope > thead")
      .getByRole("columnheader"),
  ).toHaveCount(6);
  await expect
    .poll(() =>
      groups.evaluateAll((elements) =>
        elements.every(
          (element) =>
            !(element as HTMLElement).hidden &&
            element.getBoundingClientRect().height > 0,
        ),
      ),
    )
    .toBe(true);
});

for (const [status, message] of [
  [404, "未找到这份测试结果"],
  [409, "测试结果的身份有冲突"],
  [410, "请求明细已超过七天保留期"],
] as const) {
  test(`Requests inline HTTP ${status} revokes previously displayed request facts`, async ({
    page,
    request,
  }, testInfo) => {
    testInfo.annotations.push({
      type: "synthetic-boundary",
      description: `Only the second Turn read returns HTTP ${status}; the previously displayed first Turn and request list come from the real fixture.`,
    });
    const fixture = await readDocument(request, "requests", {
      ...defaultScope,
      page_size: "50",
    });
    const first = String(fixture.items[0].turn_id),
      second = String(fixture.items[1].turn_id);
    await page.goto(requestsUrl());
    await expandButton(page, first).click();
    await expect(
      requestDetail(page, first).getByText(first, { exact: true }),
    ).toBeVisible();
    await page.route(
      (url) =>
        url.pathname === `${runPath}/turn` &&
        url.searchParams.get("turn_id") === second,
      (route) =>
        route.fulfill({
          status,
          json: { reason: `synthetic-boundary-${status}` },
        }),
    );
    await expandButton(page, second).click();
    await expect(
      page.getByRole("alert").filter({ hasText: message }).first(),
    ).toBeVisible();
    await expect(requestDetail(page, first)).toHaveCount(0);
    await expect(page.getByTestId("request-summary-row")).toHaveCount(0);
    await expect(page.getByTestId("request-detail-row")).toHaveCount(0);
    await expect(page.getByRole("region", { name: /^请求详情 / })).toHaveCount(
      0,
    );
    await page.screenshot({
      path: testInfo.outputPath(`requests-inline-error-${status}.png`),
      fullPage: true,
    });
  });
}

async function measureRequestsRound(page: Page) {
  return page
    .getByRole("table", { name: "请求", exact: true })
    .evaluate(async (element) => {
      const table = element as HTMLElement;
      const documentScroll = document.scrollingElement as HTMLElement;
      let scroller = table.parentElement;
      while (scroller && scroller !== document.body) {
        if (
          /(auto|scroll)/.test(getComputedStyle(scroller).overflowY) &&
          scroller.scrollHeight > scroller.clientHeight + 1
        )
          break;
        scroller = scroller.parentElement;
      }
      const scrollRoot =
        !scroller || scroller === document.body ? documentScroll : scroller;
      scrollRoot.scrollTop = 0;
      const summaries = [
        ...table.querySelectorAll<HTMLElement>(
          '[data-testid="request-summary-row"]',
        ),
      ];
      const startRows = summaries.length;
      const initialClip =
        scrollRoot === documentScroll
          ? { top: 0, bottom: innerHeight }
          : scrollRoot.getBoundingClientRect();
      const initiallyVisible = summaries.filter((row) => {
        const r = row.getBoundingClientRect();
        return (
          r.bottom > Math.max(0, initialClip.top) &&
          r.top < Math.min(innerHeight, initialClip.bottom)
        );
      }).length;
      const quantiles = (values: number[]) => {
        const sorted = [...values].sort((a, b) => a - b);
        const at = (p: number) =>
          sorted.length
            ? sorted[
                Math.min(sorted.length - 1, Math.ceil(sorted.length * p) - 1)
              ]
            : null;
        return {
          count: sorted.length,
          p50_ms: at(0.5),
          p95_ms: at(0.95),
          max_ms: sorted.at(-1) ?? null,
        };
      };
      const baseline: number[] = [];
      await new Promise<void>((resolve) => {
        let begin = 0,
          previous = 0;
        const frame = (now: number) => {
          if (!begin) begin = now;
          if (previous) baseline.push(now - previous);
          previous = now;
          if (now - begin < 600) requestAnimationFrame(frame);
          else resolve();
        };
        requestAnimationFrame(frame);
      });
      const frames: number[] = [],
        feedback: number[] = [],
        longTasks: number[] = [],
        scrollFeedback: number[] = [];
      const supported =
        PerformanceObserver.supportedEntryTypes.includes("longtask");
      const observer = supported
        ? new PerformanceObserver((entries) =>
            longTasks.push(
              ...entries.getEntries().map((entry) => entry.duration),
            ),
          )
        : null;
      observer?.observe({ type: "longtask" });
      let scrollAt: number | null = null;
      const onScroll = () => {
        if (scrollAt === null) scrollAt = performance.now();
      };
      const scrollTarget =
        scrollRoot === documentScroll ? document : scrollRoot;
      scrollTarget.addEventListener("scroll", onScroll, { passive: true });
      const actionTimes = [150, 450, 750, 1050, 1350, 1650, 1950, 2250];
      let actions = 0,
        completed = 0,
        maxDetailRows = 0,
        maxDomElements = 0;
      let pending: {
        button: HTMLButtonElement;
        expanded: string;
        started: number;
      } | null = null;
      const visibleButton = () => {
        const anchor = summaries[0]?.querySelector<HTMLButtonElement>(
          "button[aria-expanded]",
        );
        if (!anchor) return null;
        const buttonRect = anchor.getBoundingClientRect();
        const tableRect = table.getBoundingClientRect();
        const scrollRect =
          scrollRoot === documentScroll
            ? { top: 0, bottom: innerHeight }
            : scrollRoot.getBoundingClientRect();
        const top = Math.max(0, tableRect.top, scrollRect.top) + 4;
        const bottom =
          Math.min(innerHeight, tableRect.bottom, scrollRect.bottom) - 4;
        const x = Math.max(
          4,
          Math.min(innerWidth - 4, buttonRect.left + buttonRect.width / 2),
        );
        for (const fraction of [0.5, 0.3, 0.7, 0.15, 0.85]) {
          const row = document
            .elementFromPoint(x, top + (bottom - top) * fraction)
            ?.closest('[data-testid="request-summary-row"]');
          const button = row?.querySelector<HTMLButtonElement>(
            "button[aria-expanded]",
          );
          if (button && button.getAttribute("aria-expanded") !== "true")
            return button;
        }
        return null;
      };
      const begin = performance.now();
      await new Promise<void>((resolve) => {
        let previous = 0;
        const frame = (now: number) => {
          if (previous) frames.push(now - previous);
          previous = now;
          if (scrollAt !== null) {
            scrollFeedback.push(performance.now() - scrollAt);
            scrollAt = null;
          }
          if (
            pending &&
            pending.button.getAttribute("aria-expanded") === pending.expanded
          ) {
            feedback.push(performance.now() - pending.started);
            pending = null;
            completed++;
          }
          const elapsed = now - begin;
          if (!pending) {
            if (
              actions < actionTimes.length &&
              elapsed >= actionTimes[actions]
            ) {
              const closing = actions % 3 === 2;
              const button = closing
                ? table.querySelector<HTMLButtonElement>(
                    'button[aria-expanded="true"]',
                  )
                : visibleButton();
              if (button) {
                pending = {
                  button,
                  expanded: String(
                    button.getAttribute("aria-expanded") !== "true",
                  ),
                  started: performance.now(),
                };
                button.click();
                actions++;
              }
            }
            if (!pending) {
              const phase = (elapsed % 2600) / 1300;
              scrollRoot.scrollTop =
                (scrollRoot.scrollHeight - scrollRoot.clientHeight) *
                (phase <= 1 ? phase : 2 - phase);
            }
          }
          maxDetailRows = Math.max(
            maxDetailRows,
            table.querySelectorAll('[data-testid="request-detail-row"]').length,
          );
          if (frames.length % 30 === 0)
            maxDomElements = Math.max(
              maxDomElements,
              document.getElementsByTagName("*").length,
            );
          if (elapsed < 2600) requestAnimationFrame(frame);
          else resolve();
        };
        requestAnimationFrame(frame);
      });
      longTasks.push(
        ...(observer?.takeRecords().map((entry) => entry.duration) ?? []),
      );
      observer?.disconnect();
      scrollTarget.removeEventListener("scroll", onScroll);
      return {
        duration_ms: performance.now() - begin,
        summary_rows_in_dom: startRows,
        visible_summary_rows_at_start: initiallyVisible,
        final_summary_rows_in_dom: table.querySelectorAll(
          '[data-testid="request-summary-row"]',
        ).length,
        max_detail_rows: maxDetailRows,
        max_document_elements: maxDomElements,
        scrolling: scrollRoot === documentScroll ? "document" : "bounded-list",
        baseline_frames: quantiles(baseline),
        frames: quantiles(frames),
        action_feedback: quantiles(feedback),
        scroll_event_to_frame: quantiles(scrollFeedback),
        long_tasks_supported: supported,
        long_tasks: {
          count: longTasks.length,
          total_ms: longTasks.reduce((sum, value) => sum + value, 0),
          max_ms: Math.max(0, ...longTasks),
        },
        attempted_actions: actions,
        completed_actions: completed,
      };
    });
}

for (const synthetic of [false, true]) {
  test(`Requests inline rendering ${synthetic ? "1000 synthetic rows" : "real fixture page"} retains all three fixed rounds`, async ({
    page,
    request,
    browser,
  }, testInfo) => {
    test.setTimeout(90_000);
    const fixture = await readDocument(request, "requests", {
      ...defaultScope,
      page_size: "50",
    });
    const count = synthetic ? 1000 : fixture.items.length;
    const pageSize = synthetic ? "1000" : "50";
    if (synthetic) {
      const template = fixture.items[0];
      const originalId = String(template.turn_id);
      const [turn, attempts] = await Promise.all([
        readDocument(request, "turn", { turn_id: originalId }),
        readDocument(request, "attempts", {
          turn_id: originalId,
          offset: "0",
          page_size: "50",
        }),
      ]);
      const rows = Array.from({ length: count }, (_, index) => ({
        ...template,
        turn_id: `synthetic-request-${index + 1}`,
        request: `合成请求 ${index + 1}`,
      }));
      await page.route(
        (url) => url.pathname === `${runPath}/requests`,
        (route) =>
          route.fulfill({
            json: {
              ...fixture,
              items: rows,
              total: count,
              synthetic_rendering_fixture: true,
            },
          }),
      );
      for (const [operation, document] of [
        ["turn", turn],
        ["attempts", attempts],
      ] as const) {
        await page.route(
          (url) => url.pathname === `${runPath}/${operation}`,
          (route) => {
            const turnId = new URL(route.request().url()).searchParams.get(
              "turn_id",
            );
            return route.fulfill({
              json: {
                ...document,
                items: document.items.map((item) => ({
                  ...item,
                  turn_id: turnId,
                })),
                synthetic_rendering_fixture: true,
              },
            });
          },
        );
      }
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    const rounds = [];
    // Fixed before execution: real fixture page + 1000 synthetic rows, 3 rounds
    // each. Fresh documents reset URL selection, DOM and query caches. No
    // Playwright polling occurs inside the browser-local measurement window.
    for (let round = 1; round <= 3; round++) {
      await page.goto("about:blank");
      await page.goto(requestsUrl({ page_size: pageSize }));
      await expect(page.getByTestId("request-summary-row")).toHaveCount(count);
      await expect(page.getByTestId("request-detail-row")).toHaveCount(0);
      await page
        .getByRole("table", { name: "请求", exact: true })
        .scrollIntoViewIfNeeded();
      rounds.push({ round, ...(await measureRequestsRound(page)) });
    }
    const environment = await page.evaluate(() => ({
      user_agent: navigator.userAgent,
      hardware_concurrency: navigator.hardwareConcurrency,
      device_pixel_ratio: devicePixelRatio,
      viewport: { width: innerWidth, height: innerHeight },
    }));
    const reference = { frame_p95_ms: 33.4, action_feedback_p95_ms: 100 };
    const report = {
      kind: synthetic
        ? "synthetic-rendering-only"
        : "real-synthetic-browser-fixture",
      note: synthetic
        ? "1000 copies of a real fixture row preserve its metric values, units and status; identities and total cardinality are synthetic. Turn/Attempt payloads are cloned fixture data. No serving or backend scalability claim."
        : "Real HTTP/Metrics/SQLite fixture path. Counts come from returned items and rendered rows, not page_size or the number visible in a screenshot.",
      browser: browser.version(),
      environment,
      page_size_requested: Number(pageSize),
      request_count_returned: count,
      page_result_total: synthetic ? count : fixture.total,
      methodology: {
        round_reset:
          "Fresh document without selected_turn; initial fetch and rendering are outside the sampling window.",
        baseline:
          "600 ms idle RAF cadence, not calibrated display refresh rate.",
        active_window:
          "2600 ms scripted scroll and 8 open/switch/close actions. One selected detail is permitted.",
        latency:
          "Scripted button.click to subsequent RAF observing aria-expanded. Not physical input-to-screen latency or completion of a backend read.",
        scrolling:
          "Programmatic scroll event to RAF, not wheel/touch input-to-paint.",
        frames:
          "Main-thread RAF intervals, not compositor frame presentation or GPU FPS.",
        quantiles:
          "Nearest rank per round; eight action samples make p95 the slowest action.",
        thresholds:
          "60 Hz development-browser reference goals only; all rounds and overruns are retained.",
      },
      reference_goals: reference,
      rounds: rounds.map((round) => ({
        ...round,
        reference_met: {
          frames: (round.frames.p95_ms ?? Infinity) <= reference.frame_p95_ms,
          actions:
            (round.action_feedback.p95_ms ?? Infinity) <=
            reference.action_feedback_p95_ms,
        },
      })),
    };
    const label = synthetic ? "synthetic-1000" : "real-fixture";
    await testInfo.attach(`requests-inline-${label}-rendering.json`, {
      body: JSON.stringify(report, null, 2),
      contentType: "application/json",
    });
    console.log(
      "Requests inline fixed rendering rounds",
      JSON.stringify(report),
    );
    // Save every fixed round before evaluating behavior. Timing goals stay
    // informational; structural correctness is a deterministic assertion.
    for (const round of rounds) {
      expect(round.duration_ms).toBeGreaterThanOrEqual(2600);
      expect(round.summary_rows_in_dom).toBe(count);
      expect(round.final_summary_rows_in_dom).toBe(count);
      expect(round.max_detail_rows).toBeLessThanOrEqual(1);
      expect(round.completed_actions).toBe(8);
    }
  });
}
