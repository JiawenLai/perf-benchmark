import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import TraceWaterfall, { type TraceInterval } from "../src/TraceWaterfall";

const item = (
  id: string,
  override: Partial<TraceInterval> = {},
): TraceInterval => ({
  id,
  turn_id: "turn",
  attempt: 1,
  phase: "first_output_wait",
  label: id,
  start: 1000,
  end: 1100,
  duration_ms: 100,
  request: "Trial 1 / Session 1 / Turn 1",
  status: "succeeded",
  source: "client_observed",
  ...override,
});

beforeEach(() => {
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(360);
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(740);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(740);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("Trace waterfall", () => {
  it("shares one time axis across Attempts and preserves exact narrow and zero intervals", () => {
    const { container } = render(
      <TraceWaterfall
        items={[
          item("完整", { end: 2000, duration_ms: 1000 }),
          item("短区间", {
            attempt: 2,
            start: 1999,
            end: 2000,
            duration_ms: 1,
          }),
          item("零区间", { attempt: 2, end: 1000, duration_ms: 0 }),
        ]}
      />,
    );
    const bar = (id: string) =>
      container.querySelector<HTMLElement>(
        `[data-interval-id="${id}"] .trace-waterfall-bar`,
      );
    expect(bar("完整")?.style.width).toBe("100%");
    expect(bar("短区间")?.style.width).toBe("0.1%");
    expect(bar("短区间")?.style.left).toBe("99.9%");
    expect(bar("零区间")).toBeNull();
    expect(
      container.querySelector(
        '[data-interval-id="零区间"] .trace-waterfall-instant',
      ),
    ).toBeTruthy();
    expect(
      screen.getByLabelText("相对首个区间的时间刻度").textContent,
    ).toContain("1,000.00 ms");
    expect(container.querySelector('input[type="range"]')).toBeNull();
    expect(screen.queryByRole("button", { name: /播放|回放/ })).toBeNull();
  });

  it("distinguishes diagnostic event intervals, unavailable detail and observed client time", () => {
    render(
      <TraceWaterfall
        items={[
          item("事件间隔", {
            phase: "output_interval",
            source: "diagnostic_trace",
            status: "failed",
          }),
          item("未取得细节", {
            phase: "output_unobserved",
            source: "diagnostic_trace",
            status: "cancelled",
          }),
          item("等待首输出"),
        ]}
      />,
    );
    fireEvent.click(
      screen.getByRole("button", { name: "查看 Attempt 1 · 事件间隔" }),
    );
    const detail = screen.getByLabelText("选中区间详情");
    expect(within(detail).getByText("诊断 Trace 事件")).toBeTruthy();
    expect(detail.textContent).toContain(
      "诊断输出事件间隔不等同于逐 token ITL",
    );
    expect(detail.textContent).toContain("失败");
    fireEvent.click(
      screen.getByRole("button", { name: "查看 Attempt 1 · 未取得细节" }),
    );
    expect(detail.textContent).toContain("不代表请求或输出丢失");
    expect(detail.textContent).toContain("已取消");
    fireEvent.click(
      screen.getByRole("button", { name: "查看 Attempt 1 · 等待首输出" }),
    );
    expect(within(detail).getByText("客户端接收观测")).toBeTruthy();
    expect(detail.textContent).toContain(
      "不直接表示服务端排队、GPU prefill 或 decode",
    );
  });

  it("keeps selection and collapsed Attempts when refreshed facts arrive", () => {
    const items = [item("一"), item("二", { attempt: 2 })];
    const view = render(<TraceWaterfall items={items} />);
    fireEvent.click(
      screen.getByRole("button", { name: "Attempt 1 · 1 个区间" }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "查看 Attempt 2 · 二" }),
    );
    view.rerender(
      <TraceWaterfall
        items={[
          ...items.map((row) => ({ ...row, duration_ms: 120 })),
          item("三", { attempt: 2, start: 1100, end: 1120, duration_ms: 20 }),
        ]}
      />,
    );
    expect(
      screen
        .getByRole("button", { name: "Attempt 1 · 1 个区间" })
        .getAttribute("aria-expanded"),
    ).toBe("false");
    expect(
      screen.queryByRole("button", { name: "查看 Attempt 1 · 一" }),
    ).toBeNull();
    expect(
      screen
        .getByRole("button", { name: "查看 Attempt 2 · 二" })
        .getAttribute("aria-pressed"),
    ).toBe("true");
    expect(screen.getByLabelText("选中区间详情").textContent).toContain(
      "120.00 ms",
    );
    fireEvent.click(screen.getByRole("button", { name: "关闭区间详情" }));
    expect(screen.queryByLabelText("选中区间详情")).toBeNull();
  });

  it("supports keyboard selection and left/right disclosure", () => {
    const view = render(<TraceWaterfall items={[item("一"), item("二")]} />);
    const attempt = screen.getByRole("button", {
      name: "Attempt 1 · 2 个区间",
    });
    fireEvent.keyDown(attempt, { key: "ArrowLeft" });
    expect(attempt.getAttribute("aria-expanded")).toBe("false");
    fireEvent.keyDown(attempt, { key: "ArrowRight" });
    expect(attempt.getAttribute("aria-expanded")).toBe("true");
    fireEvent.keyDown(attempt, { key: "ArrowDown" });
    const first = screen.getByRole("button", { name: "查看 Attempt 1 · 一" });
    expect(first.getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement).toBe(first);
    fireEvent.keyDown(first, { key: "End" });
    expect(
      screen
        .getByRole("button", { name: "查看 Attempt 1 · 二" })
        .getAttribute("aria-pressed"),
    ).toBe("true");
    fireEvent.keyDown(
      screen.getByRole("button", { name: "查看 Attempt 1 · 二" }),
      { key: "Home" },
    );
    expect(document.activeElement).toBe(attempt);
    const close = screen.getByRole("button", { name: "关闭区间详情" });
    close.focus();
    view.rerender(<TraceWaterfall items={[item("一"), item("二")]} />);
    expect(document.activeElement).toBe(close);
  });

  it("virtualizes ten thousand intervals and renders later rows after scrolling", async () => {
    const items = Array.from({ length: 10_000 }, (_, index) =>
      item(`区间 ${index}`, {
        phase: "output_interval",
        source: "diagnostic_trace",
        start: 1000 + index,
        end: 1001 + index,
        duration_ms: 1,
      }),
    );
    const { container } = render(<TraceWaterfall items={items} />);
    expect(screen.getAllByTestId("trace-waterfall-row").length).toBeLessThan(
      40,
    );
    expect(
      screen.queryByRole("button", { name: "查看 Attempt 1 · 区间 9999" }),
    ).toBeNull();
    const viewport = screen.getByTestId("trace-waterfall-viewport");
    Object.defineProperty(viewport, "scrollTop", {
      configurable: true,
      value: 9995 * 38,
      writable: true,
    });
    fireEvent.scroll(viewport);
    await waitFor(() =>
      expect(
        container.querySelector('[data-interval-id="区间 9999"]'),
      ).toBeTruthy(),
    );
    expect(screen.getAllByTestId("trace-waterfall-row").length).toBeLessThan(
      40,
    );
    fireEvent.click(
      screen.getByRole("button", { name: "查看 Attempt 1 · 区间 9999" }),
    );
    expect(screen.getByLabelText("选中区间详情").textContent).toContain(
      "区间 9999",
    );
  });
});
