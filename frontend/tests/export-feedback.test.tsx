import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Toaster, toast } from "sonner";
import D3Chart from "../src/D3Chart";
import MetricExplorer from "../src/MetricExplorer";

const createObjectURL = vi.fn((_blob: Blob) => "blob:export-test");
const revokeObjectURL = vi.fn();
let downloads: { filename: string; href: string }[];

beforeEach(() => {
  vi.useFakeTimers();
  downloads = [];
  vi.stubGlobal(
    "URL",
    class extends URL {
      static createObjectURL = createObjectURL;
      static revokeObjectURL = revokeObjectURL;
    },
  );
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    downloads.push({ filename: this.download, href: this.href });
  });
  createObjectURL.mockClear();
  revokeObjectURL.mockClear();
});

afterEach(() => {
  toast.dismiss();
  cleanup();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderExport(kind: "SVG" | "表格") {
  render(
    <>
      <Toaster />
      {kind === "SVG" ? (
        <D3Chart
          identity="export"
          title="延迟"
          series={[{ id: "p95", label: "P95", points: [{ x: 4, y: 200 }] }]}
        />
      ) : (
        <MetricExplorer
          rows={[
            {
              scope: "trial",
              scope_id: "a",
              metric: "ttft",
              statistic: "p95",
              unit: "s",
              value: 0.2,
              availability: "available",
            },
          ]}
          trials={[
            {
              trial_id: "a",
              name: "并发 4",
              status: "completed",
              load_profile: { target_concurrency: 4 },
            },
          ]}
          params={new URLSearchParams("columns=workload_rps:value,ttft:p95")}
          onChange={vi.fn()}
        />
      )}
    </>,
  );
  return screen.getByRole("button", {
    name: kind === "SVG" ? "导出 SVG" : "导出表格",
  });
}

async function readExport(blob: Blob) {
  vi.useRealTimers();
  try {
    return await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(reader.error);
      reader.readAsText(blob);
    });
  } finally {
    vi.useFakeTimers();
  }
}

it.each([
  ["SVG", "延迟.svg", "image/svg+xml"],
  ["表格", "trial-results.csv", "text/csv;charset=utf-8"],
] as const)(
  "reports %s download initiation only after the user exports and releases its URL",
  async (kind, filename, contentType) => {
    const button = renderExport(kind);
    expect(screen.queryByText(`已发起${kind}下载`)).toBeNull();
    fireEvent.click(button);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(screen.getByText(`已发起${kind}下载`)).toBeTruthy();
    expect(downloads).toEqual([{ filename, href: "blob:export-test" }]);
    const blob = createObjectURL.mock.calls[0][0] as Blob;
    expect(blob.type).toBe(contentType);
    expect(revokeObjectURL).not.toHaveBeenCalled();
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(revokeObjectURL).toHaveBeenCalledExactlyOnceWith("blob:export-test");
    const content = await readExport(blob);
    if (kind === "SVG") {
      expect(content).toContain('xmlns="http://www.w3.org/2000/svg"');
      expect(content).toContain('data-point-y="200"');
      expect(content).toContain("延迟");
      expect(content).toContain("P95");
    } else {
      expect(content).toBe(
        '"Trial","状态","目标并发（请求）","workload_rps:value","ttft:p95"\r\n' +
          '"并发 4","completed","4 requests","不可用：未记录此统计值","200 ms"',
      );
    }
  },
);

it.each(["SVG", "表格"] as const)(
  "exports the current %s view after a failed download and still releases every URL",
  async (kind) => {
    const button = renderExport(kind);
    vi.mocked(HTMLAnchorElement.prototype.click).mockImplementationOnce(() => {
      throw new Error("private request payload must not appear in feedback");
    });
    fireEvent.click(button);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(screen.getByText(`${kind}导出失败`)).toBeTruthy();
    expect(
      screen.getByText(
        kind === "SVG"
          ? /请在当前图表中重新点击导出/
          : /请在当前表格中重新点击导出/,
      ),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "重试" })).toBeNull();
    expect(screen.queryByText(/private request payload/)).toBeNull();
    expect(screen.queryByText(`已发起${kind}下载`)).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(revokeObjectURL).toHaveBeenCalledExactlyOnceWith("blob:export-test");
    if (kind === "SVG") {
      fireEvent.click(screen.getByRole("button", { name: "显示系列：P95" }));
    } else {
      fireEvent.change(screen.getByRole("searchbox", { name: "搜索轮次" }), {
        target: { value: "没有匹配的轮次" },
      });
    }
    fireEvent.click(button);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(screen.getByText(`已发起${kind}下载`)).toBeTruthy();
    expect(downloads).toHaveLength(1);
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(revokeObjectURL).toHaveBeenCalledTimes(2);
    const content = await readExport(createObjectURL.mock.calls[1][0]);
    if (kind === "SVG") {
      expect(content).not.toContain('data-point-y="200"');
      expect(content).not.toContain("P95");
      expect(content).toContain("延迟");
    } else {
      expect(content).not.toContain("并发 4");
      expect(content).not.toContain("200 ms");
      expect(content).toBe(
        '"Trial","状态","目标并发（请求）","workload_rps:value","ttft:p95"',
      );
    }
  },
);

it.each(["SVG", "表格"] as const)(
  "reports %s preparation failure without announcing a download or revoking an uncreated URL",
  async (kind) => {
    const button = renderExport(kind);
    createObjectURL.mockImplementationOnce(() => {
      throw new Error("private preparation details");
    });
    fireEvent.click(button);
    await act(() => vi.advanceTimersByTimeAsync(1001));
    expect(screen.getByText(`${kind}导出失败`)).toBeTruthy();
    expect(screen.queryByText(`已发起${kind}下载`)).toBeNull();
    expect(screen.queryByText(/private preparation details/)).toBeNull();
    expect(downloads).toHaveLength(0);
    expect(revokeObjectURL).not.toHaveBeenCalled();
  },
);
